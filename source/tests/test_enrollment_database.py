"""ทดสอบเข้ากลุ่มผ่านหน้าองค์กรด้วยฐานจำลองเท่านั้น ไม่มีการติดต่อเครือข่ายจริง"""

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest
from PyQt6.QtWidgets import QApplication, QFileDialog, QLabel, QPlainTextEdit, QPushButton
from test_peer_enrollment import source
from test_peer_history_runtime import until

import database
from runtime_config import load_runtime_settings, save_runtime_database_path
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.peer_enrollment import EnrollmentDatabaseInUse, check_enrollment_database, prepare_enrollment
from services.peer_reinstallation import create_clean_database, enrollment_return_path, select_enrollment_database
from services.registration_vault import SessionRegistrationSecretStore
from services.secondary_setup import DEFAULT_WEB_PORT, SecondaryPeerCandidate, SecondaryPeerClient
from services.support_diagnostics import diagnose
from ui.peer_reinstallation import PeerReinstallationDialog
from ui.setup.wizard import SetupWizardV5

CANDIDATE = SecondaryPeerCandidate(f"https://192.0.2.42:{DEFAULT_WEB_PORT}", "Synthetic", 1, "5.3.6", "f" * 64)


def snapshot(path):
    # ตรวจทุกตาราง รวมประวัติและสถานะลงทะเบียน โดยไม่ต้องอ่านคลังรหัสผ่าน
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        return hashlib.sha256(conn.serialize()).digest()


@pytest.fixture
def profile(tmp_path, monkeypatch):
    db = Path(database.get_db_path()).resolve()
    config = tmp_path / "qa.toml"
    config.write_text('[runtime]\napi_port = 9022\n\n[other]\nkeep = "yes"\n', encoding="utf-8")
    save_runtime_database_path(db, config_path=config)
    monkeypatch.delenv("KOMI_V53_DB_PATH", raising=False)
    monkeypatch.setenv("KOMI_V53_RUNTIME_CONFIG", str(config))
    monkeypatch.setattr(SecondaryPeerClient, "discover_lan", lambda *_: [CANDIDATE])
    claim = Mock(side_effect=AssertionError("unexpected claim"))
    monkeypatch.setattr(SecondaryPeerClient, "_claim_authorization", claim)
    return db, config, claim


def open_wizard(config):
    wizard = SetupWizardV5(runtime_config_path=config, legacy_source_paths=[])
    wizard.show()
    wizard._show_secondary_manual_options()
    wizard.secondary_join_button.click()
    until(lambda: wizard._secondary_discovery_thread is None)
    assert wizard.secondary_candidates == [CANDIDATE]
    wizard.secondary_join_button.click()
    return wizard


def latest(wizard):
    return wizard._wizard_child_dialogs[-1]


def assert_blocked(wizard, text):
    alert = latest(wizard)
    message = alert.findChild(QLabel, "wizard_alert_message").text()
    assert text in message
    details = alert.findChild(QPlainTextEdit, "wizard_diagnostic_details").toPlainText()
    for part in (message, details):
        assert "KOMI-LAN-006" in part and "KOMI-APP-999" not in part
    assert wizard._secondary_sync_thread is None


def test_upgraded_database_blocked_before_join_or_path_change(profile, tmp_path, monkeypatch):
    db, config, claim = profile
    _, _, old, _ = source(tmp_path, monkeypatch)
    assert old == db
    database.set_db_path(db)
    before = snapshot(db), config.read_bytes()
    wizard = open_wizard(config)
    try:
        assert_blocked(wizard, "กลุ่มเดิม")
        latest(wizard).reject()
        other = tmp_path / "must-not-copy.db"
        assert wizard._set_database_destination(str(other))
        wizard._start_secondary_snapshot(CANDIDATE)
        assert_blocked(wizard, "กลุ่มเดิม")
        assert not other.exists()
        with pytest.raises(EnrollmentDatabaseInUse, match="KOMI-LAN-006"):
            SecondaryPeerClient().prepare_enrollment(CANDIDATE)
        claim.assert_not_called()
        assert Path(database.get_db_path()) == db
        assert (snapshot(db), config.read_bytes()) == before
    finally:
        wizard.reject()


