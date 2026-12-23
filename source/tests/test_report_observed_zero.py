"""แยกวันที่เห็นตัวนับคงเดิมจากวันตั้งต้นและวันที่ไม่มีหลักฐานร่วม"""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

import database
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.monthly_history import load_usage_history
from services.shared_report_history import load_shared_counter_days
from services.slot_epoch_store import SlotEpochStore
from services.web_observations import WebObservationStore
from test_report_timezone_equivalence import HOST, SERIAL, TOTAL, _reading

START = datetime(2026, 8, 30, 10, tzinfo=UTC)
DAY = START.date()


def _seed(*minutes):
    DeviceConfigRepository().replace_all([DeviceConfig(0, "Office", HOST, serial=SERIAL)])
    web = WebObservationStore()
    anchor = web.record(0, _reading(START), at=START, serial=SERIAL, printer_name="Office")
    store = SlotEpochStore()
    epoch = store.confirm(
        store.preview(0, anchor["id"], operation="initial", actor="setup_wizard", reason="Reviewed setup")
    )
    for minute in minutes:
        at = START + timedelta(minutes=minute)
        web.record(0, _reading(at), at=at, serial=SERIAL, printer_name="Office", epoch_id=epoch)
    return web, epoch


def _daily(day=DAY, *, graph=False):
    return load_usage_history([0], granularity="daily", period_start=day, period_end=day, graph=graph)


def _rows():
    with database._open(commit=False) as conn:
        return load_shared_counter_days(conn, [0], kind="device", report_only=True)


def _assert_zero(rows):
    (row,) = rows
    assert row.day_count == row.held_days == row.incomplete_days == 0
    assert row.provisional_days == 1
    assert row.total == row.provisional_total == row.net_cost == row.provisional_net_cost == 0
    assert row.device_serial_snapshot == SERIAL


def test_observed_zero_is_visible_on_day_graph_month_and_api_without_posting():
    import web_api

    web, epoch = _seed()
    assert not _daily()
    assert web_api.report_overview(DAY, DAY)["empty"]
    at = START + timedelta(minutes=5)
    web.record(0, _reading(at), at=at, serial=SERIAL, printer_name="Office", epoch_id=epoch)
    _assert_zero(_daily())
    _assert_zero(_daily(graph=True))
    _assert_zero(load_usage_history([0]))
    result = web_api.report_overview(DAY, DAY)
    assert not result["empty"] and len(result["devices"]) == 1
    assert result["data_quality"]["status"] == "provisional"
    assert result["totals"]["usage"] == result["totals"]["net_cost"] == 0
    with database._open(commit=False) as conn:
        for table in ("billing_ledger", "daily_meter_records"):
            assert conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0] == 0


def test_missing_dates_and_standalone_openings_remain_empty_after_repeated_read():
    _seed(2 * 1440, 2 * 1440 + 1)
    assert not _daily()
    assert not _daily(DAY + timedelta(days=1))
    assert not _daily(DAY + timedelta(days=1), graph=True)
    _assert_zero(_daily(DAY + timedelta(days=2)))


def test_same_utc_instant_or_different_days_are_not_two_reads_in_one_day():
    _seed(0, 1440)
    assert not _daily()
    assert not _daily(DAY + timedelta(days=1))


def test_later_delta_replaces_the_zero_without_a_second_allocation():
    web, epoch = _seed(5)
    _assert_zero(_daily())
    at = START + timedelta(minutes=10)
    web.record(0, _reading(at, total=102), at=at, serial=SERIAL, printer_name="Office", epoch_id=epoch)
    for rows in (_daily(), load_usage_history([0])):
        (value,) = rows
        assert value.total == 0 and value.provisional_total == 2
        assert value.provisional_days == 1 and value.day_count == 0



@pytest.mark.parametrize("fault", [
    "no-total", "duplicate", "gap", "unsafe", "hold", "incomplete", "estimated",
    "missing-value", "different-count", "different-serial", "different-epoch", "same-instant",
    "wrong-day", "same-event", "reset", "bad-date", "partial-closed",
])
def test_unproven_intervals_cannot_be_reported_as_observed_zero(monkeypatch, fault):
    from services import shared_report_history as shared

    _seed(5, 10)
    rows = list(_rows())
    total = next(row for row in rows if row.field == TOTAL)
    rows.remove(total)
    if fault == "duplicate":
        rows.extend([total, total])
    elif fault == "partial-closed":
        # เหลือหลักฐานครบบางตัวนับหลังตัดรอบที่ข้ามวันปิดบัญชีออก
        old = DAY - timedelta(days=1)
        rows.extend([total, replace(total, field="historical.counter", covered_days=(old, DAY))])
        monkeypatch.setattr("services.monthly_history._closed_usage_days", lambda slots: {(0, old)})
    elif fault != "no-total":
        changes = {
            "gap": {"covered_days": (DAY, DAY + timedelta(days=1))},
            "unsafe": {"billing_safe": False},
            "hold": {"issues": ("counter_drop",)},
            "incomplete": {"first_at": None},
            "estimated": {"estimated": True},
            "missing-value": {"opening": None, "closing": None},
            "different-count": {"count": 2},
            "different-serial": {"serial": "OTHER"},
            "different-epoch": {"epoch_id": "OTHER"},
            "same-instant": {"last_at": "2026-08-30T17:00:00+07:00"},
            "wrong-day": {"last_at": (START + timedelta(days=1)).isoformat()},
            "same-event": {"evidence_ids": (total.evidence_ids[0],) * 2},
            "reset": {"opening": total.closing + 1},
            "bad-date": {"first_at": "invalid"},
        }[fault]
        rows.append(replace(total, **changes))
        if fault in {"same-instant", "wrong-day", "bad-date"}:
            rows = [replace(row, **changes) for row in rows]
    monkeypatch.setattr(shared, "load_shared_counter_days", lambda *args, **kwargs: rows)
    assert not _daily()


def test_known_zero_does_not_confirm_missing_prices_or_reuse_a_cached_charge(monkeypatch):
    from services import shared_billing

    _seed(5)
    with database._open() as conn:
        conn.execute("DELETE FROM price_history WHERE device_slot=0")
    monkeypatch.setattr(shared_billing, "recorded_shared_meter_charge",
                        lambda *args: pytest.fail("zero evidence is not proof of a charge"))
    rows = _daily()
    _assert_zero(rows)
    assert not rows[0].provisional_cost_available
