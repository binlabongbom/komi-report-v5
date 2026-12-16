"""Printer HTTPS compatibility using a temporary loopback server and no accounts."""
from __future__ import annotations

import hashlib
import socket
import ssl
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.request import Request

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from komi_snmp_profiler.connectors import ReadOnlyWebConnectionSession, TlsPolicy, WebConnectionError
from services.printer_certificate import PrinterRedirectHandler


@pytest.fixture(scope="module", params=[False, True], ids=["current", "expired"])
def leaf(tmp_path_factory, request):
    directory = tmp_path_factory.mktemp("printer-tls")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "wrong-printer.test")])
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=2))
        .not_valid_after(now + timedelta(days=-1 if request.param else 1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("wrong-printer.test")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = directory / "public.pem", directory / "private.pem"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                          serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert_path, key_path)
    return server, certificate.public_bytes(serialization.Encoding.DER)


def _receive_one(listener, context):
    """Receive application data only through a real TLS socket."""
    conn, _ = listener.accept()
    with conn:
        conn.settimeout(5)
        first_line = b""
        try:
            with context.wrap_socket(conn, server_side=True) as tls:
                with tls.makefile("rb") as stream:
                    first_line = stream.readline()
                    if first_line:
                        while stream.readline() not in (b"\r\n", b""):
                            pass
                        tls.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK")
        except (ssl.SSLError, ConnectionResetError, ConnectionAbortedError):
            pass
        return first_line


@pytest.fixture
def printer(monkeypatch, leaf):
    server, der = leaf
    monkeypatch.setattr("urllib.request.getproxies", lambda: {})
    monkeypatch.setattr(sys, "_komi_printer_certificates", {}, raising=False)
    with socket.create_server(("127.0.0.1", 0)) as listener, ThreadPoolExecutor(1) as pool:
        listener.settimeout(5)
        address = "127.0.0.1:" + str(listener.getsockname()[1])
        yield address, der, pool.submit(_receive_one, listener, server)


@pytest.mark.parametrize("mode", ["system", "fingerprint"], ids=["default", "old-pin"])
def test_printer_https_accepts_untrusted_wrong_name_or_expired_certificate(printer, mode):
    address, der, received = printer
    wrong_pin = hashlib.sha256(b"previous certificate").hexdigest()
    assert hashlib.sha256(der).hexdigest() != wrong_pin
    policy = TlsPolicy(mode, wrong_pin if mode == "fingerprint" else "")
    session = ReadOnlyWebConnectionSession(address, tls_policy=policy)
    assert session.get_bytes("index.html") == b"OK"
    assert received.result(timeout=6) == b"GET /wcd/index.html HTTP/1.1\r\n"
    assert not sys._komi_printer_certificates
    assert session.tls_policy == policy  # Existing account references keep their stored settings.


def test_previous_company_bundle_does_not_reintroduce_certificate_checks(printer):
    address, _, received = printer
    bundle = {hashlib.sha256(address.encode()).hexdigest(): b"retired certificate"}
    sys._komi_printer_certificates = bundle.copy()
    session = ReadOnlyWebConnectionSession(address)
    assert session.get_bytes("index.html") == b"OK"
    assert received.result(timeout=6).startswith(b"GET /wcd/")
    assert sys._komi_printer_certificates == bundle


def test_default_tls_outside_printer_transport_still_rejects_untrusted_certificate(printer):
    address, _, received = printer
    # Creating a printer session must not replace any process-wide TLS defaults.
    ReadOnlyWebConnectionSession(address)
    context = ssl.create_default_context()
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    host, port = address.rsplit(":", 1)
    with socket.create_connection((host, int(port)), timeout=5) as conn:
        with pytest.raises(ssl.SSLCertVerificationError):
            context.wrap_socket(conn, server_hostname=host)
    assert received.result(timeout=6) == b""


def test_session_only_allows_same_origin_redirects(monkeypatch):
    monkeypatch.setattr("urllib.request.getproxies", lambda: {})
    session = ReadOnlyWebConnectionSession("printer.test")
    handler = next(h for h in session.opener.handlers if isinstance(h, PrinterRedirectHandler))
    request = Request("https://printer.test/wcd/index.html")
    same = "https://printer.test/wcd/top.xml"
    assert handler.redirect_request(request, None, 302, "", {}, same).full_url == same
    for target in ("http://printer.test/", "https://other.test/", "https://printer.test:8443/"):
        with pytest.raises(WebConnectionError):
            handler.redirect_request(request, None, 302, "", {}, target)
