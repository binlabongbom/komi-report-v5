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


def _seed_export_context(devices, readings):
    """Committed synthetic meter/account evidence, using the billing path."""
    import json
    from datetime import date
    import database
    from services.device_config import DeviceConfigRepository
    from services.billing_ledger import post_daily_record
    from services.pricing import PriceList, PricingRepository
    from test_billing_ledger import _daily

    DeviceConfigRepository().replace_all(devices)
    for device in devices:
        PricingRepository().set_prices(device.slot, date(2026, 7, 1), PriceList(a4_color=1))
    for day, slot, pages in readings:
        device = devices[slot]
        source = json.dumps({'device_identity': {'serial': device.serial, 'name': device.name}})
        with database._open() as conn:
            row = _daily(conn, {'reconciliation': {'billing_safe': True}}, slot=slot, record_date=day)
            conn.execute('UPDATE daily_meter_records SET delta_json=?,category_json=? WHERE id=?',
                         (json.dumps({'counter.total.total': pages, 'counter.print.full_color.a4': pages}),
                          json.dumps({'counter.total.total': 'no_charge', 'counter.print.full_color.a4': 'a4_color'}), row))
            conn.execute('''INSERT INTO daily_subject_records(device_slot,record_date,subject_type,subject_id,subject_name,
                opening_total,closing_total,delta_total,sample_count,source_json,created_at)
                VALUES(?,?,'user','007','',0,?,?,2,?,?)''',
                (slot, day, pages, pages, source, day))
            conn.execute('''INSERT INTO daily_raw_counter_records(device_slot,record_date,canonical_field,label,
                subject_type,subject_id,subject_name,opening_value,closing_value,delta_value,device_serial_snapshot,created_at,updated_at)
                VALUES(?,?,'counter.print.full_color.a4','A4','user','007','',0,?,?,?, ?,?)''',
                (slot, day, pages, pages, device.serial, day, day))
        post_daily_record(row)


