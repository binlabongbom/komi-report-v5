"""Independent arithmetic through the Collector worker and report/export entry points.

All names, hosts and counters are synthetic. Expected figures below come from
the explicit opening/closing meter pairs, not another presentation function.
"""
from datetime import UTC, date, datetime, timedelta, timezone
from threading import Event

import pytest
from openpyxl import load_workbook

import database
from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
from services.background_polling import BackgroundPollingCoordinator
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.monthly_history import load_usage_history
from services.pricing import PriceList, PricingRepository
from services.raw_counter_history import load_raw_counter_history
from services.report_export_job import export_report_selection
from services.report_snapshot import load_report_snapshot
from services.snmp_probe import SnmpProbeResult
from services.subject_history import SubjectDailyCacheStore, load_subject_history


DAY = date(2026, 8, 14)
# Bangkok's UTC+07 offset on the fixture date; no OS tzdata dependency on Windows.
THAI = timezone(timedelta(hours=7), "Asia/Bangkok")
OPENING = {
    "total.total": 100,
    "print.total": 70, "print.full_color_total": 20, "print.full_color_large": 5,
    "print.bw_total": 50, "print.bw_large": 10,
    "copy.total": 30, "copy.full_color_total": 10, "copy.full_color_large": 2,
    "copy.bw_total": 20, "copy.bw_large": 4,
    "scan_fax.print_total": 0, "scan_fax.document_read_total": 40,
    "duplex.total": 20,
    "paper.full_color.a3": 7, "paper.bw.a3": 14,
    "paper.full_color.a4": 23, "paper.bw.a4": 56,
}
CLOSING = {
    "total.total": 130,
    "print.total": 90, "print.full_color_total": 28, "print.full_color_large": 8,
    "print.bw_total": 62, "print.bw_large": 12,
    "copy.total": 40, "copy.full_color_total": 14, "copy.full_color_large": 3,
    "copy.bw_total": 26, "copy.bw_large": 6,
    "scan_fax.print_total": 0, "scan_fax.document_read_total": 49,
    "duplex.total": 27,
    "paper.full_color.a3": 11, "paper.bw.a3": 18,
    "paper.full_color.a4": 31, "paper.bw.a4": 70,
}


def reading(values, stamp, kind):
    counters = [WebCounterValue("counter." + field, field, value, "Device", "fixture." + field)
                for field, value in values.items()]
    if kind:
        counters.extend(WebCounterValue(
            f"counter.{kind}.{field}", field, value, kind, f"fixture.{kind}.007.{field}",
            subject_type=kind, subject_id="007", subject_name="Synthetic Team",
        ) for field, value in values.items())
    return MeterReading("printer.invalid", stamp.astimezone(UTC).isoformat(), tuple(counters),
                        "arithmetic-fixture", WebAuthState.ADMIN)


class FixedProbe:
    def read(self, host):
        # A heartbeat is a different observation; it must never replace Web
        # billing counters or be added to the authenticated subject's pages.
        return SnmpProbeResult(9000, "Synthetic model", "SYNTHETIC-METER")


class FixedReader:
    def __init__(self, entry):
        self.entry = entry

    def read(self, host):
        return self.entry


