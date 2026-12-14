import time
from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import Mock, call

import pytest
from PyQt6.QtCore import QCoreApplication, QEvent, QLockFile, QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QScrollArea, QTableWidget, QToolButton, QWidget

import database
from app import MainWindow
from komi_snmp_profiler.connectors import ReadOnlyWebConnectionSession
from komi_snmp_profiler.credential_store import AdminCredential, SessionCredentialStore
from komi_snmp_profiler.meter_export import MeterCountExportConnector, parse_meter_export
from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
from services import collector_activation
from services.account_print import (
    latest_synced_status,
    latest_synced_web,
    load_snapshot,
    load_snapshot_with_previous,
    print_counts,
    read_web_and_account_print,
    save_snapshot,
    snapshot_times,
    verify_report_serial,
)
from services.background_polling import BackgroundPollingCoordinator
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.reader_status import display_time
from services.runtime_snapshots import RuntimeCounterRow, runtime_snapshots
from services.snmp_probe import PaperTrayStatus, SnmpProbeError, SnmpProbeResult, SnmpTotalProbe
from services.summary_service import build_overview_summary
from services.web_observations import WebObservationStore
from ui.pages.devices import PageImportV5


def export(values, *, printer="Printer", metadata=("Serial No.\t\tTEST",)):
    # Same three-level headings as the C450i. Different Copy, Large Size,
    # colour and overall totals make a misplaced column observable.
    lines = ["Machine Name\tbizhub C450i", *metadata,
             "Account Name\tTotal Counter\tCopy\t" + printer + "\t\t\t\tScan / Fax",
             "\t\tTotal\tTotal\t\t\tLarge Size\tTotal",
             "\t\tTotal\tBlack\tTotal\tFull Color\tTotal\tScans"]
    lines.extend(f"{name}\t155\t100\t3\t{count}\t2\t1\t4" for name, count in values)
    return parse_meter_export(("\r\n".join(lines) + "\r\n").encode("utf-16"), "Track")


def test_print_column_and_account_identity():
    assert print_counts(export([("007", 0), ("7", "1,239"), ("Public", 3), ("BoxAdmin", 2)])) == {
        "007": 0, "7": 1239, "Public": 3, "BoxAdmin": 2}


@pytest.mark.parametrize("values", [
    [], [("AT1", "")], [("", 4)], [("AT1", "-----")],
    [("AT1", "2,34")], [("AT1", 1), ("AT1", 2)], [("AT1", "-1")],
])
def test_incomplete_snapshot_is_rejected(values):
    with pytest.raises(ValueError):
        print_counts(export(values))


def test_missing_header_and_wrong_export_are_rejected():
    with pytest.raises(ValueError):
        print_counts(export([("AT1", 4)], printer="Copy"))
    with pytest.raises(ValueError):
        print_counts(replace(export([("AT1", 4)]), kind="User"))


@pytest.mark.parametrize("metadata", [(), ("Serial No.\t\t",), ("Serial No.\tTEST\tOTHER",),
                                      ("Serial No.\tOTHER", "Serial No.\tTEST")])
def test_missing_or_ambiguous_metadata_fails_closed(metadata):
    # This account must never be taken as serial metadata.
    with pytest.raises(ValueError, match="Serial"):
        verify_report_serial(export([("Serial No.", 1)], metadata=metadata), "TEST")


def test_serial_matching_preserves_punctuation_and_leading_zeroes():
    table = export([("AT1", 1)], metadata=("Serial Number\t 00Ab-12 ",))
    verify_report_serial(table, " 00ab-12 ")
    for wrong in ("00AB12", "AB-12"):
        with pytest.raises(ValueError) as failure:
            verify_report_serial(table, wrong)
        assert wrong in str(failure.value) and "00Ab-12" in str(failure.value)


def test_unconfigured_serial_stops_before_credential_lookup():
    with pytest.raises(ValueError, match="Serial|serial"):
        read_web_and_account_print(DeviceConfig(0, "Test", "192.0.2.1", serial=" "), None, None)


@pytest.fixture
def namespace(tmp_path):
    original = database.get_db_path()
    path = tmp_path / "five-three.db"
    database.set_db_path(path)
    try:
        database.init_db()
        yield path
    finally:
        database.set_db_path(original)


