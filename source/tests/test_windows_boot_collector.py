"""Cloud checks use synthetic SID/vault; they are not Windows boot evidence."""
from contextlib import closing
from pathlib import Path
import json
import os
import secrets
import sqlite3
import subprocess
import sys
from xml.etree import ElementTree as ET

import pytest

import database
from services.device_config import DeviceConfig, DeviceConfigRepository
from services import windows_boot_collector as boot

SID = "S-1-5-21-100-200-300-1001"


@pytest.fixture
def configured(monkeypatch):
    path = Path(database.get_db_path())
    monkeypatch.setenv("KOMI_DB_PATH", str(path))
    monkeypatch.setattr(boot, "current_user_sid", lambda: SID)
    repository = DeviceConfigRepository()
    repository.replace_all([DeviceConfig(0, "Lab", "192.0.2.10", password=secrets.token_urlsafe(20))])
    import komi_snmp_profiler.credential_store as vault
    monkeypatch.setattr(vault, "platform_credential_store", lambda: repository.credential_store)
    return path


def test_preflight_is_read_only_and_exports_password_logon_task(configured, tmp_path):
    with closing(sqlite3.connect(configured)) as connection:
        before = list(connection.iterdump())
    output = tmp_path / "collector.boot-task.xml"
    assert boot.main(["--export-task", str(output), "--database", str(configured)]) == 0
    task = ET.fromstring(output.read_text(encoding="utf-16"))
    ns = {"t": boot.TASK_NAMESPACE}
    value = lambda xpath: task.find(xpath, ns).text
    assert value("t:Principals/t:Principal/t:UserId") == SID
    assert value("t:Principals/t:Principal/t:LogonType") == "Password"
    assert value("t:Principals/t:Principal/t:RunLevel") == "LeastPrivilege"
    assert task.find("t:Triggers/t:BootTrigger", ns) is not None
    assert value("t:Settings/t:RunOnlyIfNetworkAvailable") == "false"
    assert value("t:Settings/t:ExecutionTimeLimit") == "PT0S"
    assert value("t:Settings/t:MultipleInstancesPolicy") == "IgnoreNew"
    assert value("t:Settings/t:RestartOnFailure/t:Interval") == "PT1M"
    arguments = value("t:Actions/t:Exec/t:Arguments")
    assert "--run" in arguments and "--tray" not in arguments
    assert str(configured) in arguments and SID in arguments
    assert "KOMI_DB_PATH" not in output.read_text(encoding="utf-16")
    assert not task.findall(".//t:Password", ns)
    original = output.read_bytes()
    assert boot.main(["--export-task", str(output), "--database", str(configured)]) == 3
    assert output.read_bytes() == original
    with closing(sqlite3.connect(configured)) as connection:
        assert list(connection.iterdump()) == before


@pytest.mark.parametrize("scenario,code", [
    ("account", "account_mismatch"), ("missing", "existing_database_required"),
    ("profile", "desktop_database_mismatch"), ("schema", "desktop_schema_upgrade_required"),
    ("empty", "configured_device_required"), ("reference", "printer_credential_unavailable"),
    ("vault", "printer_credential_unavailable"), ("legacy", "desktop_vault_migration_required"),
    ("tls", "trusted_tls_required"),
])
def test_cli_blocks_before_agent_start_and_never_creates_database(
    configured, tmp_path, monkeypatch, capsys, scenario, code,
):
    owner = SID
    path = configured
    if scenario == "account":
        owner += "0"
    elif scenario == "missing":
        path = tmp_path / "absent.db"
    elif scenario == "profile":
        monkeypatch.setenv("KOMI_DB_PATH", str(tmp_path / "another.db"))
    else:
        with closing(sqlite3.connect(path)) as connection:
            if scenario == "schema":
                connection.execute("PRAGMA user_version=0")
            elif scenario == "empty":
                connection.execute("UPDATE devices SET enabled=0")
            elif scenario == "reference":
                connection.execute("UPDATE devices SET credential_ref=''")
            elif scenario == "legacy":
                connection.execute("UPDATE devices SET password=?", (secrets.token_urlsafe(20),))
            elif scenario == "tls":
                connection.execute("UPDATE devices SET tls_mode='insecure'")
            elif scenario == "vault":
                store = DeviceConfigRepository().credential_store
                for row in connection.execute("SELECT credential_ref FROM devices"):
                    store.delete(row[0])
            connection.commit()
    from services import background_agent
    monkeypatch.setattr(background_agent, "main", lambda **kwargs: pytest.fail("must not start"))
    assert boot.main(["--run", "--database", str(path), "--owner-sid", owner]) == 3
    assert json.loads(capsys.readouterr().err) == {"status": "blocked", "code": code}
    if scenario == "missing":
        assert not path.exists()


