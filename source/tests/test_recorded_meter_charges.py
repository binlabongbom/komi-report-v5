from datetime import UTC, datetime, timedelta
from fractions import Fraction

import pytest

import database
from komi_snmp_profiler.credential_store import SessionCredentialStore
from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.monthly_history import load_usage_history
from services.pricing import PriceList, PricingRepository
from services.reconciliation import reconcile_web_counters
from services.report_excel_export import build_daily_category_costs
from services.shared_billing import SharedBillingService
from services.shared_report_history import SharedCounterDay

FIELDS = ("counter.total.total", "counter.print.total", "counter.print.full_color_total",
          "counter.print.full_color_a4")
START = datetime(2026, 12, 11, 9, tzinfo=UTC)


@pytest.fixture
def charge_store(tmp_path):
    original = database.get_db_path()
    database.set_db_path(tmp_path / "charges.db")
    try:
        database.init_db()
        device = DeviceConfig(0, "Printer", "192.0.2.1", serial="METER")
        DeviceConfigRepository(SessionCredentialStore()).replace_all([device])
        PricingRepository().set_prices(0, START.date(), PriceList(a4_color=2))
        yield device, DailyCacheStore()
    finally:
        database.set_db_path(original)


def save_read(cache, device, stamp, meter):
    reading = MeterReading(device.host, stamp.isoformat(), tuple(
        WebCounterValue(field, field, meter, field, "Web/Total") for field in FIELDS
    ), "web_connection_admin_read_only", WebAuthState.ADMIN)
    return cache.update_reading(0, reading, at=stamp,
                                reconciliation=reconcile_web_counters(dict.fromkeys(FIELDS, meter)))


def test_recorded_local_charge_replaces_amount_and_keeps_price_on_rollover(charge_store):
    device, cache = charge_store
    day = START.date()
    save_read(cache, device, START, 100)
    stamp = START + timedelta(minutes=1)
    state = save_read(cache, device, stamp, 103)
    assert state["recorded_meter_charge"]["net_cents"] == 600
    assert save_read(cache, device, stamp, 103)["recorded_meter_charge"]["net_cents"] == 600
    assert save_read(cache, device, stamp + timedelta(minutes=1), 103)["recorded_meter_charge"]["net_cents"] == 600
    save_read(cache, device, stamp + timedelta(minutes=2), 105)

    records = load_usage_history([0], granularity="daily", today=day, cache=cache)
    current, = records
    assert (current.total, current.net_cost, current.provisional_total) == (5, 10, 0)
    assert build_daily_category_costs(records)[0].a4_color == 10

    PricingRepository().set_prices(0, day, PriceList(a4_color=9))
    assert cache.finalize(0, day) is not None
    history, = load_usage_history([0], granularity="daily", today=day, cache=cache)
    assert (history.total, history.net_cost, history.provisional_total) == (5, 10, 0)
    with database._open(commit=False) as conn:
        assert conn.execute("SELECT entry_kind, net_cents FROM billing_ledger").fetchall() == [("posting", 1000)]


def test_report_keeps_unposted_day_when_another_writer_posts_between_reads(charge_store, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from services import billing_ledger, monthly_history

    device, cache = charge_store
    day = START.date()
    save_read(cache, device, START, 100)
    save_read(cache, device, START + timedelta(minutes=1), 103)
    # Stop rollover after its daily row commits, before the first ledger posting.
    pending = []
    with monkeypatch.context() as patch:
        patch.setattr(billing_ledger, "post_daily_record", pending.append)
        assert cache.finalize(0, day) is None
    record_id, = pending
    ledger_rows = monthly_history._ledger_rows

    def post_after_ledger_read(*args):
        rows = ledger_rows(*args)
        assert rows == []
        # Force the second connection to commit before the daily-row exclusion
        # runs. No sleeps or assumptions about which worker is scheduled first.
        with ThreadPoolExecutor(max_workers=1) as writer:
            assert writer.submit(billing_ledger.post_daily_record, record_id).result(timeout=5) is not None
        return rows

    with monkeypatch.context() as patch:
        patch.setattr(monthly_history, "_ledger_rows", post_after_ledger_read)
        held, = load_usage_history([0], granularity="daily", today=day, cache=cache)
    assert (held.held_days, held.day_count, held.total, held.net_cost, held.provisional_total) == (1, 0, 0, 0, 0)
    evidence, = held.held_evidence
    assert (evidence.day, evidence.reason, evidence.observed_total) == (day, "not_posted", 3)

    posted, = load_usage_history([0], granularity="daily", today=day, cache=cache)
    assert (posted.held_days, posted.day_count, posted.total, posted.net_cost, posted.provisional_total) == (0, 1, 3, 6, 0)
    assert not posted.held_evidence


def test_shared_charge_uses_journal_and_is_reported_once_after_posting(charge_store, monkeypatch):
    device, cache = charge_store
    day = START.date()
    metadata = {"printer_name": device.name, "host": device.host, "label": "", "source_path": "Web/Total"}
    rows = [
        SharedCounterDay(0, device.serial, "epoch", day, field, None, None, metadata,
                         Fraction(100), Fraction(107), Fraction(7), 2, START.isoformat(),
                         (START + timedelta(minutes=1)).isoformat(), ("first", "last"), (), (), (day,), True)
        for field in FIELDS
    ]
    monkeypatch.setattr("services.group_meter_scope.group_epoch_covers_day", lambda *_args: True)
    monkeypatch.setattr("services.shared_report_history.load_shared_counter_days", lambda *_args, **_kwargs: tuple(rows))
    monkeypatch.setattr("services.shared_billing.load_shared_counter_days", lambda *_args, **_kwargs: tuple(rows))

    save_read(cache, device, START, 200)
    stamp = START + timedelta(minutes=1)
    charge = save_read(cache, device, stamp, 203)["recorded_meter_charge"]
    assert (charge["shared_epoch"], charge["net_cents"]) == ("epoch", 1400)
    assert save_read(cache, device, stamp, 203)["recorded_meter_charge"] == charge
    current, = load_usage_history([0], granularity="daily", today=day, cache=cache)
    assert (current.total, current.net_cost, current.provisional_total) == (7, 14, 0)
    tomorrow, = load_usage_history([0], granularity="daily", today=day + timedelta(days=1), cache=cache)
    assert (tomorrow.total, tomorrow.net_cost, tomorrow.provisional_total) == (7, 14, 0)

    PricingRepository().set_prices(0, day, PriceList(a4_color=9))
    posting = SharedBillingService(today=lambda: day + timedelta(days=1))
    preview = posting.preview(0, day, day)
    assert posting.confirm(preview, actor="test", reason="Close derived day")
    report, = load_usage_history([0], granularity="daily", today=day, cache=cache)
    assert (report.total, report.net_cost, report.provisional_total) == (7, 14, 0)