def test_users_table_shows_automatic_print_and_keeps_public_days(namespace, tmp_path):
    from threading import Event

    from services.monthly_history import MonthlyUsage
    from services.report_snapshot import load_report_snapshot
    from services.subject_history import SubjectDailyCacheStore, load_subject_history
    from ui.cloud_reports import CloudReportsWidget

    app = QApplication.instance() or QApplication([])
    device = DeviceConfig(0, "C450i", "192.0.2.1", model="bizhub C450i", serial="REPORT-TEST")
    repository = DeviceConfigRepository(SessionCredentialStore())
    repository.replace_all([device])
    now = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0)
    day = now.date()
    earlier = day - timedelta(days=1)
    dates = (earlier.isoformat(), day.isoformat())
    probe, reader = SnmpTotalProbe(), Mock()
    probe.read = Mock()
    subject_cache = SubjectDailyCacheStore(tmp_path / "subjects")
    coordinator = BackgroundPollingCoordinator(repository, reader=reader, probe=probe,
        cache=DailyCacheStore(tmp_path / "daily"), subject_cache=subject_cache, clock=lambda: now)
    try:
        for count in (3, 23, 23):
            now += timedelta(minutes=1)
            total = 100 + count
            probe.read.return_value = SnmpProbeResult(total, device.model, device.serial,
                total_oid=SnmpTotalProbe.PRIMARY_TOTAL_OID,
                total_candidates=((SnmpTotalProbe.PRIMARY_TOTAL_OID, total),))
            counters = (
                WebCounterValue("counter.total.total", "Total", total, "Total", "Web/Total"),
                WebCounterValue("counter.account.total.total", "Total", count, "Account", "AT/1/Total",
                                subject_type="account", subject_id="1", subject_name="AT1"),
                WebCounterValue("counter.account.print.total", "Print", count, "Account", "AT/1/Print",
                                subject_type="account", subject_id="1", subject_name="AT1"),
            )
            reader.read.return_value = MeterReading(device.host, now.isoformat(), counters,
                "web_connection_admin_read_only", WebAuthState.ADMIN)
            assert coordinator._poll_device(repository.get(0), force_web=True)
    finally:
        coordinator.stop(wait=True)
        runtime_snapshots.clear()

    assert snapshot_times(namespace, device) == []
    snapshot = load_report_snapshot(1, dates, repository=repository, cache=coordinator.cache,
                                    subject_cache=subject_cache, cancelled=Event())
    prepared = snapshot.data["prepared_models"]
    account_row, = prepared["users"]
    column, = prepared["account_print_columns"]
    assert column.by_key[account_row["key"]] == 23
    subjects = load_subject_history([0], cache=subject_cache, period_start=earlier, period_end=day)
    assert [(s.subject_id, s.period_usage, s.observed_days) for s in subjects] == [("1", 20, (day,))]
    daily = tuple(MonthlyUsage(0, d, d, pages, 0, 0, pages, 0, 0, 0, 0, 1, 0, 0,
        device_identity="serial:REPORT-TEST", print_a4_color=pages, print_available=True)
        for d, pages in ((earlier, 50), (day, 20)))
    report = CloudReportsWidget()
    try:
        report.resize(1280, 670)
        report.show()
        report.tabs.setCurrentIndex(1)
        report.set_data(records=(), daily_records=daily[:1], subjects=(), devices=(device,),
                        period=(dates[0], dates[0]), last_sync_at=None)
        report.public_user_checkbox.setChecked(True)
        table = report.users_table
        start, width = table.printer_columns["all"]
        assert (table.item(0, 0).text(), table.item(0, start + width - 2).text()) == ("Public User", "50")
        report.set_data(records=(), daily_records=daily, subjects=subjects, devices=(device,),
                        period=dates, last_sync_at=None)
        for button in (report.user_printers_button, report.user_overview_button):
            button.click()
            app.processEvents()
            rows = {table.item(i, 0).text(): i for i in range(table.rowCount())}
            start, width = next(iter(table.printer_columns.values()))
            assert table.item(rows["Public User"], start + width - 2).text() == "50"
            assert table.item(rows["AT1"], start + width - 2).text() == "20"
            assert [table.item(rows["AT1"], j).text() for j in (1, 2)] == ["1", "23"]
    finally:
        report.close()


def test_print_report_uses_latest_matching_source_in_period(namespace):
    from services.report_account_print import print_columns
    from services.web_observations import WebObservationStore

    device = DeviceConfig(0, "Printer", "192.0.2.1", serial="SER-A")
    DeviceConfigRepository(SessionCredentialStore()).replace_all([device])
    day = datetime.now().astimezone().replace(hour=10, minute=0, second=0, microsecond=0)
    period = (day.date().isoformat(), day.date().isoformat())
    row = {"key": "team", "name": "Team", "source_accounts": [(0, "serial:SER-A", "account", "007")]}
    store = WebObservationStore(namespace)

    def observe(stamp, count):
        counter = WebCounterValue("counter.account.print.total", "Print", count, "Account", "path 1",
                                  subject_type="account", subject_id="007", subject_name="Team")
        reading = MeterReading(device.host, stamp.isoformat(), (counter, replace(counter, source_path="path 2")),
                               "fixture", WebAuthState.ADMIN)
        store.record(device.slot, reading, serial=device.serial, printer_name=device.name, at=stamp)

    observe(day, 23)
    manual_time = day + timedelta(hours=1)
    save_snapshot(namespace, device, manual_time.isoformat(), {"Team": 24}, track_print={"007": 24})
    assert print_columns([device], [row], period)[0].by_key == {"team": 24}
    observe(manual_time + timedelta(minutes=1), 25)
    observe(day + timedelta(days=1), 90)
    assert print_columns([device], [row], period)[0].by_key == {"team": 25}
    assert print_columns([replace(device, serial="SER-B")], [row], period) == []


def test_history_is_atomic_and_owned(namespace):
    repo = DeviceConfigRepository(SessionCredentialStore())
    device = DeviceConfig(0, "Test", "192.0.2.1", model="C450i", serial="TEST")
    repo.replace_all([device])
    save_snapshot(namespace, device, "2026-12-01T01:00:00+00:00", {"007": 9})
    old = snapshot_times(namespace, device)
    repo.replace_all([replace(device, serial="REPLACED")])
    with pytest.raises(ValueError, match="configuration changed"):
        save_snapshot(namespace, device, "2026-12-02T01:00:00+00:00", {"007": 90})
    assert snapshot_times(namespace, device) == old
    assert snapshot_times(namespace, replace(device, serial="REPLACED")) == []
    replacement = replace(device, serial="REPLACED")
    stamp = "2026-12-03T01:00:00+00:00"
    save_snapshot(namespace, replacement, stamp, {"007": 0})
    assert load_snapshot_with_previous(namespace, replacement, stamp) == ({"007": 0}, None)
    foreign = namespace.with_name("other.db")
    foreign.write_bytes(b"unowned")
    with pytest.raises(ValueError):
        save_snapshot(foreign, device, old[0], {"007": 9})
    assert foreign.read_bytes() == b"unowned"


