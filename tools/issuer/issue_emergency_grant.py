"""Issue a permanent device grant on the issuer's offline workstation.

Run with the project's Python dependencies. This operator tool is excluded
from the Desktop package. Select the device request after authorizing it.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "source"))
from services.contract_adapters.v1_draft import DraftV1SigningAdapter
from services.emergency_activation import GRANT_PURPOSE, validate_emergency_request
from services.offline_license import MAX_OFFLINE_FILE_BYTES
from services.offline_license_keys import MAX_PUBLIC_KEYS_BYTES, parse_offline_license_public_keys


def read_bounded(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if not 0 < len(raw) <= limit:
        raise ValueError("unexpected input size")
    return raw


def strict_object(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate request field")
    return result


def sign_grant(request: dict, kid: str, key: Ed25519PrivateKey, issuer_keys: dict) -> dict:
    validate_emergency_request(request)
    expected = base64.urlsafe_b64encode(key.public_key().public_bytes_raw()).rstrip(b"=").decode("ascii")
    if issuer_keys.get(kid) != expected:
        raise ValueError("signing key does not match the approved issuer")
    encoded = request["installation_public_key"]
    device = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
    if len(device) != 32 or base64.urlsafe_b64encode(device).rstrip(b"=").decode("ascii") != encoded:
        raise ValueError("invalid device key")
    signer = DraftV1SigningAdapter()
    grant = {
        "grant_version": 1,
        "purpose": GRANT_PURPOSE,
        "algorithm": "Ed25519",
        "kid": kid,
        "installation_id": request["installation_id"],
        "installation_public_key_sha256": hashlib.sha256(device).hexdigest(),
        "request_sha256": hashlib.sha256(signer.canonical_bytes(request)).hexdigest(),
    }
    grant["signature"] = signer.sign_envelope(grant, signature_field="signature", private_key=key)
    return grant


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approved-request", type=Path, required=True)
    parser.add_argument("--issuer-keys", type=Path, required=True, help="Approved public verification bundle")
    parser.add_argument("--kid", required=True)
    parser.add_argument("--signing-key", type=Path, required=True, help="Encrypted Ed25519 PKCS#8 PEM")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    temporary = None
    try:
        if args.approved_request.suffix.lower() != ".komirequest" or args.output.suffix.lower() != ".komilicense":
            raise ValueError("unexpected request or grant extension")
        raw = read_bounded(args.approved_request, MAX_OFFLINE_FILE_BYTES)
        request = json.loads(raw.decode("utf-8"), object_pairs_hook=strict_object)
        if not isinstance(request, dict):
            raise ValueError("invalid request")
        validate_emergency_request(request)
        issuer_keys = parse_offline_license_public_keys(read_bounded(args.issuer_keys, MAX_PUBLIC_KEYS_BYTES))
        if args.kid not in issuer_keys or args.output.exists():
            raise ValueError("unknown issuer or existing destination")
        pem = read_bounded(args.signing_key, MAX_PUBLIC_KEYS_BYTES)
        if not pem.startswith(b"-----BEGIN ENCRYPTED PRIVATE KEY-----"):
            raise ValueError("encrypted PKCS#8 key required")
        key = serialization.load_pem_private_key(pem, password=getpass.getpass("Issuer key passphrase: ").encode())
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("Ed25519 issuer key required")
        grant = sign_grant(request, args.kid, key, issuer_keys)
        with NamedTemporaryFile(dir=args.output.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(DraftV1SigningAdapter().canonical_bytes(grant) + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temporary, args.output)
    except (OSError, ValueError, TypeError, EOFError, UnsupportedAlgorithm, RecursionError):
        print("Grant was not issued. Check the signed request, approved issuer, encrypted key and output path.", file=sys.stderr)
        return 1
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print("Signed device grant written.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
