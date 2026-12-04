"""Offline signed handoff -> existing Settings/UpdateManager, no binary runs."""
import base64
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from PyQt6.QtCore import QLockFile
from PyQt6.QtTest import QSignalSpy

import database
from services import update_service as updates
from test_approved_updates import Maintenance, rows, schema

SCRIPT = Path(__file__).resolve().parents[2] / "tools/updates/offline_test_ring.py"
spec = importlib.util.spec_from_file_location("offline_test_ring", SCRIPT)
ring = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ring)
AT = datetime(2027, 1, 1, tzinfo=timezone.utc)


def read_json(path):
    return json.loads(path.read_bytes())


def resign(path, field, body, *, wrong_key=False):
    domain = {"release": b"KOMI Approved Update v1\0", "provenance": ring.PROVENANCE_DOMAIN,
              "receipt": ring.RECEIPT_DOMAIN}[field]
    role = "receipt" if field == "receipt" else "approval"
    key = Ed25519PrivateKey.generate() if wrong_key else ring.test_key(role)
    signature = key.sign(domain + updates._canonical_release(body))
    path.write_bytes(updates._canonical_release({field: body, "signature": base64.b64encode(signature).decode()}))


def snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file() and p.name != "handoff.lock"}


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / "synthetic-ring"
    ring.init_demo(path, clock=lambda: AT)
    return path


