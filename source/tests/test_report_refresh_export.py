from datetime import date
from threading import Event

from openpyxl import load_workbook
from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtWidgets import QApplication, QScrollArea

import database
from services import report_account_print, report_export_job
from services.device_config import DeviceConfig
from services.legacy_readings import ReadingValue
from services.monthly_history import MonthlyUsage
from services.subject_history import SubjectPeriodUsage
from ui.reports.page import PageHistoryV5
from ui.reports.readings import LegacyReadingsPanel


def test_legacy_sort_keeps_selected_reading_and_restore_order():
    app = QApplication.instance() or QApplication([])
    panel = LegacyReadingsPanel()
    rows = tuple(ReadingValue(
        0, "C450i", "SERIAL", "localhost", "account", "Print", value,
        "2026-12-01", "key", subject_name=f"AT{n}", subject_id=str(n),
    ) for n, value in enumerate((300, 11, None, 2, 11, "Low Paper")))
    panel.set_readings(rows, ())
    panel.table.selectRow(1)
    for column, direction, expected in (
        (4, Qt.SortOrder.AscendingOrder, [2, 3, 1, 4, 0, 5]),
        (4, Qt.SortOrder.DescendingOrder, [5, 0, 1, 4, 3, 2]),
        (-1, Qt.SortOrder.AscendingOrder, list(range(6))),
    ):
        panel.table.sortByColumn(column, direction)
        app.processEvents()
        assert [panel.proxy.index(i, 3).data() for i in range(len(rows))] == [f"AT{i} · {i}" for i in expected]
        assert panel.table.currentIndex().siblingAtColumn(3).data() == "AT1 · 1"
        assert "11" in panel.detail.toPlainText()
    panel.close()


def test_staged_report_prewarming_has_no_detached_scroll_windows(monkeypatch):
    app = QApplication.instance() or QApplication([])
    detached = []

    class Watcher(QObject):
        def eventFilter(self, watched, event):
            if (event.type() == QEvent.Type.Show and isinstance(watched, QScrollArea)
                    and watched.objectName() == "cloud_tab_scroll" and watched.isWindow()):
                detached.append(watched.objectName())
            return False

    watcher = Watcher()
    app.installEventFilter(watcher)
    try:
        page = PageHistoryV5(staged=True)
        page.report_center.prewarm_tab(1)
        page.show()
        requests = []
        monkeypatch.setattr(page, "_request_snapshot",
                            lambda index, background=False: requests.append((index, background)))
        page.prewarm_tab(3)
        assert requests == [(3, True)]
        assert 3 not in page.report_center.built_tabs
        page._queue_prewarm(3, 500)
        page._schedule_report_refresh()
        page.hide()
        page.prewarm_tab(3)
        assert requests == [(3, True)]
        assert 3 not in page.report_center.built_tabs
        assert not page._report_refresh_timer.isActive()
        assert not page._prewarm_timers[3].isActive()
        assert not detached
        page.shutdown_report_loading()
        page.close()
    finally:
        app.removeEventFilter(watcher)


def test_refresh_preserves_legacy_printer_selection_and_scrolled_evidence():
    app = QApplication.instance() or QApplication([])
    panel = LegacyReadingsPanel()
    panel.resize(760, 480)
    panel.show()
    rows = tuple(ReadingValue(
        n % 2, "C450i", f"SERIAL-{n % 2}", "localhost", "account", "Print", n,
        "2026-12-01", "key", subject_name=f"AT{n}", subject_id=str(n),
    ) for n in range(200))
    panel.set_readings(rows, ())
    panel.printer.setCurrentIndex(2)
    panel.table.sortByColumn(4, Qt.SortOrder.DescendingOrder)
    app.processEvents()
    panel.table.selectRow(2)
    panel.table.verticalScrollBar().setValue(45)
    panel.table.horizontalScrollBar().setValue(50)
    app.processEvents()
    panel.set_readings(rows[0:197], ())
    app.processEvents()
    assert panel.printer.currentData() == (1, "SERIAL-1")
    assert panel.proxy.rowCount() == 98
    assert panel.table.currentIndex().row() == 0
    assert panel.proxy.index(panel.table.rowAt(0), 4).data() == "109"
    assert panel.table.horizontalScrollBar().value() == 50
    panel.close()


