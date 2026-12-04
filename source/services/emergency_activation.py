"""Permanent offline grants signed by the issuer and bound to one installation."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import sys

from services import build_edition
from services.contract_adapters.v1_draft import DraftV1SigningAdapter
from services.installation_identity import load_or_create_installation_identity
from services.offline_license import offline_utc_timestamp, offline_uuid
from services.offline_license_keys import MAX_PUBLIC_KEYS_BYTES, PUBLIC_KEYS_FILENAME, parse_offline_license_public_keys

GRANT_PURPOSE = "komi-emergency-permanent"
GRANT_FIELDS = frozenset(
    {
        "grant_version",
        "purpose",
        "algorithm",
        "kid",
        "installation_id",
        "installation_public_key_sha256",
        "request_sha256",
        "signature",
    }
)
MAX_GRANT_BYTES = 4096


class EmergencyActivationError(ValueError):
    """Use static errors at the UI boundary."""


def bundle_path() -> Path:
    root = Path(__file__).resolve().parents[2]
    if getattr(sys, "frozen", False):
        root = Path(sys._MEIPASS)
    return root / "runtime-config" / PUBLIC_KEYS_FILENAME


def issuer_keys() -> dict[str, str]:
    pin = build_edition.EMERGENCY_TRUST_BUNDLE_SHA256
    if not pin:
        raise EmergencyActivationError("issuer_not_configured")
    try:
        with bundle_path().open("rb") as source:
            raw = source.read(MAX_PUBLIC_KEYS_BYTES + 1)
        if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), pin):
            raise ValueError
        return parse_offline_license_public_keys(raw)
    except (OSError, ValueError, TypeError):
        raise EmergencyActivationError("issuer_not_configured") from None


def _unique_fields(pairs):
    obj = {}
    for key, val in pairs:
        if key in obj:
            raise ValueError
        obj[key] = val
    return obj


def _parse(raw: bytes):
    if not 0 < len(raw) <= MAX_GRANT_BYTES:
        raise ValueError
    grant = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    if not isinstance(grant, dict) or set(grant) != GRANT_FIELDS:
        raise ValueError
    return grant


def _canonical_base64url(value, length):
    if not isinstance(value, str):
        raise ValueError
    raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    if len(raw) != length or base64.urlsafe_b64encode(raw).decode().rstrip("=") != value:
        raise ValueError


def validate_emergency_request(payload):
    fields = {
        "grant_request_version",
        "purpose",
        "request_id",
        "installation_id",
        "installation_public_key",
        "created_at",
        "request_signature",
    }
    if (
        not isinstance(payload, dict)
        or set(payload) != fields
        or type(payload["grant_request_version"]) is not int
        or payload["grant_request_version"] != 1
        or payload["purpose"] != "komi-emergency-request"
    ):
        raise ValueError("Invalid Emergency request")
    offline_uuid(payload["request_id"], "request_id")
    offline_uuid(payload["installation_id"], "installation_id")
    offline_utc_timestamp(payload["created_at"], "created_at")
    _canonical_base64url(payload["installation_public_key"], 32)
    _canonical_base64url(payload["request_signature"], 64)
    if not DraftV1SigningAdapter().verify_envelope(
        payload, signature_field="request_signature", public_key_base64url=payload["installation_public_key"]
    ):
        raise ValueError("Invalid device signature")


def create_emergency_request(identity, *, request_id, created_at):
    payload = {
        "grant_request_version": 1,
        "purpose": "komi-emergency-request",
        "request_id": request_id,
        "installation_id": identity.installation_id,
        "installation_public_key": identity.public_key_base64url,
        "created_at": created_at,
    }
    payload["request_signature"] = identity.sign(DraftV1SigningAdapter.canonical_bytes(payload))
    validate_emergency_request(payload)
    return payload


def grant_reference(installation_id: str) -> str:
    return f"komi-report-v5:emergency:{installation_id}:issuer-grant-v1"


def device_key_reference(installation_id: str) -> str:
    return f"komi-report-v5:emergency:{installation_id}:device-private-v1"


def pending_request_reference(installation_id: str) -> str:
    return f"komi-report-v5:emergency:{installation_id}:pending-request-v1"


def device_identity(vault, installation_id: str, *, create_if_missing: bool):
    # Older online identities could have been stored in an enterprise-roaming
    # credential. Keep them intact and never use them to prove offline rights.
    return load_or_create_installation_identity(
        vault, installation_id, create_if_missing=create_if_missing, key_reference=device_key_reference(installation_id)
    )


class EmergencyActivation:
    def __init__(self, vault):
        self.vault = vault

    def _verify(self, grant, installation_id):
        if (
            type(grant["grant_version"]) is not int
            or grant["grant_version"] != 1
            or grant["purpose"] != GRANT_PURPOSE
            or grant["algorithm"] != "Ed25519"
            or grant["installation_id"] != installation_id
        ):
            raise ValueError
        _canonical_base64url(grant["signature"], 64)
        kid = grant["kid"]
        trusted = issuer_keys()
        signing = DraftV1SigningAdapter()
        if (
            not isinstance(kid, str)
            or kid not in trusted
            or not signing.verify_envelope(grant, signature_field="signature", public_key_base64url=trusted[kid])
        ):
            raise ValueError
        identity = device_identity(self.vault, installation_id, create_if_missing=False)
        if grant["installation_public_key_sha256"] != hashlib.sha256(identity.public_key_bytes).hexdigest():
            raise ValueError
        challenge = {"purpose": GRANT_PURPOSE, "nonce": secrets.token_hex(32)}
        challenge["proof"] = identity.sign(signing.canonical_bytes(challenge))
        if not signing.verify_envelope(
            challenge, signature_field="proof", public_key_base64url=identity.public_key_base64url
        ):
            raise ValueError

    def active(self, installation_id: str) -> bool:
        saved = self.vault.load(grant_reference(installation_id))
        if not saved:
            return False
        try:
            self._verify(_parse(saved.encode("utf-8")), installation_id)
        except (ValueError, PermissionError, TypeError, RecursionError):
            return False
        return True

    def activate(self, installation_id: str, path: Path) -> None:
        try:
            if not isinstance(path, Path) or path.suffix.lower() != ".komilicense":
                raise ValueError
            with path.open("rb") as source:
                grant = _parse(source.read(MAX_GRANT_BYTES + 1))
            self._verify(grant, installation_id)
            pending = self.vault.load(pending_request_reference(installation_id))
            if not pending or not hmac.compare_digest(grant["request_sha256"], pending):
                raise ValueError
        except (ValueError, TypeError, OSError, RecursionError, AttributeError):
            raise EmergencyActivationError("invalid_device_grant") from None
        self.vault.save(grant_reference(installation_id), DraftV1SigningAdapter.canonical_bytes(grant).decode("utf-8"))