def test_pending_confirmation_does_not_offer_new_join(profile):
    db, config, claim = profile
    database.set_cfg("peer_enrollment_pending", "{}")
    before = snapshot(db)
    wizard = open_wizard(config)
    try:
        assert_blocked(wizard, "รอการยืนยัน")
        assert latest(wizard).findChild(QPushButton, "enrollment_separate") is None
        claim.assert_not_called()
        assert before == snapshot(db)
    finally:
        wizard.reject()


@pytest.mark.parametrize("enabled", [True, False])
def test_fresh_wizard_cancel_and_change_during_confirmation(profile, enabled):
    db, config, claim = profile
    before = snapshot(db)
    wizard = open_wizard(config)
    try:
        assert "เครื่องหลัก" in latest(wizard).windowTitle()
        latest(wizard).reject()
        assert before == snapshot(db)
        wizard.secondary_join_button.click()
        DeviceConfigRepository().replace_all([DeviceConfig(0, "Test", "192.0.2.27", serial="TEST", enabled=enabled)])
        changed = snapshot(db)
        latest(wizard).accept()
        assert_blocked(wizard, "เครื่องพิมพ์")
        assert changed == snapshot(db)
        claim.assert_not_called()
    finally:
        wizard.reject()


def test_fresh_wizard_previews_once_without_saving_on_cancel(profile, tmp_path, monkeypatch):
    db, config, claim = profile
    _, endpoint, _, token = source(tmp_path, monkeypatch)
    target = Path(database.get_db_path())
    vault = SessionRegistrationSecretStore()
    calls = []

    def preview(_client, candidate, *, cancelled):
        assert candidate == CANDIDATE

        def request(operation, data):
            calls.append(operation)
            return endpoint.call(token, "127.0.0.2", operation, data)

        return prepare_enrollment(
            request, cancelled=cancelled, vault=vault, runtime_root=tmp_path / "test-preview", host="127.0.0.2"
        )

    monkeypatch.setattr(SecondaryPeerClient, "prepare_enrollment", preview)
    # จบที่ตัวอย่าง ห้ามเรียกตรวจเครื่องพิมพ์หรือ Vault ของระบบจริง
    received = []
    monkeypatch.setattr(
        SetupWizardV5, "_apply_secondary_snapshot", lambda self, peer, data: received.append((peer, data))
    )
    before = snapshot(target)
    wizard = open_wizard(config)
    try:
        latest(wizard).accept()
        wizard._start_secondary_snapshot(CANDIDATE)
        until(lambda: wizard._secondary_sync_thread is None)
        assert len(received) == 1 and received[0][0] == CANDIDATE
        assert len(received[0][1]["devices"]) == 1
        assert calls.count("begin") == 1 and "finish" not in calls
        assert wizard.secondary_enrollment is not None
    finally:
        wizard.reject()
    assert before == snapshot(target)
    claim.assert_not_called()


def test_preview_commit_rechecks_database_before_storing_membership(tmp_path, monkeypatch):
    _, endpoint, _, token = source(tmp_path, monkeypatch)
    vault = SessionRegistrationSecretStore()
    preview = prepare_enrollment(
        lambda op, data: endpoint.call(token, "127.0.0.2", op, data),
        vault=vault,
        runtime_root=tmp_path,
        host="127.0.0.2",
    )
    try:
        database.set_cfg("peer_enrollment_pending", "{}")
        save = Mock()
        monkeypatch.setattr(vault, "save", save)
        before = snapshot(database.get_db_path())
        with pytest.raises(EnrollmentDatabaseInUse) as blocked:
            preview.commit()
        assert diagnose(str(blocked.value)).error_code == "KOMI-LAN-006"
        assert not preview.committed
        save.assert_not_called()
        assert snapshot(database.get_db_path()) == before
    finally:
        preview.close()


