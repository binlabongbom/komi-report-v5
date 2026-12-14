from datetime import UTC, datetime, timedelta

import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

import database
from komi_snmp_profiler.credential_store import SessionCredentialStore
from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
from services.activity_timeline import KINDS, load_day, record_event
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.sync_schedule import default_schedule_windows, dump_schedule_windows
from services.web_observations import WebObservationStore
from ui.pages.reading_timeline import LABELS, ReadingTimeline


@pytest.fixture
def fleet(tmp_path):
    original = database.get_db_path()
    path = tmp_path / "timeline.db"
    database.set_db_path(path)
    try:
        database.init_db()
        devices = [DeviceConfig(i, f"Printer {i}", f"192.0.2.{i+1}", serial=f"S{i}") for i in range(3)]
        DeviceConfigRepository(SessionCredentialStore()).replace_all(devices)
        yield devices
    finally:
        database.set_db_path(original)


def test_exact_local_day_success_no_duplicate_and_independent_database_time(fleet):
    day = datetime(2026, 12, 11)
    at = day.replace(hour=23, minute=59, second=59, microsecond=999900).astimezone()
    stamp = at.astimezone(UTC)
    device = fleet[2]
    total = WebCounterValue("counter.total.total", "Total", 200, "Total", "Meter")
    user = WebCounterValue("counter.account.print.total", "Total", 0, "Account", "Track",
                           subject_type="account", subject_id="007", subject_name="PRIVATE")
    reading = MeterReading(device.host, stamp.isoformat(), (total, user),
                           "web_connection_admin_read_only", WebAuthState.ADMIN)
    store = WebObservationStore()
    store.record(2, reading, serial=device.serial, printer_name=device.name, at=stamp)
    with database._open() as db:
        db.execute("UPDATE web_observations SET recorded_at=?", ((stamp + timedelta(seconds=2)).isoformat(),))
    record_event("snmp", device, at=stamp, amount=200)
    record_event("web", device, at=at, amount=1)
    record_event("user", device, at=stamp, amount=1)
    record_event("web_error", fleet[0], at=at)
    with database.report_read_database(database.get_db_path()):
        data = load_day(day.date())
        after = load_day(day.date() + timedelta(days=1))
    assert sorted(m.kind for m in data.marks) == ["snmp", "user", "web", "web_error"]
    assert [m.kind for m in after.marks] == ["db_web"]
    assert all(m.identity == (2, "S2") for m in data.marks if m.kind != "web_error")
    assert "PRIVATE" not in repr(data)
    assert not data.incomplete
    assert load_day(day.date()).marks == data.marks
    with database._open(commit=False) as db:
        assert db.execute("SELECT COUNT(*) FROM activity_timeline").fetchone()[0] == 4
        assert db.execute("SELECT COUNT(*) FROM billing_ledger").fetchone()[0] == 0


def test_schedule_changes_do_not_rewrite_earlier_hours_or_count_billing_as_an_edit(fleet):
    saturday = datetime(2026, 12, 12, 12).astimezone()
    plan = dump_schedule_windows(default_schedule_windows())
    database.set_cfg("sync_schedule_windows", plan)
    with database._open() as db:
        db.execute("UPDATE config_log SET changed_at=? WHERE config_key='sync_schedule_windows'",
                   (saturday.astimezone(UTC).isoformat(),))
        db.execute("INSERT INTO config_log(config_key,changed_at) VALUES(?,?)",
                   ("shared_billing:receipt", saturday.isoformat()))
    data = load_day(saturday.date())
    assert data.bands[0].start == 0 and data.bands[-1].end == 1440
    assert all(b.snmp != "—" for b in data.bands if b.start < 720)
    assert data.bands[-1].start == 720 and data.bands[-1].snmp == "—"
    assert [m.kind for m in data.marks] == ["schedule"]
    assert all(b.snmp != "—" for b in load_day(saturday.date() - timedelta(days=1)).bands)
    assert load_day(saturday.date() + timedelta(days=1)).bands[0].snmp == "—"


