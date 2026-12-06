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
    monkeypatch.setenv("KOMI_V53_DB_PATH", str(path))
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
    assert "KOMI_V53_DB_PATH" not in output.read_text(encoding="utf-16")
    assert not task.findall(".//t:Password", ns)
    original = output.read_bytes()
    assert boot.main(["--export-task", str(output), "--database", str(configured)]) == 3
    assert output.read_bytes() == original
    with closing(sqlite3.connect(configured)) as connection:
        assert list(connection.iterdump()) == before


@pytest.mark.parametrize("scenario,code", [
    ("account", "account_mismatch"), ("missing", "foreign_or_unclaimed_collector_database"),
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
        monkeypatch.setenv("KOMI_V53_DB_PATH", str(tmp_path / "another.db"))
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
        [sys.executable, str(Path(boot.__file__)), "--check", "--database", str(path), "--owner-sid", SID],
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
from services import background_agent, collector_activation
collector_activation.collection_permitted = lambda: True  # Isolated synthetic admitted child.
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


def test_registered_boot_scheduler_persists_meter_and_subject_through_midnight_restart_and_retry(configured):
    from datetime import date
    from services.pricing import PriceList, PricingRepository
    from services.registration_data_notice import REGISTRATION_NOTICE_VERSION
    from services.v5_2_runtime_state import V52RuntimeStateRepository

    stamp = "2026-12-04T00:00:00Z"
    inventory = [dict(serial_number="SERIAL-1", model="bizhub C450i", selected=True, device_slot=1)]
    repository = DeviceConfigRepository()
    repository.update_runtime(0, status="online", checked_at=stamp, model="bizhub C450i", serial="SERIAL-1")
    # Explicit historical price evidence makes the complete synthetic meter
    # billable; absent prices must continue to hold real records unchanged.
    PricingRepository().set_prices(0, date(2026, 12, 4), PriceList(a4_bw=1))
    for key, value in (("web_service_enabled", "0"), ("snmp_interval_minutes", "1"),
                       ("web_interval_minutes", "1"), ("sync_schedule_windows", "")):
        database.set_cfg(key, value)
    state = V52RuntimeStateRepository()
    state.configure("online", "Synthetic Lab", "55555555-5555-4555-8555-555555555555", stamp, REGISTRATION_NOTICE_VERSION, stamp,
                    registration_devices=inventory)
    state.mark_registration_succeeded(inventory)
    helper = Path(__file__).with_name("boot_scheduler_scenario.py")
    for phase in ("midnight", "restart", "seal"):
        child = subprocess.run(
            [sys.executable, str(helper), str(configured), SID, phase], text=True, capture_output=True,
            timeout=90, env={**os.environ, "PYTHONPATH": str(Path(boot.__file__).resolve().parents[1])},
        )
        assert child.returncode == 0, child.stderr
        assert f"finished {phase}" in child.stdout, child.stderr
        if phase == 'midnight':
            # The process has exited: tomorrow's pending baseline must be on
            # disk before a fresh instance is permitted to resume polling.
            pending = json.loads((configured.parent / 'runtime-cache/device-1/2026-12-05.json').read_text())
            assert (pending['opening']['counter.total.total'], pending['latest']['counter.total.total'],
                    pending['delta']['counter.total.total']) == (104, 109, 5)
            with closing(sqlite3.connect(configured)) as conn:
                assert conn.execute('SELECT record_date FROM daily_meter_records').fetchall() == [('2026-12-04',)]

    with closing(sqlite3.connect(configured)) as conn:
        records = conn.execute("""SELECT record_date,opening_json,closing_json,delta_json,sample_count,
                                         error_count,incomplete FROM daily_meter_records ORDER BY record_date""").fetchall()
        total = "counter.total.total"
        assert [(day, json.loads(op)[total], json.loads(cl)[total], json.loads(delta)[total], samples, errors, incomplete)
                for day, op, cl, delta, samples, errors, incomplete in records] == [
            ("2026-12-04", 100, 104, 4, 2, 0, 0),
            ("2026-12-05", 104, 109, 5, 2, 0, 0),
            ("2026-12-06", 109, 115, 6, 2, 1, 0),
        ]
        subjects = conn.execute("""SELECT record_date,subject_id,subject_name,opening_total,closing_total,delta_total
                                   FROM daily_subject_records ORDER BY record_date""").fetchall()
        assert subjects == [
            ("2026-12-04", "1", "User 1", 10, 14, 4),
            ("2026-12-05", "1", "User 1", 14, 19, 5),
            ("2026-12-06", "1", "User 1", 19, 25, 6),
        ]
        assert conn.execute("SELECT COUNT(*),COUNT(DISTINCT source_daily_record_id) FROM billing_ledger").fetchone() == (3, 3)
        assert conn.execute("SELECT entry_kind FROM billing_ledger ORDER BY id").fetchall() == [('posting',)] * 3
        assert conn.execute("SELECT last_total FROM devices WHERE slot=0").fetchone() == (115,)

    # The original three collector processes already prove the persisted daily
    # baseline. Reopen it in two new report-only processes to also verify Raw
    # and the actual Users/Legacy worker, with collection still closed.
    from hashlib import sha256
    before_db = sha256(configured.read_bytes()).hexdigest()
    before_cache = {p.relative_to(configured.parent).as_posix(): sha256(p.read_bytes()).hexdigest()
                    for p in (configured.parent / 'runtime-cache').rglob('*.json')}
    probe = Path(__file__).with_name('restart_report_probe.py')
    results = []
    for _ in range(2):
        child = subprocess.run([sys.executable, str(probe), str(configured)],
            text=True, capture_output=True, timeout=45,
            env={**os.environ, 'PYTHONPATH': str(Path(boot.__file__).resolve().parents[1])})
        assert child.returncode == 0, child.stderr
        results.append(json.loads(child.stdout))
    assert results[0] == results[1]
    assert results[0]['daily'] == [['2026-12-04', 4], ['2026-12-05', 5], ['2026-12-06', 6]]
    assert sha256(configured.read_bytes()).hexdigest() == before_db
    assert {p.relative_to(configured.parent).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in (configured.parent / 'runtime-cache').rglob('*.json')} == before_cache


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
            env={**os.environ, "KOMI_V53_DB_PATH": str(path)},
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
        assert agent.registration.usage_eligibility() == (False, "offline_license_required")
    finally:
        agent.polling.stop(wait=True)
        agent.registration.stop(wait=True)
        app.processEvents()