def separate_from_wizard(wizard, destination, monkeypatch):
    choice = latest(wizard).findChild(QPushButton, "enrollment_separate")
    assert choice is not None
    choice.click()
    separate = latest(wizard)
    assert isinstance(separate, PeerReinstallationDialog)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destination), ""))
    next(b for b in separate.findChildren(QPushButton) if b.text() == "เลือกชื่อฐานข้อมูลใหม่").click()
    separate.ok.click()
    until(lambda: separate.future is None)
    return separate


def test_separate_database_cancel_failed_switch_and_rollback(profile, tmp_path, monkeypatch):
    db, config, claim = profile
    from test_reader_jobs import fixture

    fixture()
    database.set_cfg("installation_id", "fixture-existing")
    before = snapshot(db), config.read_bytes()
    quit_calls = Mock()
    monkeypatch.setattr(QApplication.instance(), "quit", quit_calls)
    wizard = open_wizard(config)
    assert_blocked(wizard, "ประวัติ")
    fresh = tmp_path / "new member.db"
    try:
        separate = separate_from_wizard(wizard, tmp_path / "cancelled.db", monkeypatch)
        assert separate.target is not None
        separate.reject()
        assert (snapshot(db), config.read_bytes()) == before
        wizard.secondary_join_button.click()
        separate = separate_from_wizard(wizard, db, monkeypatch)
        assert separate.target is None and separate.status.text()
        separate.reject()
        assert (snapshot(db), config.read_bytes()) == before
        wizard.secondary_join_button.click()
        separate = separate_from_wizard(wizard, fresh, monkeypatch)
        assert separate.target == fresh
        assert load_runtime_settings(config_path=config).db_path == db
        with monkeypatch.context() as patch:
            patch.setattr(Path, "replace", Mock(side_effect=PermissionError("test read only")))
            separate.ok.click()
            assert separate.isVisible()
            assert (snapshot(db), config.read_bytes()) == before
        quit_calls.assert_not_called()
        separate.ok.click()
        quit_calls.assert_called_once()
        separate.run()
        quit_calls.assert_called_once()
        assert database.get_db_path() == db
        assert load_runtime_settings(config_path=config).db_path == fresh
        assert enrollment_return_path(fresh, config) == db
        assert load_runtime_settings(config_path=config).api_port == 9022
        assert "[other]" in config.read_text(encoding="utf-8")
    finally:
        wizard.reject()
    # จำลองเปิดโปรแกรมครั้งถัดไปด้วยฐานทดสอบแยก
    database.set_db_path(fresh)
    database.init_db()
    check_enrollment_database(fresh)
    assert not database.get_cfg("installation_id", "")
    with database._open(commit=False) as conn:
        for table in ("web_observations", "lan_peer_group", "v52_runtime_state", "v52_telemetry_outbox"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)
    second = SetupWizardV5(runtime_config_path=config, legacy_source_paths=[])
    try:
        second.show()
        back = second.findChild(QPushButton, "enrollment_return")
        assert back and back.isVisible()
        back.click()
        latest(second).reject()
        assert load_runtime_settings(config_path=config).db_path == fresh
        moved = tmp_path / "moved.db"
        assert second._set_database_destination(str(moved))
        second._activate_selected_database_path()
        assert load_runtime_settings(config_path=config).db_path == moved
        assert enrollment_return_path(moved, config) == db
        back.click()
        latest(second).ok.click()
        assert quit_calls.call_count == 2
        assert load_runtime_settings(config_path=config).db_path == db
        assert enrollment_return_path(moved, config) is None
        assert snapshot(db) == before[0]
        assert fresh.exists()
        claim.assert_not_called()
    finally:
        second.reject()


