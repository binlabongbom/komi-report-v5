"""Exercise Desktop verification with an independent, ephemeral synthetic issuer."""

import base64
import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

import database
from services import build_edition, emergency_activation
from services.installation_identity import load_or_create_installation_identity
from services.offline_license_keys import PUBLIC_KEYS_FILENAME, load_offline_license_public_keys
from services.registration_data_notice import REGISTRATION_NOTICE_VERSION
from services.registration_vault import SessionRegistrationSecretStore
from services.v5_2_runtime import OfflineLicenseConfigurationError, V52RuntimeCoordinator
from services.v5_2_runtime_state import V52RuntimeStateRepository

NOW = datetime(2026, 12, 12, 8, tzinfo=UTC)
STAMP = "2026-12-12T08:00:00Z"
EXPIRES = "2026-12-13T08:00:00Z"
KID = "synthetic-test-issuer"


def _canonical(payload):
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def _encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _issue(request_path, issuer, *, emergency):
    request = json.loads(request_path.read_bytes())
    public = base64.urlsafe_b64decode(request["installation_public_key"] + "=")
    signature = base64.urlsafe_b64decode(request["request_signature"] + "==")
    unsigned = {field: value for field, value in request.items() if field != "request_signature"}
    Ed25519PublicKey.from_public_bytes(public).verify(signature, _canonical(unsigned))
    grant = {
        "algorithm": "Ed25519",
        "kid": KID,
        "installation_id": request["installation_id"],
        "installation_public_key_sha256": hashlib.sha256(public).hexdigest(),
    }
    if emergency:
        grant.update(grant_version=1, purpose="komi-emergency-permanent",
                     request_sha256=hashlib.sha256(_canonical(request)).hexdigest())
    else:
        grant.update(license_version=1, license_id=str(uuid4()), request_id=request["request_id"],
                     company_name=request["company_name"], selected_devices=request["selected_devices"],
                     max_desktop_installations=1, max_selected_printers=3,
                     issued_at=STAMP, valid_from=STAMP, expires_at=EXPIRES)
    grant["signature"] = _encode(issuer.sign(_canonical(grant)))
    path = request_path.with_suffix(".komilicense")
    path.write_bytes(_canonical(grant))
    return path


@dataclass
class SignedCase:
    runtime: V52RuntimeCoordinator
    emergency: bool
    license_path: Path
    keys: dict[str, str]

    def activate(self, runtime):
        if self.emergency:
            runtime.activate_emergency(self.license_path)
        else:
            runtime.import_offline_license(self.license_path, self.keys)


@pytest.fixture(params=["emergency", "time_limited"])
def signed_case(request, tmp_path, monkeypatch):
    emergency = request.param == "emergency"
    issuer = Ed25519PrivateKey.generate()
    public_key = _encode(issuer.public_key().public_bytes_raw())
    bundle = tmp_path / "runtime-config" / PUBLIC_KEYS_FILENAME
    bundle.parent.mkdir()
    bundle.write_bytes(_canonical({
        "schema_version": 1,
        "algorithm": "Ed25519",
        "keys": [{"kid": KID, "public_key_base64url": public_key}],
    }))
    monkeypatch.setattr(emergency_activation, "bundle_path", lambda: bundle)
    monkeypatch.setattr(build_edition, "EMERGENCY_TRUST_BUNDLE_SHA256", hashlib.sha256(bundle.read_bytes()).hexdigest())
    keys = load_offline_license_public_keys({}, bundle_root=tmp_path)
    assert keys == emergency_activation.issuer_keys() == {KID: public_key}

    original = database.get_db_path()
    try:
        database.set_db_path(tmp_path / "synthetic.db")
        database.init_db()
        state = V52RuntimeStateRepository()
        state.configure(
            "online" if emergency else "offline", "Synthetic Company", str(uuid4()), STAMP,
            REGISTRATION_NOTICE_VERSION, STAMP, now=NOW,
            registration_devices=[{"serial_number": "SYNTH-001", "model": "Test", "device_slot": 1, "selected": True}],
        )
        runtime = V52RuntimeCoordinator(None, state_repository=state, vault=SessionRegistrationSecretStore(),
                                        clock=lambda: NOW)
        try:
            create = runtime.create_emergency_request if emergency else runtime.create_offline_request
            request_path = create(tmp_path / "synthetic.komirequest")
            yield SignedCase(runtime, emergency, _issue(request_path, issuer, emergency=emergency), keys)
        finally:
            runtime.stop(wait=True)
    finally:
        database.set_db_path(original)


