"""Synthetic coexistence/recipe assertions; never compile or run an installer."""
from pathlib import Path
import hashlib
import json
import sqlite3
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def synthetic_collector_admission():
    """Override the suite's fake authority: these tests exercise default HOLD."""


def test_old_default_config_and_environment_are_not_adopted(tmp_path, monkeypatch):
    from runtime_config import load_runtime_settings
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    old = tmp_path / "KOMI Report V5"
    old.mkdir()
    database = old / "KOMI_Report_V5.db"
    database.write_bytes(b"synthetic legacy bytes")
    config = old / "runtime.toml"
    config.write_text('[runtime]\ndb_path = "' + database.as_posix() + '"\n')
    before = {p: p.read_bytes() for p in (database, config)}
    result = load_runtime_settings({"KOMI_APP_HOME": str(old), "KOMI_DB_PATH": str(database), "KOMI_RUNTIME_CONFIG": str(config)})
    assert result.app_home == tmp_path / "KOMI Report V5.3"
    assert result.db_path == result.app_home / "KOMI_Report_V5_3.db"
    assert result.api_port == 8873
    assert all(p.read_bytes() == data for p, data in before.items())
    assert not result.app_home.exists()


def test_installer_recipe_cannot_reuse_or_stop_legacy_installation():
    text = (ROOT / "packaging/windows/KOMI_Report_V5.iss").read_text()
    assert "AppId={{2977c0a7-1f44-57cc-92e7-f7412719fb67}" in text
    assert "9C32D937-21A5-4A3A-90AE-F0662E60F24A" not in text
    assert "DefaultDirName={localappdata}\\Programs\\KOMI Report V5.3\n" in text
    assert "UsePreviousAppDir=no" in text and "CloseApplications=no" in text
    assert "PrivilegesRequired=lowest" in text
    assert "AppUserModelId \"KonicaMinolta.KOMIReport.V53\"" in text
    assert "else if DirExists(Target)" in text
    for forbidden in ("[Run]", "[UninstallRun]", "[UninstallDelete]", "[InstallDelete]", "installer_shutdown", "Stop-Process", "Exec(", "ExistingDesktopShortcut", "ExistingWebShortcut"):
        assert forbidden not in text
    icons = text.split("[Icons]\n", 1)[1].split("\n[Tasks]", 1)[0]
    assert all("KOMI Report V5.3" in line for line in icons.splitlines() if line.startswith("Name:"))


def test_unclaimed_existing_copy_is_refused_before_schema_or_sidecars_change(tmp_path):
    import database
    from services.side_by_side import NamespaceBlocked, owner_path
    original = Path(database.get_db_path())
    old = tmp_path / "custom-old.sqlite3"
    with sqlite3.connect(old) as conn:
        conn.execute("CREATE TABLE proof(value TEXT)")
        conn.execute("INSERT INTO proof VALUES('007')")
        conn.execute("PRAGMA user_version=19")
    before = old.read_bytes()
    entries_before = {p.name for p in tmp_path.iterdir()}
    database.set_db_path(old)
    try:
        with pytest.raises(NamespaceBlocked, match="existing_database_requires_verified_inactive_copy"):
            database.init_db()
    finally:
        database.set_db_path(original)
    assert old.read_bytes() == before
    assert not owner_path(old).exists()
    assert {p.name for p in tmp_path.iterdir()} == entries_before


def test_new_database_is_owned_idempotently_and_does_not_claim_legacy(tmp_path):
    from services.side_by_side import require_owned_database, owner_path, NamespaceBlocked
    new = tmp_path / "new-v53.sqlite3"
    require_owned_database(new, create=True)
    owner = owner_path(new).read_bytes()
    require_owned_database(new, create=True)
    assert owner_path(new).read_bytes() == owner
    assert json.loads(owner)["namespace"] == "komi-report-v53"
    with pytest.raises(NamespaceBlocked, match="legacy_v5_location_forbidden"):
        require_owned_database(tmp_path / "KOMI_Report_V5.db", create=True)
    assert not (tmp_path / "KOMI_Report_V5.db").exists()


def test_copied_owner_record_does_not_admit_a_different_target(tmp_path):
    from services.side_by_side import require_owned_database, owner_path, NamespaceBlocked
    first, second = tmp_path / "one.sqlite3", tmp_path / "two.sqlite3"
    require_owned_database(first, create=True)
    second.write_bytes(first.read_bytes())
    owner_path(second).write_bytes(owner_path(first).read_bytes())
    with pytest.raises(NamespaceBlocked, match="namespace_owner_mismatch"):
        require_owned_database(second)