def test_tab_switch_hides_other_dates_before_the_debounced_refresh():
    app = QApplication.instance() or QApplication([])
    page = PageHistoryV5(staged=True)
    try:
        cloud = page.report_center
        cloud.set_periods((), ("2026-12-01", "2026-12-31"))
        page._snapshot_display_periods[1] = ("2026-11-01", "2026-11-30")
        page._snapshot_display_db[1] = str(database.get_db_path())
        assert not page._snapshot_poll.isActive()
        cloud.tabs.setCurrentIndex(1)
        assert 1 in cloud._context_pending
        assert not cloud.export_button.isEnabled()
    finally:
        page.shutdown_report_loading()
        page.close()
        app.processEvents()


def test_excel_users_preserves_two_day_public_totals_and_separates_cumulative_print(tmp_path, monkeypatch):
    first, second = date(2026, 12, 10), date(2026, 12, 11)
    devices = tuple(DeviceConfig(slot, name, f"192.0.2.{slot + 1}", model=name, serial=f"D{slot}")
                    for slot, name in enumerate(("C368", "C458", "C450i")))
    daily = tuple(MonthlyUsage(
        slot, day, day, pages, 0, 0, pages, 0, 0, 0, 0, 1, 0, device_identity=f"serial:D{slot}",
        print_a4_color=pages, print_available=True,
    ) for day, counts in ((first, (10, 20, 30)), (second, (11, 21, 31))) for slot, pages in enumerate(counts))
    user = SubjectPeriodUsage(2, first, second, "account", "007", "AT1", 45, 31, 0, 0, 0, 2,
                              second.isoformat(), (), device_identity="serial:D2", observed_days=(second,))
    monkeypatch.setattr(report_export_job, "report_slots", lambda: (0, 1, 2))
    monkeypatch.setattr(report_export_job, "load_usage_history", lambda *_, **kwargs: daily)
    monkeypatch.setattr(report_export_job, "load_subject_history", lambda *_, **kwargs: (user,))
    monkeypatch.setattr(report_export_job, "load_raw_counter_history", lambda *_, **kwargs: ())

    def accounts(_path, device, *, period):
        assert period == (first.isoformat(), second.isoformat())
        if device.slot == 2:
            return second.isoformat(), {"AT1": 45, "Public": 0}, {"007": 45}

    monkeypatch.setattr(report_account_print, "latest_print_report", accounts)
    previous = database.get_db_path()
    try:
        database.set_db_path(tmp_path / "qa.db")
        database.init_db()
        for selected in (False, True):
            path = report_export_job.export_report_selection(
                tmp_path / "users.xlsx", first, second, database_path=database.get_db_path(), devices=devices,
                include_public_users=selected, print_by_printer=selected, sections=("users",), language="en",
                cancelled=Event(), progress=lambda *_: None,
            )
            book = load_workbook(path)
            sheet = book.active
            assert sheet["D4"].value == "Cumulative Print"
            rows = {row[0]: row for row in sheet.iter_rows(min_row=5, values_only=True)}
            assert rows["AT1"][2:4] == ("007", 45)
            assert rows["AT1"][-2] == 31
            printer_totals = [cell.column - 1 for cell in sheet[4] if cell.value == "Total pages"]
            assert [rows["AT1"][i] for i in printer_totals] == [None, None, 31]
            if selected:
                assert [rows["Public User"][i] for i in printer_totals] == [21, 41, 30]
                assert rows["Public User"][-2] == 92 and rows["Public User"][3] is None
                assert rows["Public"][3] == 0 and rows["Public"][-2] is None
            else:
                assert set(rows) == {"AT1"}
            book.close()
    finally:
        database.set_db_path(previous)
