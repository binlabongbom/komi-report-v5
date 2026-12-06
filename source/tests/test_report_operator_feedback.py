"""Reports' real export action keeps raw failure evidence optional."""
import errno
from pathlib import Path

import pytest
from openpyxl import load_workbook
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QMessageBox, QPushButton, QTextEdit

import database
from i18n import set_language
from services.report_export_options import ReportExportSelection
from test_reports_background_loading import page as page, wait_until
from test_user_waste_view import DAY, _mixed_prices
from ui.reports import page as report_page
from ui.warning_diagnostics import install_warning_diagnostics


@pytest.mark.parametrize('language', ['th', 'en'])
@pytest.mark.parametrize('failure', ['save', 'read', 'empty'])
def test_export_failure_is_actionable_without_raw_primary_text_and_retry_preserves_scope(
    page, monkeypatch, tmp_path, language, failure
):
    set_language(language)
    app = QApplication.instance()
    install_warning_diagnostics(app)
    if failure != 'empty':
        _mixed_prices(missing=False)
    center = page.report_center
    center.tabs.setCurrentIndex(1)
    center.set_periods((), (str(DAY), str(DAY)))
    page.refresh_visible_cached()
    wait_until(lambda: center.has_data)
    if failure != 'empty':
        center.user_printers_button.click()
        wait_until(lambda: center.users_table.item(0, 4) is not None and center.users_table.item(0, 4).text() == '126')
        assert center.users_table.item(0, 5).text() == '185.52'
    target = tmp_path / 'synthetic-export.xlsx'
    previous = b'previous document retained during failed attempt'
    target.write_bytes(previous)
    before = database.get_db_path()
    with database._open(commit=False) as conn:
        ledger = conn.execute('SELECT * FROM billing_ledger ORDER BY id').fetchall()
    monkeypatch.setattr(report_page.ReportExportPeriodDialog, 'get_selection',
        lambda *a, **k: ReportExportSelection(DAY, DAY))
    monkeypatch.setattr(report_page.QFileDialog, 'getSaveFileName', lambda *a, **k: (str(target), ''))
    successes = []
    monkeypatch.setattr(report_page.QMessageBox, 'information', lambda *a, **k: successes.append(a[2]))
    dialogs = []
    watcher = QTimer()
    def observe():
        box = app.activeModalWidget()
        if not isinstance(box, QMessageBox):
            return
        copy = box.findChild(QPushButton, 'copy_warning_diagnostic')
        if copy is None:
            return
        copy.click()
        dialogs.append(dict(text=box.text(), advice=box.informativeText(), details=box.detailedText(),
            copied=app.clipboard().text(), stayed_open=box.isVisible(),
            raw_visible=any(x.isVisible() for x in box.findChildren(QTextEdit))))
        box.accept()
    watcher.timeout.connect(observe); watcher.start(10)
    try:
        import services.report_excel_export as excel
        import services.report_export_job as export_job
        with monkeypatch.context() as patch:
            if failure == 'save':
                replace = excel.os.replace
                def denied(source, destination):
                    if Path(destination) == target:
                        raise PermissionError(errno.EACCES, 'SYNTHETIC_EXPORT_WRITE_DENIED', str(target))
                    return replace(source, destination)
                patch.setattr(excel.os, 'replace', denied)
            elif failure == 'read':
                def unreadable(*a, **k):
                    raise RuntimeError('SYNTHETIC_REPORT_READ_UNAVAILABLE')
                patch.setattr(export_job, 'load_usage_history', unreadable)
            center.export_button.click()
            wait_until(lambda: bool(dialogs), timeout=8)
            wait_until(lambda: not page._export_controller.busy)
        assert len(dialogs) == 1 and not successes
        shown = dialogs[0]
        primary = shown['text'] + '\n' + shown['advice']
        assert 'SYNTHETIC_EXPORT' not in primary and 'SYNTHETIC_REPORT' not in primary
        assert str(target) not in primary
        assert shown['details'] == shown['copied'] and shown['stayed_open'] and not shown['raw_visible']
        assert target.read_bytes() == previous
        assert not tuple(tmp_path.glob('.komi-export-*'))
        if failure == 'empty':
            assert ('ไม่มีข้อมูล' if language == 'th' else 'No data') in primary
            assert 'Code: report_empty' in shown['details']
        else:
            assert ('ลองใหม่' if language == 'th' else 'try again') in primary
            marker = 'SYNTHETIC_EXPORT_WRITE_DENIED' if failure == 'save' else 'SYNTHETIC_REPORT_READ_UNAVAILABLE'
            assert marker in shown['details']
            center.export_button.click()
            wait_until(lambda: not page._export_controller.busy)
            assert len(successes) == 1 and len(dialogs) == 1
            book = load_workbook(target, data_only=True)
            sheet = book['มุมมองผู้ใช้' if language == 'th' else 'Users']
            assert sheet['C5'].value == '007' and sheet['C5'].data_type == 's'
            from services.report_excel_export import OPERATION_DEVICE_SUBHEADERS
            cost_column = 3 + len(OPERATION_DEVICE_SUBHEADERS)
            assert sheet.cell(5, cost_column - 1).value == 126
            assert sheet.cell(5, cost_column).value == 185.52
            book.close()
        assert database.get_db_path() == before
        with database._open(commit=False) as conn:
            assert conn.execute('SELECT * FROM billing_ledger ORDER BY id').fetchall() == ledger
    finally:
        watcher.stop()