def test_namespace_marker_never_opens_collector_or_copied_preferences(tmp_path, monkeypatch):
    from services import collector_activation
    from services.background_polling import BackgroundPollingCoordinator
    import database
    assert collector_activation.collection_permitted() is False
    database.set_cfg("collector_cutover_approved", "1")
    monkeypatch.setenv("KOMI_V53_COLLECTOR_APPROVED", "1")
    poller = BackgroundPollingCoordinator()
    for target in (poller.peer_history, poller.peer_network_runtime, poller.archive_maintenance):
        monkeypatch.setattr(target, "start", lambda: pytest.fail("No worker may start without protected cutover"))
    try:
        poller.start()
        poller.resume()
        poller.tick()
        poller.poll_now()
        assert poller.is_paused and not poller.timer.isActive()
        assert not poller.active_slots()
        assert not poller._scheduler_initialized
    finally:
        poller.stop(wait=True)


def test_unattended_real_entry_is_held_before_any_database_creation(tmp_path):
    database = tmp_path / "must-not-exist.sqlite3"
    helper = ROOT / "source/services/windows_boot_collector.py"
    result = subprocess.run([sys.executable, str(helper), "--run", "--database", str(database), "--owner-sid", "S-1-5-21-100-200-300-1001"], capture_output=True, text=True, timeout=15)
    assert result.returncode == 3
    assert "collector_cutover_authority_unavailable" in result.stderr
    assert not database.exists()


def test_boot_task_and_autostart_are_separate_and_disabled(tmp_path, monkeypatch):
    from services import windows_boot_collector as boot, autostart
    monkeypatch.setattr(autostart.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    old = tmp_path / "Microsoft/Windows/Start Menu/Programs/Startup/KOMI Report V5.cmd"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"synthetic old startup")
    planned = autostart.configure_autostart(True, apply=False)
    assert planned.name == "KOMI Report V5.3.cmd"
    assert autostart.configure_autostart(True) is None
    autostart.configure_autostart(False)
    assert old.read_bytes() == b"synthetic old startup"
    xml = boot.task_xml(tmp_path / "new.sqlite3", "S-1-5-21-100-200-300-1001", executable=tmp_path / "python.exe")
    assert "KOMI Report V5.3" in xml
    assert xml.count("<Enabled>false</Enabled>") == 2


def test_legacy_maintenance_journal_is_not_adopted_or_deleted(tmp_path):
    from services.maintenance_admission import require_writer_admission, MaintenancePending
    database = tmp_path / "new.sqlite3"
    old = database.with_name(database.name + ".updates")
    old.mkdir()
    (old / "proof").write_bytes(b"synthetic old pending state")
    with pytest.raises(MaintenancePending, match="foreign_update_journal_requires_review"):
        require_writer_admission(database)
    assert (old / "proof").read_bytes() == b"synthetic old pending state"


def test_default_updater_stays_closed_and_never_creates_legacy_transaction(tmp_path):
    from services.update_service import UpdateManager, UpdateBlocked, PRODUCT, TRUSTED_POLICY_SHA256
    old = tmp_path / "KOMI_Report_V5.db"
    old.write_bytes(b"synthetic old DB")
    before = hashlib.sha256(old.read_bytes()).hexdigest()
    manager = UpdateManager(old, None)
    assert PRODUCT == "KOMI Report V5.3" and TRUSTED_POLICY_SHA256 is None
    assert manager.root.name.endswith(".updates-v53")
    with pytest.raises(UpdateBlocked, match="policy_unavailable"):
        manager.prepare()
    assert hashlib.sha256(old.read_bytes()).hexdigest() == before
    assert not manager.root.exists()


@pytest.mark.parametrize("alias", ["symlink", "hardlink", "parent_symlink"])
def test_alias_cannot_claim_or_initialize_a_legacy_database(tmp_path, alias):
    import os
    from services.side_by_side import require_owned_database, NamespaceBlocked
    source = tmp_path / "legacy.sqlite3"
    source.write_bytes(b"synthetic legacy source")
    target = tmp_path / "target.sqlite3"
    if alias == "symlink":
        target.symlink_to(source)
    elif alias == "hardlink":
        os.link(source, target)
    else:
        original = tmp_path / "old-directory"
        original.mkdir()
        (original / "database.sqlite3").write_bytes(b"synthetic old directory")
        (tmp_path / "alias").symlink_to(original, target_is_directory=True)
        target = tmp_path / "alias/database.sqlite3"
    before = source.read_bytes()
    with pytest.raises(NamespaceBlocked, match="(aliased|linked)_namespace"):
        require_owned_database(target, create=True)
    assert source.read_bytes() == before


