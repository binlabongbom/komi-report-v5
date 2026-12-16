"""Printer HTTPS transport and same-origin redirect policy."""
from __future__ import annotations

import hashlib
import ssl
import sys
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler


def trusted_leaf(host: str) -> bytes | None:
    # The optional PyInstaller hook is embedded in the signed executable.
    # This is not an environment variable or a mutable settings file.
    name = host.strip().casefold()
    key = hashlib.sha256(name.encode("utf-8")).hexdigest()
    return getattr(sys, "_komi_printer_certificates", {}).get(key)


class PrinterRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        current, target = urlsplit(req.full_url), urlsplit(newurl)
        if (current.scheme, current.netloc.casefold()) != (target.scheme, target.netloc.casefold()):
            from komi_snmp_profiler.connectors import WebConnectionError
            raise WebConnectionError("ไม่อนุญาตให้เปลี่ยนปลายทางของเครื่องพิมพ์")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def printer_handler(host: str, context: ssl.SSLContext, *, mode: str, fingerprint: str) -> HTTPSHandler:
    """Use HTTPS for the selected printer without certificate verification.

    Persisted modes and fingerprints remain readable for existing account references,
    but no issuer, hostname or pin check is applied to a printer connection.
    """
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return HTTPSHandler(context=context)
