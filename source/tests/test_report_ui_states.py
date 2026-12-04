"""Visible report states must not retain old numbers or confuse zero with missing."""
from dataclasses import replace
from datetime import date
import os
from pathlib import Path

import pytest
from openpyxl import load_workbook
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from excel_export_fixture import report_for
from i18n import set_language
from services.report_excel_export import export_cloud_reports_xlsx
from test_report_excel_export import _raw
from ui.cloud_reports import CloudReportsWidget


def settle(widget):
    for _ in range(100):
        QApplication.processEvents()
        if widget._pending_render_tail is None:
            return
        QTest.qWait(5)
    pytest.fail("Report render did not complete")


def deliver(widget, report, index, *, empty=False):
    widget.tabs.setCurrentIndex(index)
    widget.set_data(records=() if empty else report.selected_records,
        daily_records=() if empty else report.selected_daily_records,
        monthly_records=(), subjects=() if empty else report.subjects,
        devices=report.devices, raw_counter_records=() if empty else report.raw_counter_records,
        period=report.period, last_sync_at=None, tab_index=index)
    settle(widget)


def capture(widget, name):
    destination = os.environ.get("KOMI_UX_EVIDENCE_DIR")
    if destination:
        directory = Path(destination)
        directory.mkdir(parents=True, exist_ok=True)
        assert widget.grab().save(str(directory / name))


@pytest.mark.parametrize("language", ["th", "en"])
@pytest.mark.parametrize("staged", [False, True])
def test_successful_empty_usage_clears_previous_numbers_after_loading_and_error(language, staged):
    set_language(language)
    report = report_for(users=1, days=1, printers=1)
    widget = CloudReportsWidget(staged=staged)
    widget.resize(1100, 850)
    widget.show()
    try:
        deliver(widget, report, 3)
        table = widget.usage_monthly_table
        assert table.groupedHeaderItem(0, 0).text() == ("เดือน" if language == "th" else "Month")
        assert table.groupedHeaderItem(0, 12).text() == ("รวม" if language == "th" else "Total")
        assert table.groupedHeaderItem(0, 13).text() == ("ค่าใช้จ่าย" if language == "th" else "Cost")
        assert any(table.item(0, c) and table.item(0, c).text() not in ("0", "—")
                   for c in range(1, table.columnCount()))
        widget.set_loading(True)
        assert widget.loading_indicator.isVisible()
        widget.show_error("Synthetic report read failed")
        assert widget.error_label.text() == "Synthetic report read failed"
        assert widget.retry_button.isVisible()
        if staged:
            assert widget.loading_label.text() == ("โหลดไม่สำเร็จ · แสดงข้อมูลเดิม" if language == "th"
                                                  else "Load failed · Previous data shown")
        deliver(widget, report, 3, empty=True)
        capture(widget, f"usage-empty-{language}-staged{int(staged)}.png")
        assert table.rowCount() == 1
        assert all(table.item(0, c) is None for c in range(1, table.columnCount())), \
            "A successful empty report must not retain the previous period's numeric cells"
        assert table.item(0, 0).text() == ("ยังไม่มีข้อมูลการใช้งานรายเดือน" if language == "th"
                                         else "No monthly usage data")
        assert table.item(0, 0).toolTip() == table.item(0, 0).text(), \
            "The full localized empty message must remain accessible despite the narrow frozen label column"
        assert widget.error_label.isHidden() and widget.loading_panel.isHidden()
        deliver(widget, report, 3)
        assert table.item(0, 1) is not None
    finally:
        widget.close()


@pytest.mark.parametrize("language", ["th", "en"])
@pytest.mark.parametrize("staged", [False, True])
def test_legacy_zero_missing_and_empty_are_distinct_and_match_excel(tmp_path, language, staged):
    set_language(language)
    day = date(2026, 7, 1)
    raw = (_raw(day, slot=0, field="counter.print.total", label="Print", delta=0),
           _raw(day, slot=1, field="counter.copy.total", label="Copy", delta=2))
    report = replace(report_for(users=0, days=1, printers=2), raw_counter_records=raw,
                     sections=("legacy_printers", "legacy_users", "legacy_daily"))
    widget = CloudReportsWidget(staged=staged)
    try:
        deliver(widget, report, 4)
        table = widget.legacy_machine_table
        print_row, = [r for r in range(table.rowCount()) if table.item(r, 1).text() == "Print"]
        assert (table.item(print_row, 2).text(), table.item(print_row, 3).text()) == ("0", "—")
        book = load_workbook(export_cloud_reports_xlsx(tmp_path / "states.xlsx", report, language=language), data_only=True)
        try:
            sheet = book["Legacy-รายเครื่อง" if language == "th" else "Legacy printers"]
            excel_row, = [r for r in range(5, sheet.max_row + 1) if sheet.cell(r, 2).value == "Print"]
            assert (sheet.cell(excel_row, 3).value, sheet.cell(excel_row, 4).value) == (0, "—")
        finally:
            book.close()
        deliver(widget, report, 4, empty=True)
        expected = (("ยังไม่มี Raw Counter ในช่วงวันที่เลือก", "ยังไม่มี Raw Counter แยกผู้ใช้ / Account ในช่วงวันที่เลือก",
                     "ยังไม่มี Raw Counter รายวันในช่วงวันที่เลือก") if language == "th" else
                    ("No raw counters in the selected period", "No user or account raw counters in the selected period",
                     "No daily raw counters in the selected period"))
        for control, text in zip((widget.legacy_machine_table, widget.legacy_user_table, widget.legacy_daily_table), expected):
            assert control.item(0, 0).text() == text
            assert control.item(0, 0).toolTip() == text
        deliver(widget, report, 4)
        assert table.columnSpan(0, 0) == 1, "The previous empty-state span must not hide a new data row"
        assert (table.item(print_row, 2).text(), table.item(print_row, 3).text()) == ("0", "—")
    finally:
        widget.close()