@pytest.mark.parametrize("record", [b"{", b"{}", b" " * 1025,
    b'{"format":1,"format":1,"namespace":"komi-report-v53","path_sha256":"x"}'])
def test_incomplete_owner_record_is_held_without_reclaim(tmp_path, record):
    from services.side_by_side import require_owned_database, owner_path, NamespaceBlocked
    db = tmp_path / "copy.sqlite3"
    db.write_bytes(b"synthetic source")
    owner_path(db).write_bytes(record)
    with pytest.raises(NamespaceBlocked):
        require_owned_database(db, create=True)
    assert db.read_bytes() == b"synthetic source" and owner_path(db).read_bytes() == record


def test_selected_unclaimed_database_cannot_be_saved_as_next_active_path(tmp_path):
    from runtime_config import save_runtime_database_path
    from services.side_by_side import NamespaceBlocked
    db, config = tmp_path / "old.sqlite3", tmp_path / "runtime.toml"
    db.write_bytes(b"synthetic old source")
    config.write_bytes(b"[runtime]\napi_port=9100\n")
    with pytest.raises(NamespaceBlocked):
        save_runtime_database_path(db, config_path=config)
    assert config.read_bytes() == b"[runtime]\napi_port=9100\n"
    assert db.read_bytes() == b"synthetic old source"


def test_5_3_move_uses_wal_snapshot_and_preserves_ownership_and_recovery(tmp_path):
    from contextlib import closing
    import database
    from services.side_by_side import require_owned_database, owner_path
    from tools.db_recovery import backup_database, restore_database
    source = Path(database.get_db_path())
    target = tmp_path / "new-home/current-v53.sqlite3"
    with closing(sqlite3.connect(source)) as keeper:
        keeper.execute("PRAGMA journal_mode=WAL")
        keeper.execute("PRAGMA wal_autocheckpoint=0")
        keeper.execute("INSERT INTO settings VALUES('side_by_side.proof','10')")
        keeper.commit()
        wal = Path(str(source) + "-wal")
        before = source.read_bytes(), wal.read_bytes()
        database.copy_database_for_first_run(target)
        assert (source.read_bytes(), wal.read_bytes()) == before
    require_owned_database(target)
    marker = owner_path(target).read_bytes()
    backup = tmp_path / "snapshot.sqlite3"
    backup_database(target, backup)
    with closing(sqlite3.connect(target)) as conn, conn:
        conn.execute("UPDATE settings SET value='3' WHERE key='side_by_side.proof'")
    restore_database(backup, target)
    require_owned_database(target)
    assert owner_path(target).read_bytes() == marker
    with closing(sqlite3.connect(target)) as conn:
        assert conn.execute("SELECT value FROM settings WHERE key='side_by_side.proof'").fetchone() == ('10',)
    with pytest.raises(FileExistsError):
        database.copy_database_for_first_run(target)


@pytest.mark.parametrize("mismatch", ["product", "current_line", "target_line", "database"])
def test_signed_update_never_crosses_release_or_database_namespace(tmp_path, mismatch, monkeypatch):
    from test_approved_updates import Fixture
    from services.update_service import UpdateBlocked
    f = Fixture(tmp_path)
    if mismatch == "product":
        f.release['product'] = 'KOMI Report V5'
    elif mismatch == "current_line":
        f.manager.current = '5.2.17'
    elif mismatch == "target_line":
        f.release['version'] = '5.2.18'
    else:
        f.manager.database = tmp_path / 'unclaimed.sqlite3'
        f.manager.database.write_bytes(b'synthetic old DB')
    f.write_manifest()
    before = f.manager.database.read_bytes()
    monkeypatch.setattr('services.update_service.backup_database', lambda *a: pytest.fail('Foreign update reached backup'))
    with pytest.raises(UpdateBlocked):
        f.manager.prepare()
    assert f.manager.database.read_bytes() == before
    assert not f.manager.root.exists()


