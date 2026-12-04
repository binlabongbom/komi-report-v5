"""Receiver admission through Settings: synthetic keys/data, no executable runs."""
import base64
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtTest import QSignalSpy

import database
from services import update_service as updates
from test_update_test_ring import AT, ring, snapshot
from test_approved_updates import Maintenance, rows, schema


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def signed(body, key=None, domain=updates.ADMISSION_DOMAIN):
    signature = (key or ring.test_key("admission")).sign(domain + updates._canonical_release(body))
    return updates._canonical_release({"admission": body, "signature": base64.b64encode(signature).decode()})


def body(receiver):
    return json.loads(receiver.manager.policy.receipt.path.read_bytes())["admission"]


@pytest.fixture
def receiver(tmp_path):
    root = tmp_path / "receiver"
    ring.init_receiver_demo(root, clock=lambda: AT)
    policy = ring.receiver_policy(root)
    manager = updates.UpdateManager(Path(database.get_db_path()), policy, current=ring.CURRENT,
                                   publisher_check=ring.check_test_publisher, clock=lambda: AT)
    return SimpleNamespace(root=root, frozen=root / "handoff/prepared", manager=manager)


def untouched_rejection(receiver):
    manager = receiver.manager
    before = manager.database.read_bytes()
    inputs = snapshot(receiver.root)
    with pytest.raises((updates.UpdateBlocked, OSError)):
        manager.prepare()
    assert manager.database.read_bytes() == before
    assert not manager.root.exists()
    assert snapshot(receiver.root) == inputs


def test_required_receipt_missing_cannot_create_staging_or_backup(receiver):
    receiver.manager.policy.receipt.path.unlink()
    untouched_rejection(receiver)


def click(panel, *, cancel=False):
    completed = QSignalSpy(panel.checks.completed)
    (panel.cancel if cancel else panel.check).click()
    if not completed:
        assert completed.wait(10000)
    assert len(completed) == 1
    return list(completed[0])


def panel_for(receiver, monkeypatch, tmp_path):
    """Real config loader, ReleaseChecks worker, UpdateManager and button.

    Only platform availability, reviewed provisioning and publisher/clock are
    fixture stand-ins. No fixture authority is added to shipped configuration.
    """
    from ui import update_panel
    policy = receiver.manager.policy
    raw = updates._canonical_release({"approval_key": policy.approval_key.hex(),
        "publisher_sha256": policy.publisher_sha256, "manifest": str(policy.manifest),
        "receipt": {"key": policy.receipt.key.hex(), "ring": policy.receipt.ring,
            "max_validity_seconds": policy.receipt.max_validity_seconds, "path": str(policy.receipt.path)}})
    config = tmp_path / "provision/runtime-config/approved-updates.json"
    config.parent.mkdir(parents=True)
    config.write_bytes(raw)
    monkeypatch.setattr(updates.sys, "_MEIPASS", str(config.parent.parent), raising=False)
    monkeypatch.setattr(updates, "_policy_platform_supported", lambda: True)
    monkeypatch.setattr(updates, "TRUSTED_POLICY_SHA256", sha(raw))
    assert updates.configured_policy() == policy
    managers = []
    def factory(db, configured):
        manager = updates.UpdateManager(db, configured, current=ring.CURRENT,
                    publisher_check=ring.check_test_publisher, clock=lambda: AT)
        managers.append(manager)
        return manager
    monkeypatch.setattr(update_panel, "UpdateManager", factory)
    panel = update_panel.UpdatePanel(registration=SimpleNamespace(snapshot=lambda: {"mode": "online"}))
    return panel, managers, config


def test_settings_rejects_review_only_handoff_without_admission(receiver, monkeypatch, tmp_path):
    panel, managers, _ = panel_for(receiver, monkeypatch, tmp_path)
    receiver.manager.policy.receipt.path.unlink()
    try:
        assert panel.check.isEnabled()
        assert click(panel)[1] is False
        assert len(managers) == 1 and not managers[0].root.exists()
        assert rows(receiver.manager.database) == []
    finally:
        panel.close()


