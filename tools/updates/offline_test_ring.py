"""Synthetic offline test-ring handoff; never provision, upload or install.

All authorities are publicly reproducible TEST keys. No key/config argument is
accepted. Reuse the application's approved-manifest verifier and artifact name;
the original outer provenance/receipt stays review-only. receiver-demo adds
an explicitly separate TEST admission for the app contract, without provisioning
a runtime trust policy.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
from uuid import uuid4

SOURCE = Path(__file__).resolve().parents[2] / "source"
if str(SOURCE) not in sys.path:
    sys.path.insert(0, str(SOURCE))

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from PyQt6.QtCore import QLockFile
from services import update_service as updates

APP_SOURCE = "8bf8d776713e514112c1fca09371433435677d8a"
KIT_SOURCE = "6a856c6d0be89c1f5315a4e31a8192cf786de3dc"
APP_CI, KIT_CI = 47409278038, 47417924365
CURRENT, TARGET = "5.2.18", "5.3.1"
MARKER = {"kind": "KOMI offline synthetic test-ring workspace", "real_authority": False}
PREFIX = b"KOMI INERT SYNTHETIC UPDATE FIXTURE v1\n"
PROVENANCE_DOMAIN = b"KOMI Offline Test Ring Provenance v1\0"
RECEIPT_DOMAIN = b"KOMI Offline Test Ring Receipt v1\0"
Blocked = updates.UpdateBlocked


def now():
    return datetime.now(timezone.utc)


def _stamp(value):
    if value.utcoffset() is None:
        raise Blocked("aware_clock_required")
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _time(value):
    parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if _stamp(parsed) != value:
        raise Blocked("canonical_utc_timestamp_required")
    return parsed


def test_key(role):
    """Public fixture derivation, NOT a secret or real authorization authority."""
    if role not in {"approval", "publisher", "receipt", "admission"}:
        raise Blocked("unknown_test_key_role")
    seed = hashlib.sha256(b"KOMI PUBLIC INSECURE TEST FIXTURE KEY v1\0" + role.encode()).digest()
    return Ed25519PrivateKey.from_private_bytes(seed)


def _signed(field, body, role, domain):
    signature = test_key(role).sign(domain + updates._canonical_release(body))
    return updates._canonical_release({field: body, "signature": base64.b64encode(signature).decode("ascii")})


def _verified(raw, field, role, domain):
    try:
        value = json.loads(raw, object_pairs_hook=updates._object)
        if not isinstance(value, dict) or set(value) != {field, "signature"} or not isinstance(value[field], dict):
            raise Blocked("invalid_test_envelope")
        test_key(role).public_key().verify(base64.b64decode(value["signature"], validate=True),
            domain + updates._canonical_release(value[field]))
        return value[field]
    except Blocked:
        raise
    except (InvalidSignature, UnicodeError, ValueError, TypeError, KeyError, RecursionError):
        raise Blocked("invalid_test_signature") from None


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def test_policy(bundle):
    publisher = _sha(test_key("publisher").public_key().public_bytes_raw())
    return updates.UpdatePolicy(test_key("approval").public_key().public_bytes_raw(), publisher,
                                bundle / "consumer" / "approved.json")


def _linked(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def _plain(path, limit=16384):
    if any(_linked(item) for item in (path, *path.parents)):
        raise Blocked("plain_local_fixture_required")
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= limit:
        raise Blocked("bounded_plain_fixture_required")
    return path


def _read(path):
    return updates._small_file(_plain(path))


def _write_new(path, raw):
    with path.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def _members(path, expected):
    if any(_linked(item) for item in (path, *path.parents)) or not path.is_dir():
        raise Blocked("plain_local_fixture_required")
    if {item.name for item in path.iterdir()} != set(expected):
        raise Blocked("unexpected_bundle_members")


def _root(path):
    path = updates._local_path(path.absolute())
    marker = json.loads(_read(path / "workspace.json"), object_pairs_hook=updates._object)
    if marker != MARKER or marker.get("real_authority") is not False:
        raise Blocked("synthetic_workspace_required")
    for directory in (path / "candidate", path / "handoff"):
        if _linked(directory) or not directory.is_dir():
            raise Blocked("plain_local_fixture_required")
    return path.resolve(strict=True)


@contextmanager
def _locked(root):
    root = _root(root)
    lock = QLockFile(str(root / "handoff.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        raise Blocked("another_handoff_in_progress")
    try:
        yield root
    finally:
        lock.unlock()


def _inert_body(release):
    return PREFIX + updates._canonical_release({"inert": True, "source_commit": release["source_commit"],
                                              "version": release["version"]})


def check_test_publisher(path, fingerprint):
    """Explicit mock adapter only; never a substitute for Authenticode."""
    key = test_key("publisher").public_key()
    if fingerprint != _sha(key.public_bytes_raw()):
        raise Blocked("test_publisher_pin_mismatch")
    raw = _plain(path, 4096).read_bytes()
    try:
        key.verify(raw[:64], raw[64:])
    except InvalidSignature:
        raise Blocked("invalid_test_publisher") from None
    expected = _inert_body({"source_commit": APP_SOURCE, "version": TARGET})
    if raw[64:] != expected:
        raise Blocked("inert_fixture_only")


def _provenance(release, approval_raw):
    return {"schema": "komi.offline-test-provenance.v1", "ring": "test", "audience": "synthetic_offline",
            "build_kind": "inert_fixture", "approval": "test_only", "source_commit": APP_SOURCE,
            "source_ci_run": APP_CI, "acceptance_kit_commit": KIT_SOURCE, "acceptance_ci_run": KIT_CI,
            "version": release["version"], "artifact_sha256": release["sha256"], "artifact_bytes": release["bytes"],
            "approval_sha256": _sha(approval_raw), "expires_at": release["expires_at"]}


def verify_candidate(directory, at):
    """Reuse the application's exact v1 manifest; do not extend its eight fields."""
    consumer = directory / "consumer"
    approval = _read(consumer / "approved.json")
    policy = test_policy(directory)
    release = updates._approved(approval, policy, CURRENT, at)
    if release["source_commit"] != APP_SOURCE or release["version"] != TARGET:
        raise Blocked("test_provenance_not_pinned")
    if not at < _time(release["expires_at"]) <= at + timedelta(hours=2):
        raise Blocked("bounded_test_expiry_required")
    artifact = _plain(consumer / updates._filename(release), 4096)
    _members(consumer, {"approved.json", updates._filename(release)})
    if artifact.stat().st_size != release["bytes"] or updates._digest(artifact) != release["sha256"]:
        raise Blocked("artifact_digest_mismatch")
    check_test_publisher(artifact, policy.publisher_sha256)
    provenance_raw = _read(directory / "provenance.json")
    provenance = _verified(provenance_raw, "provenance", "approval", PROVENANCE_DOMAIN)
    if provenance != _provenance(release, approval):
        raise Blocked("test_provenance_mismatch")
    return release, {"approval_sha256": _sha(approval), "provenance_sha256": _sha(provenance_raw),
                     "artifact_sha256": release["sha256"], "artifact_bytes": release["bytes"]}


