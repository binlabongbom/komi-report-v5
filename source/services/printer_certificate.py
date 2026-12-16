"""Per-endpoint printer trust bundled by a company's signed installer.

Only the explicit deployment input can add a trust anchor. Discovered certificates
are never installed in Windows, written to disk, or accepted on first use.
"""
from __future__ import annotations

import hashlib
import hmac
import ssl
import sys
from functools import partial
from http.client import HTTPSConnection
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


class _PinnedConnection(HTTPSConnection):
    def __init__(self, *args, expected: str, **kwargs):
        self.expected = expected
        super().__init__(*args, **kwargs)

    def connect(self) -> None:
        super().connect()
        # Check the socket carrying the request, before transmitting HTTP data.
        try:
            der = self.sock.getpeercert(binary_form=True)
            if not der or not hmac.compare_digest(hashlib.sha256(der).hexdigest(), self.expected):
                from komi_snmp_profiler.connectors import WebConnectionCertificateError
                error = WebConnectionCertificateError("ใบรับรองไม่ตรงกับเครื่องพิมพ์ที่กำหนดไว้")
                error.diagnostic_code = "certificate_pin"
                raise error
        except Exception:
            self.close()
            raise


class _PinnedHandler(HTTPSHandler):
    def __init__(self, context: ssl.SSLContext, expected: str):
        super().__init__(context=context)
        self.expected = expected

    def https_open(self, request):
        connection = partial(_PinnedConnection, expected=self.expected)
        return self.do_open(connection, request, context=self._context)


def printer_handler(host: str, context: ssl.SSLContext, *, mode: str, fingerprint: str) -> HTTPSHandler:
    if mode == "fingerprint":
        return _PinnedHandler(context, fingerprint)
    if mode == "system":
        leaf = trusted_leaf(host)
        if leaf is not None:
            if context.verify_mode != ssl.CERT_REQUIRED or not context.check_hostname:
                raise ValueError("Printer certificate verification requires normal HTTPS validation")
            context.load_verify_locations(cadata=leaf)
            return _PinnedHandler(context, hashlib.sha256(leaf).hexdigest())
    return HTTPSHandler(context=context)