@pytest.mark.parametrize("locale", ["th", "en"])
def test_settings_accepts_pinned_receipt_and_keeps_committed_wal(receiver, monkeypatch, tmp_path, locale):
    from i18n import set_language
    set_language(locale)
    manager = receiver.manager
    panel, managers, _ = panel_for(receiver, monkeypatch, tmp_path)
    try:
        with closing(sqlite3.connect(manager.database)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA wal_autocheckpoint=0")
            conn.execute("INSERT INTO settings VALUES('uat.update.pages','10')")
            conn.commit()
            assert click(panel) == ["5.3.1", True]
            assert rows(manager.ready / "preview/database.sqlite3") == ["10"]
            assert ("5.3.1" in panel.status.text())
        proof = manager.ready / "admission"
        assert (proof / "admission.json").read_bytes() == manager.policy.receipt.path.read_bytes()
        assert (proof / "provenance.json").read_bytes() == (receiver.frozen / "provenance.json").read_bytes()
        assert manager.prepare() == "5.3.1"
        with pytest.raises(updates.UpdateBlocked, match="native_apply_unavailable"):
            manager.apply()
        assert click(panel, cancel=True) == ["", True]
        assert len(managers) == 2 and not manager.ready.exists()
        with pytest.raises(updates.UpdateBlocked, match="release_withdrawn"):
            manager.prepare(automatic=True)
        assert rows(manager.database) == ["10"]
    finally:
        panel.close()


@pytest.mark.parametrize("field,value", [
    ("schema", "komi.offline-test-receipt.v1"), ("product", "another app"), ("platform", "linux-x64"),
    ("ring", "pilot"), ("ring", "stable"), ("decision", "prepared_for_review"),
    ("receipt_id", "a" * 31), ("current_version", "5.2.17"), ("target_version", "5.3.2"),
    ("source_commit", "b" * 40), ("manifest_sha256", "0" * 64), ("provenance_sha256", "0" * 64),
    ("handoff_receipt_sha256", "0" * 64), ("artifact_sha256", "0" * 64), ("artifact_bytes", True),
    ("artifact_bytes", 1), ("issued_at", "2027-01-01T00:00:01Z"), ("issued_at", "2026-12-31T20:00:00Z"),
    ("issued_at", "2027-1-1T00:00:00Z"), ("expires_at", "2027-01-01T00:00:00Z"),
    ("expires_at", "2027-01-01T01:00:01Z"), ("expires_at", "2027-01-01T03:00:00Z"),
    ("promoted", True), ("url", "PRIVATE_SENTINEL"),
])
def test_signed_but_wrong_admission_is_rejected_before_local_transaction(receiver, field, value):
    changed = body(receiver)
    changed[field] = value
    receiver.manager.policy.receipt.path.write_bytes(signed(changed))
    untouched_rejection(receiver)


@pytest.mark.parametrize("kind", ["wrong_key", "wrong_role", "wrong_domain", "duplicate", "oversize", "review_only"])
def test_receipt_signature_and_structure_are_mandatory(receiver, kind):
    path = receiver.manager.policy.receipt.path
    changed = body(receiver)
    raw = {"wrong_key": lambda: signed(changed, Ed25519PrivateKey.generate()),
        "wrong_role": lambda: signed(changed, ring.test_key("approval")),
        "wrong_domain": lambda: signed(changed, domain=ring.RECEIPT_DOMAIN),
        "duplicate": lambda: signed(changed).replace(b'"admission":', b'"admission":{},"admission":', 1),
        "oversize": lambda: b" " * 16385,
        "review_only": lambda: (receiver.frozen / "receipt.json").read_bytes()}[kind]()
    path.write_bytes(raw)
    untouched_rejection(receiver)


@pytest.mark.parametrize("member", ["consumer/approved.json", "consumer/artifact", "provenance.json", "receipt.json"])
def test_substituted_handoff_bytes_are_rejected(receiver, member):
    if member == "consumer/artifact":
        member = "consumer/" + next((receiver.frozen / "consumer").glob("*.exe")).name
    path = receiver.frozen / member
    if member == "consumer/approved.json":
        path.write_text(json.dumps(json.loads(path.read_bytes()), indent=2))  # Same valid signed body, different raw bytes.
    else:
        path.write_bytes(path.read_bytes()[:-1] + b"!")
    untouched_rejection(receiver)


def test_hardlinked_admission_is_not_a_plain_local_package(receiver):
    import os
    path = receiver.manager.policy.receipt.path
    link = path.with_name("hardlink.json")
    os.link(path, link)
    untouched_rejection(receiver)


def test_missing_policy_and_wrong_policy_digest_never_enable_settings(receiver, monkeypatch, tmp_path):
    from ui import update_panel
    assert updates.TRUSTED_POLICY_SHA256 is None and updates.configured_policy() is None
    manager = receiver.manager
    manager.policy = None
    with pytest.raises(updates.UpdateBlocked, match="policy_unavailable"):
        manager.prepare()
    panel = update_panel.UpdatePanel(registration=SimpleNamespace(snapshot=lambda: {"mode": "online"}))
    try:
        assert not panel.check.isEnabled()
        assert not manager.root.exists()
    finally:
        panel.close()
    manager.policy = ring.receiver_policy(receiver.root)
    panel, _, config = panel_for(receiver, monkeypatch, tmp_path)
    try:
        raw = json.loads(config.read_bytes())
        raw.pop("receipt")  # Keeps the reviewed digest; cannot downgrade to the legacy channel.
        config.write_bytes(updates._canonical_release(raw))
        assert updates.configured_policy() is None
        panel.refresh_availability()
        assert not panel.check.isEnabled()
    finally:
        panel.close()


@pytest.mark.parametrize("receipt", [None, {}, {"key": "0" * 64}, "legacy"])
def test_invalid_required_receipt_policy_has_no_legacy_fallback(receiver, receipt):
    policy = receiver.manager.policy
    raw = {"approval_key": policy.approval_key.hex(), "publisher_sha256": policy.publisher_sha256,
           "manifest": str(policy.manifest), "receipt": receipt}
    with pytest.raises(updates.UpdateBlocked):
        updates._parse_policy(updates._canonical_release(raw))


def test_reviewed_legacy_config_remains_compatible_but_cannot_consume_admitted_transaction(receiver):
    manager = receiver.manager
    manager.prepare()
    policy = manager.policy
    legacy = updates._parse_policy(updates._canonical_release({"approval_key": policy.approval_key.hex(),
        "publisher_sha256": policy.publisher_sha256, "manifest": str(policy.manifest)}))
    manager.policy = legacy
    manager.maintenance = lambda: pytest.fail("Downgrade reached maintenance")
    with pytest.raises(updates.UpdateBlocked, match="prepared_receipt_policy_required"):
        manager.prepare()
    with pytest.raises(updates.UpdateBlocked, match="prepared_receipt_policy_required"):
        manager.apply()


@pytest.mark.parametrize("tamper", ["missing", "modified", "expired", "policy_changed", "old_prepared"])
def test_prepared_receipt_is_rechecked_before_backup_or_maintenance(receiver, monkeypatch, tamper):
    manager = receiver.manager
    if tamper == "old_prepared":
        policy = manager.policy
        manager.policy = replace(policy, receipt=None)
        manager.prepare()
        manager.policy = policy
    else:
        manager.prepare()
    if tamper == "missing":
        (manager.ready / "admission/admission.json").unlink()
    elif tamper == "modified":
        path = manager.ready / "admission/provenance.json"
        path.write_bytes(path.read_bytes() + b" ")
    elif tamper == "expired":
        manager.clock = lambda: AT + timedelta(hours=1)
    elif tamper == "policy_changed":
        manager.policy = replace(manager.policy, receipt=replace(manager.policy.receipt, ring="pilot"))
    before = manager.database.read_bytes()
    manager.maintenance = lambda: pytest.fail("Invalid receipt reached maintenance")
    monkeypatch.setattr(updates, "backup_database", lambda *_: pytest.fail("Invalid receipt reached backup"))
    with pytest.raises((updates.UpdateBlocked, OSError)):
        manager.apply()
    assert manager.ready.exists() and manager.database.read_bytes() == before


@pytest.mark.parametrize("failure", ["failed", "crash"])
def test_admitted_package_preserves_latest_ten_pages_on_failure_and_expired_recovery(receiver, failure):
    manager = receiver.manager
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
        # Expiry prohibits new code, but must not prevent recovery of the
        # original continuously held admission generation and final snapshot.
        manager.clock = lambda: AT + timedelta(hours=4)
        manager.recover()
    assert rows(manager.database) == ["10"]
    assert schema(manager.database) == before_schema
    assert session.program.read_text() == "5.2.18" and session.install_calls == 1 and not session.blocked


def test_receipt_is_rechecked_after_maintenance_admission_before_final_backup(receiver):
    manager = receiver.manager
    manager.prepare()
    before = manager.database.read_bytes()
    session = Maintenance(SimpleNamespace(db=manager.database))
    original = session.block_restart_until_recovery
    def expire(admission):
        original(admission)
        manager.clock = lambda: AT + timedelta(hours=1)
    session.block_restart_until_recovery = expire
    manager.maintenance = session.session
    with pytest.raises(updates.UpdateBlocked):
        manager.apply()
    assert session.install_calls == 0 and not session.blocked
    assert manager.database.read_bytes() == before


def test_automatic_check_uses_the_same_required_receipt(receiver, monkeypatch, tmp_path):
    from ui import update_panel
    panel, managers, _ = panel_for(receiver, monkeypatch, tmp_path)
    receiver.manager.policy.receipt.path.write_bytes(signed({**body(receiver), "ring": "pilot"}))
    window = panel
    window.registration = SimpleNamespace(snapshot=lambda: {"mode": "online"})
    try:
        update_panel.start_automatic_checks(window)
        timer = window._approved_release_timer
        assert timer.isActive()
        outcomes = []
        loop = QEventLoop()
        def finished(value, ok):
            outcomes.append((value, ok))
            loop.quit()
        timer.parent().completed.connect(finished)
        QTimer.singleShot(10000, loop.quit)
        loop.exec()
        timer.stop()
        assert len(outcomes) == 1 and outcomes[0][1] is False
        assert len(managers) == 1 and not managers[0].root.exists()
    finally:
        panel.close()


def test_public_receiver_demo_cli_does_not_provision_authority(tmp_path):
    root = tmp_path / "cli-receiver"
    before = Path(database.get_db_path()).read_bytes()
    result = subprocess.run([sys.executable, str(ring.SOURCE.parent / "tools/updates/offline_test_ring.py"),
        "receiver-demo", "--workspace", str(root)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout) == {"status": "synthetic_receiver_inputs_created", "deployable": False,
        "application_consumer_enabled": False, "private_keys_written": False}
    assert updates.TRUSTED_POLICY_SHA256 is None and updates.configured_policy() is None
    assert Path(database.get_db_path()).read_bytes() == before
    assert not (root / "runtime-config").exists()
    assert ring.verify(root)["status"] == "offline_test_handoff_verified"


@pytest.mark.parametrize("field,value", [("ring", "stable"), ("max_validity_seconds", True),
    ("max_validity_seconds", 0), ("max_validity_seconds", 7201), ("key", b"short")])
def test_invalid_receipt_rule_never_opens_database(receiver, field, value):
    manager = receiver.manager
    manager.policy = replace(manager.policy, receipt=replace(manager.policy.receipt, **{field: value}))
    untouched_rejection(receiver)


def test_pinned_but_invalid_receipt_config_disables_settings(receiver, monkeypatch, tmp_path):
    panel, managers, config = panel_for(receiver, monkeypatch, tmp_path)
    try:
        raw = json.loads(config.read_bytes())
        raw["receipt"] = None
        data = updates._canonical_release(raw)
        config.write_bytes(data)
        monkeypatch.setattr(updates, "TRUSTED_POLICY_SHA256", sha(data))
        assert updates.configured_policy() is None
        panel.refresh_availability()
        assert not panel.check.isEnabled() and not managers
        assert not receiver.manager.root.exists()
    finally:
        panel.close()


def test_frozen_admission_is_independent_of_source_after_preparation(receiver):
    manager = receiver.manager
    manager.prepare()
    manager.policy.receipt.path.unlink()
    session = Maintenance(SimpleNamespace(db=manager.database))
    manager.maintenance = session.session
    manager.apply()
    assert session.install_calls == 1 and session.program.read_text() == "5.3.1"
    assert not manager.ready.exists() and not session.blocked


def test_new_valid_receipt_cannot_silently_replace_pending_receipt(receiver):
    manager = receiver.manager
    manager.prepare()
    original = (manager.ready / "admission/admission.json").read_bytes()
    changed = body(receiver)
    changed["receipt_id"] = "a" * 32
    manager.policy.receipt.path.write_bytes(signed(changed))
    before = manager.database.read_bytes()
    with pytest.raises(updates.UpdateBlocked, match="pending_transaction"):
        manager.prepare()
    assert (manager.ready / "admission/admission.json").read_bytes() == original
    assert manager.database.read_bytes() == before