def _receipt(release, hashes, receipt_id, issued_at):
    return {"schema": "komi.offline-test-receipt.v1", "ring": "test", "audience": "synthetic_offline",
            "decision": "prepared_for_review", "promoted": False, "deployable": False,
            "application_consumer_enabled": False, "receipt_id": receipt_id, "issued_at": issued_at,
            "expires_at": release["expires_at"], "source_commit": release["source_commit"],
            "current_version": CURRENT, "target_version": release["version"], **hashes}


def verify_bundle(directory, at):
    _members(directory, {"consumer", "provenance.json", "receipt.json"})
    release, hashes = verify_candidate(directory, at)
    raw = _read(directory / "receipt.json")
    body = _verified(raw, "receipt", "receipt", RECEIPT_DOMAIN)
    if not updates._hex(body.get("receipt_id"), 32):
        raise Blocked("invalid_receipt_identity")
    try:
        issued = _time(body["issued_at"])
        if not issued <= at < _time(release["expires_at"]) <= issued + timedelta(hours=2):
            raise Blocked("invalid_receipt_validity")
    except (ValueError, TypeError, KeyError):
        raise Blocked("invalid_receipt_validity") from None
    if (body != _receipt(release, hashes, body["receipt_id"], body["issued_at"])
            or any(type(body.get(k)) is not bool for k in ("promoted", "deployable", "application_consumer_enabled"))):
        raise Blocked("test_ring_receipt_mismatch")
    return body, _sha(raw)