def test_run_pins_database_and_bypasses_initialization_after_preflight(configured, monkeypatch):
    from services import background_agent
    observed = []
    def run(**kwargs):
        observed.append((Path(database.get_db_path()), kwargs))
        return 17
    monkeypatch.setattr(background_agent, "main", run)
    assert boot.main(["--run", "--database", str(configured), "--owner-sid", SID]) == 17
    assert observed == [(configured, {"initialize_database": False})]


def test_unavailable_vault_outputs_only_static_code(configured, monkeypatch, capsys):
    import komi_snmp_profiler.credential_store as vault
    def fail():
        raise RuntimeError("synthetic-private-detail-must-not-be-logged")
    monkeypatch.setattr(vault, "platform_credential_store", fail)
    assert boot.main(["--check", "--database", str(configured)]) == 3
    assert "synthetic-private" not in capsys.readouterr().err


def test_network_paths_and_service_account_are_rejected():
    with pytest.raises(boot.BootPreflightError):
        boot.local_database(Path("//server/share/test.db"))
    with pytest.raises(boot.BootPreflightError):
        boot.task_xml(Path("test.db"), "S-1-5-18")


def test_real_cli_entry_refuses_unsupported_os_without_creating_database(tmp_path):
    if sys.platform == "win32":
        pytest.skip("Linux failure path only; Windows uses SID/vault checks")
    path = tmp_path / "never-created.db"
    child = subprocess.run(
        [sys.executable, str(Path(boot.__file__)), "--run", "--database", str(path), "--owner-sid", SID],
        capture_output=True, text=True, timeout=15,
    )
    assert child.returncode == 3
    assert json.loads(child.stderr) == {"status": "blocked", "code": "windows_required"}
    assert not path.exists()


@pytest.mark.parametrize("entry", ["boot", "startup"])
@pytest.mark.parametrize("owner_kind", ["desktop", "agent"])
def test_real_entries_respect_existing_owner_without_initializing(configured, entry, owner_kind):
    from PyQt6.QtCore import QLockFile
    from PyQt6.QtWidgets import QApplication
    from services.background_agent import desktop_lock_path, agent_lock_path
    app = QApplication.instance() or QApplication([])
    lock_path = desktop_lock_path if owner_kind == "desktop" else agent_lock_path
    desktop = QLockFile(str(lock_path(configured)))
    assert desktop.tryLock(0)
    # Child traverses real boot + headless entry points. Only Windows identity
    # and vault are synthetic; no sockets are substituted on this duplicate path.
    child_code = '''
import sys
from services import windows_boot_collector as boot
from services import background_agent
from komi_snmp_profiler import credential_store
boot.current_user_sid = lambda: sys.argv[1]
class Vault:
    def load(self, reference):
        return credential_store.AdminCredential(password='synthetic-lab-only')
credential_store.platform_credential_store = Vault
def forbidden():
    raise AssertionError('duplicate boot touched schema')
background_agent.init_db = forbidden
if sys.argv[3] == 'boot':
    raise SystemExit(boot.main(['--run', '--database', sys.argv[2], '--owner-sid', sys.argv[1]]))
raise SystemExit(background_agent.main())
'''
    try:
        child = subprocess.run(
            [sys.executable, "-c", child_code, SID, str(configured), entry],
            capture_output=True, text=True, timeout=15,
            env={**os.environ, "PYTHONPATH": str(Path(boot.__file__).resolve().parents[1])},
        )
        assert child.returncode == 0, child.stderr
    finally:
        desktop.unlock()
        app.processEvents()


