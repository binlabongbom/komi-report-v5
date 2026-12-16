"""Printer TLS checks with a temporary loopback server and no real accounts."""
from __future__ import annotations

import hashlib
import socket
import ssl
import sys
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request

import pytest

from komi_snmp_profiler.connectors import (
    ReadOnlyWebConnectionSession,
    TlsPolicy,
    WebConnectionCertificateError,
    WebConnectionError,
)
from services.lan_tls import ensure_generated_certificate
from services.printer_certificate import PrinterRedirectHandler, trusted_leaf


@pytest.fixture(scope="module")
def leaf(tmp_path_factory):
    material = ensure_generated_certificate(
        tmp_path_factory.mktemp("printer-tls"), hostname="printer.test", lan_ips=()
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(material.certificate_path, material.private_key_path)
    return server, ssl.PEM_cert_to_DER_cert(material.certificate_path.read_text(encoding="ascii"))


def _receive_one(listener, context):
    """Return the first HTTP line, or empty bytes if no application data arrived."""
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
            # A rejected handshake or a client reset cannot erase any bytes received.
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


def test_unknown_issuer_is_not_learned_on_first_contact(printer):
    address, _, received = printer
    session = ReadOnlyWebConnectionSession(address)
    with pytest.raises(WebConnectionCertificateError):
        session.get_bytes("index.html")
    assert received.result(timeout=6) == b""
    assert trusted_leaf(address) is None


def test_preapproved_leaf_keeps_system_checks_and_is_scoped_to_the_endpoint(printer):
    address, der, received = printer
    sys._komi_printer_certificates[hashlib.sha256(address.encode()).hexdigest()] = der
    assert trusted_leaf(address) == der
    assert trusted_leaf("other.test") is None
    session = ReadOnlyWebConnectionSession(address)
    assert session.ssl_context.check_hostname
    assert session.ssl_context.verify_mode == ssl.CERT_REQUIRED
    assert session.get_bytes("index.html") == b"OK"
    assert received.result(timeout=6) == b"GET /wcd/index.html HTTP/1.1\r\n"


def test_replaced_bundled_leaf_is_rejected_even_if_the_new_issuer_is_trusted(printer, tmp_path):
    address, der, received = printer
    previous = ensure_generated_certificate(tmp_path, hostname="printer.test", lan_ips=())
    sys._komi_printer_certificates[hashlib.sha256(address.encode()).hexdigest()] = (
        ssl.PEM_cert_to_DER_cert(previous.certificate_path.read_text(encoding="ascii"))
    )
    session = ReadOnlyWebConnectionSession(address)
    # Simulate a valid replacement chain in this one test context.
    session.ssl_context.load_verify_locations(cadata=der)
    with pytest.raises(WebConnectionCertificateError) as exc:
        session.get_bytes("index.html")
    assert exc.value.diagnostic_code == "certificate_pin"
    assert received.result(timeout=6) == b""


@pytest.mark.parametrize("matches", [False, True])
def test_configured_pin_is_checked_before_any_http_bytes(printer, matches):
    address, der, received = printer
    pin = hashlib.sha256(der if matches else b"different leaf").hexdigest()
    session = ReadOnlyWebConnectionSession(address, tls_policy=TlsPolicy("fingerprint", pin))
    if matches:
        assert session.get_bytes("index.html") == b"OK"
        assert received.result(timeout=6).startswith(b"GET /wcd/")
    else:
        with pytest.raises(WebConnectionCertificateError) as exc:
            session.get_bytes("index.html")
        assert exc.value.diagnostic_code == "certificate_pin"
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