def init_demo(root, clock=now):
    """New synthetic files only; no private key material is saved."""
    root = updates._local_path(root.absolute())
    if any(_linked(item) for item in root.parents):
        raise Blocked("plain_local_fixture_required")
    root.mkdir(exist_ok=False)
    _write_new(root / "workspace.json", updates._canonical_release(MARKER))
    candidate = root / "candidate"
    (candidate / "consumer").mkdir(parents=True)
    (root / "handoff").mkdir()
    release = {"product": updates.PRODUCT, "platform": updates.TARGET, "decision": "approved", "version": TARGET,
               "source_commit": APP_SOURCE, "expires_at": _stamp(clock() + timedelta(hours=1))}
    body = _inert_body(release)
    artifact = test_key("publisher").sign(body) + body
    release.update(sha256=_sha(artifact), bytes=len(artifact))
    approval = _signed("release", release, "approval", b"KOMI Approved Update v1\0")
    _write_new(candidate / "consumer" / updates._filename(release), artifact)
    _write_new(candidate / "consumer" / "approved.json", approval)
    _write_new(candidate / "provenance.json", _signed("provenance", _provenance(release, approval), "approval", PROVENANCE_DOMAIN))
    return {"status": "synthetic_inputs_created", "deployable": False, "private_keys_written": False}


def _state(root):
    body = json.loads(_read(root / "handoff" / "state.json"), object_pairs_hook=updates._object)
    if (not isinstance(body, dict) or set(body) != {"status", "receipt_sha256"}
            or body["status"] not in {"staged", "prepared"} or not updates._hex(body["receipt_sha256"], 64)):
        raise Blocked("invalid_handoff_state")
    return body


def _summary(body, receipt_hash):
    return {"status": "offline_test_handoff_prepared", "ring": "test", "deployable": False,
            "application_consumer_enabled": False, "receipt_id": body["receipt_id"],
            "receipt_sha256": receipt_hash, "version": body["target_version"], "source_commit": body["source_commit"]}


def _match_source(root, bundle, clock):
    _members(root / "candidate", {"consumer", "provenance.json"})
    _, source_hashes = verify_candidate(root / "candidate", clock())
    body, receipt_hash = verify_bundle(bundle, clock())
    if any(body[k] != value for k, value in source_hashes.items()):
        raise Blocked("candidate_changed_after_handoff")
    return body, receipt_hash


def publish_pending(pending, prepared):
    """One same-filesystem directory rename; deliberately no active app pointer."""
    if prepared.exists():
        raise Blocked("existing_handoff_preserved")
    pending.rename(prepared)


def prepare(root, *, ring="test", clock=now):
    if ring != "test":
        raise Blocked("test_ring_only")
    with _locked(root) as root:
        pending, prepared = root / "handoff/pending", root / "handoff/prepared"
        state_path = root / "handoff/state.json"
        if state_path.exists():
            state = _state(root)
            if state["status"] != "prepared" or pending.exists():
                raise Blocked("handoff_recovery_required")
            body, receipt_hash = _match_source(root, prepared, clock)
            if receipt_hash != state["receipt_sha256"]:
                raise Blocked("handoff_receipt_changed")
            return _summary(body, receipt_hash)
        if pending.exists() or prepared.exists():
            raise Blocked("untracked_handoff_preserved")
        _members(root / "candidate", {"consumer", "provenance.json"})
        release, hashes = verify_candidate(root / "candidate", clock())
        (pending / "consumer").mkdir(parents=True)
        for source, target in ((root / "candidate/consumer/approved.json", pending / "consumer/approved.json"),
                               (root / "candidate/consumer" / updates._filename(release), pending / "consumer" / updates._filename(release)),
                               (root / "candidate/provenance.json", pending / "provenance.json")):
            _write_new(target, _read(source))
        body = _receipt(release, hashes, uuid4().hex, _stamp(clock()))
        _write_new(pending / "receipt.json", _signed("receipt", body, "receipt", RECEIPT_DOMAIN))
        _, receipt_hash = _match_source(root, pending, clock)
        updates._write_json(state_path, {"status": "staged", "receipt_sha256": receipt_hash})
        publish_pending(pending, prepared)
        updates._write_json(state_path, {"status": "prepared", "receipt_sha256": receipt_hash})
        return _summary(body, receipt_hash)


