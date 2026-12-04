"""Verify and prepare an explicitly approved Windows release from a local folder.

An installer is never launched here. An apply adapter must hold an offline
maintenance session for the complete transaction, including any rollback.
"""
from __future__ import annotations

import base64
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from uuid import uuid4

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from PyQt6.QtCore import QLockFile

from komi_version import APP_VERSION
from tools.db_recovery import backup_database, inspect_database, restore_database

# Set only by a reviewed release that provisions its own approval authority.
# User preferences, environment variables and downloaded manifests cannot set it.
TRUSTED_POLICY_SHA256 = None
PRODUCT = "KOMI Report V5"
TARGET = "windows-x64"


class UpdateBlocked(ValueError):
    """The current installation remains authoritative."""


@dataclass(frozen=True)
class UpdatePolicy:
    approval_key: bytes
    publisher_sha256: str
    manifest: Path


def _hex(value, length):
    return isinstance(value, str) and re.fullmatch(f"[0-9a-f]{{{length}}}", value) is not None


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise UpdateBlocked("duplicate_manifest_field")
        result[key] = value
    return result


def _small_file(path):
    with path.open("rb") as handle:
        data = handle.read(16385)
    if not data or len(data) > 16384:
        raise UpdateBlocked("invalid_document_size")
    return data


def _local_path(path):
    path = Path(path)
    if not path.is_absolute() or PureWindowsPath(path).drive.startswith("\\\\"):
        raise UpdateBlocked("local_path_required")
    if sys.platform == "win32":
        from ctypes import windll
        if windll.kernel32.GetDriveTypeW(str(path.anchor)) != 3:
            raise UpdateBlocked("fixed_local_drive_required")
    return path


def configured_policy():
    if (not _hex(TRUSTED_POLICY_SHA256, 64) or sys.platform != "win32"
            or platform.machine().lower() not in {"amd64", "x86_64"}):
        return None
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    try:
        raw = _small_file(root / "runtime-config" / "approved-updates.json")
        if hashlib.sha256(raw).hexdigest() != TRUSTED_POLICY_SHA256:
            return None
        policy = json.loads(raw, object_pairs_hook=_object)
        if (not isinstance(policy, dict) or set(policy) != {"approval_key", "publisher_sha256", "manifest"}
                or not _hex(policy["approval_key"], 64) or not _hex(policy["publisher_sha256"], 64)):
            return None
        return UpdatePolicy(bytes.fromhex(policy["approval_key"]), policy["publisher_sha256"],
                            _local_path(policy["manifest"]))
    except (OSError, TypeError, ValueError):
        return None


def _version(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,3})(?:\.(?:0|[1-9][0-9]{0,3})){2}", value):
        raise UpdateBlocked("invalid_version")
    return tuple(map(int, value.split(".")))


