"""Prepare approved printer certificates for an organization-specific installer."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import ssl

from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding


def load_certificates(folder: Path) -> dict[str, bytes]:
    """Load explicit DER files named by SHA-256 of one SAN hostname or IP.

    Supply only public certificates verified by an administrator or exported
    from an already authenticated management computer. Do not fetch from LAN.
    """
    result = {}
    now = datetime.now(timezone.utc)
    for path in sorted(folder.glob("*.der")):
        if not path.is_file() or not 0 < path.stat().st_size <= 65536:
            raise ValueError("Invalid certificate file")
        data = path.read_bytes()
        certificate = x509.load_der_x509_certificate(data)
        if certificate.public_bytes(Encoding.DER) != data:
            raise ValueError("Expected a single public DER certificate")
        if not certificate.not_valid_before_utc <= now <= certificate.not_valid_after_utc:
            raise ValueError("Printer certificate is outside its validity period")
        san = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        names = [str(value).casefold() for cls in (x509.IPAddress, x509.DNSName)
                 for value in san.get_values_for_type(cls) if "*" not in str(value)]
        key = path.stem.lower()
        if not any(hashlib.sha256(name.encode("utf-8")).hexdigest() == key for name in names):
            raise ValueError("Printer certificate SAN does not match the deployment endpoint")
        if key in result:
            raise ValueError("Duplicate printer certificate")
        ssl.create_default_context(cadata=data)
        result[key] = data
    if not result:
        raise ValueError("No approved printer certificates found")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--certificates", required=True, type=Path)
    parser.add_argument("--hook", required=True, type=Path)
    args = parser.parse_args()
    approved = load_certificates(args.certificates)
    args.hook.write_text("import sys\nsys._komi_printer_certificates = " + repr(approved) + "\n",
                         encoding="utf-8")
    print(f"Bundling {len(approved)} approved printer certificate(s) in a private build")


if __name__ == "__main__":
    main()