def test_boot_entry_collects_synthetic_meter_through_real_scheduler(configured, tmp_path):
    """Real CLI/Qt/gate/scheduler/storage; fake OS identity, vault, IPC, printer.

    IPC listen is deliberately substituted here because Cloud forbids sockets.
    The unmodified cross-process IPC suite remains required on Windows.
    """
    from services.v5_2_runtime_state import V52RuntimeStateRepository
    database.set_cfg("web_service_enabled", "0")
    V52RuntimeStateRepository().configure("offline", "Synthetic Lab", "synthetic-lab", "2026-12-04T00:00:00Z", "", "")
    child_code = '''
import sys
from pathlib import Path
from datetime import datetime, timezone, timedelta
from PyQt6.QtCore import QCoreApplication, QTimer
from services import windows_boot_collector as boot, background_agent, build_edition
from komi_snmp_profiler import credential_store
from test_background_polling import FakeProbe, FakeReader
from services.daily_cache import DailyCacheStore
from database import get_cfg
boot.current_user_sid = lambda: sys.argv[1]
build_edition.BUILD_EDITION = 'offline'  # synthetic build fixture only
class Vault:
    def load(self, reference):
        return credential_store.AdminCredential(password='synthetic-lab-only')
credential_store.platform_credential_store = Vault
class NoSocketServer(background_agent.QLocalServer):
    def listen(self, name):
        return True
background_agent.QLocalServer = NoSocketServer
Original = background_agent.BackgroundAgent
class LabAgent(Original):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.repository._credential_store = Vault()
        self.polling.probe = FakeProbe()
        self.polling.reader = FakeReader()
        self.polling.cache = DailyCacheStore(Path(sys.argv[3]))
        self.polling.clock = lambda: datetime(2026,12,5,0,1,tzinfo=timezone(timedelta(hours=7)))
        self.polling.reading_saved.connect(self.collected)
    def start(self):
        super().start()
        self.polling.poll_now(0)
        QTimer.singleShot(5000, self.stop)
    def collected(self, slot):
        assert not self.polling.is_paused
        assert self.repository.get(slot).last_total == 101
        Path(sys.argv[4]).write_text('synthetic-meter-saved')
        self.stop()
background_agent.BackgroundAgent = LabAgent
raise SystemExit(boot.main(['--run','--database',sys.argv[2],'--owner-sid',sys.argv[1]]))
'''
    marker = tmp_path / "collected"
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join((str(Path(boot.__file__).resolve().parents[1]), str(Path(__file__).parent))),
    }
    child = subprocess.run(
        [sys.executable, "-c", child_code, SID, str(configured), str(tmp_path / "cache"), str(marker)],
        capture_output=True, text=True, timeout=20, env=environment,
    )
    assert child.returncode == 0, child.stderr
    assert marker.read_text() == "synthetic-meter-saved", child.stderr
    with closing(sqlite3.connect(configured)) as connection:
        assert connection.execute("SELECT last_total FROM devices WHERE slot=0").fetchone() == (101,)


@pytest.mark.skipif(sys.platform != "win32", reason="Requires actual Windows SID and Credential Manager")
def test_native_windows_cli_reads_actual_account_vault_in_child(tmp_path):
    """Current Windows logon only; pre-sign-in batch logon still needs lab UAT."""
    from komi_snmp_profiler.credential_store import KeyringCredentialStore
    path = Path(database.get_db_path())
    vault = KeyringCredentialStore()
    repository = DeviceConfigRepository(credential_store=vault)
    try:
        repository.replace_all([DeviceConfig(0, "Synthetic Lab", "192.0.2.10", password=secrets.token_urlsafe(24))])
        owner = boot.current_user_sid()
        child = subprocess.run(
            [sys.executable, str(Path(boot.__file__)), "--check", "--database", str(path), "--owner-sid", owner],
            capture_output=True, text=True, timeout=20,
            env={**os.environ, "KOMI_DB_PATH": str(path)},
        )
        assert child.returncode == 0, child.stderr
        assert json.loads(child.stdout) == {"status": "ready", "registered": False}
    finally:
        with closing(sqlite3.connect(path)) as connection:
            references = [row[0] for row in connection.execute("SELECT credential_ref FROM devices") if row[0]]
        for reference in references:
            vault.delete(reference)


def test_offline_agent_construction_does_not_write_before_desktop_handoff(monkeypatch):
    from PyQt6.QtNetwork import QLocalServer
    from PyQt6.QtWidgets import QApplication
    from services import build_edition
    from services.background_agent import BackgroundAgent
    from services.v5_2_runtime_state import V52RuntimeStateRepository
    app = QApplication.instance() or QApplication([])
    state = V52RuntimeStateRepository()
    state.configure("online", "Synthetic Lab", "synthetic-lab", "2026-12-04T00:00:00Z", "", "")
    monkeypatch.setattr(build_edition, "BUILD_EDITION", "offline")
    with closing(sqlite3.connect(database.get_db_path())) as connection:
        before = list(connection.iterdump())
    agent = BackgroundAgent(QLocalServer())
    try:
        with closing(sqlite3.connect(database.get_db_path())) as connection:
            assert list(connection.iterdump()) == before
        agent.registration.start()
        assert state.internal()["mode"] == "offline"
        assert agent.registration.usage_eligibility() == (True, "offline_edition")
    finally:
        agent.polling.stop(wait=True)
        agent.registration.stop(wait=True)
        app.processEvents()
