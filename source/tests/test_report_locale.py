from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date

from openpyxl import load_workbook
from PyQt6.QtCore import QDate
from PyQt6.QtGui import QFontInfo, QRawFont
from PyQt6.QtWidgets import QApplication

from excel_export_fixture import report_for
from i18n import get_language, set_language
from services.report_excel_export import export_cloud_reports_xlsx
from services.report_export_options import REPORT_SECTIONS
from ui.cloud_reports import CloudReportsWidget
from ui.styles.typography import configure_application_font, fnt


def test_parallel_bilingual_xlsx_preserves_numbers_dates_notes_and_source_names(tmp_path):
    report = report_for(users=1, days=1, printers=1)
    remark = "ทดสอบเลข 0123456789"
    user = "พร้อมใช้"  # Also a translated status label. Here it is the name from the device.
    report = replace(report,
        subjects=tuple(replace(row, subject_name=user) for row in report.subjects),
        selected_daily_records=tuple(replace(row, remarks=(remark,)) for row in report.selected_daily_records),
        raw_counter_records=tuple(replace(row, subject_name=user if row.is_subject else "", remarks=(remark,))
                                  for row in report.raw_counter_records))
    with ThreadPoolExecutor(max_workers=2) as pool:
        files = [pool.submit(export_cloud_reports_xlsx, tmp_path / lang, report, language=lang)
                 for lang in ("th", "en")]
    for lang, future in zip(("th", "en"), files):
        book = load_workbook(future.result())
        try:
            titles = [thai if lang == "th" else english for _, thai, english in REPORT_SECTIONS]
            assert book.sheetnames[:6] == titles
            printer, users, daily = (book[name] for name in titles[:3])
            assert users["A5"].value == user
            assert daily["A4"].value == ("วันที่" if lang == "th" else "Date")
            assert daily["A5"].value.date() == date(2026, 7, 1)
            assert daily["A5"].number_format == '[$-409]dd"/"mm"/"yyyy'
            assert daily["B5"].number_format == "[$-409]#,##0" and daily["B5"].value == 1
            assert daily["C5"].number_format == "[$-409]#,##0.00" and daily["C5"].data_type == "n"
            assert "01/07/2026" in printer["A2"].value
            notes = book["หมายเหตุรายละเอียด" if lang == "th" else "Counter notes"]
            assert notes["C2"].value.date() == date(2026, 7, 1)
            assert notes["C2"].number_format == daily["A5"].number_format
            assert notes["F2"].value == "06/08/2026 09:00:00+07:00"
            assert notes["G2"].value == remark
            for sheet in book:
                assert all(cell.font.name == "Prompt" for row in sheet for cell in row if cell.value is not None)
        finally:
            book.close()


def test_qt_report_loads_prompt_and_displays_gregorian_dates_in_both_languages():
    app = QApplication.instance() or QApplication([])
    previous_language, previous_font = get_language(), app.font()
    try:
        configure_application_font(app)
        assert QFontInfo(app.font()).family() == "Prompt"
        for bold in (False, True):
            font = QRawFont.fromFont(fnt(12, bold=bold))
            assert font.familyName() == "Prompt"
            assert all(font.supportsCharacter(ord(char)) for char in "ก้A0123456789")
        for lang, label in (("th", "ข้อมูลล่าสุด"), ("en", "Last update")):
            set_language(lang)
            widget = CloudReportsWidget()
            try:
                widget.set_data(records=(), daily_records=(), monthly_records=(), subjects=(), devices=(),
                    period=("2026-12-04", "2026-12-07"), last_sync_at="2026-12-04T11:58:01+07:00")
                assert widget.updated_label.text() == label + " 04/12/2026 11:58"
                for start, end in widget.period_edit_pairs:
                    assert start.date() == QDate(2026, 12, 4)
                    assert (start.text(), end.text()) == ("04/12/2026", "07/12/2026")
            finally:
                widget.close()
    finally:
        set_language(previous_language)
        app.setFont(previous_font)


def test_history_period_and_legacy_table_export_preserve_gregorian_year_and_text(tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QFileDialog, QMessageBox, QTableWidget, QTableWidgetItem
    from ui.reports.page import PageHistoryV5

    app = QApplication.instance() or QApplication([])
    page = PageHistoryV5(staged=True)
    table = QTableWidget(1, 3, page)
    table.setHorizontalHeaderLabels(["User / Account", "Pages", "Cost (THB)"])
    for column, text in enumerate(("00123", "9,876", "฿12.30")):
        table.setItem(0, column, QTableWidgetItem(text))
    row = report_for(users=1, days=1, printers=1).selected_daily_records[0]
    row = replace(row, period_start=date(2025, 12, 26), period_end=date(2026, 1, 25))
    previous = get_language()
    target = tmp_path / "history.xlsx"
    messages = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(target), ""))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: messages.append(args[1]))
    try:
        for lang, quarter, title in (("th", "ไตรมาส", "รายงาน"), ("en", "Quarter", "Report")):
            set_language(lang)
            assert page._history_period_label(row, "daily") == "26/12/2025"
            assert page._history_period_label(row, "monthly") == "01/2026 · 26/12/2025–25/01/2026"
            assert page._history_period_label(row, "quarterly") == f"{quarter} 1/2026 · 26/12/2025–25/01/2026"
            page._export_to_excel(table, "history")
            book = load_workbook(target)
            try:
                sheet = book[title]
                assert sheet["A2"].value == "00123"
                assert sheet["B2"].value == 9876 and sheet["B2"].number_format == "[$-409]#,##0"
                assert sheet["C2"].value == 12.3 and sheet["C2"].number_format == "[$-409]#,##0.00"
                assert all(cell.font.name == "Prompt" for row in sheet for cell in row)
            finally:
                book.close()
        assert messages == ["สำเร็จ", "Export complete"]
    finally:
        set_language(previous)
        page.shutdown_report_loading()
        page.close()
        app.processEvents()