@pytest.mark.parametrize('language', ['th', 'en'])
@pytest.mark.parametrize('failure', [False, True])
def test_late_period_a_cannot_replace_b_or_its_clicked_excel(page, monkeypatch, tmp_path, language, failure):
    """Real SQLite readers + Qt controls/export, only A completion is delayed."""
    from datetime import date
    from hashlib import sha256
    from openpyxl import load_workbook
    import database
    from services.device_config import DeviceConfig
    from services.report_export_options import ReportExportSelection, ALL_REPORT_SECTIONS

    devices = (DeviceConfig(0, 'Synthetic A', '192.0.2.10', serial='RACE-A'),
               DeviceConfig(1, 'Synthetic B', '192.0.2.11', serial='RACE-B'))
    _seed_export_context(devices, (('2026-07-01', 0, 5), ('2026-07-02', 1, 7)))
    source_before = sha256(database.get_db_path().read_bytes()).hexdigest()
    center = page.report_center
    set_language(language)
    center.tabs.setCurrentIndex(1)
    original = report_page.load_report_snapshot
    # Set the ordinary initial preview to A, before exercising overlapping loads.
    def initial(index, period, **kwargs):
        return original(index, ('2026-07-01', '2026-07-01'), **kwargs)
    monkeypatch.setattr(report_page, 'load_report_snapshot', initial)
    page.refresh_visible_cached()
    wait_until(lambda: center.has_data and center.users_table.item(0, 12) is not None)
    assert center.users_table.item(0, 12).text() == '5'
    started, release, returned = Event(), Event(), Event()
    order = []
    reject_b = [failure]
    def overlapping(index, period, **kwargs):
        if period == ('2026-07-01', '2026-07-01'):
            # Read the real A snapshot first; emulate a provider returning its
            # completed value late even after cooperative cancellation.
            kwargs = {**kwargs, 'cancelled': Event()}
            result = original(index, period, **kwargs)
            started.set()
            assert release.wait(8), 'Synthetic A was not released'
            order.append('A'); returned.set()
            return result
        if period == ('2026-07-02', '2026-07-02'):
            order.append('B')
            if reject_b[0]:
                raise OSError('synthetic B unavailable')
        return original(index, period, **kwargs)
    monkeypatch.setattr(report_page, 'load_report_snapshot', overlapping)
    try:
        page.refresh_visible()
        wait_until(started.is_set)
        assert center.period_edit_pairs[1][0].isVisible()
        center.period_edit_pairs[1][0].setDate(QDate(2026, 7, 2))
        if failure:
            wait_until(lambda: 'synthetic B unavailable' in center.error_label.text())
            release.set(); wait_until(returned.is_set)
            wait_until(lambda: not page._snapshot_jobs)
            assert not center.has_data and not center.users_table.isVisible()
            assert not center.export_button.isEnabled()
            selections = []
            monkeypatch.setattr(report_page.ReportExportPeriodDialog, 'get_selection', lambda *a, **k: selections.append(True))
            center.export_button.click()
            assert not selections and not list(tmp_path.glob('*.xlsx'))
            assert ('ลองอีกครั้ง' if language == 'th' else 'Retry') in center.retry_button.text()
            assert ('ลอง' if language == 'th' else 'Retry') in center.error_label.text()
            reject_b[0] = False
            center.retry_button.click()
        wait_until(lambda: center.has_data and center.users_table.item(0, 12).text() == '7')
        release.set(); wait_until(returned.is_set)
        wait_until(lambda: not page._snapshot_jobs)
        assert order.index('B') < order.index('A')
        assert center.current_period() == ('2026-07-02', '2026-07-02')
        assert all(editor.date().toString('yyyy-MM-dd') == '2026-07-02'
                   for editor in center.period_edit_pairs[1])
        assert center.users_table.item(0, 12).text() == '7'
        assert center.users_table.item(0, 0).text() == '007'
        center.user_printers_button.click()
        table = center.users_table
        assert 'Synthetic B' in dict((k, name) for k, name, _ in table._printer_groups)['slot:1']
        start_b, _ = table.printer_columns['slot:1']
        start_a, _ = table.printer_columns['slot:0']
        assert table.item(0, start_b + 3).text() == '7'
        assert table.item(0, start_a + 3).text() != '5'
        target = tmp_path / 'b-selected.xlsx'
        selections = []
        def select(_parent, start, end, **kwargs):
            selections.append((start, end))
            return ReportExportSelection(start, end, ALL_REPORT_SECTIONS)
        monkeypatch.setattr(report_page.ReportExportPeriodDialog, 'get_selection', select)
        monkeypatch.setattr(report_page.QFileDialog, 'getSaveFileName', lambda *a, **k: (str(target), ''))
        messages = []
        monkeypatch.setattr(report_page.QMessageBox, 'information', lambda *a: messages.append('saved'))
        monkeypatch.setattr(report_page.QMessageBox, 'critical', lambda *a: messages.append('failed'))
        center.export_button.click()
        wait_until(lambda: getattr(page, '_export_controller', None) is not None and not page._export_controller.busy, timeout=8)
        assert messages == ['saved'] and selections == [(date(2026, 7, 2), date(2026, 7, 2))]
        book = load_workbook(target, data_only=True)
        users = book['มุมมองผู้ใช้' if language == 'th' else 'Users']
        assert users['C5'].value == '007' and users['C5'].data_type == 's'
        assert users.cell(5, users.max_column-1).value == 7
        daily = book['มุมมองรายวัน' if language == 'th' else 'Daily usage']
        assert daily['A5'].value.date() == date(2026, 7, 2) and daily.max_row == 5
        assert 'Synthetic B' in str([[c.value for c in row] for row in daily])
        # The export intentionally retains both configured printer groups;
        # A's header must not be mistaken for an A observation in B's period.
        assert daily.cell(3, 2).value == 'Synthetic A'
        assert daily.cell(3, 27).value == 'Synthetic B'
        assert daily.cell(5, 25).value is None
        assert daily.cell(5, 50).value == 7
        assert book['Legacy-ผู้ใช้' if language == 'th' else 'Legacy users']['B5'].value == 7
        book.close()
        assert sha256(database.get_db_path().read_bytes()).hexdigest() == source_before
    finally:
        release.set()
        controller = getattr(page, '_export_controller', None)
        if controller is not None:
            controller.shutdown()