def test_exclusive_desktop_locks_out_both_v52_writers_and_schedules_only_selected_printers(namespace, monkeypatch):
    _qt_app = QApplication.instance() or QApplication([])
    legacy = namespace.parent / "legacy.db"
    legacy.touch()
    agent_path = legacy.with_suffix(".background-agent.lock")
    desktop_path = legacy.with_suffix(".instance.lock")
    old_agent = QLockFile(str(agent_path))
    assert old_agent.tryLock(0)
    assert not collector_activation._acquire_legacy_locks(legacy)
    old_desktop = QLockFile(str(desktop_path))
    assert old_desktop.tryLock(0)  # The failed attempt released the other lock.
    old_desktop.unlock()
    old_agent.unlock()

    locks = collector_activation._acquire_legacy_locks(legacy)
    assert len(locks) == 2
    target = DeviceConfig(2, "C450i", "192.0.2.3", model="C450i", serial="TARGET")
    second = DeviceConfig(0, "C368", "192.0.2.1", model="C368", serial="SECOND")
    other = DeviceConfig(1, "C458", "192.0.2.2", model="C458", serial="OTHER")
    legacy_config = legacy.parent / "runtime.toml"
    identities = frozenset((device.slot, device.host, device.serial) for device in (target, second))
    scope = collector_activation.DesktopMeterScope(identities, locks, legacy_config)
    monkeypatch.setattr(collector_activation, "desktop_scope", scope)
    monkeypatch.setattr(collector_activation, "desktop_exclusive_requested", True)
    monkeypatch.setattr(collector_activation, "collection_permitted", lambda: False)
    assert collector_activation.desktop_collection_permitted()
    assert not old_agent.tryLock(0) and not old_desktop.tryLock(0)
    repo = DeviceConfigRepository(SessionCredentialStore())
    repo.replace_all([target, second, other])
    poller = BackgroundPollingCoordinator(repository=repo)
    monkeypatch.setattr(poller, "_finalize_before", lambda _day: None)
    submitted = Mock()
    monkeypatch.setattr(poller, "_submit", submitted)
    try:
        poller.tick()
        assert submitted.call_args_list == [
            call(repo.get(second.slot), force_web=False),
            call(repo.get(target.slot), force_web=False),
        ]
        submitted.reset_mock()
        repo.replace_all([target, replace(second, host=other.host + "0"), other])
        poller.tick()
        submitted.assert_called_once_with(repo.get(target.slot), force_web=False)
        submitted.reset_mock()
        # A different legacy namespace must suspend the desktop collector.
        legacy_config.touch()
        poller.tick()
        submitted.assert_not_called()
    finally:
        poller.stop(wait=True)
        scope.release()
    assert old_agent.tryLock(0) and old_desktop.tryLock(0)
    old_agent.unlock()
    old_desktop.unlock()


def test_desktop_scheduler_starts_with_enabled_printers_from_settings(namespace, monkeypatch):
    _qt_app = QApplication.instance() or QApplication([])
    repo = DeviceConfigRepository(SessionCredentialStore())
    first = DeviceConfig(0, "Enabled printer", "192.0.2.1", serial="CUSTOM")
    disabled = DeviceConfig(1, "Disabled printer", "192.0.2.2", serial="DISABLED", enabled=False)
    repo.replace_all([first, disabled])

    poller = BackgroundPollingCoordinator(repository=repo)
    submitted = Mock()
    monkeypatch.setattr(poller, "_submit", submitted)
    monkeypatch.setattr(poller.archive_maintenance, "start", Mock())
    monkeypatch.setattr(poller.peer_network_runtime, "start", Mock())
    try:
        poller.pause("status_check_pending")
        poller.start()
        assert not poller.timer.isActive()
        poller.resume()
        assert poller.timer.isActive()
        poller.peer_network_runtime.start.assert_not_called()
        poller.tick()
        submitted.assert_called_once_with(repo.get(first.slot), force_web=False)

        replacement = replace(first, serial="REPLACEMENT", host="192.0.2.3")
        repo.replace_all([replacement, disabled])
        submitted.reset_mock()
        poller.tick()
        submitted.assert_called_once_with(repo.get(replacement.slot), force_web=False)
    finally:
        poller.stop(wait=True)


def _dispose_device_page(page):
    # Closing a standalone QWidget only hides it. Release its card widgets while
    # QApplication is alive, including cards queued for deletion by a refresh.
    page.close()
    page.deleteLater()
    QCoreApplication.sendPostedEvents(page, QEvent.Type.DeferredDelete)


def test_devices_page_reopens_latest_saved_print_by_physical_printer(namespace, monkeypatch):
    _qt_app = QApplication.instance() or QApplication([])
    repo = DeviceConfigRepository(SessionCredentialStore())
    first = DeviceConfig(0, "C368", "192.0.2.1", serial="FIRST")
    target = DeviceConfig(2, "C450i", "192.0.2.2", serial="TARGET")
    repo.replace_all([first, target])
    save_snapshot(namespace, target, "2026-12-01T02:00:00+00:00", {"old": 99})
    save_snapshot(namespace, target, "2026-12-01T03:00:00+00:00", {"007": 4, "Public": 0})
    page = PageImportV5(QWidget(), repository=repo)
    a, b = page._device_cards
    assert a._subject_table is None
    table = b._subject_table
    assert table.objectName() == "import_subject_table" and table.columnCount() == 5
    assert [table.horizontalHeaderItem(column).text() for column in range(5)] == [
        "ID", "Username", "Print", "Copy", "Scan",
    ]
    body = b.findChild(QScrollArea, 'device_card_view').widget().layout()
    assert body.indexOf(b._web_table.parentWidget()) < body.indexOf(table.parentWidget())
    assert len(b.findChildren(QTableWidget)) == 2
    assert table.rowCount() == 2
    assert [[table.item(i, j).text() for j in range(5)] for i in range(2)] == [
        ["—", "007", "4", "—", "—"], ["—", "Public", "0", "—", "—"]]
    assert b.findChild(QLabel, "subject_observation").text().endswith(" 4")
    assert b.findChild(QLabel, "import_web_total").text() == "—"
    assert b.findChild(QLabel, "import_snmp_total").text() == "—"
    # A live user and a saved account may have the same name but different counters.
    live_user = tuple(
        RuntimeCounterRow(f"counter.user.{field}", field, count, "Web",
                          subject_type="user", subject_id="9", subject_name="007")
        for field, count in (
            ("print.total", 15), ("print.total_print_paper", 99), ("copy.total", 3),
            ("scan_fax.document_read_total", 7), ("scan_fax.print_total", 99),
        )
    )
    snapshot = page._snapshot
    with monkeypatch.context() as patch:
        patch.setattr(page, "_snapshot", lambda d: {**snapshot(d), "subject_rows": live_user})
        page.refresh()
        mixed = page._device_cards[1]._subject_table
        assert mixed.rowCount() == 3 and mixed.columnCount() == 5
        assert [mixed.item(0, i).text() for i in range(5)] == ["9", "007", "15", "3", "7"]
        assert [mixed.item(1, i).text() for i in range(5)] == ["—", "007", "4", "—", "—"]
    repo.replace_all([first, replace(target, serial="REPLACEMENT")])
    page.refresh()
    assert page._device_cards[1]._subject_table is None
    _dispose_device_page(page)