def test_new_member_cannot_roll_back_after_local_join(profile, tmp_path, monkeypatch):
    db, config, claim = profile
    # ใช้ต้นทางจำลองที่อนุมัติสมาชิกผ่านกลไกเดิม และเก็บประวัติฝั่งเครื่องรับแยกไว้
    _, endpoint, primary, token = source(tmp_path, monkeypatch)
    receiver = database.get_db_path()
    from test_reader_jobs import fixture

    fixture()
    database.set_cfg("installation_id", "fixture-original")
    save_runtime_database_path(receiver, config_path=config)
    old_hash = snapshot(receiver)
    target = tmp_path / "separate.db"
    create_clean_database(receiver, target)
    select_enrollment_database(receiver, target, config)
    database.set_db_path(target)
    database.init_db()
    p = prepare_enrollment(
        lambda op, data: endpoint.call(token, "127.0.0.2", op, data),
        vault=SessionRegistrationSecretStore(),
        runtime_root=tmp_path / "new",
        host="127.0.0.2",
    )
    try:
        first = p.commit()
        assert p.commit() == first
        assert database.get_cfg("installation_id") != "fixture-original"
        with database._open(commit=False) as conn:
            assert conn.execute("SELECT COUNT(*) FROM lan_peer_group").fetchone() == (1,)
            assert conn.execute("SELECT COUNT(*) FROM v52_runtime_state").fetchone() == (0,)
        with pytest.raises(EnrollmentDatabaseInUse):
            select_enrollment_database(target, receiver, config, returning=True)
        with pytest.raises(EnrollmentDatabaseInUse):
            SecondaryPeerClient().prepare_enrollment(CANDIDATE)
        claim.assert_not_called()
        assert load_runtime_settings(config_path=config).db_path == target
        assert snapshot(receiver) == old_hash
    finally:
        p.close()


def test_worker_reports_change_without_claim_or_generic_error(profile, monkeypatch):
    db, config, claim = profile
    original = SecondaryPeerClient.prepare_enrollment
    calls = []

    def changed(client, candidate, *, cancelled):
        calls.append(candidate)
        raise EnrollmentDatabaseInUse("history")

    monkeypatch.setattr(SecondaryPeerClient, "prepare_enrollment", changed)
    before = snapshot(db), config.read_bytes()
    wizard = open_wizard(config)
    try:
        latest(wizard).accept()
        until(lambda: wizard._secondary_sync_thread is None)
        assert calls == [CANDIDATE]
        assert_blocked(wizard, "ประวัติ")
        assert (snapshot(db), config.read_bytes()) == before
        from concurrent.futures import CancelledError

        with pytest.raises(CancelledError):
            original(SecondaryPeerClient(), CANDIDATE, cancelled=lambda: True)
        claim.assert_not_called()
    finally:
        wizard.reject()


def test_switch_rechecks_pending_before_changing_path(profile, tmp_path, monkeypatch):
    db, config, claim = profile
    target = tmp_path / "pending.db"
    create_clean_database(db, target)
    database.set_cfg("peer_enrollment_pending", "{}")
    before = snapshot(db), config.read_bytes()
    with pytest.raises(ValueError, match="รอการยืนยัน"):
        select_enrollment_database(db, target, config)
    monkeypatch.setenv("KOMI_V53_DB_PATH", str(db))
    with pytest.raises(ValueError, match="ตำแหน่งฐาน"):
        select_enrollment_database(db, target, config)
    assert enrollment_return_path(target, config) is None
    assert (snapshot(db), config.read_bytes()) == before
    claim.assert_not_called()


def test_existing_group_default_location_can_open_empty_database_and_return(profile, tmp_path, monkeypatch):
    # การติดตั้งที่ใช้ตำแหน่งมาตรฐานอาจยังไม่เคยสร้าง runtime.toml
    config = tmp_path / "default-profile" / "runtime.toml"
    monkeypatch.setenv("KOMI_V53_APP_HOME", str(config.parent))
    monkeypatch.setenv("KOMI_V53_RUNTIME_CONFIG", str(config))
    previous = load_runtime_settings().db_path
    database.set_db_path(previous)
    database.init_db()
    _, _, old, _ = source(tmp_path, monkeypatch)
    assert old == previous and not config.exists()
    database.set_db_path(previous)
    before = snapshot(previous)
    target = tmp_path / "empty.db"
    create_clean_database(previous, target)
    select_enrollment_database(previous, target, config)
    assert load_runtime_settings().db_path == target
    database.set_db_path(target)
    database.init_db()
    database.set_cfg("first_setup_pending", "1")
    check_enrollment_database()
    assert enrollment_return_path(target, config) == previous
    select_enrollment_database(target, previous, config, returning=True)
    assert load_runtime_settings().db_path == previous
    assert snapshot(previous) == before
