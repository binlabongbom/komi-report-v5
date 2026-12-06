"""Real report date changes must not present a previous scope as current."""
from dataclasses import replace
from threading import Event
import os
from pathlib import Path

import pytest
from PyQt6.QtCore import QDate
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel
from excel_export_fixture import report_for
from i18n import set_language
from services.report_snapshot import ReportSnapshot
from test_reports_background_loading import page as page, wait_until
from ui.reports import page as report_page


def capture(widget, name):
    dest = os.environ.get('V53_EVERYDAY_SCREENSHOTS')
    if dest:
        from config import build_qss
        from ui.styles.typography import configure_application_font
        app = QApplication.instance()
        configure_application_font(app)
        app.setStyleSheet(build_qss())
        app.processEvents()
        QTest.qWait(40)
        path = Path(dest); path.mkdir(parents=True, exist_ok=True)
        assert widget.grab().save(str(path / (name + '.png')))


def sample(days):
    r = report_for(users=2, days=days, printers=2)
    subjects = tuple(replace(s, subject_id='007' if s.subject_id == '0' else s.subject_id) for s in r.subjects)
    raw = tuple(replace(s, subject_id='007') if s.subject_id == '0' else s for s in r.raw_counter_records)
    r = replace(r, subjects=subjects, raw_counter_records=raw)
    return r, ReportSnapshot((r.period,), dict(records=r.selected_records, daily_records=r.selected_daily_records,
        usage_daily_records=r.usage_daily_records, monthly_records=r.selected_records, subjects=subjects,
        devices=r.devices, legacy_history=(), raw_counter_records=raw, category_costs=r.category_costs,
        usage_meter_baselines=(), period=r.period, last_sync_at=None))


@pytest.mark.parametrize('language', ['th', 'en'])
@pytest.mark.parametrize('failure', [False, True])
@pytest.mark.parametrize('width', [800, 1100])
def test_users_changed_period_hides_previous_totals_until_correct_snapshot(page, monkeypatch, language, failure, width, tmp_path):
    set_language(language)
    page.resize(width, 750)
    report, old = sample(2)
    new_report, new = sample(1)
    monkeypatch.setattr(report_page, 'load_report_snapshot', lambda *a, **k: old)
    page.report_center.tabs.setCurrentIndex(1)
    page.prepare_overview()
    wait_until(lambda: page.report_center.has_data)
    center = page.report_center
    wait_until(lambda: center.users_table.item(0, 12) is not None and center.users_table.item(0, 12).text() == '32')
    capture(center, f'users-{language}-{width}-loaded')
    release = Event()
    def blocked(*a, **k):
        release.wait(4)
        if failure:
            raise OSError('synthetic read unavailable')
        return new
    monkeypatch.setattr(report_page, 'load_report_snapshot', blocked)
    try:
        center.period_edit_pairs[0][1].setDate(QDate(2026, 7, 1))
        capture(center, f'users-{language}-{width}-pending')
        assert not center.has_data
        assert not center.export_button.isEnabled()
        assert not center.users_table.isVisible()
        assert center.period_edit_pairs[1][1].isVisible()
        render = center._render_users_table
        render_visibility = []
        def render_checked():
            render_visibility.append((center.users_table.isVisible(), center.export_button.isEnabled()))
            render()
        monkeypatch.setattr(center, '_render_users_table', render_checked)
        release.set()
        if failure:
            wait_until(lambda: 'synthetic read unavailable' in center.error_label.text())
            assert not center.has_data and not center.users_table.isVisible()
            capture(center, f'users-{language}-{width}-failed')
            monkeypatch.setattr(report_page, 'load_report_snapshot', lambda *a, **k: new)
            page.refresh_visible()
        wait_until(lambda: center.has_data)
        assert center.users_table.isVisible()
        assert center.export_button.isEnabled()
        wait_until(lambda: center.users_table.item(0, 12).text() == '16')
        assert render_visibility == [(False, False)]
        assert center.users_table.item(0, 13).text() == '32.00'
        if language == 'en':
            assert 'Costs are allocated' in center.users_page.findChild(QLabel, 'cloud_panel_subtitle').text()
        from openpyxl import load_workbook
        from services.report_excel_export import export_cloud_reports_xlsx
        book = load_workbook(export_cloud_reports_xlsx(tmp_path / 'selected-period.xlsx', new_report, language=language), data_only=True)
        sheet = book['มุมมองผู้ใช้' if language == 'th' else 'Users']
        assert sheet.cell(5, 3).value == '007'
        assert sheet.cell(5, 3).data_type == 's'
        assert sheet.cell(5, sheet.max_column - 1).value == 16
        from services.report_excel_export import OPERATION_DEVICE_SUBHEADERS
        cost_columns = [3 + len(OPERATION_DEVICE_SUBHEADERS) * i for i in (1, 2)]
        assert sum(sheet.cell(5, col).value for col in cost_columns) == 32
        book.close()
        capture(center, f'users-{language}-{width}-ready')
    finally:
        release.set()


@pytest.mark.parametrize('language', ['th', 'en'])
def test_selected_database_hides_the_previous_database_even_for_the_same_dates(page, monkeypatch, language, tmp_path):
    import database
    set_language(language)
    _, old = sample(2)
    _, new = sample(1)
    new = ReportSnapshot(old.periods, {**new.data, 'period': old.data['period']})
    monkeypatch.setattr(report_page, 'load_report_snapshot', lambda *a, **k: old)
    page.report_center.tabs.setCurrentIndex(1)
    page.prepare_overview()
    wait_until(lambda: page.report_center.has_data)
    wait_until(lambda: page.report_center.users_table.item(0, 12) is not None)
    release = Event()
    def load(*a, **k):
        release.wait(4)
        return new
    monkeypatch.setattr(report_page, 'load_report_snapshot', load)
    database.set_db_path(tmp_path / 'independent.sqlite3'); database.init_db()
    try:
        page.refresh_visible_cached()
        center = page.report_center
        assert not center.has_data and not center.users_table.isVisible()
        assert not center.export_button.isEnabled()
        assert ('ฐานก่อนหน้า' if language == 'th' else 'Previous database') in center.error_label.text()
        release.set()
        wait_until(lambda: center.has_data)
        assert center.users_table.item(0, 12).text() == '16'
    finally:
        release.set()
