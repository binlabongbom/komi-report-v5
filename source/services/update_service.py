"""Verify and prepare an explicitly approved Windows release from a local folder.

An installer is never launched here. An apply adapter must hold an offline
maintenance session for the complete transaction, including any rollback.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath
from uuid import uuid4

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from PyQt6.QtCore import QLockFile

from komi_version import APP_VERSION
from tools.db_recovery import backup_database, inspect_database, restore_database

# Set only by a reviewed release that provisions its own approval authority.
# User preferences, environment variables and downloaded manifests cannot set it.
TRUSTED_POLICY_SHA256 = None
PRODUCT = "KOMI Report V5.3"
TARGET = "windows-x64"
ADMISSION_DOMAIN = b"KOMI Update Admission v1\0"


class UpdateBlocked(ValueError):
    """The current installation remains authoritative."""


@dataclass(frozen=True)
class ReceiptPolicy:
    key: bytes
    ring: str
    max_validity_seconds: int
    path: Path


@dataclass(frozen=True)
class UpdatePolicy:
    approval_key: bytes
    publisher_sha256: str
    manifest: Path
    receipt: ReceiptPolicy | None = None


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


def windows_installer_supported():
    return sys.platform == "win32" and platform.machine().lower() in {"amd64", "x86_64"}


def configured_policy():
    if not _hex(TRUSTED_POLICY_SHA256, 64) or not windows_installer_supported():
        return None
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    try:
        raw = _small_file(root / "runtime-config" / "approved-updates.json")
        if hashlib.sha256(raw).hexdigest() != TRUSTED_POLICY_SHA256:
            return None
        return _parse_policy(raw)
    except (OSError, TypeError, ValueError):
        return None


def _parse_policy(raw):
    """Only the compiled hash above authorizes this file, including its mode.

    Existing reviewed three-field policies retain their local-manifest channel.
    A malformed/missing receipt in a receipt-mode policy never falls back to it.
    """
    policy = json.loads(raw, object_pairs_hook=_object)
    fields = {"approval_key", "publisher_sha256", "manifest"}
    if (not isinstance(policy, dict) or set(policy) not in (fields, fields | {"receipt"})
            or not _hex(policy["approval_key"], 64) or not _hex(policy["publisher_sha256"], 64)):
        raise UpdateBlocked("invalid_update_policy")
    receipt = None
    if "receipt" in policy:
        body = policy["receipt"]
        if (not isinstance(body, dict) or set(body) != {"key", "ring", "max_validity_seconds", "path"}
                or not _hex(body["key"], 64)):
            raise UpdateBlocked("invalid_receipt_policy")
        receipt = ReceiptPolicy(bytes.fromhex(body["key"]), body["ring"], body["max_validity_seconds"],
                                _local_path(body["path"]))
    result = UpdatePolicy(bytes.fromhex(policy["approval_key"]), policy["publisher_sha256"],
                          _local_path(policy["manifest"]), receipt)
    _receipt_policy(result)
    return result


def _receipt_policy(policy):
    receipt = policy.receipt
    if receipt is not None:
        if (not isinstance(receipt.key, bytes) or len(receipt.key) != 32 or receipt.key == policy.approval_key
                or receipt.ring not in {"test", "pilot"} or type(receipt.max_validity_seconds) is not int
                or not 0 < receipt.max_validity_seconds <= 7200):
            raise UpdateBlocked("invalid_receipt_policy")
        _local_path(receipt.path)
    return receipt


def _plain_file(path):
    path = _local_path(path)
    if any(p.is_symlink() or getattr(p, "is_junction", lambda: False)() for p in (path, *path.parents)):
        raise UpdateBlocked("plain_local_package_required")
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise UpdateBlocked("plain_local_package_required")
    return path


def _receipt_documents(policy):
    manifest = _plain_file(policy.manifest)
    if manifest.name != "approved.json" or manifest.parent.name != "consumer":
        raise UpdateBlocked("invalid_handoff_layout")
    bundle = manifest.parent.parent
    return {"admission.json": _small_file(_plain_file(policy.receipt.path)),
            "provenance.json": _small_file(_plain_file(bundle / "provenance.json")),
            "handoff-receipt.json": _small_file(_plain_file(bundle / "receipt.json"))}


def _receipt_policy_digest(policy):
    receipt = policy.receipt
    return hashlib.sha256(_canonical_release({"approval_key": policy.approval_key.hex(),
        "publisher_sha256": policy.publisher_sha256, "receipt_key": receipt.key.hex(),
        "ring": receipt.ring, "max_validity_seconds": receipt.max_validity_seconds})).hexdigest()


def _utc_time(value):
    result = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    if result.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise UpdateBlocked("invalid_admission_time")
    return result


def _admitted(raw, release, documents, policy, current, now):
    """An independent trusted receipt authorizes preparation of exact bytes.

    The tooling's review-only handoff receipt is evidence, not authority. Its
    raw bytes and provenance must be explicitly attested by this new receipt.
    Neither envelope supplies a URL, executable command or trust policy.
    """
    try:
        rule = _receipt_policy(policy)
        envelope = json.loads(documents["admission.json"], object_pairs_hook=_object)
        if not isinstance(envelope, dict) or set(envelope) != {"admission", "signature"}:
            raise UpdateBlocked("invalid_admission_receipt")
        body = envelope["admission"]
        Ed25519PublicKey.from_public_bytes(rule.key).verify(
            base64.b64decode(envelope["signature"], validate=True), ADMISSION_DOMAIN + _canonical_release(body))
        if not isinstance(body, dict) or not _hex(body.get("receipt_id"), 32):
            raise UpdateBlocked("invalid_admission_receipt")
        issued, expires = _utc_time(body["issued_at"]), _utc_time(body["expires_at"])
        if (now.utcoffset() is None or not issued <= now < expires <= _utc_time(release["expires_at"])
                or expires > issued + timedelta(seconds=rule.max_validity_seconds)):
            raise UpdateBlocked("invalid_admission_time")

        def sha(data):
            return hashlib.sha256(data).hexdigest()

        expected = {"schema": "komi.update-admission.v1", "product": PRODUCT, "platform": TARGET,
            "ring": rule.ring, "decision": "approved_for_preparation", "receipt_id": body["receipt_id"],
            "issued_at": body["issued_at"], "expires_at": body["expires_at"],
            "current_version": current, "target_version": release["version"],
            "source_commit": release["source_commit"], "manifest_sha256": sha(raw),
            "provenance_sha256": sha(documents["provenance.json"]),
            "handoff_receipt_sha256": sha(documents["handoff-receipt.json"]),
            "artifact_sha256": release["sha256"], "artifact_bytes": release["bytes"]}
        if body != expected or type(body["artifact_bytes"]) is not int:
            raise UpdateBlocked("admission_binding_mismatch")
    except UpdateBlocked:
        raise
    except (InvalidSignature, UnicodeError, KeyError, ValueError, TypeError, RecursionError) as error:
        raise UpdateBlocked("invalid_admission_receipt") from error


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
        if not isinstance(release, dict):
            raise UpdateBlocked("invalid_manifest")
        if _version(current)[:2] != (5, 3) or _version(release.get("version"))[:2] != (5, 3):
            raise UpdateBlocked("foreign_update_release_line")
        message = _canonical_release(release)
        signature = base64.b64decode(envelope["signature"], validate=True)
        Ed25519PublicKey.from_public_bytes(policy.approval_key).verify(signature, b"KOMI Approved Update v1\0" + message)
        fields = {"product", "platform", "decision", "version", "source_commit", "sha256", "bytes", "expires_at"}
        if (not isinstance(release, dict) or set(release) != fields or release["decision"] != "approved"
                or release["product"] != PRODUCT or release["platform"] != TARGET
                or not _hex(release["sha256"], 64) or not _hex(release["source_commit"], 40)
                or type(release["bytes"]) is not int or not 0 < release["bytes"] <= 4 * 1024**3):
            raise UpdateBlocked("release_not_approved_for_this_product")
        expires = datetime.strptime(release["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        if now >= expires or _version(release["version"]) <= _version(current):
            raise UpdateBlocked("expired_or_not_newer")
        return release
    except UpdateBlocked:
        raise
    except (InvalidSignature, UnicodeError, KeyError, ValueError, TypeError, RecursionError) as error:
        raise UpdateBlocked("invalid_approval") from error


def _windows_system_folder():
    if sys.platform != "win32":
        raise UpdateBlocked("publisher_unavailable")
    import ctypes
    folder = ctypes.create_unicode_buffer(32768)
    if not 0 < ctypes.windll.kernel32.GetSystemDirectoryW(folder, len(folder)) < len(folder):
        raise UpdateBlocked("publisher_unavailable")
    return Path(folder.value)


def _windows_signature(path, *, github_version=None, release_signature=""):
    system_shell = _windows_system_folder() / "WindowsPowerShell" / "v1.0"
    powershell = system_shell / "powershell.exe"
    check = r"""
