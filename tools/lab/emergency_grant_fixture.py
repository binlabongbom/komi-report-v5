"""Generate ephemeral signed grants for tests. Never packaged with the desktop."""

import base64
import hashlib
import json

from services.contract_adapters.v1_draft import DraftV1SigningAdapter
from services.emergency_activation import GRANT_PURPOSE, validate_emergency_request


def public_bundle(private, kid="ephemeral-fixture"):
    public = (
        base64.urlsafe_b64encode(private.public_key().public_bytes_raw())
        .decode()
        .rstrip("=")
    )
    return json.dumps(
        {
            "schema_version": 1,
            "algorithm": "Ed25519",
            "keys": [{"kid": kid, "public_key_base64url": public}],
        }
    ).encode()


def signed_grant(request, private, kid="ephemeral-fixture"):
    validate_emergency_request(request)
    public = request["installation_public_key"]
    key_bytes = base64.urlsafe_b64decode(public + "=" * (-len(public) % 4))
    signing = DraftV1SigningAdapter()
    grant = {
        "grant_version": 1,
        "purpose": GRANT_PURPOSE,
        "algorithm": "Ed25519",
        "kid": kid,
        "installation_id": request["installation_id"],
        "installation_public_key_sha256": hashlib.sha256(key_bytes).hexdigest(),
        "request_sha256": hashlib.sha256(signing.canonical_bytes(request)).hexdigest(),
    }
    grant["signature"] = signing.sign_envelope(
        grant, signature_field="signature", private_key=private
    )
    return grant