def cli(command, workspace, expected=0, *extra):
    result = subprocess.run([sys.executable, str(SCRIPT), command, "--workspace", str(workspace), *extra],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == expected, result.stdout + result.stderr
    assert "PRIVATE_SENTINEL" not in result.stdout + result.stderr
    return json.loads(result.stdout or result.stderr)


def test_public_cli_demo_prepare_verify_are_inert_and_do_not_provision_app(tmp_path):
    root = tmp_path / "cli-ring"
    before_db = Path(database.get_db_path()).read_bytes()
    assert cli("demo", root)["private_keys_written"] is False
    result = cli("prepare", root)
    assert result["status"] == "offline_test_handoff_prepared" and result["deployable"] is False
    assert result["application_consumer_enabled"] is False
    assert cli("verify", root)["receipt_sha256"] == result["receipt_sha256"]
    files = {p.name for p in root.rglob("*") if p.is_file()}
    assert files == {"workspace.json", "state.json", "approved.json", "provenance.json", "receipt.json",
                     "KOMI_Report_V5_3_1_Windows_x64_Unified_Installer.exe"}
    assert updates.configured_policy() is None and updates.TRUSTED_POLICY_SHA256 is None
    assert Path(database.get_db_path()).read_bytes() == before_db
    assert cli("prepare", root, 2, "--ring", "stable")["code"] == "invalid_arguments"
    assert not (root / "runtime-config").exists()


def test_signed_receipt_pins_raw_approval_provenance_and_artifact_bytes(workspace):
    first = ring.prepare(workspace, clock=lambda: AT)
    frozen = workspace / "handoff/prepared"
    manifest_raw = (frozen / "consumer/approved.json").read_bytes()
    receipt = read_json(frozen / "receipt.json")["receipt"]
    assert receipt["approval_sha256"] == hashlib.sha256(manifest_raw).hexdigest()
    assert receipt["provenance_sha256"] == hashlib.sha256((frozen / "provenance.json").read_bytes()).hexdigest()
    artifact, = (p for p in (frozen / "consumer").iterdir() if p.suffix == ".exe")
    assert receipt["artifact_sha256"] == hashlib.sha256(artifact.read_bytes()).hexdigest()
    assert receipt["artifact_bytes"] == len(artifact.read_bytes())
    assert artifact.read_bytes()[64:].startswith(b"KOMI INERT SYNTHETIC UPDATE FIXTURE v1\n")
    assert not artifact.read_bytes().startswith(b"MZ")
    before = snapshot(workspace)
    assert ring.prepare(workspace, clock=lambda: AT) == first
    assert ring.verify(workspace, clock=lambda: AT)["receipt_id"] == first["receipt_id"]
    assert snapshot(workspace) == before


@pytest.mark.parametrize("field,value", [
    ("decision", "pending"), ("source_commit", "b" * 40), ("version", "5.2.18"),
    ("version", "5.03.1"), ("expires_at", "2026-12-31T23:59:59Z"),
    ("expires_at", "2027-01-02T00:00:00Z"), ("bytes", True), ("sha256", "0" * 64),
    ("url", "PRIVATE_SENTINEL"),
])
def test_rejected_app_manifest_never_creates_a_handoff(workspace, field, value):
    path = workspace / "candidate/consumer/approved.json"
    release = read_json(path)["release"]
    release[field] = value
    resign(path, "release", release)
    before = snapshot(workspace)
    with pytest.raises(updates.UpdateBlocked):
        ring.prepare(workspace, clock=lambda: AT)
    assert snapshot(workspace) == before
    assert not (workspace / "handoff/prepared").exists()


@pytest.mark.parametrize("document,field", [("consumer/approved.json", "release"), ("provenance.json", "provenance")])
def test_only_compiled_test_authorities_are_accepted(workspace, document, field):
    path = workspace / "candidate" / document
    resign(path, field, read_json(path)[field], wrong_key=True)
    with pytest.raises(updates.UpdateBlocked):
        ring.prepare(workspace, clock=lambda: AT)
    assert not (workspace / "handoff/prepared").exists()


@pytest.mark.parametrize("field,value", [("ring", "stable"), ("source_ci_run", 1),
    ("acceptance_kit_commit", "c" * 40), ("build_kind", "installer"), ("approval_sha256", "f" * 64)])
def test_signed_but_wrong_provenance_is_not_approved(workspace, field, value):
    path = workspace / "candidate/provenance.json"
    body = read_json(path)["provenance"]
    body[field] = value
    resign(path, "provenance", body)
    with pytest.raises(updates.UpdateBlocked, match="test_provenance_mismatch"):
        ring.prepare(workspace, clock=lambda: AT)


@pytest.mark.parametrize("field,value", [("ring", "production"), ("deployable", True), ("promoted", True),
    ("application_consumer_enabled", True), ("application_consumer_enabled", 0),
    ("audience", "customers"), ("artifact_sha256", "e" * 64)])
def test_signed_receipt_cannot_promote_or_substitute_bytes(workspace, field, value):
    ring.prepare(workspace, clock=lambda: AT)
    path = workspace / "handoff/prepared/receipt.json"
    body = read_json(path)["receipt"]
    body[field] = value
    resign(path, "receipt", body)
    before = snapshot(workspace)
    with pytest.raises(updates.UpdateBlocked):
        ring.verify(workspace, clock=lambda: AT)
    assert snapshot(workspace) == before


def test_changed_artifact_or_raw_manifest_cannot_be_reused(workspace):
    ring.prepare(workspace, clock=lambda: AT)
    frozen = workspace / "handoff/prepared"
    approval = frozen / "consumer/approved.json"
    raw = approval.read_bytes()
    approval.write_text(json.dumps(json.loads(raw), indent=2))
    with pytest.raises(updates.UpdateBlocked):
        ring.verify(workspace, clock=lambda: AT)
    approval.write_bytes(raw)
    artifact, = (frozen / "consumer").glob("*.exe")
    artifact.write_bytes(artifact.read_bytes()[:-1] + b"!")
    with pytest.raises(updates.UpdateBlocked):
        ring.verify(workspace, clock=lambda: AT)


@pytest.mark.parametrize("wrong_role,wrong_domain", [(True, False), (False, True)])
def test_receipt_signature_requires_its_own_authority_and_domain(workspace, wrong_role, wrong_domain):
    ring.prepare(workspace, clock=lambda: AT)
    path = workspace / "handoff/prepared/receipt.json"
    body = read_json(path)["receipt"]
    key = ring.test_key("approval" if wrong_role else "receipt")
    domain = ring.PROVENANCE_DOMAIN if wrong_domain else ring.RECEIPT_DOMAIN
    signature = key.sign(domain + updates._canonical_release(body))
    path.write_text(json.dumps({"receipt": body, "signature": base64.b64encode(signature).decode()}))
    with pytest.raises(updates.UpdateBlocked, match="invalid_test_signature"):
        ring.verify(workspace, clock=lambda: AT)


def test_expired_prepared_handoff_and_changed_source_cannot_silently_refresh(workspace):
    ring.prepare(workspace, clock=lambda: AT)
    before = snapshot(workspace)
    with pytest.raises(updates.UpdateBlocked):
        ring.prepare(workspace, clock=lambda: AT + timedelta(hours=1))
    with pytest.raises(updates.UpdateBlocked):
        ring.verify(workspace, clock=lambda: AT + timedelta(hours=1))
    assert snapshot(workspace) == before
    approval = workspace / "candidate/consumer/approved.json"
    body = read_json(approval)["release"]
    body["decision"] = "pending"
    resign(approval, "release", body)
    before = snapshot(workspace)
    with pytest.raises(updates.UpdateBlocked):
        ring.prepare(workspace, clock=lambda: AT)
    assert snapshot(workspace) == before


def test_real_binary_shape_is_refused_even_with_test_signatures(workspace):
    consumer = workspace / "candidate/consumer"
    approval = consumer / "approved.json"
    release = read_json(approval)["release"]
    body = b"MZ INERT NONEXECUTABLE NEGATIVE FIXTURE"
    artifact = ring.test_key("publisher").sign(body) + body
    (consumer / updates._filename(release)).write_bytes(artifact)
    release.update(sha256=hashlib.sha256(artifact).hexdigest(), bytes=len(artifact))
    resign(approval, "release", release)
    resign(workspace / "candidate/provenance.json", "provenance", ring._provenance(release, approval.read_bytes()))
    with pytest.raises(updates.UpdateBlocked, match="inert_fixture_only"):
        ring.prepare(workspace, clock=lambda: AT)


def test_interrupted_preparation_resumes_exact_receipt_without_reapproval(workspace, monkeypatch):
    publish = ring.publish_pending
    monkeypatch.setattr(ring, "publish_pending", lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        ring.prepare(workspace, clock=lambda: AT)
    pending = (workspace / "handoff/pending/receipt.json").read_bytes()
    before = snapshot(workspace)
    with pytest.raises(updates.UpdateBlocked, match="handoff_recovery_required"):
        ring.prepare(workspace, clock=lambda: AT)
    assert snapshot(workspace) == before
    monkeypatch.setattr(ring, "publish_pending", publish)
    result = ring.resume(workspace, clock=lambda: AT + timedelta(minutes=1))
    assert (workspace / "handoff/prepared/receipt.json").read_bytes() == pending
    assert result["receipt_sha256"] == hashlib.sha256(pending).hexdigest()
    assert not (workspace / "handoff/pending").exists()


def test_crash_after_rename_before_journal_commit_is_idempotently_recovered(workspace, monkeypatch):
    original = updates._write_json
    def interrupt(path, value):
        if value["status"] == "prepared":
            raise KeyboardInterrupt()
        original(path, value)
    monkeypatch.setattr(updates, "_write_json", interrupt)
    with pytest.raises(KeyboardInterrupt):
        ring.prepare(workspace, clock=lambda: AT)
    receipt = (workspace / "handoff/prepared/receipt.json").read_bytes()
    monkeypatch.setattr(updates, "_write_json", original)
    ring.resume(workspace, clock=lambda: AT)
    assert (workspace / "handoff/prepared/receipt.json").read_bytes() == receipt
    assert read_json(workspace / "handoff/state.json")["status"] == "prepared"


def test_expired_or_changed_pending_evidence_is_preserved_without_promotion(workspace, monkeypatch):
    monkeypatch.setattr(ring, "publish_pending", lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        ring.prepare(workspace, clock=lambda: AT)
    before = snapshot(workspace)
    with pytest.raises(updates.UpdateBlocked):
        ring.resume(workspace, clock=lambda: AT + timedelta(hours=1))
    assert snapshot(workspace) == before
    assert not (workspace / "handoff/prepared").exists()
    state = workspace / "handoff/state.json"
    value = read_json(state)
    value["receipt_sha256"] = "0" * 64
    state.write_text(json.dumps(value))
    before = snapshot(workspace)
    with pytest.raises(updates.UpdateBlocked, match="handoff_receipt_changed"):
        ring.resume(workspace, clock=lambda: AT)
    assert snapshot(workspace) == before


def test_concurrent_preparation_and_unknown_members_fail_closed(workspace):
    lock = QLockFile(str(workspace / "handoff.lock"))
    assert lock.tryLock(0)
    try:
        with pytest.raises(updates.UpdateBlocked, match="another_handoff_in_progress"):
            ring.prepare(workspace, clock=lambda: AT)
    finally:
        lock.unlock()
    (workspace / "candidate/PRIVATE_SENTINEL").write_text("private")
    with pytest.raises(updates.UpdateBlocked, match="unexpected_bundle_members"):
        ring.prepare(workspace, clock=lambda: AT)


def test_handoff_directory_symlink_cannot_write_outside_fixture(workspace, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (workspace / "handoff").rmdir()
    try:
        (workspace / "handoff").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation capability unavailable")
    with pytest.raises(updates.UpdateBlocked, match="plain_local_fixture_required"):
        ring.prepare(workspace, clock=lambda: AT)
    assert list(outside.iterdir()) == []


@pytest.mark.skipif(sys.platform != "win32", reason="Native junction fixture requires Windows")
def test_local_windows_junction_cannot_redirect_handoff_writes(workspace, tmp_path):
    outside = tmp_path / "outside-junction-target"
    outside.mkdir()
    link = workspace / "handoff"
    link.rmdir()
    result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(outside)],
                            capture_output=True, timeout=15)
    assert result.returncode == 0, "Disposable junction creation unavailable; no permission escalation permitted"
    try:
        assert link.is_junction()
        with pytest.raises(updates.UpdateBlocked, match="plain_local_fixture_required"):
            ring.prepare(workspace, clock=lambda: AT)
        assert list(outside.iterdir()) == []
    finally:
        link.rmdir()


def prepared_manager(workspace):
    ring.prepare(workspace, clock=lambda: AT)
    frozen = workspace / "handoff/prepared"
    return updates.UpdateManager(Path(database.get_db_path()), ring.test_policy(frozen), current=ring.CURRENT,
        publisher_check=ring.check_test_publisher, clock=lambda: AT)


def test_handoff_is_consumed_through_existing_update_button_and_wal_snapshot(workspace, monkeypatch):
    from ui import update_panel
    manager = prepared_manager(workspace)
    monkeypatch.setattr(update_panel, "configured_policy", lambda: manager.policy)
    monkeypatch.setattr(update_panel, "UpdateManager", lambda *_: manager)
    panel = update_panel.UpdatePanel(registration=SimpleNamespace(snapshot=lambda: {"mode": "online"}))
    try:
        with closing(sqlite3.connect(manager.database)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA wal_autocheckpoint=0")
            conn.execute("INSERT INTO settings VALUES('uat.update.committed-wal','10')")
            conn.commit()
            completed = QSignalSpy(panel.checks.completed)
            panel.check.click()
            if not completed:
                assert completed.wait(10000)
            assert list(completed) == [["5.3.1", True]]
            assert rows(manager.ready / "preview/database.sqlite3") == ["10"]
            assert (manager.ready / "approval.json").read_bytes() == manager.policy.manifest.read_bytes()
        with pytest.raises(updates.UpdateBlocked, match="native_apply_unavailable"):
            manager.apply()
        manager.cancel()
        with pytest.raises(updates.UpdateBlocked, match="release_withdrawn"):
            manager.prepare(automatic=True)
    finally:
        panel.close()


@pytest.mark.parametrize("failure", ["failed", "crash"])
def test_existing_apply_recovery_retains_ten_pages_after_handoff(workspace, failure):
    manager = prepared_manager(workspace)
    with closing(sqlite3.connect(manager.database)) as conn, conn:
        conn.execute("INSERT INTO settings VALUES('uat.update.pages','3')")
    before_schema = schema(manager.database)
    manager.prepare()
    with closing(sqlite3.connect(manager.database)) as conn, conn:
        conn.execute("UPDATE settings SET value='10' WHERE key='uat.update.pages'")
    session = Maintenance(SimpleNamespace(db=manager.database))
    session.failure = failure
    manager.maintenance = session.session
    with pytest.raises(RuntimeError if failure == "failed" else KeyboardInterrupt):
        manager.apply()
    if failure == "crash":
        restarted = updates.UpdateManager(manager.database, manager.policy, current=ring.CURRENT,
            publisher_check=ring.check_test_publisher, clock=lambda: AT, maintenance=session.session)
        restarted.recover()
    assert rows(manager.database) == ["10"]
    assert schema(manager.database) == before_schema
    assert session.program.read_text() == "5.2.18"
    assert session.install_calls == 1 and not session.blocked
