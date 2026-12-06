"""Normal Settings presentation must not change saved/runtime authority."""
from datetime import datetime, time, timedelta
from pathlib import Path
import os

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog, QLabel

import database
from i18n import apply_language, set_language
from services import collector_activation
from services.polling import ScheduleWindow
from services.sync_schedule import dump_schedule_windows
from test_settings_navigation import settings as settings
from ui import update_panel


def saved():
    with database._open(commit=False) as conn:
        return conn.execute('SELECT * FROM settings ORDER BY key').fetchall()


def capture(widget, name):
    dest = os.environ.get('V53_SETTINGS_SCREENSHOTS')
    if dest:
        from config import build_qss
        from ui.styles.typography import configure_application_font
        app = QApplication.instance(); configure_application_font(app); app.setStyleSheet(build_qss())
        app.processEvents(); QTest.qWait(35)
        path = Path(dest); path.mkdir(exist_ok=True, parents=True)
        assert widget.grab().save(str(path / (name + '.png')))


def test_live_language_preserves_update_failure_and_unconfigured_is_not_a_retry(settings, monkeypatch):
    monkeypatch.setattr(update_panel, 'configured_policy', lambda: None)
    panel = settings.updates
    before = saved()
    panel._completed('incomplete_artifact', False)
    for language in ('en', 'th', 'en'):
        set_language(language); apply_language(settings)
        assert ('The local package copy is incomplete' if language == 'en' else 'คัดลอกไฟล์ไม่ครบ') in panel.status.text()
        assert not panel.check.isEnabled() and panel.checks.work is None
    panel.refresh_availability()
    assert 'No approved update source' in panel.status.text()
    assert 'retry' not in panel.status.text().lower()
    assert saved() == before


@pytest.mark.parametrize('mode,ready,english,thai', [
    ('online', True, 'Ready to check', 'พร้อมตรวจ'),
    ('offline', False, 'paused in offline', 'พักการตรวจรุ่น'),
    ('pending', False, 'mode is not confirmed', 'ยังยืนยันโหมด'),
])
def test_update_availability_does_not_claim_running_or_installed(settings, monkeypatch, mode, ready, english, thai):
    from types import SimpleNamespace
    panel = settings.updates; before = saved()
    monkeypatch.setattr(update_panel, 'configured_policy', lambda: object())
    monkeypatch.setattr(update_panel, 'is_offline_edition', lambda: False)
    panel.checks.registration = SimpleNamespace(snapshot=lambda: {'mode': mode})
    panel.refresh_availability()
    for language, text in (('en', english), ('th', thai)):
        set_language(language); apply_language(settings)
        assert text in panel.status.text()
        assert panel.check.isEnabled() is ready and panel.cancel.isEnabled()
        assert panel.checks.work is None
    assert saved() == before


@pytest.mark.parametrize('registered', [False, None, True])
def test_unsaved_autostart_never_claims_running_or_saved_registration(settings, registered):
    before = saved(); fleet = settings.fleet_content
    fleet._refresh_autostart_status(registered)
    fleet.autostart.setChecked(True)
    fleet._refresh_task_summaries(registration=registered)
    for language in ('en', 'th'):
        set_language(language); apply_language(settings)
        assert ('running' if language == 'en' else 'กำลังทำงาน') not in fleet.autostart_status.text().lower()
        assert ('not confirmed' if language == 'en' else 'ยังไม่ยืนยัน') in fleet.schedule_task_summary.text()
        expected = ({False: 'No sign-in entry found', None: 'Sign-in entry could not be checked', True: 'Sign-in entry exists'}
            if language == 'en' else {False: 'ยังไม่พบรายการเปิดเมื่อเข้าสู่ระบบ', None: 'ยังตรวจรายการเปิดเมื่อเข้าสู่ระบบไม่ได้', True: 'พบรายการเปิดเมื่อเข้าสู่ระบบ'})
        assert expected[registered] in fleet.schedule_task_summary.text()
        assert ('pre-sign-in' if language == 'en' else 'ก่อนเข้าสู่ระบบ') in fleet.autostart_section.autostart_note.text()
    assert saved() == before


@pytest.mark.parametrize('language', ['th', 'en'])
@pytest.mark.parametrize('empty', [False, True])
def test_automation_view_is_a_plan_not_a_running_or_five_minute_claim(settings, monkeypatch, language, empty):
    windows = () if empty else (ScheduleWindow(time(0), time(23,59), timedelta(minutes=29),
        'Synthetic window', timedelta(minutes=17), frozenset(range(7))),)
    database.set_cfg('sync_schedule_windows', dump_schedule_windows(windows))
    before = saved()
    monkeypatch.setattr(collector_activation, 'collection_permitted', lambda: False)
    set_language(language); settings.activity.refresh_timeline(); apply_language(settings)
    note = settings.activity.next_poll_label.text()
    assert ('ไม่มีช่วงอ่าน' if language == 'th' else 'No reading windows') in note if empty else (
        'ยังไม่เปิดการอ่านอัตโนมัติ' if language == 'th' else 'Automatic collection is not enabled') in note
    assert 'SNMP ทุก 5' not in settings.activity.timeline_status.text()
    assert 'SNMP ทุก 5' not in settings.activity.schedule_summary.text()
    band = '\n'.join(label.text() for i in range(settings.activity.schedule_band_layout.count())
        for label in settings.activity.schedule_band_layout.itemAt(i).widget().findChildren(QLabel))
    if empty:
        assert ('ไม่ได้ตั้งเวลาอ่าน' if language == 'th' else 'Not scheduled') in band
    else:
        assert ('SNMP ทุก 17 นาที' if language == 'th' else 'SNMP every 17 min') in band
        assert ('อย่างน้อย 29 นาที' if language == 'th' else 'at least 29 min') in band
    detail = '\n'.join(settings.activity.timeline_table.item(r, c).text()
        for r in range(1, settings.activity.timeline_table.rowCount()) for c in (2, 3))
    if empty:
        assert ('ไม่มีรอบอ่าน' if language == 'th' else 'No readings') in detail
    else:
        assert ('SNMP ทุก 17 นาที' if language == 'th' else 'SNMP every 17 min') in detail
        assert ('อย่างน้อย 29 นาที' if language == 'th' else 'at least 29 min') in detail
    assert 'throttle' not in band
    assert saved() == before