$ErrorActionPreference = 'Stop'
$s = Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $env:KOMI_UPDATE_CANDIDATE
if ($null -eq $s.SignerCertificate) { exit 1 }
$hash = [Security.Cryptography.SHA256]::Create().ComputeHash($s.SignerCertificate.RawData)
$fingerprint = [BitConverter]::ToString($hash).Replace('-', '').ToLowerInvariant()
if ($env:KOMI_GITHUB_VERSION) {
    $publisher = $s.SignerCertificate.GetNameInfo([Security.Cryptography.X509Certificates.X509NameType]::SimpleName, $false)
    $info = [Diagnostics.FileVersionInfo]::GetVersionInfo($env:KOMI_UPDATE_CANDIDATE)
    $version = '{0}.{1}.{2}' -f $info.ProductMajorPart, $info.ProductMinorPart, $info.ProductBuildPart
    if ($info.ProductName.Trim() -notin @('KOMI Report V5', 'KOMI Report V5.3') -or $version -ne $env:KOMI_GITHUB_VERSION) { exit 1 }
    if ($fingerprint -eq '0ced52361edc4289243a3a466c28557e3a531bd92a9d85e5bb1339604d4443b6') {
        # Verify the full installer against the embedded V5.3 release key without adding a Windows root.
        $cert = $s.SignerCertificate
        $now = Get-Date
        if ($now -lt $cert.NotBefore -or $now -gt $cert.NotAfter) { exit 1 }
        $rsa = [Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPublicKey($cert)
        $signature = [Convert]::FromBase64String($env:KOMI_RELEASE_SIGNATURE)
        $stream = [IO.File]::OpenRead($env:KOMI_UPDATE_CANDIDATE)
        try {
            $ok = $rsa.VerifyData($stream, $signature, [Security.Cryptography.HashAlgorithmName]::SHA256,
                                  [Security.Cryptography.RSASignaturePadding]::Pkcs1)
            if (-not $ok) { exit 1 }
        } finally { $stream.Dispose() }
    } elseif ($s.Status -ne 'Valid' -or $publisher -cne 'Wongsakorn Uphonram') { exit 1 }
} elseif ($s.Status -ne 'Valid') { exit 1 }
[Console]::Write($fingerprint)
"""
    try:
        result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", check],
                                env={**os.environ, "PSModulePath": str(system_shell / "Modules"),
                                     "KOMI_UPDATE_CANDIDATE": str(path),
                                     "KOMI_GITHUB_VERSION": github_version or "",
                                     "KOMI_RELEASE_SIGNATURE": release_signature},
                                capture_output=True, timeout=60, check=False,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise UpdateBlocked("publisher_unavailable") from error
    digest = result.stdout.strip().decode("ascii", errors="replace")
    if result.returncode or not _hex(digest, 64):
        raise UpdateBlocked("untrusted_publisher")
    return digest


def _authenticode(path, expected_publisher):
    if not _hex(expected_publisher, 64) or _windows_signature(path) != expected_publisher:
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
                 clock=lambda: datetime.now(UTC), maintenance=None):
        self.database = _local_path(database)
        self.root = self.database.parent / (self.database.name + ".updates-v53")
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
        with self.transaction_lock():
            yield

    @contextmanager
    def transaction_lock(self):
        """Serialize update channels and verify ownership before writing any files."""
        from services.side_by_side import NamespaceBlocked, plain_path, require_owned_database
        try:
            require_owned_database(self.database)
            for path in (self.root, self.ready, self.root / "transaction.lock"):
                plain_path(path)
        except NamespaceBlocked:
            raise UpdateBlocked("foreign_or_unclaimed_update_database") from None
        legacy = self.database.with_name(self.database.name + ".updates")
        if legacy.exists() or legacy.is_symlink():
            raise UpdateBlocked("foreign_update_journal_requires_review")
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

    def _prepared_release(self, directory=None):
        directory = self.ready if directory is None else directory
        raw = _small_file(directory / "approval.json")
        release = _approved(raw, self.policy, self.current, self.clock())
        proof = directory / "admission"
        if _receipt_policy(self.policy) is not None:
            documents = {name: _small_file(_plain_file(proof / name)) for name in
                         ("admission.json", "provenance.json", "handoff-receipt.json")}
            pin = json.loads(_small_file(_plain_file(proof / "policy.json")), object_pairs_hook=_object)
            if pin != {"sha256": _receipt_policy_digest(self.policy)}:
                raise UpdateBlocked("prepared_receipt_policy_changed")
            _admitted(raw, release, documents, self.policy, self.current, self.clock())
        elif proof.exists() or proof.is_symlink():
            # An already admitted package cannot silently change channels.
            raise UpdateBlocked("prepared_receipt_policy_required")
        return release

    def prepare(self, *, automatic=False):
        """Prepare one approved payload, and take a verified online SQLite snapshot."""
        if self.policy is None:
            raise UpdateBlocked("policy_unavailable")
        rule = _receipt_policy(self.policy)
        documents = None
        manifest = _local_path(self.policy.manifest)
        raw = _small_file(_plain_file(manifest))
        release = _approved(raw, self.policy, self.current, self.clock())
        if rule is not None:
            # Reject unadmitted input before creating a transaction directory,
            # preview backup or opening the application database.
            documents = _receipt_documents(self.policy)
            _admitted(raw, release, documents, self.policy, self.current, self.clock())
            self._check_file(_plain_file(self.policy.manifest.parent / _filename(release)), release)
        with self._locked():
            approval_hash = hashlib.sha256(_canonical_release(release)).hexdigest()
            declined = self.root / "withdrawn-approval.json"
            if (automatic and declined.is_file()
                    and json.loads(_small_file(declined)) == approval_hash):
                raise UpdateBlocked("release_withdrawn")
            if self.ready.exists():
                if (self._state().get("status") == "prepared"
                        and self._prepared_release() == release):
                    if documents is not None and any(
                            _small_file(self.ready / "admission" / name) != data for name, data in documents.items()):
                        raise UpdateBlocked("pending_transaction")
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
                if documents is not None:
                    (staged / "admission").mkdir()
                    for name, data in documents.items():
                        (staged / "admission" / name).write_bytes(data)
                    _write_json(staged / "admission/policy.json", {"sha256": _receipt_policy_digest(self.policy)})
                    # Read the frozen evidence back before taking any snapshot.
                    if self._prepared_release(staged) != release:
                        raise UpdateBlocked("prepared_release_changed")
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
            release = self._prepared_release()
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
                    if self._prepared_release() != release:
                        raise UpdateBlocked("prepared_release_changed")
                    self._check_file(artifact, release)
                    self._check_database_handles()
                    # A writer can finish between the provisional backup and admission.
                    # Only a snapshot taken under this generation can be restored.
                    final_snapshot = self.ready / "recovery" / uuid4().hex / "database.sqlite3"
                    final_backup = backup_database(self.database, final_snapshot)
                    session.assert_continuous_admission(state["admission_id"])
                    # Backup can outlive the last package/receipt check. Reject
                    # before installer entry, using the pre-install abort path.
                    self._check_file(_plain_file(artifact), release)
                    if self._prepared_release() != release:
                        raise UpdateBlocked("prepared_release_changed")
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
        if _version(previous)[:2] != (5, 3) or _version(state.get("target"))[:2] != (5, 3) or _version(previous) >= _version(state.get("target")) or state.get("previous") != previous:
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