def test_window_and_config_events_survive_reopen_without_secret_values(fleet):
    for kind in ("open", "minimize", "restore", "tray", "close"):
        record_event(kind)
    database.set_cfg("autostart_enabled", "1")
    database.set_cfg("autostart_enabled", "1")
    database.set_settings_password("not-in-timeline")
    database.init_db()
    data = load_day(datetime.now().date())
    assert [m.kind for m in data.marks if m.lane in ("window", "app")] == [
        "open", "minimize", "restore", "tray", "close"]
    assert [m.kind for m in data.marks].count("autostart") == 1
    assert "password" in [m.kind for m in data.marks]
    assert "not-in-timeline" not in repr(data)
    assert set(LABELS) == set(KINDS)


def test_chart_filter_click_zoom_navigation_and_slot_replacement(fleet):
    app = QApplication.instance() or QApplication([])
    stamp = datetime.now().replace(hour=10, minute=14, second=51).astimezone()
    record_event("open", at=stamp - timedelta(seconds=10))
    record_event("snmp", fleet[0], at=stamp - timedelta(seconds=5), amount=123)
    record_event("web", fleet[2], at=stamp, amount=96)
    record_event("user", fleet[2], at=stamp, amount=10)
    record_event("db_snapshot", fleet[2], at=stamp + timedelta(milliseconds=250))
    old = DeviceConfig(2, "Old printer", "192.0.2.12", serial="OLD")
    record_event("snmp", old, at=stamp, amount=100)
    panel = ReadingTimeline()
    panel.resize(980, 530)
    panel.show()
    try:
        panel._loaded(load_day(stamp.date()))
        app.processEvents()
        chart = panel.chart
        assert len(chart.marks) == 6
        panel.printer.setCurrentIndex(3)
        assert {m.kind for m in chart.marks} == {"open", "web", "user", "db_snapshot"}
        assert panel.printer.currentData() == (2, "S2")
        user = next(m for m in chart.marks if m.kind == "user")
        pos = QPoint(round(chart.x(user.minute)) - 1, int(chart.top + chart.row_height * 3.5))
        QTest.mouseDClick(chart, Qt.MouseButton.LeftButton, pos=pos)
        assert chart.span == 60 and chart.start == 600
        assert "User / Account" in panel.details.toPlainText().splitlines()[0]
        panel.previous.click()
        assert chart.start == 540 and not chart.marks
        panel.next.click()
        assert chart.start == 600 and len(chart.marks) == 4
        panel._loaded(load_day(stamp.date()))
        assert panel.printer.currentData() == (2, "S2")
        panel.scale.setCurrentIndex(0)
        assert chart.start == 0 and chart.span == 1440
    finally:
        panel.reader.shutdown()
        panel.close()


def test_only_overdue_printer_turns_red_and_next_good_read_closes_span(fleet):
    start = datetime(2026, 12, 11, 10).astimezone()
    record_event("open", at=start)
    for device in fleet:
        record_event("snmp", device, at=start, amount=123)
    for device in fleet[1:]:
        record_event("snmp", device, at=start + timedelta(minutes=5, seconds=30), amount=123)
    assert not load_day(start.date(), now=start + timedelta(minutes=5, seconds=55)).gaps
    for device in fleet:
        record_event("snmp", device, at=start + timedelta(minutes=10), amount=123)
    data = load_day(start.date(), now=start + timedelta(minutes=11))
    assert [(g.lane, g.identity, g.start, g.end) for g in data.gaps] == [("snmp", (0, "S0"), 605, 610)]
    assert not load_day(start.date() - timedelta(days=1), now=start).gaps
    app = QApplication.instance() or QApplication([])
    panel = ReadingTimeline()
    panel.resize(1000, 540)
    panel.show()
    try:
        panel._loaded(data)
        panel._zoom(607)
        app.processEvents()
        chart = panel.chart
        x, y = int(chart.x(607)), int(chart.top + chart.row_height * 1.77)
        rendered = chart.grab().toImage()
        scale = rendered.devicePixelRatio()
        # The selection line at 10:07 is intentionally painted over the gap.
        assert all(any(rendered.pixelColor(int(chart.x(t) * scale) + dx, int(y * scale)).name() == "#d12438"
                       for dx in range(4)) for t in (606, 608, 609))
        QTest.mouseClick(chart, Qt.MouseButton.LeftButton, pos=QPoint(x, y))
        assert "Printer 0" in panel.details.toPlainText().splitlines()[0]
        panel.printer.setCurrentIndex(2)
        assert not chart.gaps
    finally:
        panel.reader.shutdown()
        panel.close()