def resume(root, *, clock=now):
    """Recover interrupted handoff preparation only. Never restore an app DB."""
    with _locked(root) as root:
        state = _state(root)
        pending, prepared = root / "handoff/pending", root / "handoff/prepared"
        if pending.exists() == prepared.exists():
            raise Blocked("ambiguous_handoff_preserved")
        bundle = pending if pending.exists() else prepared
        if state["status"] == "prepared" and bundle != prepared:
            raise Blocked("invalid_handoff_state")
        body, receipt_hash = _match_source(root, bundle, clock)
        if receipt_hash != state["receipt_sha256"]:
            raise Blocked("handoff_receipt_changed")
        if bundle == pending:
            publish_pending(pending, prepared)
        updates._write_json(root / "handoff/state.json", {"status": "prepared", "receipt_sha256": receipt_hash})
        return _summary(body, receipt_hash)


def verify(root, *, clock=now):
    root = _root(root)
    state = _state(root)
    if state["status"] != "prepared" or (root / "handoff/pending").exists():
        raise Blocked("handoff_recovery_required")
    body, receipt_hash = _match_source(root, root / "handoff/prepared", clock)
    if receipt_hash != state["receipt_sha256"]:
        raise Blocked("handoff_receipt_changed")
    return {**_summary(body, receipt_hash), "status": "offline_test_handoff_verified"}


def receiver_policy(root):
    """Synthetic injection only. Does not provision configured_policy()."""
    policy = test_policy(root / "handoff/prepared")
    return updates.UpdatePolicy(policy.approval_key, policy.publisher_sha256, policy.manifest,
        updates.ReceiptPolicy(test_key("admission").public_key().public_bytes_raw(), "test", 7200,
                              root / "handoff/admission.json"))


def init_receiver_demo(root, clock=now):
    """New inert workspace + explicit TEST admission; no production key input."""
    init_demo(root, clock=clock)
    prepare(root, clock=clock)
    policy = receiver_policy(root)
    bundle = root / "handoff/prepared"
    raw = _read(policy.manifest)
    release = updates._approved(raw, policy, CURRENT, clock())
    body = {"schema": "komi.update-admission.v1", "product": updates.PRODUCT, "platform": updates.TARGET,
        "ring": "test", "decision": "approved_for_preparation", "receipt_id": uuid4().hex,
        "issued_at": _stamp(clock()), "expires_at": release["expires_at"],
        "current_version": CURRENT, "target_version": release["version"], "source_commit": release["source_commit"],
        "manifest_sha256": _sha(raw), "provenance_sha256": _sha(_read(bundle / "provenance.json")),
        "handoff_receipt_sha256": _sha(_read(bundle / "receipt.json")),
        "artifact_sha256": release["sha256"], "artifact_bytes": release["bytes"]}
    _write_new(policy.receipt.path, _signed("admission", body, "admission", updates.ADMISSION_DOMAIN))
    updates._admitted(raw, release, updates._receipt_documents(policy), policy, CURRENT, clock())
    verify(root, clock=clock)  # Original review-only bundle remains unchanged.
    return {"status": "synthetic_receiver_inputs_created", "deployable": False,
            "application_consumer_enabled": False, "private_keys_written": False}


class QuietParser(argparse.ArgumentParser):
    def error(self, message):
        raise Blocked("invalid_arguments")


def main(argv=None):
    try:
        parser = QuietParser(description=__doc__)
        parser.add_argument("command", choices=("demo", "prepare", "verify", "resume", "receiver-demo"))
        parser.add_argument("--workspace", required=True, type=Path)
        parser.add_argument("--ring", choices=("test",), default="test")
        args = parser.parse_args(argv)
        action = {"demo": init_demo, "prepare": prepare, "verify": verify, "resume": resume,
                  "receiver-demo": init_receiver_demo}[args.command]
        result = action(args.workspace)
        print(json.dumps(result, sort_keys=True))
        return 0
    except Blocked as error:
        print(json.dumps({"status": "blocked", "deployable": False, "code": str(error)}), file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        print(json.dumps({"status": "blocked", "deployable": False, "code": "offline_handoff_unavailable"}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