@pytest.mark.parametrize("kind", [None, "user", "account", "track"])
def test_collector_to_report_and_excel_preserves_operation_arithmetic(tmp_path, kind):
    database.set_waste_paper_pct(0)
    device = DeviceConfig(0, "Synthetic Printer", "printer.invalid", serial="SYNTHETIC-METER")
    repository = DeviceConfigRepository()
    repository.replace_all([device])
    PricingRepository().set_prices(0, DAY, PriceList(a3_color=8, a3_bw=2, a4_color=4, a4_bw=1))
    cache, subjects = DailyCacheStore(), SubjectDailyCacheStore()
    # 00:15 Bangkok is the preceding UTC date. Persist the observation's local
    # accounting day, not the date obtained by truncating the transmitted UTC.
    clock = [datetime(2026, 8, 14, 0, 15, tzinfo=THAI)]
    reader = FixedReader(reading(OPENING, clock[0], kind))
    collector = BackgroundPollingCoordinator(repository, probe=FixedProbe(), reader=reader,
        cache=cache, subject_cache=subjects, clock=lambda: clock[0])
    try:
        assert collector._poll_device(repository.get(0), force_web=True)
        clock[0] = clock[0].replace(hour=1)
        reader.entry = reading(CLOSING, clock[0], kind)
        assert collector._poll_device(repository.get(0), force_web=True)
        # Retry the exact immutable observation. No second delta may be posted.
        assert collector._poll_device(repository.get(0), force_web=True)
    finally:
        collector.stop(wait=True)
    cache.finalize(0, DAY)
    subjects.finalize(0, DAY)
    daily, = load_usage_history([0], granularity="daily", cache=cache,
                               period_start=DAY, period_end=DAY)
    # Print: color 8 = A3 3 + A4 5; BW 12 = A3 2 + A4 10.
    # Copy: color 4 = A3 1 + A4 3; BW 6 = A3 2 + A4 4.
    assert (daily.total, daily.print_color, daily.print_bw, daily.copy_color, daily.copy_bw) == (30, 8, 12, 4, 6)
    assert (daily.print_a3_color, daily.print_a3_bw, daily.print_a4_color, daily.print_a4_bw,
            daily.copy_a3_color, daily.copy_a3_bw, daily.copy_a4_color, daily.copy_a4_bw) == (3, 2, 5, 10, 1, 2, 3, 4)
    assert daily.scan == 9  # neither scans nor seven duplex sheets add pages
    # (3+1)*8 + (2+2)*2 + (5+3)*4 + (10+4)*1 = 86 THB.
    assert daily.gross_cost == daily.net_cost == 86
    raw = load_raw_counter_history([0], period_start=DAY, period_end=DAY)
    device_total, = [r for r in raw if not r.subject_type and r.canonical_field == "counter.total.total"]
    assert device_total.record_date == DAY and device_total.delta_value == 30
    snapshot = load_report_snapshot(1, (DAY.isoformat(), DAY.isoformat()), cache=cache,
        subject_cache=subjects, repository=repository, database_path=database.get_db_path(), cancelled=Event())
    model = snapshot.data["prepared_models"]
    if kind:
        subject, = load_subject_history([0], cache=subjects, period_start=DAY, period_end=DAY)
        assert subject.subject_id == "007" and subject.period_usage == 30
        row, = model["users"]
        assert row["usage"] == 30 and not model["public_users"]
    else:
        assert not model["users"]
        row, = model["public_users"]
        assert row["usage"] == 30 and row["by_slot"][0]["cost"] == 0
        assert not row["by_slot"][0]["cost_available"]
    target = export_report_selection(tmp_path / "arithmetic.xlsx", DAY, DAY,
        database_path=database.get_db_path(), devices=(device,), language="en",
        sections=("printers", "users", "daily"), cancelled=Event(), progress=lambda *args: None)
    book = load_workbook(target, data_only=True)
    try:
        printer, = book["Printer usage"].iter_rows(min_row=5, values_only=True)
        # Ten operation buckets alternate page/cost cells, followed by scan,
        # print, copy, pages, cost and status. Check independent scalar totals.
        assert printer[-6:-1] == (9, 20, 10, 30, 86)
        daily_row, = book["Daily usage"].iter_rows(min_row=5, values_only=True)
        assert daily_row[0].date() == DAY and daily_row[-2:] == (30, 86)
        user_row, = book["Users"].iter_rows(min_row=5, values_only=True)
        if kind:
            assert user_row[-2] == 30
            assert user_row[1:3] == (kind, "007")
            assert book["Users"].cell(5, 3).data_type == "s"
        else:
            # Public is an optional screen grouping, not an authenticated
            # account. Existing export policy must not invent its login/charge.
            assert user_row[-2:] == (None, None)
    finally:
        book.close()


def test_bangkok_midnight_rollover_posts_each_day_once_and_preserves_interval(tmp_path):
    device = DeviceConfig(0, "Synthetic Printer", "printer.invalid", serial="SYNTHETIC-METER")
    repository = DeviceConfigRepository()
    repository.replace_all([device])
    PricingRepository().set_prices(0, DAY, PriceList())
    cache, subjects = DailyCacheStore(), SubjectDailyCacheStore()
    clock = [datetime(2026, 8, 14, 23, 50, tzinfo=THAI)]
    reader = FixedReader(reading(OPENING, clock[0], "track"))
    collector = BackgroundPollingCoordinator(repository, probe=FixedProbe(), reader=reader,
        cache=cache, subject_cache=subjects, clock=lambda: clock[0])
    tomorrow = DAY + timedelta(days=1)
    try:
        assert collector._poll_device(repository.get(0), force_web=True)
        clock[0] += timedelta(minutes=20)
        reader.entry = reading(CLOSING, clock[0], "track")
        assert collector._poll_device(repository.get(0), force_web=True)
        assert collector._poll_device(repository.get(0), force_web=True)
    finally:
        collector.stop(wait=True)
    # The actual Collector rollover finalizes yesterday before caching today.
    # Repeating finalization must not duplicate the already posted interval.
    for _ in range(2):
        cache.finalize(0, DAY)
        cache.finalize(0, tomorrow)
        subjects.finalize(0, DAY)
        subjects.finalize(0, tomorrow)
    daily = load_usage_history([0], granularity="daily", cache=cache,
                               period_start=DAY, period_end=tomorrow)
    assert {r.period_start: r.total for r in daily} == {DAY: 0, tomorrow: 30}
    tracks, = load_subject_history([0], cache=subjects, period_start=DAY, period_end=tomorrow)
    assert tracks.subject_id == "007" and tracks.period_usage == 30
    raw = load_raw_counter_history([0], period_start=DAY, period_end=tomorrow)
    assert {(r.record_date, r.delta_value) for r in raw
            if r.canonical_field == "counter.total.total" and not r.subject_type} == {(DAY, 0), (tomorrow, 30)}
    with database._open(commit=False) as conn:
        assert conn.execute("SELECT record_date, count(*) FROM daily_meter_records GROUP BY record_date ORDER BY record_date").fetchall() == [
            (DAY.isoformat(), 1), (tomorrow.isoformat(), 1)]
        assert conn.execute("SELECT count(*) FROM billing_ledger WHERE entry_kind='posting'").fetchone()[0] == 2
