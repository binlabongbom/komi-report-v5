"""Factory password choices for explicitly approved printer setup."""
from __future__ import annotations

import hmac
import re
from collections.abc import Mapping

PUBLIC_DEFAULT = "1234567812345678"


def candidate(entry: Mapping, environ: Mapping[str, str]) -> str:
    """Never use a candidate for unknown or differently identified devices."""
    pin = str(entry.get("tls_fingerprint") or "").lower()
    configured_pin = environ.get("KOMI_SETUP_LAB_PRINTER_SHA256", "").lower()
    serial = entry.get("serial")
    if (
        entry.get("is_virtual") or entry.get("password")
        or entry.get("tls_mode") != "fingerprint"
        or not re.fullmatch(r"[0-9a-f]{64}", pin)
        or not hmac.compare_digest(pin, configured_pin)
        or not entry.get("host") or entry["host"] != environ.get("KOMI_SETUP_LAB_PRINTER_HOST")
        or not serial or serial in {"—", "-", "UNKNOWN", "N/A"}
        or serial != environ.get("KOMI_SETUP_LAB_PRINTER_SERIAL")
        or not re.search(r"\bbizhub\s+C450i\b", str(entry.get("model") or ""), re.IGNORECASE)
    ):
        return ""
    # Use the public default only after the enrolled device is verified.
    # An explicitly empty value disables it.
    return environ.get("KOMI_SETUP_LAB_FACTORY_PASSWORD", PUBLIC_DEFAULT)