def test_runtime_vault_and_discovery_names_never_borrow_legacy_identity(monkeypatch, tmp_path):
    from services import lan_discovery, peer_network_runtime, peer_sync_authorization, registration_policy
    from services.registration_vault import KeyringRegistrationSecretStore
    from komi_snmp_profiler.credential_store import KeyringCredentialStore
    from services.background_agent import agent_server_name, agent_lock_path, desktop_lock_path
    from services.instance_guard import SingleInstanceGuard
    assert KeyringRegistrationSecretStore.SERVICE_NAME == 'KOMI Report V5.3 Registration Credentials'
    assert KeyringCredentialStore.SERVICE_NAME == 'KOMI Report V5.3 Printer Credentials'
    assert (lan_discovery.DISCOVERY_PORT, peer_network_runtime.DEFAULT_PEER_PORT) == (37863, 37864)
    legacy = {'contract':'komi-discovery/v1','nonce':'a'*32,'kind':'reply','https_port':3000}
    assert lan_discovery._decode(json.dumps(legacy).encode()) is None
    db = tmp_path/'current.sqlite3'
    assert agent_server_name(db).startswith('komi-report-v53-agent-')
    assert SingleInstanceGuard(desktop_lock_path(db)).server_name.startswith('komi-report-v53-')
    assert agent_lock_path(db) != db.with_suffix('.background-agent.lock')
    assert desktop_lock_path(db) != db.with_suffix('.instance.lock')
    monkeypatch.setenv('KOMI_PEER_SYNC_STATE_FILE', str(tmp_path/'old-policy.json'))
    assert peer_sync_authorization.state_path() != tmp_path/'old-policy.json'
    assert registration_policy.load_registration_policy({'KOMI_REGISTRATION_POLICY_FILE':str(tmp_path/'old-policy.json')}) is None


def test_settings_backup_and_restore_buttons_keep_5_3_snapshot_separate(tmp_path, monkeypatch):
    import database
    from PyQt6.QtWidgets import QFileDialog, QMessageBox
    from ui.settings.legacy import PageSettings
    monkeypatch.setattr(PageSettings, '_confirm_database_restore', lambda *a: 'use')
    from services.side_by_side import require_owned_database
    from runtime_config import load_runtime_settings
    active = Path(database.get_db_path())
    database.set_cfg('side_by_side.ui', '10')
    backup, restored = tmp_path/'backup.db', tmp_path/'restored.db'
    config = tmp_path/'selected.toml'
    monkeypatch.setenv('KOMI_V53_RUNTIME_CONFIG', str(config))
    destinations = iter((backup, restored))
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *a, **k: (str(next(destinations)), ''))
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a, **k: (str(backup), ''))
    monkeypatch.setattr(QMessageBox, 'information', lambda *a: None)
    monkeypatch.setattr(QMessageBox, 'warning', lambda *a: pytest.fail(str(a[1:])))
    page = PageSettings()
    try:
        page._btn_backup_db.click()
        require_owned_database(backup)
        before = active.read_bytes()
        page._btn_restore_db.click()
        require_owned_database(restored)
        assert Path(database.get_db_path()) == active and active.read_bytes() == before
        assert load_runtime_settings({}, config_path=config).db_path == restored
        with sqlite3.connect(restored) as conn:
            assert conn.execute("SELECT value FROM settings WHERE key='side_by_side.ui'").fetchone() == ('10',)
    finally:
        page.close()


def test_parent_traversal_cannot_make_validated_and_opened_database_paths_differ(tmp_path):
    from runtime_config import load_runtime_settings
    from services.side_by_side import NamespaceBlocked
    # Reject the lexical ambiguity before a symlink/.. can resolve elsewhere.
    with pytest.raises(NamespaceBlocked, match='ambiguous_namespace_path'):
        load_runtime_settings({'KOMI_V53_DB_PATH': str(tmp_path/'alias/../selected.sqlite3')})
    assert not (tmp_path/'selected.sqlite3').exists()


def test_aliased_new_update_journal_cannot_mutate_another_installation(tmp_path):
    from test_approved_updates import Fixture
    from services.update_service import UpdateBlocked
    f = Fixture(tmp_path)
    old = tmp_path/'old-update-state'
    old.mkdir()
    (old/'proof').write_bytes(b'synthetic old transaction')
    f.manager.root.symlink_to(old, target_is_directory=True)
    with pytest.raises(UpdateBlocked):
        f.manager.prepare()
    assert [p.name for p in old.iterdir()] == ['proof']
    assert (old/'proof').read_bytes() == b'synthetic old transaction'


