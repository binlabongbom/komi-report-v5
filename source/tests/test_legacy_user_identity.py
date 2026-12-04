"""Collector history -> Legacy tab and the user's selected Excel export path."""
from datetime import UTC, date, datetime
from threading import Event

import pytest
from openpyxl import load_workbook
from PyQt6.QtWidgets import QApplication

from database import get_db_path
from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.raw_counter_history import RawCounterHistoryStore
from services.report_export_job import export_report_selection
from services.report_snapshot import load_report_snapshot
from services.subject_history import SubjectDailyCacheStore
from ui.cloud_reports import CloudReportsWidget


@pytest.mark.parametrize("prepared", [False, True])
@pytest.mark.parametrize("names,expected_rows", [(("7", "007"), 2), (("Alice", "Bob"), 2), (("Alice", "Alice"), 1)])
def test_same_slot_id_007_has_five_and_seven_pages_in_legacy_tab_and_excel(tmp_path, prepared, names, expected_rows):
    repo = DeviceConfigRepository()
    store = RawCounterHistoryStore()
    day = date(2026, 8, 6)
    for serial, printer, usage, name in zip(("OLD-0001", "NEW-0002"), ("Old Printer", "New Printer"), (5, 7), names):
        repo.replace_all([DeviceConfig(0, printer, "printer.invalid", serial=serial)])
        for hour, value in ((8, 100), (9, 100 + usage)):
            at = datetime(2026, 8, 6, hour, tzinfo=UTC)
            store.update_reading(0, MeterReading("printer.invalid", at.isoformat(), (
                WebCounterValue("counter.print.total", "Print", value, "user", "/print",
                                subject_type="user", subject_id="007", subject_name=name),
            ), "fixture", WebAuthState.ADMIN), at=at)
    snapshot = load_report_snapshot(4, (day.isoformat(), day.isoformat()),
        cache=DailyCacheStore(), subject_cache=SubjectDailyCacheStore(), repository=repo, cancelled=Event())
    assert {r.subject_id for r in snapshot.data["raw_counter_records"]} == {"007"}
    app = QApplication.instance()
    widget = CloudReportsWidget(staged=prepared)
    try:
        widget.tabs.setCurrentIndex(4)
        data = dict(snapshot.data)
        if not prepared:
            data.pop("prepared_models")
        widget.set_data(**data, tab_index=4)
        widget.legacy_raw_tabs.setCurrentIndex(1)  # The visible Legacy Users tab.
        app.processEvents()
        table = widget.legacy_user_table
        assert table.rowCount() == expected_rows
        assert table.columnCount() == 3
        headers = [table.horizontalHeaderItem(c).text() for c in range(1, 3)]
        screen = []
        for row in range(table.rowCount()):
            values = [table.item(row, c).text() for c in range(3)]
            if names[0] == "7":
                assert values[0] == "007 (user)"
            screen.append((values[0], *(None if v == "—" else float(v) for v in values[1:])))
        assert sorted(sum(row[c] or 0 for row in screen) for c in (1, 2)) == [5, 7]
        assert all(value != 12 for row in screen for value in row[1:])
        for label, amount in (("Old Printer", 5), ("New Printer", 7)):
            column, = [i + 1 for i, text in enumerate(headers) if label in text]
            assert sum(row[column] or 0 for row in screen) == amount
        result = export_report_selection(tmp_path / "legacy-users.xlsx", day, day,
            database_path=get_db_path(), devices=repo.list(enabled_only=False), sections=("legacy_users",),
            cancelled=Event(), progress=lambda *args: None)
        book = load_workbook(result, data_only=True)
        try:
            sheet = book["Legacy-ผู้ใช้"]
            exported = [tuple(None if value == "—" else value for value in row)
                        for row in sheet.iter_rows(min_row=5, values_only=True)]
            assert sorted(screen, key=str) == sorted(exported, key=str)
            assert all(sheet.cell(row, 1).data_type == "s" for row in range(5, 5 + expected_rows))
            for label, amount in (("Old Printer", 5), ("New Printer", 7)):
                column, = [c for c in (2, 3) if label in sheet.cell(4, c).value]
                assert sum((sheet.cell(r, column).value if isinstance(sheet.cell(r, column).value, (int, float)) else 0)
                           for r in range(5, 5 + expected_rows)) == amount
        finally:
            book.close()
    finally:
        widget.close()