@pytest.mark.parametrize('language', ['th', 'en'])
def test_database_paths_are_optional_and_next_selection_is_not_active(settings, monkeypatch, language, tmp_path):
    view = settings.legacy_content
    active = Path(database.get_db_path())
    pending = tmp_path / 'other-folder' / active.name
    monkeypatch.setattr(view, '_next_start_database_path', lambda: pending)
    before = saved()
    view._refresh_db_path_label()
    set_language(language); apply_language(settings)
    settings.section_tabs.setCurrentIndex(4); QApplication.processEvents()
    assert not view.db_lbl.isVisible()
    assert str(active) in view.db_details.text and str(pending) in view.db_details.text
    assert str(tmp_path) not in view.db_summary.text()
    assert ('ยังไม่เปิดใช้' if language == 'th' else 'not active') in view.db_summary.text()
    view.db_details.toggle.setFocus(); QTest.keyClick(view.db_details.toggle, Qt.Key.Key_Space)
    assert view.db_details.content.isVisible()
    view.db_details.copy_evidence(); assert str(active) in QApplication.clipboard().text()
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *a, **k: ('',''))
    view._btn_backup_db.click()
    assert saved() == before and Path(database.get_db_path()) == active


@pytest.mark.parametrize('language', ['th', 'en'])
def test_emergency_entry_and_cancel_are_a_request_not_activation(settings, monkeypatch, language):
    class Runtime:
        def snapshot(self):return {'emergency_active':False}
        def activate_emergency(self, *a):pytest.fail('Entry activated Emergency mode')
        def create_emergency_request(self,*a):pytest.fail('Entry exported identity without user action')
    fleet = settings.fleet_content; fleet.registration_runtime = Runtime()
    monkeypatch.setattr(fleet,'_refresh_registration_status',lambda:None)
    before = saved()
    set_language(language); apply_language(settings)
    fleet.registration_section.emergency_button.click()
    dialog = fleet._emergency_dialog
    assert dialog.isVisible() and dialog.thread is None
    assert ('ยังไม่เปิดใช้' if language == 'th' else 'not activated') in dialog.status.text()
    capture(dialog, 'emergency-' + language)
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a, **k: ('',''))
    dialog.import_button.click(); dialog.cancel_button.click()
    assert not dialog.isVisible() and saved() == before


@pytest.mark.parametrize('language', ['th', 'en'])
def test_invalid_schedule_draft_is_not_presented_as_no_saved_schedule(settings, language):
    before = saved(); section = settings.fleet_content.schedule_section
    for box in section.row_controls[0][2].boxes:
        box.setChecked(False)
    set_language(language); apply_language(settings)
    assert ('มีค่าตารางเวลาที่ต้องตรวจ' if language == 'th' else 'draft schedule needs review') in section.schedule.text()
    assert saved() == before


@pytest.mark.parametrize('language', ['th', 'en'])
def test_database_precedes_optional_history_and_keyboard_toggle_preserves_settings(settings, language):
    before = saved(); view = settings.legacy_content
    set_language(language); apply_language(settings)
    settings.section_tabs.setCurrentIndex(4); QApplication.processEvents()
    assert view.layout().indexOf(view.database_card) < view.layout().indexOf(view.config_log_toggle)
    assert not view.config_log_card.isVisible()
    assert ('ประวัติ' if language == 'th' else 'history') in view.config_log_toggle.text()
    view.config_log_toggle.setFocus(); QTest.keyClick(view.config_log_toggle, Qt.Key.Key_Space)
    assert view.config_log_card.isVisible()
    view.ensure_unlocked()
    assert view.config_log_card.isVisible()
    QTest.keyClick(view.config_log_toggle, Qt.Key.Key_Space)
    assert not view.config_log_card.isVisible()
    assert saved() == before


@pytest.mark.parametrize('language', ['th', 'en'])
def test_automation_band_respects_the_selected_weekday_without_changing_policy(settings, monkeypatch, language):
    from ui.pages import activity
    class Clock(datetime):
        day = 7
        @classmethod
        def now(cls): return cls(2026, 12, cls.day, 9, 30)
    monkeypatch.setattr(activity, 'datetime', Clock)
    window = ScheduleWindow(time(9), time(10), timedelta(minutes=29), 'Synthetic Monday',
        timedelta(minutes=17), frozenset({0}))
    database.set_cfg('sync_schedule_windows', dump_schedule_windows((window,)))
    before = saved(); set_language(language)
    def band():
        settings.activity.refresh_timeline()
        return '\n'.join(label.text() for i in range(settings.activity.schedule_band_layout.count())
            for label in settings.activity.schedule_band_layout.itemAt(i).widget().findChildren(QLabel))
    assert 'Synthetic Monday' in band()
    Clock.day = 8
    assert 'Synthetic Monday' not in band()
    assert ('ไม่ได้ตั้งเวลาอ่าน' if language == 'th' else 'Not scheduled') in band()
    assert saved() == before