def _canonical_release(release):
    return json.dumps(release, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _approved(raw, policy, current, now):
    try:
        envelope = json.loads(raw, object_pairs_hook=_object)
        if not isinstance(envelope, dict) or set(envelope) != {"release", "signature"}:
            raise UpdateBlocked("invalid_manifest")
        release = envelope["release"]
        message = _canonical_release(release)
        signature = base64.b64decode(envelope["signature"], validate=True)
        Ed25519PublicKey.from_public_bytes(policy.approval_key).verify(signature, b"KOMI Approved Update v1\0" + message)
        fields = {"product", "platform", "decision", "version", "source_commit", "sha256", "bytes", "expires_at"}
        if (not isinstance(release, dict) or set(release) != fields or release["decision"] != "approved"
                or release["product"] != PRODUCT or release["platform"] != TARGET
                or not _hex(release["sha256"], 64) or not _hex(release["source_commit"], 40)
                or type(release["bytes"]) is not int or not 0 < release["bytes"] <= 4 * 1024**3):
            raise UpdateBlocked("release_not_approved_for_this_product")
        expires = datetime.strptime(release["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if now >= expires or _version(release["version"]) <= _version(current):
            raise UpdateBlocked("expired_or_not_newer")
        return release
    except UpdateBlocked:
        raise
    except (InvalidSignature, UnicodeError, KeyError, ValueError, TypeError, RecursionError) as error:
        raise UpdateBlocked("invalid_approval") from error


def _authenticode(path, expected_publisher):
    if sys.platform != "win32" or not _hex(expected_publisher, 64):
        raise UpdateBlocked("publisher_unavailable")
    import ctypes
    folder = ctypes.create_unicode_buffer(32768)
    if not 0 < ctypes.windll.kernel32.GetSystemDirectoryW(folder, len(folder)) < len(folder):
        raise UpdateBlocked("publisher_unavailable")
    system_shell = Path(folder.value) / "WindowsPowerShell" / "v1.0"
    powershell = system_shell / "powershell.exe"
    check = r"""
$ErrorActionPreference = 'Stop'
$s = Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $env:KOMI_UPDATE_CANDIDATE
if ($s.Status -ne 'Valid' -or $null -eq $s.SignerCertificate) { exit 1 }
$hash = [Security.Cryptography.SHA256]::Create().ComputeHash($s.SignerCertificate.RawData)
[Console]::Write([BitConverter]::ToString($hash).Replace('-', '').ToLowerInvariant())
"""
    try:
        result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", check],
                                env={**os.environ, "PSModulePath": str(system_shell / "Modules"),
                                     "KOMI_UPDATE_CANDIDATE": str(path)},
                                capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise UpdateBlocked("publisher_unavailable") from error
    if result.returncode or result.stdout.strip() != expected_publisher.encode("ascii"):
        raise UpdateBlocked("untrusted_publisher")


def _digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _filename(release):
    return "KOMI_Report_V" + release["version"].replace(".", "_") + "_Windows_x64_Unified_Installer.exe"


def _write_json(path, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as out:
        temporary = Path(out.name)
        try:
            json.dump(value, out, sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class UpdateManager:
    def __init__(self, database, policy, *, current=APP_VERSION, publisher_check=_authenticode,
                 clock=lambda: datetime.now(timezone.utc), maintenance=None):
        self.database = _local_path(database)
        self.root = self.database.parent / (self.database.name + ".updates")
        self.ready = self.root / "prepared"
        self.policy = policy
        self.current = current
        self.publisher_check = publisher_check
        self.clock = clock
        self.maintenance = maintenance

    @contextmanager
    def _locked(self):
        if self.policy is None:
            raise UpdateBlocked("policy_unavailable")
        self.root.mkdir(mode=0o700, exist_ok=True)
        lock = QLockFile(str(self.root / "transaction.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            raise UpdateBlocked("another_update_is_running")
        try:
            yield
        finally:
            lock.unlock()

    def _check_file(self, path, release):
        if path.stat().st_size != release["bytes"] or _digest(path) != release["sha256"]:
            raise UpdateBlocked("artifact_digest_mismatch")
        self.publisher_check(path, self.policy.publisher_sha256)

    def _state(self):
        return json.loads(_small_file(self.ready / "state.json"), object_pairs_hook=_object)

    def prepare(self, *, automatic=False):
        """Prepare one approved payload, and take a verified online SQLite snapshot."""
        with self._locked():
            manifest = _local_path(self.policy.manifest)
            raw = _small_file(manifest)
            release = _approved(raw, self.policy, self.current, self.clock())
            approval_hash = hashlib.sha256(_canonical_release(release)).hexdigest()
            declined = self.root / "withdrawn-approval.json"
            if (automatic and declined.is_file()
                    and json.loads(_small_file(declined)) == approval_hash):
                raise UpdateBlocked("release_withdrawn")
            if self.ready.exists():
                if (self._state().get("status") == "prepared"
                        and _approved(_small_file(self.ready / "approval.json"), self.policy, self.current, self.clock()) == release):
                    self._check_file(self.ready / _filename(release), release)
                    return release["version"]
                raise UpdateBlocked("pending_transaction")
            source = manifest.parent / _filename(release)
            staged = Path(tempfile.mkdtemp(prefix=".preparing-", dir=self.root))
            try:
                path = staged / _filename(release)
                if source.stat().st_size != release["bytes"]:
                    raise UpdateBlocked("artifact_size_mismatch")
                with source.open("rb") as input_file, path.open("xb") as output:
                    remaining = release["bytes"]
                    while remaining:
                        chunk = input_file.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            raise UpdateBlocked("incomplete_artifact")
                        output.write(chunk)
                        remaining -= len(chunk)
                    if input_file.read(1):
                        raise UpdateBlocked("artifact_size_mismatch")
                    output.flush()
                    os.fsync(output.fileno())
                self._check_file(path, release)
                (staged / "approval.json").write_bytes(raw)
                backup = backup_database(self.database, staged / "preview" / "database.sqlite3")
                _write_json(staged / "state.json", {"status": "prepared", "approval_sha256": approval_hash,
                                                   "preview_backup_sha256": backup["sha256"]})
                staged.rename(self.ready)
            finally:
                if staged.exists():
                    shutil.rmtree(staged)
            return release["version"]

    def cancel(self):
        """Withdraw the prepared release and retain its backup for recovery."""
        with self._locked():
            state = self._state()
            if state.get("status") != "prepared":
                raise UpdateBlocked("recovery_required")
            if _hex(state.get("approval_sha256"), 64):
                _write_json(self.root / "withdrawn-approval.json", state["approval_sha256"])
            self.ready.rename(self.root / ("withdrawn-" + uuid4().hex))

    def _check_database_handles(self):
        """A point-in-time check. The offline adapter still controls admission."""
        if not self.database.exists():
            return
        try:
            with closing(sqlite3.connect(self.database.as_uri() + "?mode=rw", uri=True, timeout=0)) as conn:
                if conn.execute("PRAGMA locking_mode=EXCLUSIVE").fetchone()[0] != "exclusive":
                    raise UpdateBlocked("database_exclusive_access_unavailable")
                conn.execute("BEGIN EXCLUSIVE")
                conn.rollback()
        except sqlite3.OperationalError as error:
            raise UpdateBlocked("database_exclusive_access_unavailable") from error

    @contextmanager
    def _offline_session(self):
        # Normal desktop and Collector processes coordinate on these exact
        # per-database paths. An external maintenance owner must also drain Web,
        # other database profiles and tools, and prevent restart after a crash.
        from services.background_agent import agent_lock_path, desktop_lock_path

        with self.maintenance() as session, ExitStack() as locks:
            session.assert_quiescent()
            for owner_path in (desktop_lock_path(self.database), agent_lock_path(self.database)):
                owner = QLockFile(str(owner_path))
                owner.setStaleLockTime(0)
                if not owner.tryLock(0):
                    raise UpdateBlocked("desktop_or_collector_active")
                locks.callback(owner.unlock)
            self._check_database_handles()
            yield session

    def apply(self):
        """Used only with a verified platform adapter; the desktop supplies none."""
        with self._locked():
            if self.maintenance is None:
                raise UpdateBlocked("native_apply_unavailable")
            if self._state().get("status") != "prepared":
                raise UpdateBlocked("recovery_required")
            release = _approved(_small_file(self.ready / "approval.json"), self.policy, self.current, self.clock())
            artifact = self.ready / _filename(release)
            self._check_file(artifact, release)
            with self._offline_session() as session:
                previous = session.verified_rollback_version()
                if previous != self.current:
                    raise UpdateBlocked("unexpected_installed_release")
                # Meter rows can change between preparation and exclusive maintenance.
                snapshot = self.ready / "recovery" / uuid4().hex / "database.sqlite3"
                backup = backup_database(self.database, snapshot)
                state = {"status": "arming", "previous": previous, "target": release["version"],
                         "backup_id": snapshot.parent.name, "backup_sha256": backup["sha256"],
                         "admission_id": uuid4().hex}
                _write_json(self.ready / "state.json", state)
                try:
                    session.block_restart_until_recovery(state["admission_id"])
                    session.assert_continuous_admission(state["admission_id"])
                    _approved(_small_file(self.ready / "approval.json"), self.policy, self.current, self.clock())
                    self._check_file(artifact, release)
                    self._check_database_handles()
                    # A writer can finish between the provisional backup and admission.
                    # Only a snapshot taken under this generation can be restored.
                    final_snapshot = self.ready / "recovery" / uuid4().hex / "database.sqlite3"
                    final_backup = backup_database(self.database, final_snapshot)
                    session.assert_continuous_admission(state["admission_id"])
                except Exception:
                    # No install was attempted; newer live rows must never be
                    # rewound merely because final verification lost its race.
                    self._abandon_before_install(session, state)
                    raise
                state.update(status="applying", backup_id=final_snapshot.parent.name,
                             backup_sha256=final_backup["sha256"],
                             backup_admission_id=state["admission_id"])
                _write_json(self.ready / "state.json", state)
                try:
                    session.install(artifact, release["version"])
                    session.assert_continuous_admission(state["admission_id"])
                    session.verify_installed(release["version"])
                    _write_json(self.ready / "state.json", {**state, "status": "applied"})
                except Exception:
                    self._restore(session, state)
                    raise
                session.allow_restart(state["admission_id"])
                self.ready.rename(self.root / ("applied-" + uuid4().hex))

    def recover(self):
        """Recover an interrupted apply before the offline adapter admits writers."""
        with self._locked():
            if self.maintenance is None:
                raise UpdateBlocked("native_apply_unavailable")
            state = self._state()
            status = state.get("status")
            with self._offline_session() as session:
                if status in {"applied", "rolled_back", "aborted"}:
                    session.assert_quiescent()
                    session.verify_installed(state["target"] if status == "applied" else state["previous"])
                    session.allow_restart(state["admission_id"])
                    self.ready.rename(self.root / ("recovered-" + uuid4().hex))
                elif status == "arming":
                    self._abandon_before_install(session, state)
                elif status in {"applying", "recovery_required"}:
                    self._restore(session, state)
                else:
                    raise UpdateBlocked("no_interrupted_apply")

    def _abandon_before_install(self, session, state):
        previous = session.verified_rollback_version()
        if previous != state.get("previous"):
            raise UpdateBlocked("rollback_source_untrusted")
        session.verify_installed(previous)
        _write_json(self.ready / "state.json", {**state, "status": "aborted"})
        session.allow_restart(state["admission_id"])
        self.ready.rename(self.root / ("aborted-" + uuid4().hex))

    def _restore(self, session, state):
        _write_json(self.ready / "state.json", {**state, "status": "recovery_required"})
        if not _hex(state.get("admission_id"), 32):
            raise UpdateBlocked("continuous_admission_unverified")
        # A new quiet session cannot prove that no jobs committed after a
        # crash. Only the original external admission generation is acceptable.
        session.assert_continuous_admission(state["admission_id"])
        # Older journals can name a valid snapshot taken before Collector
        # drained. A quiet DB and a matching hash cannot prove its ordering.
        # Only the final snapshot journaled under this admission may replace DB.
        if state.get("backup_admission_id") != state["admission_id"]:
            raise UpdateBlocked("backup_admission_unverified")
        if not _hex(state.get("backup_id"), 32) or not _hex(state.get("backup_sha256"), 64):
            raise UpdateBlocked("backup_identity_invalid")
        self._check_database_handles()
        previous = session.verified_rollback_version()
        if _version(previous) >= _version(state.get("target")) or state.get("previous") != previous:
            raise UpdateBlocked("rollback_source_untrusted")
        snapshot = self.ready / "recovery" / state["backup_id"] / "database.sqlite3"
        if inspect_database(snapshot)["sha256"] != state["backup_sha256"]:
            raise UpdateBlocked("backup_integrity_failure")
        session.restore_previous_program(previous)
        session.verify_installed(previous)
        session.assert_continuous_admission(state["admission_id"])
        self._check_database_handles()
        if self.database.exists():
            with closing(sqlite3.connect(self.database.as_uri() + "?mode=rw", uri=True)) as conn:
                if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] != 0:
                    raise UpdateBlocked("database_is_busy")
        result = restore_database(snapshot, self.database)
        if not result["critical_counts_match_backup"]:
            raise UpdateBlocked("database_restore_unverified")
        _write_json(self.ready / "state.json", {**state, "status": "rolled_back"})
        session.allow_restart(state["admission_id"])
        self.ready.rename(self.root / ("rolled-back-" + uuid4().hex))