@pytest.mark.parametrize('language', ['th', 'en'])
@pytest.mark.parametrize('state', ['posted', 'estimated', 'unpriced'])
def test_same_printer_day_scope_keeps_estimates_and_unknown_cost_distinct_in_workbook(tmp_path, language, state):
    from dataclasses import replace
    from excel_export_fixture import report_for
    from services.report_excel_export import export_cloud_reports_xlsx
    from ui.cloud_reports import CloudReportsWidget
    from test_report_ui_states import settle

    set_language(language)
    app = QApplication.instance() or QApplication([])
    report = report_for(users=2, days=1, printers=1)
    record = report.selected_records[0]
    if state != 'posted':
        record = replace(record, provisional_total=4, provisional_print_bw=4, provisional_a4_bw=4,
            provisional_print_a4_bw=4, provisional_days=1, provisional_gross_cost=8,
            provisional_net_cost=8, provisional_cost_available=state != 'unpriced')
    report = replace(report, selected_records=(record,), selected_daily_records=(record,),
        usage_daily_records=(record,), subjects=(), sections=('printers',))
    widget = CloudReportsWidget(staged=True); widget.resize(1100, 800); widget.show()
    try:
        widget.set_data(records=(record,), daily_records=(record,), subjects=(), devices=report.devices,
            period=report.period, last_sync_at=None)
        settle(widget)
        card = widget.overview_kpis['total_cost']
        if state != 'unpriced':
            expected = ('ยอดลงบัญชี' if language == 'th' else 'Posted') if state == 'posted' else (
                'รวมยอดประมาณการ' if language == 'th' else 'Includes estimates')
            assert expected in card.lbl_detail.toolTip()
        else:
            assert card.lbl_val.text() == '—'
        widget.tabs.setCurrentIndex(2); settle(widget)
        pages = 16 if state == 'posted' else 20
        assert widget.printers_table.item(0, 7).text() == str(pages)
        assert widget.printers_table.item(0, 8).text() == ('—' if state == 'unpriced' else (
            '32.00' if state == 'posted' else '40.00'))
        book = load_workbook(export_cloud_reports_xlsx(tmp_path / f'{state}-{language}.xlsx', report,
            language=language), data_only=True)
        try:
            sheet = book['การใช้งานรายเครื่อง' if language == 'th' else 'Printer usage']
            assert sheet['Y5'].value == pages
            assert sheet['Z5'].value == (None if state == 'unpriced' else (32 if state == 'posted' else 40))
        finally:
            book.close()
        assert report.period == ('2026-07-01', '2026-07-01')
        assert report.devices[0].serial == 'SYNTH-0'
    finally:
        widget.close(); app.processEvents()