def test_verified_activation_survives_restart_and_respects_expiry(signed_case):
    case = signed_case
    assert not case.runtime.usage_eligibility()[0]
    case.activate(case.runtime)
    status = "emergency_offline" if case.emergency else "offline_license"
    assert case.runtime.usage_eligibility() == (True, status)
    assert case.runtime.snapshot()["mode"] == "offline"
    assert case.runtime.snapshot()["status"] == status
    case.runtime.stop(wait=True)
    now = NOW + timedelta(hours=23, minutes=59, seconds=59)
    runtime = V52RuntimeCoordinator(None, vault=case.runtime.vault, clock=lambda: now)
    try:
        runtime.start()
        assert not runtime.timer.isActive()
        assert runtime.usage_eligibility() == (True, status)
        now += timedelta(seconds=1)
        expected = (True, status) if case.emergency else (False, "offline_license_expired")
        assert runtime.usage_eligibility() == expected
    finally:
        runtime.stop(wait=True)


def test_tampered_signature_and_reissued_request_are_rejected(signed_case):
    case = signed_case
    original = case.license_path.read_bytes()
    grant = json.loads(original)
    signature = grant["signature"]
    grant["signature"] = ("A" if signature[0] != "A" else "B") + signature[1:]
    case.license_path.write_bytes(_canonical(grant))
    with pytest.raises(ValueError, match="invalid_device_grant|signature is invalid"):
        case.activate(case.runtime)
    assert not case.runtime.usage_eligibility()[0]

    case.license_path.write_bytes(original)
    create = case.runtime.create_emergency_request if case.emergency else case.runtime.create_offline_request
    create(case.license_path.with_suffix(".komirequest"))
    with pytest.raises(ValueError, match="invalid_device_grant|request_id does not match"):
        case.activate(case.runtime)
    assert not case.runtime.usage_eligibility()[0]


def test_another_machine_cannot_use_same_database_and_request(signed_case):
    case = signed_case
    installation_id = case.runtime.state_repository.internal()["installation_id"]
    other_vault = SessionRegistrationSecretStore()
    if case.emergency:
        emergency_activation.device_identity(other_vault, installation_id, create_if_missing=True)
        pending = emergency_activation.pending_request_reference(installation_id)
        other_vault.save(pending, case.runtime.vault.load(pending))
    else:
        load_or_create_installation_identity(other_vault, installation_id)
    other = V52RuntimeCoordinator(None, vault=other_vault, clock=lambda: NOW)
    try:
        with pytest.raises(ValueError, match="invalid_device_grant|installation public key does not match"):
            case.activate(other)
        assert not other.usage_eligibility()[0]
        case.activate(case.runtime)
        assert case.runtime.usage_eligibility()[0]
        assert not other.usage_eligibility()[0]
    finally:
        other.stop(wait=True)


def test_pin_required_at_import_and_bundle_rechecked_after_activation(signed_case, monkeypatch):
    case = signed_case
    with monkeypatch.context() as missing:
        missing.setattr(build_edition, "EMERGENCY_TRUST_BUNDLE_SHA256", "")
        expected = emergency_activation.EmergencyActivationError if case.emergency else OfflineLicenseConfigurationError
        with pytest.raises(expected):
            case.activate(case.runtime)
        assert not case.runtime.usage_eligibility()[0]
    case.activate(case.runtime)
    assert case.runtime.usage_eligibility()[0]
    bundle = emergency_activation.bundle_path()
    bundle.write_bytes(bundle.read_bytes() + b"\n")
    with pytest.raises(emergency_activation.EmergencyActivationError, match="issuer_not_configured"):
        emergency_activation.issuer_keys()
    assert not case.runtime.usage_eligibility()[0]