@pytest.mark.parametrize('language', ['th', 'en'])
@pytest.mark.parametrize('failure', [False, True])
def test_save_picker_refresh_requires_review_before_replacing_workbook(page, monkeypatch, tmp_path, language, failure):
    """A modal save picker still processes refresh completions on Qt."""
    from datetime import date
    from hashlib import sha256
    from openpyxl import load_workbook
    import database
    from services.device_config import DeviceConfig
    from services.report_export_options import ReportExportSelection, ALL_REPORT_SECTIONS

    set_language(language)
    first = database.get_db_path()
    _seed_export_context((DeviceConfig(0, 'Synthetic A', '192.0.2.10', serial='RACE-A'),),
                         (('2026-07-01', 0, 5),))
    second = tmp_path / 'independent-b.sqlite3'
    database.set_db_path(second); database.init_db()
    _seed_export_context((DeviceConfig(0, 'Synthetic B', '192.0.2.11', serial='RACE-B'),),
                         (('2026-07-01', 0, 7),))
    hashes = {path: sha256(path.read_bytes()).hexdigest() for path in (first, second)}
    database.set_db_path(first)
    center = page.report_center
    center.tabs.setCurrentIndex(1)
    reader = report_page.load_report_snapshot
    reject_b = [failure]
    def read(index, period, **kwargs):
        if Path(kwargs['database_path']) == second and reject_b[0]:
            raise OSError('synthetic B unavailable')
        return reader(index, ('2026-07-01', '2026-07-01'), **kwargs)
    monkeypatch.setattr(report_page, 'load_report_snapshot', read)
    page.refresh_visible_cached()
    wait_until(lambda: center.has_data and center.users_table.item(0, 12) is not None)
    assert center.users_table.item(0, 12).text() == '5'
    target = tmp_path / 'existing.xlsx'
    from openpyxl import Workbook
    previous = Workbook()
    previous.active['A1'] = 'Previously reviewed A: 5 pages'
    previous.save(target); previous.close()
    original_book = target.read_bytes()
    monkeypatch.setattr(report_page.ReportExportPeriodDialog, 'get_selection',
                        lambda _p, start, end, **kw: ReportExportSelection(start, end, ALL_REPORT_SECTIONS))
    warnings, completions = [], []
    monkeypatch.setattr(report_page.QMessageBox, 'warning', lambda *a: warnings.append(a[-1]))
    monkeypatch.setattr(report_page.QMessageBox, 'information', lambda *a: completions.append('saved'))
    monkeypatch.setattr(report_page.QMessageBox, 'critical', lambda *a: completions.append('failed'))
    def save_after_refresh(*a, **kw):
        database.set_db_path(second)
        page.refresh_visible_cached()
        if failure:
            wait_until(lambda: 'synthetic B unavailable' in center.error_label.text())
            assert not center.has_data and not center.export_button.isEnabled()
        else:
            wait_until(lambda: center.has_data and center.users_table.item(0, 12).text() == '7')
            assert center._devices[0].name == 'Synthetic B'
        return str(target), ''
    monkeypatch.setattr(report_page.QFileDialog, 'getSaveFileName', save_after_refresh)
    try:
        center.export_button.click()
        controller = getattr(page, '_export_controller', None)
        if controller is not None:
            wait_until(lambda: not controller.busy, timeout=8)
        # On an unguarded build this diagnostic reads the actual wrong-success
        # workbook even when B has failed and the visible Export is disabled.
        if target.read_bytes() != original_book:
            book = load_workbook(target, data_only=True)
            users = book['มุมมองผู้ใช้' if language == 'th' else 'Users']
            print({'B_preview_failed': failure, 'exported_pages': users.cell(5, users.max_column-1).value,
                   'completion': completions, 'export_button_enabled': center.export_button.isEnabled()})
            book.close()
        assert target.read_bytes() == original_book
        assert not completions and len(warnings) == 1
        assert ('ส่งออกอีกครั้ง' if language == 'th' else 'export again') in warnings[0]
        # Reopen after reviewing the new scope; normal export remains available.
        reject_b[0] = False
        if failure:
            center.retry_button.click()
        wait_until(lambda: center.has_data and center.users_table.item(0, 12).text() == '7')
        monkeypatch.setattr(report_page.QFileDialog, 'getSaveFileName', lambda *a, **kw: (str(target), ''))
        center.export_button.click()
        wait_until(lambda: getattr(page, '_export_controller', None) is not None and not page._export_controller.busy, timeout=8)
        assert completions == ['saved']
        book = load_workbook(target, data_only=True)
        users = book['มุมมองผู้ใช้' if language == 'th' else 'Users']
        daily = book['มุมมองรายวัน' if language == 'th' else 'Daily usage']
        assert users['C5'].value == '007' and users['C5'].data_type == 's'
        assert users.cell(5, users.max_column-1).value == 7
        assert daily.cell(3, 2).value == 'Synthetic B'
        assert daily['A5'].value.date() == date(2026, 7, 1)
        assert daily.cell(5, 25).value == 7
        assert book['Legacy-ผู้ใช้' if language == 'th' else 'Legacy users']['B5'].value == 7
        book.close()
        assert {p: sha256(p.read_bytes()).hexdigest() for p in hashes} == hashes
    finally:
        controller = getattr(page, '_export_controller', None)
        if controller is not None:
            controller.shutdown()