def test_device_details_toggle_independently_and_keep_state_on_refresh(namespace):
    app = QApplication.instance() or QApplication([])
    repo = DeviceConfigRepository(SessionCredentialStore())
    printers = (
        DeviceConfig(0, "C368", "192.0.2.1", model="C368", serial="FIRST"),
        DeviceConfig(1, "C458", "192.0.2.2", model="C458", serial="SECOND"),
        DeviceConfig(2, "Printer C450i", "192.0.2.3", model="C450i", serial="TARGET"),
    )
    repo.replace_all(printers)
    printer = printers[-1]
    stamp = "2026-12-09T04:25:43+00:00"
    counters = tuple(
        WebCounterValue(f"counter.total.sample_{n}", f"Counter {n}", n, "Total", "Web/Total")
        for n in range(20)
    )
    reading = MeterReading(printer.host, stamp, counters,
                           "web_connection_admin_read_only", WebAuthState.ADMIN)
    save_snapshot(namespace, printer, stamp, {f"AT{i}": i for i in range(20)}, web=reading)
    page = PageImportV5(QWidget(), repository=repo)
    page.resize(1350, 1080)
    page.show()
    app.processEvents()
    first, _, card = page._device_cards

    def toggles(device_card):
        return tuple(device_card.findChild(QToolButton, f"device_{name}_toggle") for name in ("web", "subjects"))

    web, subjects = toggles(card)
    assert all(other.isVisible() for other in page._device_cards)
    assert not page.device_selector.isVisible()
    assert not web.isChecked() and not subjects.isChecked()
    assert not card._web_table.isVisible() and not card._subject_table.isVisible()
    collapsed_height = card.height()

    QTest.mouseClick(web, Qt.MouseButton.LeftButton)
    QTest.mouseClick(subjects, Qt.MouseButton.LeftButton)
    app.processEvents()
    body_view = card.findChild(QScrollArea, 'device_card_view')
    QTest.qWait(30)
    assert card.height() > collapsed_height, (web.isChecked(), subjects.isChecked(), card.sizeHint(),
                                              body_view.sizeHint(), body_view.widget().size(), body_view.size())
    assert card._web_table.isVisible() and card._subject_table.isVisible()
    assert card._subject_table.verticalScrollBar().maximum() > 0
    view = card.findChild(QScrollArea, 'device_card_view')
    assert view.verticalScrollBar().maximum() == 0, (page.size(), view.size(), card.size(), card.minimumSizeHint(), view.widget().minimumSizeHint())
    assert not any(button.isChecked() for button in toggles(first))

    QTest.mouseClick(web, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert not card._web_table.isVisible() and card._subject_table.isVisible()
    page.refresh()
    app.processEvents()
    card = page._device_cards[-1]
    web, subjects = toggles(card)
    assert not web.isChecked() and subjects.isChecked()
    assert card._subject_table.rowCount() == 20

    page.resize(600, 560)
    app.processEvents()
    assert page.device_selector.isVisible()
    page.device_selector.setCurrentIndex(page.device_selector.findData(printers[-1].slot))
    app.processEvents()
    assert card.isVisible() and not page._device_cards[0].isVisible() and subjects.isChecked()
    QTest.mouseClick(web, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert web.isChecked() and subjects.isChecked()
    view = card.findChild(QScrollArea, 'device_card_view')
    header = card.findChild(QWidget, 'device_card_header')
    model = next(label for label in header.findChildren(QLabel) if label.text() == printers[-1].model)
    before = header.mapTo(page, header.rect().topLeft())
    indicator_before = card._connection_indicator.mapTo(page, card._connection_indicator.rect().topLeft())
    first_detail = view.widget().mapTo(page, view.widget().rect().topLeft())
    scrollbar = view.verticalScrollBar()
    assert scrollbar.maximum() > 0
    scrollbar.setValue(scrollbar.maximum())
    app.processEvents()
    assert header.mapTo(page, header.rect().topLeft()) == before
    assert card._connection_indicator.mapTo(page, card._connection_indicator.rect().topLeft()) == indicator_before
    assert not model.visibleRegion().isEmpty()
    assert view.widget().mapTo(page, view.widget().rect().topLeft()).y() < first_detail.y()
    scrollbar_right = scrollbar.mapTo(card, QPoint(scrollbar.width(), 0)).x()
    assert card.width() - scrollbar_right == 5
    for table in (card._web_table, card._subject_table):
        assert table.rowCount() == 20 and table.viewport().height() >= 5 * table.rowHeight(0)
        assert table.horizontalHeader().length() == table.viewport().width()
        scrollbar_x = scrollbar.mapTo(view, QPoint()).x()
        table_right = table.mapTo(view, QPoint(table.width(), 0)).x()
        assert scrollbar_x - table_right == 5
        table.verticalScrollBar().setValue(3)
    positions = tuple(area.verticalScrollBar().value() for area in page._scroll_areas(card))
    assert all(position > 0 for position in positions)
    page.refresh()
    QTest.qWait(30)
    card = page._device_cards[-1]
    assert tuple(area.verticalScrollBar().value() for area in page._scroll_areas(card)) == positions
    page.resize(1350, 1080)
    app.processEvents()
    assert all(other.isVisible() for other in page._device_cards)
    assert card._subject_table.isVisible()
    _dispose_device_page(page)


def test_device_refresh_reuses_only_current_cards_and_pauses_hidden_indicators(namespace):
    app = QApplication.instance() or QApplication([])
    repo = DeviceConfigRepository(SessionCredentialStore())
    first = DeviceConfig(0, "A", "192.0.2.1", serial="FIRST")
    second = DeviceConfig(1, "B", "192.0.2.2", serial="SECOND")
    repo.replace_all([first, second])
    now = datetime.now().astimezone()
    repo.update_runtime(0, status="online", checked_at=now.isoformat())
    repo.update_runtime(1, status="online", checked_at=(now - timedelta(hours=1)).isoformat())
    page = PageImportV5(QWidget(), repository=repo)
    page.resize(1040, 680)
    page.show()
    app.processEvents()
    a, b = page._device_cards
    animation = a._connection_indicator._animation
    assert animation.state() == animation.State.Running
    assert b._connection_indicator.status == "stale"
    page.refresh()
    assert page._device_cards == [a, b]
    save_snapshot(namespace, second, now.isoformat(), {"AT1": 1234567})
    page.refresh()
    assert page._device_cards[0] is a and page._device_cards[1] is not b
    table = page._device_cards[1]._subject_table
    assert table.item(0, 2).text() == "1,234,567"
    assert table.columnWidth(2) >= table.fontMetrics().horizontalAdvance("1,234,567")
    page.hide()
    assert animation.state() == animation.State.Stopped
    _dispose_device_page(page)


def test_device_deferred_refresh_reuses_snapshot_until_database_or_memory_changes(namespace, monkeypatch):
    app = QApplication.instance() or QApplication([])
    repo = DeviceConfigRepository(SessionCredentialStore())
    printer = DeviceConfig(0, "Test", "192.0.2.1", serial="TEST")
    repo.replace_all([printer])
    stamp = datetime.now().astimezone()
    save_snapshot(namespace, printer, stamp.isoformat(), {"AT2": 2, "AT3": 3})
    page = PageImportV5(None, repository=repo, defer_initial_refresh=True)
    assert page.legacy is None and not page._device_cards
    try:
        page.show()
        app.processEvents()
        snapshot = Mock(wraps=page._snapshot)
        monkeypatch.setattr(page, "_snapshot", snapshot)
        page.refresh()
        table = page._device_cards[0]._subject_table
        table.setCurrentCell(0, 1)
        assert table.item(0, 1).text() == "AT2"
        page.refresh()
        assert snapshot.call_count == 1 and page._device_cards[0]._subject_table is table
        save_snapshot(namespace, printer, (stamp + timedelta(seconds=1)).isoformat(),
                      {"AT1": 1, "AT2": 99, "AT3": 3})
        page.refresh()
        table = page._device_cards[0]._subject_table
        assert snapshot.call_count == 2
        assert table.item(table.currentRow(), 1).text() == "AT2"
        assert table.item(table.currentRow(), 2).text() == "99"
        assert table.selectionModel().selectedRows()[0].row() == table.currentRow()
        save_snapshot(namespace, printer, (stamp + timedelta(seconds=2)).isoformat(),
                      {"AT1": 1, "AT2": 1234567, "AT3": 3})
        page.refresh()
        assert table is page._device_cards[0]._subject_table
        assert table.item(table.currentRow(), 1).text() == "AT2"
        assert table.item(table.currentRow(), 2).text() == "1,234,567"
        assert table.selectionModel().selectedRows()[0].row() == table.currentRow()
        assert page._device_cards[0]._subject_detail.text().endswith("1,234,571")
        reading = MeterReading(printer.host, stamp.isoformat(), (
            WebCounterValue("counter.total.total", "Total", 7000, "Total", "Web/Total"),
        ), "web_connection_admin_read_only", WebAuthState.ADMIN)
        runtime_snapshots.update(0, reading, serial=printer.serial)
        page.refresh()
        assert page._device_cards[0].findChild(QLabel, "import_web_total").text() == "7,000"
        page.hide()
        assert page._read_version.connection is None
    finally:
        runtime_snapshots.clear(0)
        _dispose_device_page(page)


def test_device_card_drops_previous_printer_telemetry_on_replacement(namespace):
    _qt_app = QApplication.instance() or QApplication([])
    repo = DeviceConfigRepository(SessionCredentialStore())
    original = DeviceConfig(0, "Previous printer", "192.0.2.1", serial="OLD")
    repo.replace_all([original])
    cache = DailyCacheStore()
    now = datetime.now().astimezone()
    cache.record_heartbeat(0, total=91327, toner={"K": 71}, at=now,
                           paper=[PaperTrayStatus("Tray 1", 50, 500, 8).to_cache()])
    reading = MeterReading(original.host, now.isoformat(), (
        WebCounterValue("counter.total.total", "Total", 91327, "Total", "Web/Total"),
    ), "web_connection_admin_read_only", WebAuthState.ADMIN)
    runtime_snapshots.update(0, reading, serial=original.serial)
    page = PageImportV5(QWidget(), repository=repo, cache=cache)
    try:
        card = page._device_cards[0]
        assert card.findChild(QLabel, "import_snmp_total").text() == "91,327"
        tray = card.findChild(QWidget, "paper_tray_tile")
        assert tray.property("paperState") == "low"
        assert "50/500" in tray.toolTip()
        replacement = replace(original, name="New printer", serial="NEW")
        repo.replace_all([replacement])
        page.refresh()
        card = page._device_cards[0]
        assert card.findChild(QLabel, "import_snmp_total").text() == "—"
        assert card.findChild(QLabel, "import_web_total").text() == "—"
        assert card.findChild(QWidget, "paper_tray_tiles") is None
        assert all(bar.property("tonerPercent") is None
                   for bar in card.findChildren(QWidget, "toner_level_bar"))
    finally:
        runtime_snapshots.clear(0)
        _dispose_device_page(page)


def test_device_warning_appears_above_toner_only_for_the_affected_printer(namespace):
    _qt_app = QApplication.instance() or QApplication([])
    repo = DeviceConfigRepository(SessionCredentialStore())
    repo.replace_all([
        DeviceConfig(0, "C368", "192.0.2.1"),
        DeviceConfig(1, "C458", "192.0.2.2"),
        DeviceConfig(2, "C450i", "192.0.2.3"),
    ])
    stamp = "2026-12-11T03:09:00+00:00"
    repo.update_runtime(1, status="online", checked_at=stamp, error="Web read unavailable")
    repo.update_runtime(2, status="online", checked_at=stamp)
    page = PageImportV5(QWidget(), repository=repo)

    pending, partial, online = page._device_cards
    pending_warning = pending.findChild(QLabel, "device_read_warning")
    partial_warning = partial.findChild(QLabel, "device_read_warning")
    assert pending_warning.text() != partial_warning.text()
    assert partial_warning.toolTip() == "Web read unavailable"
    assert online.findChild(QLabel, "device_read_warning") is None
    for warning in (pending_warning, partial_warning):
        body = warning.parentWidget().layout()
        index = body.indexOf(warning)
        note = body.itemAt(index - 1).widget()
        assert note.objectName() == "import_snmp_freshness"
        assert warning.font() == note.font()
        assert body.itemAt(index + 1).widget().text() == "ปริมาณหมึก"

    repo.update_runtime(1, status="online", checked_at=stamp)
    page.refresh()
    assert page._device_cards[1].findChild(QLabel, "device_read_warning") is None
    _dispose_device_page(page)


def test_device_card_uses_saved_web_after_restart(namespace, monkeypatch):
    _qt_app = QApplication.instance() or QApplication([])
    repo = DeviceConfigRepository(SessionCredentialStore())
    d = DeviceConfig(2, "C450i", "192.0.2.1", model="C450i", serial="S123")
    repo.replace_all([d])
    store = WebObservationStore(namespace)
    total = WebCounterValue("counter.total.total", "Total", 2585, "Total", "Web/Total")
    duplex = replace(total, canonical_field="counter.total.duplex_total", count=0)
    account = replace(total, canonical_field="counter.account.print.total", subject_type="account",
                      subject_id="001", subject_name="AT1", count=1)
    latest = MeterReading(d.host, "2026-12-08T10:24:59+07:00", (total, duplex, account),
                          "web_connection_admin_read_only", WebAuthState.ADMIN)
    # Received out of order. The newest record contains only a subject counter.
    for r in (latest, replace(latest, collected_at="2026-12-08T01:59:00+00:00", counters=(replace(total, count=1),)),
              replace(latest, collected_at="2026-12-09T01:00:00+00:00", counters=(account,))):
        store.record(d.slot, r, serial=d.serial, printer_name=d.name, at=datetime.fromisoformat(r.collected_at))
    page = PageImportV5(QWidget(), repository=repo)
    card = page._device_cards[0]
    assert card.findChild(QLabel, "import_web_total").text() == "2,585"
    assert display_time(latest.collected_at) in card.findChild(QLabel, "import_web_freshness").text()
    assert [(card._web_table.item(i,0).text(), card._web_table.item(i,1).text())
            for i in range(card._web_table.rowCount())] == [("counter.total.total", "2,585"), ("counter.total.duplex_total", "0")]
    assert [card._subject_table.item(0, c).text() for c in range(5)] == ["001", "AT1", "1", "—", "—"]
    assert store.latest_subject_reading(d.slot, "WRONG", d.host) is None
    assert store.latest_subject_reading(d.slot, d.serial, "192.0.2.2") is None
    assert store.latest_device_reading(d.slot, "WRONG", d.host) is None
    assert store.latest_device_reading(d.slot, d.serial, "192.0.2.2") is None
    assert store.latest_device_reading(0, d.serial, d.host) is None

    runtime_snapshots.update(d.slot, replace(latest, counters=(replace(total,count=3000),)), serial=d.serial)
    try:
        assert page._snapshot(d)["web_total"] == 3000
        assert not page._snapshot(d)["web_from_history"]
    finally:
        runtime_snapshots.clear(d.slot)
    monkeypatch.setattr("ui.pages.devices.latest_counters", lambda slot: {"counter.total.total": 2800})
    assert page._snapshot(d)["web_total"] == 2800
    assert not page._snapshot(d)["web_from_history"]
    _dispose_device_page(page)


def test_combined_reader_uses_one_session_and_cleans_up():
    session = Mock(spec=ReadOnlyWebConnectionSession)
    session.get.return_value = {"MFP":{"LoginMode":"Admin", "Token":"sample",
                               "AuthSetting":{"TrackMode":{"TrackType":"On"}}}}
    session.post_json.side_effect = [
        {"MFP":{"Result":{"ResultInfo":"Ack"}, "UserCounterInfo":{
            "TotalCounterList":{"Counter":[{"Type":"Total","Count":"123"}]}}}},
        {"MFP":{"TrackCounterList":{"TrackCounter":[{"TrackID": "007", "PrintCounterList":{
            "Counter":[{"Type":"TotalLarge","Count":"12"},{"Type":"Total","Count":"0"}]}}]}}},
    ]
    session.post_temporary_export.return_value = {"MFP":{"Message":{"Item":{"#text":"ReadyToDownload"}},
                                                           "UserCgiName":"a_meter.cgi"}}
    session.download_temporary_export.return_value = export([("AT1",0)]).raw_text.encode("utf-16")
    factory = Mock(return_value=session)
    table, counters = MeterCountExportConnector(session_factory=factory).collect_track_and_web(
        "192.0.2.1", AdminCredential(password="fixture-only"))
    factory.assert_called_once()
    assert print_counts(table) == {"AT1": 0}
    assert [(c.canonical_field,c.count) for c in counters] == [("counter.total.total",123)]
    assert table.track_print == (("007", 0),)
    assert [c.args[0] for c in session.post_json.call_args_list] == [
        "api/AppReqGetCounterInfo/_Total", "api/AppReqGetTrackCounterInfo"]
    assert [call.args[0] for call in session.post_session_form.call_args_list] == ["login.cgi","a_user.cgi"]
    assert session.post_temporary_export.call_args_list[-1].args[1]["func"] == "PSL_AS_CLR_IMP"
    session.clear.assert_called_once()


def test_incomplete_web_result_does_not_create_a_paired_reading(namespace, monkeypatch):
    d = DeviceConfig(2, "C450i", "192.0.2.1", model="C450i", serial="TEST")
    DeviceConfigRepository(SessionCredentialStore()).replace_all([d])
    earlier = "2026-12-01T01:00:00+00:00"
    save_snapshot(namespace, d, earlier, {"AT1": 0})
    store = SessionCredentialStore()
    store.save(d.host, AdminCredential(password="fixture-only"))
    monkeypatch.setattr(MeterCountExportConnector, "collect_track_and_web",
                        lambda *_: (export([("AT1", 2)]), ()))
    with pytest.raises(ValueError, match="Web"):
        read_web_and_account_print(d, store, namespace)
    assert snapshot_times(namespace, d) == [earlier]
    assert latest_synced_web(namespace, d) is None


def test_printer_tray_issues_distinguish_empty_low_and_unknown_levels():
    trays = (
        PaperTrayStatus("Tray 1", 50, 500, 8),
        PaperTrayStatus("Tray 2", 51, 500, 8),
        PaperTrayStatus("Tray 3", None, 500, 8),
        PaperTrayStatus("Tray 4", -3, 500, 8),
        PaperTrayStatus("Tray 5", 0, 500, 8),
        PaperTrayStatus("Tray 6", -2, 500, 6),
        PaperTrayStatus("Bypass Tray", 0, 150, 8),
    )
    alerts = ("No Paper Tray5", "Low Paper Tray3", "No Paper Tray20", "Maintenance Required P-5")
    assert dict(SnmpTotalProbe.paper_tray_issues(trays, alerts)) == {
        "Tray 1": "low",
        "Tray 3": "low",
        "Tray 5": "empty",
        "Tray 6": "unavailable",
        "Bypass Tray": "empty",
        "Tray 20": "empty",
    }


def test_devices_sync_stays_inline_and_history_opens_on_request(namespace, monkeypatch):
    monkeypatch.setattr(collector_activation, "desktop_collection_permitted", lambda: False)
    qapp = QApplication.instance() or QApplication([])
    window = MainWindow()
    monkeypatch.setattr("i18n._language", "en")
    repository = window.polling.repository
    repository._credential_store = SessionCredentialStore()
    device = DeviceConfig(0, "C450i lab", "192.0.2.1", model="bizhub C450i", serial="TEST")
    repository.replace_all([replace(device, password="fixture-only")])
    counts = {"AT1": 0, **{f"AT{i}": 1 for i in range(2, 11)}, "Public": 0, "BoxAdmin": 0}
    calls = []
    serial = "TEST"
    probe_result = SnmpProbeResult(2585, serial="TEST", toner=(("C", 0), ("M", 81)),
                                   paper_trays=(PaperTrayStatus("Tray1", 0, 100, 0, 1),))
    probe_read = Mock(return_value=probe_result)
    monkeypatch.setattr(window.polling.probe, "read", probe_read)

    web_total = WebCounterValue("counter.total.total", "Total", 2585, "Total", "Web/Total")
    def collect(connector, host, credential):
        assert (host, credential.password) == (device.host, "fixture-only")
        calls.append("Track")
        return export(counts.items(), metadata=(f"Serial No.\t\t{serial}",)), (web_total,)

    monkeypatch.setattr("services.account_print.MeterCountExportConnector.collect_track_and_web", collect)
    monkeypatch.setattr(window.polling, "poll_now", lambda *a: pytest.fail("primary collector was invoked"))
    monkeypatch.setattr(window, "_registration_usage_eligibility", lambda: (True, "registered"))
    window._background_started = True
    assert not collector_activation.collection_permitted()
    window._apply_registration_collection_gate()
    button = window.pg_import.sync_button
    page_index = window._page_widgets.index(window.pg_import)
    window.nav_btns[page_index].click()
    assert button.isEnabled()
    button.click()
    reader = window._account_print_sync
    assert reader.busy and not button.isEnabled()
    assert getattr(window, "_account_print_dialog", None) is None
    window._request_manual_poll()  # the in-flight request must be reused
    def wait_for_read():
        end = time.monotonic() + 6
        while reader.busy and time.monotonic() < end:
            qapp.processEvents()
            time.sleep(0.01)
        assert not reader.busy and button.isEnabled()
        assert window.stack.currentIndex() == page_index
        assert getattr(window, "_account_print_dialog", None) is None

    wait_for_read()
    assert calls == ["Track"], window.statusBar().currentMessage()
    probe_read.assert_called_once_with(device.host, preferred_oid="")
    status_at, status = latest_synced_status(namespace, device)
    card = window.pg_import._device_cards[0]
    assert card.findChild(QLabel, "import_snmp_total").text() == "2,585"
    assert display_time(status_at) in card.findChild(QLabel, "import_snmp_freshness").text()
    assert {b.property("tonerKey"): b.property("tonerPercent") for b in card.findChildren(QWidget, "toner_level_bar")
            } == {"C": 0, "M": 81, "Y": None, "K": None}
    assert card.findChild(QWidget, "paper_tray_tile").property("paperState") == "empty"
    assert latest_synced_status(namespace, replace(device, serial="OTHER")) is None
    assert window.pg_import._device_cards[0]._subject_table.rowCount() == 12
    times = snapshot_times(namespace, device)
    assert len(times) == 1 and load_snapshot(namespace, device, times[0]) == counts
    assert sum(counts.values()) == 9
    assert latest_synced_web(namespace, device)[0] == times[0]
    assert window.pg_import._device_cards[0].findChild(QLabel, "import_web_total").text() == "2,585"
    assert display_time(times[0]) in window.pg_import._device_cards[0].findChild(QLabel, "import_web_freshness").text()
    assert window.pg_import._device_cards[0].findChild(QLabel, "subject_observation").text().endswith(" 9")
    assert "First reading" in window.statusBar().currentMessage()

    sync_time = display_time(times[0])
    overview = window.pg_overview
    overview_index = window._page_widgets.index(overview)
    assert overview_index in window._dirty_pages
    window.nav_btns[overview_index].click()
    end = time.monotonic() + 6
    while sync_time not in overview.overview_status.text() and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert sync_time in overview.overview_status.text()
    assert "Online 1/1" in overview.overview_status.text()
    printer_row = overview.findChild(QWidget, "overview_printer_row_v2")
    assert {bar.property("tonerKey"): bar.property("tonerPercent")
            for bar in printer_row.findChildren(QWidget, "overview_toner_bar")} == {
                "C": 0, "Y": None, "M": 81, "K": None,
            }
    assert overview.card_total_usage.lbl_val.text() == overview.card_total_cost.lbl_val.text() == "—"
    assert not overview._trend["available"]
    later = datetime.fromisoformat(status_at) + timedelta(minutes=16)
    stale = build_overview_summary("day", now=later)
    assert stale["devices"][0]["status"] == "stale" and stale["quality"]["last_sync_at"] == times[0]
    assert stale["devices"][0]["snmp_total"] == 2585
    assert stale["devices"][0]["paper_status"] == "empty"
    assert stale["devices"][0]["paper_trays"] == ("Tray1",)
    assert stale["devices"][0]["paper_tray_issues"] == (("Tray 1", "empty"),)
    window.nav_btns[page_index].click()

    # Reject a different physical printer at the same address. The previous reading stays visible.
    serial = "REPLACEMENT"
    probe_read.return_value = replace(probe_result, total=2586)
    button.click()
    wait_for_read()
    assert "TEST" in window.statusBar().currentMessage() and "REPLACEMENT" in window.statusBar().currentMessage()
    assert snapshot_times(namespace, device) == times
    assert latest_synced_status(namespace, device)[1]["total"] == 2586
    assert window.pg_import._device_cards[0].findChild(QLabel, "import_snmp_total").text() == "2,586"
    assert latest_synced_web(namespace, device)[0] == times[0]
    assert window.pg_import._device_cards[0]._subject_table.rowCount() == 12

    serial = "TEST"
    previous_status = latest_synced_status(namespace, device)
    probe_read.side_effect = SnmpProbeError("timeout")
    web_total = replace(web_total, count=2700)
    del counts["AT1"]  # a missing zero must not be treated as a current zero
    counts["AT2"] = 0
    counts["AT3"] = 2
    counts["NEW"] = 4
    button.click()
    wait_for_read()
    changed = snapshot_times(namespace, device)[0]
    assert latest_synced_web(namespace, device)[0] == changed
    assert window.pg_import._device_cards[0].findChild(QLabel, "import_web_total").text() == "2,700"
    assert load_snapshot(namespace, device, changed) == counts
    assert window.pg_import._device_cards[0].findChild(QLabel, "subject_observation").text().endswith(" 13")
    msg = window.statusBar().currentMessage()
    assert "SNMP unavailable" in msg and latest_synced_status(namespace, device) == previous_status
    assert "Total Print 13 across 12 accounts" in msg
    assert "Missing AT1" in msg and "AT2 1 → 0" in msg
    probe_read.side_effect = None
    probe_read.return_value = replace(probe_result, serial="OTHER")
    button.click()
    wait_for_read()
    assert "No missing accounts or decreased counters" in window.statusBar().currentMessage()
    assert "serial could not be verified" in window.statusBar().currentMessage()
    assert latest_synced_status(namespace, device) == previous_status
    history_action = next(a for a in window.pg_import._device_cards[0]._subject_table.actions()
                          if a.text() == "View Print history")
    history_action.trigger()
    dialog = window._account_print_dialog
    assert dialog.isVisible() and dialog.table.rowCount() == 12 and calls == ["Track"] * 4
    def displayed_changes():
        return {dialog.table.item(i, 0).text(): (dialog.table.item(i, 1).text(), dialog.table.item(i, 2).text())
                for i in range(dialog.table.rowCount()) if dialog.table.item(i, 2) is not None}
    expected_changes = {"AT1": ("—", "Missing this reading · previous 0"),
                        "AT2": ("0", "Decreased from 1 to 0")}
    assert "No missing accounts or decreased counters" in dialog.status.text()
    assert displayed_changes() == {}
    dialog.history.setCurrentIndex(dialog.history.findData(changed))
    assert displayed_changes() == expected_changes
    dialog.history.setCurrentIndex(dialog.history.findData(times[0]))
    assert "First reading" in dialog.status.text() and displayed_changes() == {}
    dialog.close()
    second = DeviceConfig(1, "Second C450i", "192.0.2.2", model="C450i", serial="SECOND")
    repository.replace_all([replace(device, password="fixture-only"), second])
    window.pg_import.refresh()
    button.click()
    assert "right-click" in window.statusBar().currentMessage()
    assert not reader.busy and calls == ["Track"] * 4 and not dialog.isVisible()
    action = next(a for a in window.pg_import._device_cards[0].actions() if a.text() == "Read from printers")
    action.trigger()
    end = time.monotonic() + 6
    while reader.busy and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert not reader.busy and calls == ["Track"] * 5 and not dialog.isVisible()
    assert snapshot_times(namespace, second) == []
    with database._open(commit=False) as conn:
        for table in ("readings", "billing_ledger", "daily_meter_records", "daily_subject_records"):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    monkeypatch.setattr(window, "_registration_usage_eligibility", lambda: (False, "expired"))
    window._apply_registration_collection_gate()
    assert not button.isEnabled()
    window._request_manual_poll()
    assert calls == ["Track"] * 5 and not reader.busy
    dialog.hide()
    window._quitting = True
    window.close()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)


def test_card_refresh_shares_one_read_only_snapshot(namespace, monkeypatch):
    import sqlite3

    from services import account_print

    device = DeviceConfig(0, "Test", "192.0.2.1", serial="TEST-1")
    opened = []
    connect = account_print.read_only_connection

    def track(path):
        opened.append(connect(path))
        return opened[-1]

    monkeypatch.setattr(account_print, "read_only_connection", track)
    with account_print.card_read_scope(namespace):
        assert not opened
        assert account_print.latest_synced_web(namespace, device) is None
        assert account_print.latest_synced_status(namespace, device) is None
        assert account_print.latest_print_report(namespace, device) is None
        assert len(opened) == 1 and opened[0].in_transaction
        with pytest.raises(sqlite3.OperationalError):
            opened[0].execute("CREATE TABLE forbidden(id INTEGER)")
    with pytest.raises(sqlite3.ProgrammingError):
        opened[0].execute("SELECT 1")
    assert account_print.latest_synced_web(namespace, device) is None
    assert len(opened) == 2
