"""Local signed update checks and WAL-aware recovery without executing a binary."""
from __future__ import annotations

import base64
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
import shutil
import sqlite3
import subprocess
import sys

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from database import get_db_path
from services import update_service as updates


def put(db, row):
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("INSERT INTO settings(key,value) VALUES (?,?)", ("uat.update." + row, row))
        conn.commit()


def rows(db):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        return [r[0] for r in conn.execute("SELECT value FROM settings WHERE key LIKE 'uat.update.%' ORDER BY rowid")]


def schema(db):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        return (conn.execute("PRAGMA user_version").fetchone(),
                conn.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name").fetchall())


class Fixture:
    def __init__(self, tmp):
        self.db = Path(get_db_path())
        self.signer = Ed25519PrivateKey.generate()
        self.publisher = Ed25519PrivateKey.generate()
        self.raw = b"synthetic inert update fixture"
        self.manifest = tmp / "approved.json"
        self.artifact = tmp / "KOMI_Report_V5_3_1_Windows_x64_Unified_Installer.exe"
        self.artifact.write_bytes(self.publisher.sign(self.raw) + self.raw)
        self.release = {
            "product": updates.PRODUCT, "platform": updates.TARGET, "decision": "approved",
            "version": "5.3.1", "source_commit": "a" * 40, "expires_at": "2030-01-01T00:00:00Z",
            "sha256": hashlib.sha256(self.artifact.read_bytes()).hexdigest(), "bytes": self.artifact.stat().st_size,
        }
        self.write_manifest()
        put(self.db, "original")
        publisher_pin = hashlib.sha256(self.publisher.public_key().public_bytes_raw()).hexdigest()
        self.policy = updates.UpdatePolicy(self.signer.public_key().public_bytes_raw(), publisher_pin, self.manifest)
        self.manager = updates.UpdateManager(self.db, self.policy, current="5.2.18",
                                             publisher_check=self.check_publisher, clock=self.now)

    @staticmethod
    def now():
        return datetime(2027, 1, 1, tzinfo=timezone.utc)

    def check_publisher(self, path, fingerprint):
        payload = path.read_bytes()
        pub = self.publisher.public_key()
        assert hashlib.sha256(pub.public_bytes_raw()).hexdigest() == fingerprint
        try:
            pub.verify(payload[:64], payload[64:])
        except InvalidSignature as exc:
            raise updates.UpdateBlocked("untrusted_publisher") from exc

    def write_manifest(self, signer=None):
        signed = b"KOMI Approved Update v1\0" + json.dumps(
            self.release, sort_keys=True, separators=(",", ":")
        ).encode("ascii")
        signature = (signer or self.signer).sign(signed)
        self.manifest.write_text(json.dumps({"release": self.release, "signature": base64.b64encode(signature).decode()}))


@pytest.fixture
def candidate(tmp_path, isolated_database):
    before = schema(Path(get_db_path()))
    fixture = Fixture(tmp_path)
    yield fixture
    assert schema(fixture.db) == before


@pytest.mark.parametrize(("field", "value"), [
    ("decision", "pending"), ("platform", "other"), ("product", "another product"),
    ("expires_at", "2026-12-01T00:00:00Z"), ("version", "5.2.18"), ("version", "5.02.18"),
    ("version", "../escape"), ("sha256", "0" * 64), ("bytes", True), ("bytes", 1),
    ("url", "not-accepted"),
])
def test_invalid_approval_or_artifact_cannot_reach_backup_or_adapter(candidate, field, value, monkeypatch):
    candidate.release[field] = value
    candidate.write_manifest()
    monkeypatch.setattr(updates, "backup_database", lambda *args: pytest.fail("backup called"))
    candidate.manager.maintenance = lambda: pytest.fail("maintenance called")
    with pytest.raises(updates.UpdateBlocked):
        candidate.manager.prepare()
    assert not candidate.manager.ready.exists()
    assert rows(candidate.db) == ["original"]


def test_untrusted_manifest_or_publisher_cannot_stage(candidate):
    candidate.write_manifest(Ed25519PrivateKey.generate())
    with pytest.raises(updates.UpdateBlocked, match="invalid_approval"):
        candidate.manager.prepare()
    candidate.artifact.write_bytes(Ed25519PrivateKey.generate().sign(candidate.raw) + candidate.raw)
    candidate.release["sha256"] = hashlib.sha256(candidate.artifact.read_bytes()).hexdigest()
    candidate.write_manifest()
    with pytest.raises(updates.UpdateBlocked, match="untrusted_publisher"):
        candidate.manager.prepare()
    assert not candidate.manager.ready.exists()


def test_missing_policy_fails_closed_without_local_io(candidate):
    assert updates.configured_policy() is None
    candidate.manager.policy = None
    with pytest.raises(updates.UpdateBlocked, match="policy_unavailable"):
        candidate.manager.prepare()
    assert not candidate.manager.root.exists()


def test_prepare_uses_wal_snapshot_is_idempotent_and_withdraw_keeps_backup(candidate):
    with closing(sqlite3.connect(candidate.db)) as keeper:
        assert keeper.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        keeper.execute("PRAGMA wal_autocheckpoint=0")
        keeper.execute("INSERT INTO settings(key,value) VALUES('uat.update.wal-row','wal-row')")
        keeper.commit()
        assert Path(str(candidate.db) + "-wal").exists()
        manager = candidate.manager
        assert manager.prepare() == manager.prepare() == "5.3.1"
        assert rows(manager.ready / "preview/database.sqlite3") == ["original", "wal-row"]
        with pytest.raises(updates.UpdateBlocked, match="native_apply_unavailable"):
            manager.apply()
        manager.cancel()
        assert not manager.ready.exists()
        assert rows(next(manager.root.glob("withdrawn-*/preview/database.sqlite3"))) == rows(candidate.db)
        candidate.manifest.write_text(json.dumps(json.loads(candidate.manifest.read_bytes()), indent=2))
        with pytest.raises(updates.UpdateBlocked, match="release_withdrawn"):
            manager.prepare(automatic=True)


def test_backup_failure_never_publishes_prepared_release(candidate, monkeypatch):
    def full(*_):
        raise OSError("disk full")
    monkeypatch.setattr(updates, "backup_database", full)
    with pytest.raises(OSError):
        candidate.manager.prepare()
    assert not candidate.manager.ready.exists()
    assert rows(candidate.db) == ["original"]


class Maintenance:
    """Exclusive test adapter with durable-version stand-in and an inert installer."""
    def __init__(self, fixture):
        self.db = fixture.db
        self.program = fixture.db.parent / "installed-version.txt"
        self.previous = "5.2.18"
        self.program.write_text(self.previous)
        self.quiet = True
        self.held = False
        self.blocked = False
        self.admission = None
        self.failure = None
        self.install_calls = 0

    @contextmanager
    def session(self):
        assert not self.held
        self.held = True
        try:
            yield self
        finally:
            self.held = False

    def assert_quiescent(self):
        if not (self.held and self.quiet):
            raise updates.UpdateBlocked("active_writer")

    def verified_rollback_version(self):
        self.assert_quiescent()
        return self.previous

    def block_restart_until_recovery(self, admission_id):
        assert self.admission in {None, admission_id}
        self.admission = admission_id
        self.blocked = True

    def assert_continuous_admission(self, admission_id):
        self.assert_quiescent()
        if not self.blocked or self.admission != admission_id:
            raise updates.UpdateBlocked("continuous_admission_unverified")

    def allow_restart(self, admission_id):
        assert self.admission in {None, admission_id}
        self.admission = None
        self.blocked = False

    def install(self, artifact, version):
        self.assert_quiescent()
        assert self.blocked and artifact.is_file()
        self.install_calls += 1
        self.program.write_text(version)
        put(self.db, "install-change")
        if self.failure == "lost-drain":
            self.quiet = False
            raise RuntimeError("maintenance lost")
        if self.failure == "crash":
            raise KeyboardInterrupt()
        if self.failure == "failed":
            raise RuntimeError("installation failed")

    def verify_installed(self, version):
        assert self.program.read_text() == version

    def restore_previous_program(self, version):
        assert self.blocked
        self.assert_quiescent()
        self.program.write_text(version)


@pytest.mark.parametrize("failure", [None, "failed", "crash", "lost-drain"])
def test_apply_and_recovery_through_same_manager_preserve_rows_since_prepare(candidate, failure):
    manager = candidate.manager
    manager.prepare()
    put(candidate.db, "printed-after-prepare")
    session = Maintenance(candidate)
    manager.maintenance = session.session
    session.failure = failure
    if failure is None:
        manager.apply()
        assert session.program.read_text() == "5.3.1"
        assert rows(candidate.db) == ["original", "printed-after-prepare", "install-change"]
    else:
        if failure == "failed":
            with pytest.raises(RuntimeError, match="installation failed"):
                manager.apply()
        else:
            with pytest.raises((KeyboardInterrupt, updates.UpdateBlocked)):
                manager.apply()
            assert session.blocked
            assert rows(candidate.db) == ["original", "printed-after-prepare", "install-change"]
            session.quiet = True
            restarted = updates.UpdateManager(candidate.db, candidate.policy, current="5.2.18",
                                              publisher_check=candidate.check_publisher, clock=candidate.now,
                                              maintenance=session.session)
            restarted.recover()
        assert session.program.read_text() == "5.2.18"
        assert rows(candidate.db) == ["original", "printed-after-prepare"]
    assert not manager.ready.exists() and not session.blocked
    assert session.install_calls == 1
    assert "printed-after-prepare" in rows(next(manager.root.glob("*/recovery/*/database.sqlite3")))


def test_prepared_tamper_and_active_writer_do_not_reach_installer(candidate):
    manager = candidate.manager
    manager.prepare()
    session = Maintenance(candidate)
    manager.maintenance = session.session
    session.quiet = False
    with pytest.raises(updates.UpdateBlocked, match="active_writer"):
        manager.apply()
    session.quiet = True
    (manager.ready / candidate.artifact.name).write_bytes(b"changed")
    with pytest.raises(updates.UpdateBlocked, match="artifact_digest_mismatch"):
        manager.apply()
    assert session.install_calls == 0 and rows(candidate.db) == ["original"]


def test_normal_app_check_timer_provisions_only_approved_source(candidate, monkeypatch):
    from PyQt6.QtCore import QEventLoop, QTimer
    from PyQt6.QtWidgets import QApplication, QWidget
    from ui import update_panel

    app = QApplication.instance() or QApplication([])
    window = QWidget()
    mode = ["online"]
    window.registration = SimpleNamespace(snapshot=lambda: {"mode": mode[0]})
    update_panel.start_automatic_checks(window)
    assert not hasattr(window, "_approved_release_timer")
    monkeypatch.setattr(update_panel, "configured_policy", lambda: candidate.policy)
    monkeypatch.setattr(update_panel, "get_db_path", lambda: candidate.db)
    monkeypatch.setattr(update_panel, "UpdateManager", lambda *args: candidate.manager)
    panel = update_panel.UpdatePanel(window, registration=window.registration)
    assert panel.check.isEnabled()
    update_panel.start_automatic_checks(window)
    timer = window._approved_release_timer
    assert timer.isActive()
    loop = QEventLoop()
    outcomes = []
    def finished(version, success):
        outcomes.append((version, success))
        loop.quit()
    timer.parent().completed.connect(finished)
    QTimer.singleShot(10000, loop.quit)
    loop.exec()
    assert outcomes == [("5.3.1", True)] and candidate.manager.ready.is_dir()
    mode[0] = "offline"
    timer.timeout.emit()
    assert outcomes[-1] == ("policy_unavailable", False)
    timer.stop()
    panel.checks.completed.connect(finished)
    panel.cancel.click()
    QTimer.singleShot(10000, loop.quit)
    loop.exec()
    assert outcomes[-1] == ("", True) and not candidate.manager.ready.exists()
    window.close()
    app.processEvents()

def test_prepared_release_is_rechecked_for_expiry_before_maintenance(candidate):
    manager = candidate.manager
    manager.prepare()
    manager.clock = lambda: datetime(2031, 1, 1, tzinfo=timezone.utc)
    manager.maintenance = lambda: pytest.fail("expired approval reached maintenance")
    with pytest.raises(updates.UpdateBlocked, match="expired_or_not_newer"):
        manager.apply()
    assert manager.ready.is_dir() and rows(candidate.db) == ["original"]


def test_overlapping_automatic_and_manual_checks_publish_one_snapshot(candidate):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    entered, finish = Event(), Event()
    def hold_signature_check(path, publisher):
        entered.set()
        assert finish.wait(10)
        candidate.check_publisher(path, publisher)
    manager = candidate.manager
    manager.publisher_check = hold_signature_check
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(manager.prepare, automatic=True)
        try:
            assert entered.wait(10)
            with pytest.raises(updates.UpdateBlocked, match="another_update_is_running"):
                manager.prepare()
        finally:
            finish.set()
        assert first.result(timeout=10) == "5.3.1"
    assert len(list(manager.root.glob("*/preview/database.sqlite3"))) == 1


@pytest.mark.parametrize("tamper", ["snapshot", "previous"])
def test_recovery_rejects_corrupt_backup_or_unapproved_rollback_program(candidate, tamper):
    manager = candidate.manager
    manager.prepare()
    session = Maintenance(candidate)
    manager.maintenance = session.session
    session.failure = "crash"
    with pytest.raises(KeyboardInterrupt):
        manager.apply()
    if tamper == "snapshot":
        snapshot = manager.ready / "recovery" / manager._state()["backup_id"] / "database.sqlite3"
        put(snapshot, "tampered")
    else:
        state = manager._state()
        state["previous"] = "5.0.0"
        (manager.ready / "state.json").write_text(json.dumps(state))
    with pytest.raises(updates.UpdateBlocked):
        manager.recover()
    assert session.blocked and session.program.read_text() == "5.3.1"
    assert rows(candidate.db) == ["original", "install-change"]


@pytest.mark.skipif(
    sys.platform != "win32" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
    or os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_OS") != "Windows",
    reason="requires a disposable GitHub-hosted Windows runner and its native certificate store",
)
def test_native_authenticode_matches_embedded_microsoft_signer_and_rejects_changed_copy(tmp_path):
    # Find an OS-supplied binary with an actual embedded signing certificate.
    # Trust and signer identity are obtained independently from the test fixture.
    system_root = Path(os.environ["SystemRoot"])
    shell = system_root / "System32/WindowsPowerShell/v1.0/powershell.exe"
    query = r"""
$ErrorActionPreference = 'Stop'
$sys = [Environment]::SystemDirectory
$preferred = @(
    "$PSHOME\powershell.exe", "$sys\winload.exe", "$sys\ntoskrnl.exe",
    "$sys\winload.efi", "$env:SystemRoot\Boot\EFI\bootmgfw.efi",
    "$env:SystemRoot\Microsoft.NET\Framework64\v4.0.30319\MSBuild.exe"
)
$paths = $preferred + @([IO.Directory]::EnumerateFiles($sys, '*.exe'))
foreach ($path in $paths) {
    if (-not [IO.File]::Exists($path) -or ([IO.FileInfo]::new($path)).Length -gt (32 * 1024 * 1024)) { continue }
    try { $embedded = [Security.Cryptography.X509Certificates.X509Certificate]::CreateFromSignedFile($path) }
    catch [Security.Cryptography.CryptographicException] { continue }
    try {
        if ($embedded.Subject -notmatch '(?:^|,\s*)O=Microsoft Corporation(?:,|$)') { continue }
        $sig = Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $path
        if ($sig.Status -ne 'Valid' -or $null -eq $sig.SignerCertificate) { continue }
        if ($embedded.GetCertHashString() -ne $sig.SignerCertificate.Thumbprint) { continue }
        $hash = [Security.Cryptography.SHA256]::Create().ComputeHash($sig.SignerCertificate.RawData)
        [Console]::Write((@{ path = $path; publisher = [BitConverter]::ToString($hash).Replace('-', '').ToLowerInvariant() } | ConvertTo-Json -Compress))
        exit 0
    } finally { $embedded.Dispose() }
}
throw 'No Windows system binary with a trusted embedded Microsoft signature was found'
"""
    evidence = subprocess.run(
        [str(shell), "-NoProfile", "-NonInteractive", "-Command", query], check=True,
        capture_output=True, timeout=120, env={**os.environ, "PSModulePath": str(shell.parent / "Modules")},
    )
    selected = json.loads(evidence.stdout)
    signed = Path(selected["path"]).resolve(strict=True)
    assert signed.is_relative_to(system_root.resolve(strict=True))
    pin = selected["publisher"]
    assert len(pin) == 64
    updates._authenticode(signed, pin)
    wrong_pin = ("0" if pin[0] != "0" else "1") + pin[1:]
    with pytest.raises(updates.UpdateBlocked, match="untrusted_publisher"):
        updates._authenticode(signed, wrong_pin)

    altered = tmp_path / ("changed-copy" + signed.suffix)
    shutil.copyfile(signed, altered)
    # A reserved byte of the DOS header is covered by Authenticode. Change only
    # the disposable copy; neither the original nor the copy is executed.
    with altered.open("r+b") as handle:
        assert handle.read(2) == b"MZ"
        handle.seek(32)
        original = handle.read(1)
        handle.seek(32)
        handle.write(bytes([original[0] ^ 1]))
    with pytest.raises(updates.UpdateBlocked, match="untrusted_publisher"):
        updates._authenticode(altered, pin)


@pytest.mark.parametrize("operation", ["apply", "recover"])
@pytest.mark.parametrize("owner", ["desktop", "collector", "wal_reader", "wal_writer"])
def test_native_ownership_and_sqlite_handles_block_apply_and_recovery(candidate, owner, operation):
    from contextlib import ExitStack

    from PyQt6.QtCore import QLockFile
    from services.background_agent import agent_lock_path, desktop_lock_path

    manager = candidate.manager
    manager.prepare()
    session = Maintenance(candidate)
    manager.maintenance = session.session
    if operation == "recover":
        session.failure = "crash"
        with pytest.raises(KeyboardInterrupt):
            manager.apply()

    previous_version = session.program.read_text()
    original_rows = rows(candidate.db)
    with ExitStack() as held:
        if owner in {"desktop", "collector"}:
            lock_path = (desktop_lock_path if owner == "desktop" else agent_lock_path)(candidate.db)
            lock = QLockFile(str(lock_path))
            assert lock.tryLock(0)
            held.callback(lock.unlock)
            expected = "desktop_or_collector_active"
        else:
            db = held.enter_context(closing(sqlite3.connect(candidate.db, timeout=0)))
            assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
            if owner == "wal_writer":
                db.execute("BEGIN IMMEDIATE")
                db.execute("INSERT INTO settings(key,value) VALUES('uat.update.busy','busy')")
            else:
                db.execute("BEGIN")
                db.execute("SELECT COUNT(*) FROM settings").fetchone()
            expected = "database_exclusive_access_unavailable"

        # The adapter's optimistic quiet flag cannot override a real owner.
        assert session.quiet
        with pytest.raises(updates.UpdateBlocked, match=expected):
            getattr(manager, operation)()
        assert session.program.read_text() == previous_version
        if owner == "wal_writer":
            db.commit()
            original_rows.append("busy")
        assert rows(candidate.db) == original_rows
    assert session.install_calls == (1 if operation == "recover" else 0)


def test_apply_holds_existing_launch_locks_for_entire_install_step(candidate, monkeypatch):
    from PyQt6.QtCore import QLockFile
    from services.background_agent import agent_lock_path, desktop_lock_path

    manager = candidate.manager
    manager.prepare()
    session = Maintenance(candidate)
    manager.maintenance = session.session
    install = session.install
    def check_other_launches(artifact, version):
        for owner_path in (desktop_lock_path(candidate.db), agent_lock_path(candidate.db)):
            attempt = QLockFile(str(owner_path))
            assert not attempt.tryLock(0)
        install(artifact, version)
    monkeypatch.setattr(session, "install", check_other_launches)
    manager.apply()
    assert session.program.read_text() == "5.3.1"
    for owner_path in (desktop_lock_path(candidate.db), agent_lock_path(candidate.db)):
        attempt = QLockFile(str(owner_path))
        assert attempt.tryLock(0)
        attempt.unlock()


def test_preinstall_verification_failure_cannot_restore_over_newer_committed_meter_data(candidate, monkeypatch):
    manager = candidate.manager
    manager.prepare()
    session = Maintenance(candidate)
    manager.maintenance = session.session
    def reject_after_backup(admission_id):
        session.admission = admission_id
        session.blocked = True
        put(candidate.db, "printed-during-final-check")
        raise updates.UpdateBlocked("admission_changed")
    monkeypatch.setattr(session, "block_restart_until_recovery", reject_after_backup)
    with pytest.raises(updates.UpdateBlocked, match="admission_changed"):
        manager.apply()
    assert session.install_calls == 0 and session.program.read_text() == "5.2.18"
    assert rows(candidate.db) == ["original", "printed-during-final-check"]
    assert not session.blocked and not manager.ready.exists()


def test_crash_before_installer_entry_recovers_without_restoring_database(candidate, monkeypatch):
    manager = candidate.manager
    manager.prepare()
    session = Maintenance(candidate)
    manager.maintenance = session.session
    def interrupt_after_backup(admission_id):
        session.admission = admission_id
        session.blocked = True
        raise KeyboardInterrupt()
    monkeypatch.setattr(session, "block_restart_until_recovery", interrupt_after_backup)
    with pytest.raises(KeyboardInterrupt):
        manager.apply()
    assert session.install_calls == 0 and manager._state()["status"] == "arming"
    put(candidate.db, "printed-before-install")
    manager.recover()
    assert rows(candidate.db) == ["original", "printed-before-install"]
    assert session.program.read_text() == "5.2.18" and not session.blocked


@pytest.mark.parametrize("interrupt", ["failed-install", "during-final-backup", "after-applying"])
def test_last_meter_commit_before_successful_admission_survives_rollback(candidate, monkeypatch, interrupt):
    manager = candidate.manager
    manager.prepare()
    session = Maintenance(candidate)
    manager.maintenance = session.session
    block = session.block_restart_until_recovery

    def finish_old_writer_then_block(admission_id):
        put(candidate.db, "last-meter-row")
        block(admission_id)

    monkeypatch.setattr(session, "block_restart_until_recovery", finish_old_writer_then_block)
    if interrupt == "during-final-backup":
        backup = updates.backup_database

        def interrupt_final_backup(*args):
            result = backup(*args)
            if session.blocked:
                raise KeyboardInterrupt()
            return result

        monkeypatch.setattr(updates, "backup_database", interrupt_final_backup)
    elif interrupt == "after-applying":
        write = updates._write_json

        def interrupt_after_applying(path, state):
            write(path, state)
            if state["status"] == "applying":
                raise KeyboardInterrupt()

        monkeypatch.setattr(updates, "_write_json", interrupt_after_applying)

    session.failure = "failed"
    if interrupt == "failed-install":
        with pytest.raises(RuntimeError, match="installation failed"):
            manager.apply()
    else:
        with pytest.raises(KeyboardInterrupt):
            manager.apply()
        assert manager._state()["status"] == ("arming" if interrupt == "during-final-backup" else "applying")
        manager.recover()
    assert rows(candidate.db) == ["original", "last-meter-row"]
    assert session.program.read_text() == session.previous and not session.blocked


def test_recovery_cannot_replace_a_quiet_database_after_loss_of_continuous_admission(candidate):
    manager = candidate.manager
    manager.prepare()
    session = Maintenance(candidate)
    manager.maintenance = session.session
    session.failure = "crash"
    with pytest.raises(KeyboardInterrupt):
        manager.apply()
    # The old exclusive generation was lost. An unrelated process committed
    # to SQLite and closed its handle before the new maintenance job arrived.
    session.admission = "a-new-maintenance-generation"
    put(candidate.db, "printed-after-admission-loss")
    with pytest.raises(updates.UpdateBlocked, match="continuous_admission_unverified"):
        manager.recover()
    assert rows(candidate.db) == ["original", "install-change", "printed-after-admission-loss"]
    assert session.blocked and session.program.read_text() == "5.3.1"
    assert manager._state()["status"] == "recovery_required"


def collector_meter(candidate):
    from datetime import timedelta
    from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
    from services.device_config import DeviceConfig, DeviceConfigRepository
    from services.raw_counter_history import RawCounterHistoryStore, load_raw_counter_history

    DeviceConfigRepository().replace_all([DeviceConfig(0, "Fixture", "printer.invalid", serial="FIXTURE")])
    store = RawCounterHistoryStore()
    start = datetime(2026, 8, 1, 8, tzinfo=timezone.utc)

    def commit(value, hour):
        at = start + timedelta(hours=hour)
        store.update_reading(0, MeterReading("printer.invalid", at.isoformat(), (
            WebCounterValue("counter.print.total", "Print", value, "fixture", "/print"),
        ), "fixture", WebAuthState.ADMIN), at=at)

    def total():
        record, = load_raw_counter_history([0])
        return record.delta_value

    commit(0, 0)
    commit(3, 1)
    assert total() == 3
    return commit, total


@pytest.mark.parametrize("failure", ["failed", "crash"])
def test_real_recovery_entry_preserves_ten_pages_after_final_collector_commit(candidate, monkeypatch, failure):
    commit, total = collector_meter(candidate)
    manager = candidate.manager
    manager.prepare()  # The provisional backup contains only 3 pages.
    session = Maintenance(candidate)
    manager.maintenance = session.session
    block = session.block_restart_until_recovery

    def drain(admission_id):
        commit(10, 2)  # Last Collector transaction completes before exclusion.
        block(admission_id)

    monkeypatch.setattr(session, "block_restart_until_recovery", drain)
    session.failure = failure
    with pytest.raises(RuntimeError if failure == "failed" else KeyboardInterrupt):
        manager.apply()
    if failure == "crash":
        restarted = updates.UpdateManager(candidate.db, candidate.policy, current="5.2.18",
            publisher_check=candidate.check_publisher, clock=candidate.now, maintenance=session.session)
        restarted.recover()
    assert total() == 10
    assert session.program.read_text() == session.previous
    assert not session.blocked and not manager.ready.exists()


@pytest.mark.parametrize("status", ["applying", "recovery_required"])
@pytest.mark.parametrize("proof", [None, "f" * 32])
def test_old_or_unproven_backup_never_replaces_latest_ten_pages(candidate, monkeypatch, status, proof):
    commit, total = collector_meter(candidate)
    manager = candidate.manager
    manager.prepare()
    session = Maintenance(candidate)
    manager.maintenance = session.session
    session.failure = "crash"
    with pytest.raises(KeyboardInterrupt):
        manager.apply()
    # This is a valid old backup with a valid hash and continuous admission,
    # but no proof it was captured after the final Collector commit.
    commit(10, 2)
    state = manager._state()
    state["status"] = status
    state.pop("backup_admission_id")
    if proof is not None:
        state["backup_admission_id"] = proof
    updates._write_json(manager.ready / "state.json", state)
    before = updates.inspect_database(candidate.db)["sha256"]
    monkeypatch.setattr(updates, "restore_database", lambda *a: pytest.fail("DB restore must not run"))
    monkeypatch.setattr(session, "restore_previous_program", lambda *a: pytest.fail("Program restore must not run"))
    with pytest.raises(updates.UpdateBlocked, match="backup_admission_unverified"):
        manager.recover()
    assert updates.inspect_database(candidate.db)["sha256"] == before
    assert total() == 10
    assert session.blocked and manager.ready.exists()
    assert session.program.read_text() == "5.3.1"
