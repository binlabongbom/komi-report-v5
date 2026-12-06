"""Saved network/schedule state stays distinct from an unsaved operator choice."""
from datetime import time, timedelta

import pytest
from PyQt6.QtWidgets import QLabel, QMessageBox

import database
from i18n import apply_language, set_language
from services import peer_sync_authorization as access
from services.polling import ScheduleWindow
from services.sync_schedule import dump_schedule_windows
from test_settings_navigation import settings as settings


def saved_settings():
    with database._open(commit=False) as connection:
        return connection.execute('SELECT * FROM settings ORDER BY key').fetchall()


@pytest.mark.parametrize('language', ['th', 'en'])
@pytest.mark.parametrize('state', ['off', 'always', 'temporary'])
def test_member_access_note_matches_saved_state_and_choice_requires_save(settings, monkeypatch, tmp_path, language, state):
    state_file = tmp_path / 'synthetic-member-access.json'
    database.set_cfg('installation_id', 'synthetic-ui-installation')
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args: pytest.fail('Synthetic member access Save was refused'))
    monkeypatch.setenv('KOMI_V53_PEER_SYNC_STATE_FILE', str(state_file))
    if state == 'off':
        access.close_pairing_window()
    else:
        access.open_pairing_window('synthetic-ui-installation', always_open=state == 'always')
    fleet = settings.fleet_content
    fleet.refresh_from_config(force=True)
    set_language(language); apply_language(settings)
    fleet._refresh_peer_sync_status()
    frame = fleet.peer_sync_mode.parentWidget()
    words = '\n'.join(label.text() for label in frame.findChildren(QLabel))
    if state == 'off':
        assert ('เปิดรับสมาชิกตลอดโดยอัตโนมัติ' if language == 'th' else 'Joining is enabled automatically and stays open') not in words
    assert ('เครื่องใหม่' if language == 'th' else 'new computers') in fleet.peer_sync_status.text()
    assert ('สมาชิกเดิม' if language == 'th' else 'existing members') in words
    original = state_file.read_bytes(), saved_settings()
    opposite = 'always' if state == 'off' else 'off'
    fleet.peer_sync_mode.setCurrentIndex(fleet.peer_sync_mode.findData(opposite))
    note = fleet.network_section.peer_sync_note.text()
    assert ('ยังไม่บันทึก' if language == 'th' else 'not saved') in note
    # Changing a selector or the language is read-only until the existing Save action.
    for locale in ('en', 'th', language):
        set_language(locale); apply_language(settings)
        assert (state_file.read_bytes(), saved_settings()) == original
    fleet.peer_sync_authorize_button.click()
    assert access.pairing_window_status().open is (opposite == 'always')
    assert ('ยังไม่บันทึก' if language == 'th' else 'not saved') not in fleet.network_section.peer_sync_note.text()
    assert ('สมาชิกเดิม' if language == 'th' else 'existing members') in fleet.network_section.peer_sync_note.text()


@pytest.mark.parametrize('language', ['th', 'en'])
def test_invalid_draft_keeps_known_saved_window_visible_and_cancels_without_writes(settings, language):
    window = ScheduleWindow(time(9), time(17), timedelta(minutes=29), 'Synthetic saved shift',
        timedelta(minutes=17), frozenset(range(7)))
    database.set_cfg('sync_schedule_windows', dump_schedule_windows((window,)))
    fleet = settings.fleet_content
    fleet.refresh_from_config(force=True)
    section = fleet.schedule_section
    original = saved_settings()
    for checkbox in section.row_controls[0][2].boxes:
        checkbox.setChecked(False)
    set_language(language); apply_language(settings)
    summary = section.schedule.text()
    assert ('ตารางที่บันทึกไว้' if language == 'th' else 'Saved schedule') in summary
    assert '09:00' in summary and '17:00' in summary
    assert ('ยังไม่บันทึก' if language == 'th' else 'not saved') in summary
    assert saved_settings() == original
    fleet._cancel_section('schedule')
    assert section.values() == (window,)
    assert saved_settings() == original
