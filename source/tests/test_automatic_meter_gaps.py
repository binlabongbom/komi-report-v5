from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

import database
from komi_snmp_profiler.credential_store import SessionCredentialStore
from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.monthly_history import load_usage_history
from services.pricing import PriceList, PricingRepository
from services.shared_billing import SharedBillingService
from services.slot_epoch_store import SlotEpochStore
from services.web_observations import WebObservationStore

BEFORE = datetime(2026, 12, 11, 9, tzinfo=UTC)
RESUMED = BEFORE + timedelta(days=3)
ALLOCATED = RESUMED.date() - timedelta(days=1)
FIELDS = ("counter.total.total", "counter.print.total", "counter.print.full_color_total",
          "counter.print.full_color_a4")


@pytest.fixture
def fleet(tmp_path):
    original = database.get_db_path()
    database.set_db_path(tmp_path / "meter-gaps.db")
    try:
        database.init_db()
        devices = [DeviceConfig(slot, name, f"192.0.2.{slot + 1}", serial=f"DEMO{slot}")
                   for slot, name in enumerate(("C368", "C458", "C450i"))]
        DeviceConfigRepository(SessionCredentialStore()).replace_all(devices)
        for device in devices:
            PricingRepository().set_prices(device.slot, BEFORE.date(), PriceList(a4_color=2))
            baseline = observe(device, BEFORE, 100)
            store = SlotEpochStore()
            store.confirm(store.preview(device.slot, baseline['id'], operation='initial',
                                        actor='test', reason='Verified opening meter'))
        yield devices
    finally:
        database.set_db_path(original)


def observe(device, at, value):
    reading = MeterReading(device.host, at.isoformat(), tuple(
        WebCounterValue(field, field, value, field, "Web/Total") for field in FIELDS
    ), "web_connection_admin_read_only", WebAuthState.ADMIN)
    head = SlotEpochStore().head(device.slot)
    return WebObservationStore().record(device.slot, reading, serial=device.serial,
                                        printer_name=device.name, at=at, epoch_id=head['id'] if head else None)


def posted_amounts():
    with database._open(commit=False) as conn:
        return conn.execute('SELECT device_slot,record_date,net_cents FROM billing_ledger ORDER BY device_slot').fetchall()


def test_gap_waits_for_all_printers_and_posts_once_even_with_concurrent_runs(fleet):
    service = SharedBillingService()
    service.enable_automatic_gaps(BEFORE.date())
    for device, value in zip(fleet[:2], (105, 108), strict=False):
        observe(device, RESUMED, value)
    assert service.post_verified_gaps(RESUMED.date()) == ()
    assert posted_amounts() == []

    observe(fleet[2], RESUMED, 103)
    with ThreadPoolExecutor(max_workers=2) as pool:
        runs = [pool.submit(service.post_verified_gaps, RESUMED.date()) for _ in range(2)]
        assert sorted(len(run.result()) for run in runs) == [0, 3]
    assert posted_amounts() == [(slot, ALLOCATED.isoformat(), cents)
                                for slot, cents in enumerate((1000, 1600, 600))]

    for device, value in zip(fleet, (105, 108, 103), strict=False):
        observe(device, RESUMED + timedelta(minutes=2), value)
    assert service.post_verified_gaps(RESUMED.date()) == ()
    rows = load_usage_history([0, 1, 2], granularity='daily', today=RESUMED.date())
    assert sum(row.total for row in rows) == 16
    assert sum(row.net_cost for row in rows) == 32
    assert sum(row.provisional_total for row in rows) == 0


def test_zero_usage_recovers_the_fleet_without_a_charge_and_late_reads_cannot_rebill(fleet):
    service = SharedBillingService()
    service.enable_automatic_gaps(BEFORE.date())
    for device, value in zip(fleet, (105, 108, 100), strict=False):
        observe(device, RESUMED, value)
    assert len(service.post_verified_gaps(RESUMED.date())) == 2

    first = fleet[0]
    observe(first, BEFORE + timedelta(days=1), 102)
    observe(first, RESUMED - timedelta(minutes=15), 104)
    observe(first, RESUMED + timedelta(minutes=1), 107)
    assert service.post_verified_gaps(RESUMED.date()) == ()
    assert posted_amounts() == [(0, ALLOCATED.isoformat(), 1000), (1, ALLOCATED.isoformat(), 1600)]
    for graph in (False, True):
        rows = load_usage_history([0], granularity='daily', today=RESUMED.date(), graph=graph)
        assert sum(row.total + row.provisional_total for row in rows) == 7
        assert sum(row.net_cost + row.provisional_net_cost for row in rows) == 14
    resumed, = load_usage_history([0], granularity='daily', today=RESUMED.date(),
                                  period_start=RESUMED.date(), period_end=RESUMED.date())
    assert (resumed.provisional_total, resumed.provisional_net_cost) == (2, 4)


def test_gap_crossing_a_price_change_stays_pending_for_the_fleet(fleet):
    service = SharedBillingService()
    service.enable_automatic_gaps(BEFORE.date())
    PricingRepository().set_prices(2, ALLOCATED, PriceList(a4_color=3))
    for device in fleet:
        observe(device, RESUMED, 105)
    assert service.post_verified_gaps(RESUMED.date()) == ()
    assert posted_amounts() == []


def test_staggered_recovery_settles_the_overlapping_gap_as_one_fleet(fleet):
    service = SharedBillingService()
    service.enable_automatic_gaps(BEFORE.date())
    for device in fleet[:2]:
        observe(device, RESUMED, 105)
    next_day = RESUMED + timedelta(days=1)
    observe(fleet[2], next_day, 110)
    assert service.post_verified_gaps(next_day.date()) == ()
    for device in fleet[:2]:
        observe(device, next_day, 105)
    assert len(service.post_verified_gaps(next_day.date())) == 3
    assert posted_amounts() == [(0, ALLOCATED.isoformat(), 1000), (1, ALLOCATED.isoformat(), 1000),
                                (2, RESUMED.date().isoformat(), 2000)]


def test_enabling_automatic_posting_does_not_backfill_earlier_approved_dates(fleet):
    service = SharedBillingService()
    service.enable_automatic_gaps(RESUMED.date())
    for device in fleet:
        observe(device, RESUMED, 105)
    assert service.post_verified_gaps(RESUMED.date()) == ()
    assert posted_amounts() == []