@pytest.mark.parametrize('operation', ['move', 'backup', 'restore'])
def test_settings_refuses_raw_parent_alias_before_normalization(tmp_path, monkeypatch, operation):
    import database
    from PyQt6.QtWidgets import QFileDialog, QMessageBox
    from ui.settings.legacy import PageSettings
    monkeypatch.setattr(PageSettings, '_confirm_database_restore', lambda *a: 'use')
    old = tmp_path/'synthetic-old-custom-data'
    old.mkdir()
    (old/'keep.txt').write_bytes(b'unchanged synthetic source')
    alias = tmp_path/'redirect'
    alias.symlink_to(old, target_is_directory=True)
    config = tmp_path/'next.toml'
    monkeypatch.setenv('KOMI_V53_RUNTIME_CONFIG', str(config))
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *a, **k: (str(alias/'new.db'), ''))
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a, **k: (str(database.get_db_path()), ''))
    warnings = []
    monkeypatch.setattr(QMessageBox, 'warning', lambda *a: warnings.append(a))
    monkeypatch.setattr(QMessageBox, 'information', lambda *a: pytest.fail('Aliased target reported as success'))
    page = PageSettings()
    try:
        {'move':page._change_db, 'backup':page._btn_backup_db.click, 'restore':page._btn_restore_db.click}[operation]()
        assert warnings
        assert sorted(p.name for p in old.iterdir()) == ['keep.txt']
        assert (old/'keep.txt').read_bytes() == b'unchanged synthetic source'
        assert not config.exists()
    finally:
        page.close()


@pytest.mark.parametrize('phase', ['selection', 'before_commit'])
def test_setup_refuses_aliased_destination_and_rechecks_before_copy(tmp_path, monkeypatch, phase):
    import database
    from services.side_by_side import NamespaceBlocked
    from ui.setup.wizard import SetupWizardV5
    old = tmp_path/'synthetic-old-custom-data'
    old.mkdir()
    (old/'keep.txt').write_bytes(b'unchanged synthetic source')
    parent = tmp_path/'selected'
    target = parent/'new.db'
    config = tmp_path/'setup.toml'
    wizard = SetupWizardV5(runtime_config_path=str(config), legacy_source_paths=[])
    before = Path(database.get_db_path())
    warnings = []
    monkeypatch.setattr(wizard, '_show_wizard_message', lambda *a: warnings.append(a))
    try:
        if phase == 'selection':
            parent.symlink_to(old, target_is_directory=True)
            assert wizard._set_database_destination(str(target)) is False
            assert warnings
        else:
            parent.mkdir()
            assert wizard._set_database_destination(str(target)) is True
            parent.rmdir()
            parent.symlink_to(old, target_is_directory=True)
            with pytest.raises(NamespaceBlocked):
                wizard._activate_selected_database_path()
        assert Path(database.get_db_path()) == before
        assert sorted(p.name for p in old.iterdir()) == ['keep.txt']
        assert not config.exists()
    finally:
        wizard.close()


@pytest.mark.parametrize('operation', ['backup', 'restore'])
def test_settings_never_reports_current_database_as_a_new_backup(tmp_path, monkeypatch, operation):
    import database
    from PyQt6.QtWidgets import QFileDialog, QMessageBox
    from ui.settings.legacy import PageSettings
    monkeypatch.setattr(PageSettings, '_confirm_database_restore', lambda *a: 'use')
    previous = Path(database.get_db_path())
    active = database.copy_database_for_first_run(tmp_path/'active.db')
    database.set_db_path(active)
    config = tmp_path/'next.toml'
    monkeypatch.setenv('KOMI_V53_RUNTIME_CONFIG', str(config))
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *a, **k: (str(active), ''))
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a, **k: (str(active), ''))
    warnings, successes = [], []
    monkeypatch.setattr(QMessageBox, 'warning', lambda *a: warnings.append(a))
    monkeypatch.setattr(QMessageBox, 'information', lambda *a: successes.append(a))
    page = PageSettings()
    try:
        before = active.read_bytes()
        {'backup':page._btn_backup_db.click, 'restore':page._btn_restore_db.click}[operation]()
        assert warnings and not successes
        assert active.read_bytes() == before and not config.exists()
    finally:
        page.close()
        database.set_db_path(previous)


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows 8.3 path normalization requires NTFS')
def test_native_windows_short_and_long_paths_share_one_namespace(tmp_path):
    import ctypes
    from services.side_by_side import require_owned_database, owner_path
    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetShortPathNameW(str(tmp_path), buffer, len(buffer))
    assert 0 < length < len(buffer), 'Windows short-path query failed'
    short = Path(buffer.value)/'canonical.db'
    long = (tmp_path/'canonical.db').resolve()
    assert require_owned_database(short, create=True) == long
    marker = owner_path(long).read_bytes()
    assert require_owned_database(long) == long
    assert owner_path(long).read_bytes() == marker
    assert short.samefile(long)
    length = ctypes.windll.kernel32.GetShortPathNameW(str(long), buffer, len(buffer))
    assert 0 < length < len(buffer)
    assert require_owned_database(Path(buffer.value)) == long