def test_missing_save_matches_exact_observation_across_printers_and_reloads(fleet):
    start = datetime(2026, 12, 11, 11).astimezone()
    at = start + timedelta(seconds=10)
    record_event("open", at=start)
    for device in fleet:
        record_event("snmp", device, at=start)
    for device in fleet[:2]:
        record_event("web", device, at=at)
    record_event("user", fleet[0], at=at)
    record_event("db_snapshot", fleet[0], at=at + timedelta(seconds=5))
    from services.account_print import save_snapshot
    def persist(device, stamp):
        save_snapshot(database.get_db_path(), device, stamp.astimezone(UTC).isoformat(), {"007": 1})
    persist(fleet[1], at)
    assert not load_day(start.date(), now=at + timedelta(seconds=40)).gaps
    later = at + timedelta(minutes=2)
    persist(fleet[0], later)
    data = load_day(start.date(), now=at + timedelta(minutes=3))
    assert len(data.gaps) == 1
    gap = data.gaps[0]
    assert (gap.lane, gap.identity) == ("db", (0, "S0"))
    assert gap.end - gap.start == pytest.approx(2)
    persist(fleet[0], at)
    assert not load_day(start.date(), now=at + timedelta(minutes=3)).gaps


def test_conditional_web_only_expected_after_policy_request_and_no_disabled_slots(fleet):
    start = datetime(2026, 12, 11, 11).astimezone()
    with database._open() as db:
        db.execute("UPDATE devices SET enabled=0 WHERE slot=2")
    record_event("open", at=start)
    for device in fleet[:2]:
        record_event("snmp", device, at=start)
    record_event("web_due", fleet[0], at=start)
    data = load_day(start.date(), now=start + timedelta(minutes=2))
    assert [(g.lane, g.identity) for g in data.gaps] == [("web", (0, "S0"))]
    assert "web_due" not in {m.kind for m in data.marks}


def test_schedule_holes_midnight_and_device_replacements_are_not_outages():
    from services.activity_timeline import Band
    from services.timeline_gaps import find_gaps
    midnight = datetime(2026, 12, 11).astimezone()
    before = midnight - timedelta(hours=3)
    old, new = (0, "before"), (0, "after")
    bands = (Band(0, 10, "", "", "", 5, 5), Band(10, 30, "", "", ""), Band(30, 60, "", "", "", 5))
    gaps = find_gaps(midnight.date(), bands, now=midnight + timedelta(minutes=38), first=before,
                     enabled={new: "New"}, fleet_edits=[(midnight + timedelta(minutes=30), {old: "Old"})],
                     events={old: {"snmp": [-1, 4, 9], "web": [-1]}, new: {"snmp": [30]}}, saved={})
    assert {(g.lane, g.identity, g.start, g.end) for g in gaps} == {
        ("web", old, 4, 10), ("snmp", new, 35, 38),
    }


def test_status_tab_defaults_to_timeline_even_after_choosing_history(fleet):
    from ui.settings.legacy import PageSettings
    from ui.settings.page import PageSettingsV5
    app = QApplication.instance() or QApplication([])
    page = PageSettingsV5(PageSettings())
    page.resize(1080, 730)
    page.show()
    try:
        app.processEvents()
        tabs = page.section_tabs
        bar = tabs.tabBar()
        def click_status():
            QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(2).center())
            app.processEvents()
            assert page.activity.views.currentWidget() is page.activity.audit
        click_status()
        page.activity.view_mode.setCurrentIndex(1)
        assert page.activity.views.currentIndex() == 1
        click_status()
        page.activity.view_mode.setCurrentIndex(0)
        tabs.setCurrentIndex(0)
        click_status()
        page.activity.view_mode.setCurrentIndex(1)
        page.show_activity()
        assert page.activity.views.currentWidget() is page.activity.audit
    finally:
        page.activity.audit.reader.shutdown()
        page.close()
