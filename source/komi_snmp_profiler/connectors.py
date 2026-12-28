from __future__ import annotations

import hashlib
import json
import re
import socket
import ssl
import warnings
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from http.cookiejar import Cookie, CookieJar
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener

from services.printer_certificate import PrinterRedirectHandler, printer_handler

from .credential_store import AdminCredential
from .device_profiles import TlsCompatibility
from .models import PUBLIC_USER_DISABLED_MARKER, WebAuthState, WebCounterValue
from .mono_950i import SCHEMA_VERSION as MONO_950I_SCHEMA_VERSION
from .mono_950i import TEMPLATE_PATH as MONO_950I_TEMPLATE_PATH
from .mono_950i import is_950i_model, map_950i_user_totals


class WebConnectionError(RuntimeError):
    """Raised when a bizhub Web Connection counter request cannot be completed."""


class WebConnectionAuthenticationError(WebConnectionError):
    """Raised when Web Connection requires or rejects Administrator authentication."""
    diagnostic_code = 'auth_rejected'

    def __init__(self, message, *, diagnostic_code=None):
        super().__init__(message)
        if diagnostic_code:
            self.diagnostic_code = diagnostic_code


class WebConnectionCertificateError(WebConnectionError):
    """Raised when the printer presents a certificate the operating system does not trust."""
    diagnostic_code = 'tls_certificate'


class WebConnectionTlsError(WebConnectionError):
    """Raised when a profile-scoped TLS handshake cannot be completed."""
    diagnostic_code = 'tls_handshake'


class WebConnectionSessionBusyError(WebConnectionError):
    """Raised when an older single-session Web Connection is already in use."""
    diagnostic_code = 'session_busy'


class WebConnectionUnsupportedError(WebConnectionError):
    """Raised when the selected endpoint is missing, not proof of firmware incompatibility."""
    diagnostic_code = 'endpoint_missing'


class WebConnectionAttributionRejectedError(WebConnectionError):
    """The authenticated subject-counter endpoint explicitly returned non-Ack."""
    diagnostic_code = 'attribution_rejected'


@dataclass(frozen=True)
class TlsPolicy:
    mode: str = "system"
    fingerprint_sha256: str = ""
    compatibility: TlsCompatibility = TlsCompatibility.DEFAULT

    def __post_init__(self) -> None:
        if self.mode not in {"system", "fingerprint", "insecure"}:
            raise ValueError("TLS mode ต้องเป็น system, fingerprint หรือ insecure")
        normalized = self.fingerprint_sha256.replace(":", "").lower()
        if self.mode == "fingerprint" and (
            len(normalized) != 64 or any(char not in "0123456789abcdef" for char in normalized)
        ):
            raise ValueError("TLS fingerprint ต้องเป็น SHA-256 hex 64 ตัว")
        if self.mode != "fingerprint" and normalized:
            raise ValueError("TLS fingerprint ใช้ได้เฉพาะ fingerprint mode")
        if self.compatibility not in set(TlsCompatibility):
            raise ValueError("TLS compatibility profile ไม่ถูกต้อง")
        object.__setattr__(self, "fingerprint_sha256", normalized)


def _tls_context(policy: TlsPolicy) -> ssl.SSLContext:
    # Device Web Connection supports self-signed and mismatched-name certificates.
    # This context belongs only to a printer session. Keep global TLS defaults intact.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    if policy.compatibility == TlsCompatibility.TLS11_LEGACY:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            context.minimum_version = ssl.TLSVersion.TLSv1_1
        context.maximum_version = ssl.TLSVersion.MAXIMUM_SUPPORTED
        # OpenSSL defines SSL_OP_LEGACY_SERVER_CONNECT as bit 2.  Some Windows
        # Python runtimes are linked against an OpenSSL build that supports the
        # option but does not expose ssl.OP_LEGACY_SERVER_CONNECT.  Apply the
        # stable OpenSSL value only inside an explicitly selected legacy device
        # profile; modern/default profiles retain the system TLS policy.
        legacy_server_connect = getattr(ssl, "OP_LEGACY_SERVER_CONNECT", 1 << 2)
        context.options |= legacy_server_connect
        context.set_ciphers("DEFAULT:@SECLEVEL=0")
    return context


class AccountCounterConnector(Protocol):
    """Extension boundary for model-specific Web Connection or counter export readers."""

    def supported(self, model: str) -> bool: ...

    def collect(self, host: str) -> list[WebCounterValue]: ...


@dataclass(frozen=True)
class WebCounterCollection:
    counters: tuple[WebCounterValue, ...]
    source: str
    auth_state: WebAuthState
    warnings: tuple[str, ...] = ()
    schema_version: str = "komi.meter.reading.v1"
    # Enabled subject directories whose counter response was empty or unsupported.
    missing_subject_exports: tuple[str, ...] = ()
    # Only used within this read if the device supplied a name-only TXT instead.
    track_directory: tuple[tuple[str, str], ...] = field(default=(), repr=False, compare=False)


EMPTY_SUBJECT_DIRECTORY = {
    "User": "เปิด User Authentication อยู่ แต่ snapshot นี้ยังไม่มีรายการผู้ใช้งาน",
    "Track": "เปิด Account Track อยู่ แต่ snapshot นี้ยังไม่มีรายการบัญชี",
}


def server_certificate_fingerprint(
    host: str,
    *,
    timeout: float = 5.0,
    tls_policy: TlsPolicy | None = None,
) -> str:
    """Read a printer certificate without sending an HTTP request or credential."""

    parsed = urlsplit(f"//{host.strip()}")
    hostname = parsed.hostname
    if not hostname:
        raise WebConnectionCertificateError("IP address ของ Web Connection ไม่ถูกต้อง")
    try:
        port = parsed.port or 443
    except ValueError as err:
        raise WebConnectionCertificateError("Port ของ Web Connection ไม่ถูกต้อง") from err

    policy = tls_policy or TlsPolicy()
    context = _tls_context(policy)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((hostname, port), timeout=timeout) as connection:
            with context.wrap_socket(connection, server_hostname=hostname) as secured:
                certificate_der = secured.getpeercert(binary_form=True)
    except (OSError, ssl.SSLError, TimeoutError) as err:
        raise WebConnectionCertificateError(
            f"อ่าน certificate ของ Web Connection ไม่สำเร็จ: {type(err).__name__}"
        ) from err
    if not certificate_der:
        raise WebConnectionCertificateError("Web Connection ไม่คืน certificate")
    return hashlib.sha256(certificate_der).hexdigest()


def _snake(value: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", value).replace("__", "_").lower()


def _as_list(value: object) -> list[dict[str, object]]:
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return []


def _nested(payload: dict[str, object], path: str, default: object = None) -> object:
    value: object = payload
    for key in path.split("."):
        if not isinstance(value, dict) or key not in value:
            return default
        value = value[key]
    return value


class _PublicCounterLinkParser(HTMLParser):
    """Recognize only fixed same-origin public Counter links advertised by the UI."""

    def __init__(self) -> None:
        super().__init__()
        self.found = False
        self.has_base = False

    def handle_starttag(self, tag, attrs):
        if tag == "base":
            self.has_base = True
        attribute = "href" if tag == "a" else "src" if tag in {"frame", "iframe"} else None
        for name, value in attrs:
            if attribute and name == attribute and value in {
                "system_counter.xml", "./system_counter.xml", "/wcd/system_counter.xml",
            }:
                self.found = True


class ReadOnlyWebConnectionSession:
    """Cookie session with strict read and temporary Meter-export allowlists."""

    GET_PATHS = {
        "index.html",
        "spa_main.html",
        "spa_login.html",
        "login_ex.json",
        "top.xml",
        "login.xml",
        "system_counter.xml",
        "a_system_counter.xml",
        "spa_000_002_IMP000.tmpl.html",
        "spa_000_002_IMP003.tmpl.html",
        "a_system_impexp.json",
        "api/AppReqGetCustomData/_A-00-00001",
        "api/AppReqGetCustomData/_000_002_IMP000",
        MONO_950I_TEMPLATE_PATH,
    }
    JSON_POST_PATHS = {
        "api/AppReqGetCounterInfo/_Total",
        "api/AppReqGetAuthCounter",
        "api/AppReqGetUserAuthSetting",
        "api/AppReqGetTrackSetting",
        "api/AppReqGetTrackCounterInfo",
    }
    SESSION_FORM_PATHS = {"ulogin.cgi", "login.cgi", "a_user.cgi"}
    TEMP_EXPORT_FUNCTIONS = {
        "api/AppReqSetCustomMessage/_000_002_IMP003": "PSL_AS_CNL_EXP",
        "api/AppReqSetCustomMessage/_000_002_IMP014": "PSL_AS_CLR_IMP",
    }
    TEMP_PROGRESS_PATHS = {"progress", "result.html"}
    METER_EXPORT_TELEMETRY_PATH = "api/Request/_CommonExecutor"

    def __init__(
        self,
        host: str,
        *,
        timeout: float = 5.0,
        tls_policy: TlsPolicy | None = None,
        verify_tls: bool | None = None,
        scheme: str = "https",
    ) -> None:
        self.timeout = timeout
        if scheme not in {"http", "https"}:
            raise ValueError("Web Connection scheme ต้องเป็น http หรือ https")
        self.scheme = scheme
        self.base_url = f"{scheme}://{host}/wcd"
        self.cookies = CookieJar()
        if tls_policy is not None and verify_tls is not None:
            raise ValueError("ระบุ tls_policy หรือ verify_tls เพียงแบบเดียว")
        self.tls_policy = tls_policy or TlsPolicy(
            mode="system" if verify_tls is not False else "insecure"
        )
        self.ssl_context = _tls_context(self.tls_policy)
        if self.tls_policy.mode == "insecure":
            warnings.warn(
                "Web Connection TLS verification disabled by explicit compatibility setting",
                RuntimeWarning,
                stacklevel=2,
            )
        self.opener = build_opener(
            HTTPCookieProcessor(self.cookies),
            PrinterRedirectHandler(),
            printer_handler(host, self.ssl_context, mode=self.tls_policy.mode,
                            fingerprint=self.tls_policy.fingerprint_sha256),
        )

    def get(self, path: str, *, expect_json: bool = True) -> dict[str, object]:
        if path not in self.GET_PATHS:
            raise WebConnectionError(f"endpoint ไม่อยู่ใน read-only allowlist: {path}")
        raw = self._request(path, method="GET")
        if path == "index.html" and not expect_json:
            parser = _PublicCounterLinkParser()
            parser.feed(raw.decode("utf-8", errors="replace"))
            self.public_counter_advertised = parser.found and not parser.has_base
        return json.loads(raw) if expect_json else {}

    def get_bytes(self, path: str) -> bytes:
        if path not in self.GET_PATHS:
            raise WebConnectionError(f"endpoint ไม่อยู่ใน read-only allowlist: {path}")
        return self._request(path, method="GET")

    def prepare_admin_login(self) -> None:
        """Create the same read-only login context as the Web Connection UI."""
        self._diagnostic_mode = 'Admin'
        for path in ("spa_main.html", "spa_login.html", "login_ex.json", "top.xml"):
            self.get(path, expect_json=False)

    def prepare_legacy_admin_login(self) -> None:
        """Create the fixed browser context used by legacy Meter Admin login."""
        self._diagnostic_mode = 'Admin'
        for name, value in {
            "pf": "PC",
            "uatype": "NN",
            "vm": "Html",
            "lang": "En",
            "selno": "En",
            "usr": "",
            "srv": "",
            "access": "ASYS_COU",
            "param": "",
            # login_f.html calls setCookie('AS_COU') immediately before the
            # browser submits the legacy Administrator form.
            "adm": "AS_COU",
        }.items():
            self._set_session_cookie(name, value)
        # This is a fixed read-only entry route, not a caller-controlled URL.
        # Opening it first mirrors the firmware UI and prevents DirectAccessError.
        self._request("index.html?access=ASYS_COU", method="GET")
        self.get_bytes("login.xml")

    def prepare_meter_export(self, token: str) -> None:
        """Initialize the firmware's temporary Meter-export CustomID context."""
        # These client-side UI flags are normally created by Integrated_main.js.
        # The firmware expects the cookie names (including blank cou/adm) when
        # selecting the CustomID table for the Meter Count screen.
        for name, value in {
            "pf": "PC",
            "uatype": "NN",
            "vm": "Html",
            "lang": "En",
            "selno": "En",
            "menuType": "Admin",
            "sourcePage": "1",
            "loginState": "true",
            "webUI": "new",
            "cou": "",
            "adm": "",
        }.items():
            self._set_session_cookie(name, value)
        self.get("spa_000_002_IMP000.tmpl.html", expect_json=False)
        self.post_temporary_export(
            "api/AppReqSetCustomMessage/_000_002_IMP014",
            {"func": "PSL_AS_CLR_IMP", "h_token": token},
        )
        for path in (
            "api/AppReqGetCustomData/_000_002_IMP000",
            "spa_000_002_IMP003.tmpl.html",
            "a_system_impexp.json",
        ):
            self.get(path, expect_json=False)
        self.post_meter_export_telemetry()

    def _set_session_cookie(self, name: str, value: str) -> None:
        domain = urlsplit(self.base_url).hostname or ""
        self.cookies.set_cookie(
            Cookie(
                version=0,
                name=name,
                value=value,
                port=None,
                port_specified=False,
                domain=domain,
                domain_specified=False,
                domain_initial_dot=False,
                path="/wcd",
                path_specified=True,
                secure=True,
                expires=None,
                discard=True,
                comment=None,
                comment_url=None,
                rest={},
                rfc2109=False,
            )
        )

    def post_meter_export_telemetry(self) -> None:
        """Mirror the UI's fixed PcmLog initialization without accepting arbitrary calls."""
        self._request(
            self.METER_EXPORT_TELEMETRY_PATH,
            method="POST",
            data=b'{"WebApiKey":"PcmLog"}',
            content_type="application/x-www-form-urlencoded; charset=UTF-8",
        )

    def post_json(self, path: str, body: dict[str, object]) -> dict[str, object]:
        if path not in self.JSON_POST_PATHS or "AppReqSet" in path:
            raise WebConnectionError(f"endpoint ไม่อยู่ใน read-only allowlist: {path}")
        raw = self._request(
            path,
            method="POST",
            data=json.dumps(body, separators=(",", ":")).encode("utf-8"),
            content_type="application/json",
        )
        return json.loads(raw)

    def post_session_form(self, path: str, fields: dict[str, str]) -> bytes:
        if path not in self.SESSION_FORM_PATHS:
            raise WebConnectionError(f"endpoint ไม่อยู่ใน session allowlist: {path}")
        return self._request(
            path,
            method="POST",
            data=urlencode(fields).encode("utf-8"),
            content_type="application/x-www-form-urlencoded",
        )

    def post_temporary_export(self, path: str, body: dict[str, object]) -> dict[str, object]:
        expected_func = self.TEMP_EXPORT_FUNCTIONS.get(path)
        if expected_func is None or body.get("func") != expected_func:
            raise WebConnectionError(f"endpoint ไม่อยู่ใน temporary Meter export allowlist: {path}")
        if path.endswith("IMP014"):
            data = urlencode({key: str(value) for key, value in body.items()}).encode("utf-8")
        else:
            # Web Connection sends a raw JSON body with this legacy content type.
            data = json.dumps(body, separators=(",", ":")).encode("utf-8")
        raw = self._request(
            path,
            method="POST",
            data=data,
            content_type="application/x-www-form-urlencoded; charset=UTF-8",
        )
        if path.endswith("IMP014") and not raw.lstrip().startswith(b"{"):
            return {}
        return json.loads(raw)

    def post_export_progress(self, path: str) -> dict[str, object]:
        if path not in self.TEMP_PROGRESS_PATHS:
            raise WebConnectionError(f"progress endpoint ไม่ปลอดภัย: {path}")
        return json.loads(
            self._request(
                path,
                method="POST",
                data=b"",
                content_type="application/x-www-form-urlencoded",
            )
        )

    def download_temporary_export(self, path: str, fields: dict[str, str]) -> bytes:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", path) or ".." in path:
            raise WebConnectionError("temporary download endpoint ไม่ปลอดภัย")
        return self._request(
            path,
            method="POST",
            data=urlencode(fields).encode("utf-8"),
            content_type="application/x-www-form-urlencoded",
        )

    def _request(
        self, path: str, *, method: str, data: bytes | None = None,
        content_type: str | None = None,
    ) -> bytes:
        try:
            return self._request_impl(path, method=method, data=data, content_type=content_type)
        except Exception as error:
            # Retain route/method, never POST fields, cookies or response bodies.
            error.diagnostic_endpoint = f'{method} {self.base_url}/{path.split("?", 1)[0]}'
            error.diagnostic_mode = getattr(self, '_diagnostic_mode', 'User/Public')
            raise

    def _request_impl(
        self,
        path: str,
        *,
        method: str,
        data: bytes | None = None,
        content_type: str | None = None,
    ) -> bytes:
        headers = {} if content_type is None else {"Content-Type": content_type}
        request = Request(f"{self.base_url}/{path}", data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                return response.read()
        except HTTPError as err:
            if err.code == 404:
                raise WebConnectionUnsupportedError(
                    "Web Connection ตอบ HTTP 404: ไม่พบ Meter endpoint ที่เลือก"
                ) from err
            raise WebConnectionError(f"อ่าน Web Connection ไม่สำเร็จ: HTTP {err.code}") from err
        except URLError as err:
            if isinstance(err.reason, ssl.SSLCertVerificationError):
                raise WebConnectionCertificateError(
                    "certificate ของเครื่องพิมพ์ยังไม่ได้รับการยืนยัน"
                ) from err
            if isinstance(err.reason, ssl.SSLError):
                raise WebConnectionTlsError(
                    f"TLS ของเครื่องพิมพ์เชื่อมต่อไม่สำเร็จ: {type(err.reason).__name__}"
                ) from err
            raise WebConnectionError(f"อ่าน Web Connection ไม่สำเร็จ: {type(err.reason).__name__}") from err
        except ssl.SSLCertVerificationError as err:
            raise WebConnectionCertificateError(
                "certificate ของเครื่องพิมพ์ยังไม่ได้รับการยืนยัน"
            ) from err
        except ssl.SSLError as err:
            raise WebConnectionTlsError(
                f"TLS ของเครื่องพิมพ์เชื่อมต่อไม่สำเร็จ: {type(err).__name__}"
            ) from err
        except TimeoutError as err:
            raise WebConnectionError("อ่าน Web Connection ไม่สำเร็จ: Timeout") from err

    def clear(self) -> None:
        self.cookies.clear()


class WebConnectionCounterConnector:
    """Read public counter data from the bizhub Web Connection JSON API."""

    def __init__(
        self,
        *,
        timeout: float = 5.0,
        tls_policy: TlsPolicy | None = None,
        verify_tls: bool | None = None,
        session_factory=ReadOnlyWebConnectionSession,
        scheme: str = "https",
    ) -> None:
        self.timeout = timeout
        self.tls_policy = tls_policy or TlsPolicy(mode="system" if verify_tls is not False else "insecure")
        self.session_factory = session_factory
        if scheme not in {"http", "https"}:
            raise ValueError("Web Connection scheme ต้องเป็น http หรือ https")
        self.scheme = scheme

    def supported(self, model: str) -> bool:
        return "bizhub" in model.lower() or not model

    def collect(self, host: str) -> list[WebCounterValue]:
        return list(self.collect_result(host).counters)

    def collect_result(self, host: str) -> WebCounterCollection:
        session = self.session_factory(
            host,
            timeout=self.timeout,
            tls_policy=self.tls_policy,
            scheme=self.scheme,
        )
        try:
            session.get("index.html", expect_json=False)
            try:
                common = session.get("api/AppReqGetCustomData/_A-00-00001")
            except WebConnectionUnsupportedError:
                # No guessed model/path, scheme downgrade, login or settings writes.
                # Reuse this public session only if the entry page advertised the
                # existing allowlisted legacy endpoint, and require a valid Total.
                if getattr(session, "public_counter_advertised", False) is not True:
                    raise
                counters = LegacyWebConnectionCounterConnector.parse_xml(
                    session.get_bytes("system_counter.xml")
                )
                return WebCounterCollection(
                    tuple(counters), "web_connection_legacy_xml_public", WebAuthState.PUBLIC,
                    ("อ่าน Public Counter XML ที่หน้า Web Connection ระบุ หลัง JSON endpoint ตอบ 404",),
                )
            if _nested(common, "MFP.LoginMode") != "PublicUser":
                raise WebConnectionAuthenticationError(
                    "Web Connection ปิด PublicUser และต้องใช้ Administrator", diagnostic_code='admin_required'
                )
            counters = self.read_device_counters(session)
            return WebCounterCollection(tuple(counters), "web_connection_public", WebAuthState.PUBLIC)
        except json.JSONDecodeError as err:
            raise WebConnectionError("Web Connection คืน JSON ไม่ถูกต้อง") from err
        finally:
            session.clear()

    @classmethod
    def read_device_counters(cls, session):
        payload = session.post_json("api/AppReqGetCounterInfo/_Total", {"NetworkType": "NW1"})
        return cls._parse_total_payload(payload)

    @classmethod
    def _parse_total_payload(cls, payload: dict[str, object]) -> list[WebCounterValue]:
        mfp = payload.get("MFP", {})
        if not isinstance(mfp, dict) or _nested(mfp, "Result.ResultInfo") != "Ack":
            detail = mfp.get("ErrorDetails") if isinstance(mfp, dict) else None
            raise WebConnectionError(f"Web Connection counter ถูกปฏิเสธ: {detail or 'unknown response'}")
        info = mfp.get("UserCounterInfo")
        if not isinstance(info, dict):
            raise WebConnectionError("Web Connection ไม่คืน UserCounterInfo")
        return cls._parse_counter_info(info)

    @staticmethod
    def _parse_counter_info(
        info: dict[str, object],
        *,
        source_root: str = "MFP.UserCounterInfo",
        subject_type: str | None = None,
        subject_id: str | None = None,
        subject_name: str | None = None,
    ) -> list[WebCounterValue]:
        counters: list[WebCounterValue] = []

        def append_list(items: object, *, category: str, prefix: str, source: str) -> None:
            for item in _as_list(items):
                if "Type" not in item or "Count" not in item:
                    continue
                counter_type = str(item["Type"])
                raw_count = str(item["Count"])
                try:
                    count: int | float = int(raw_count)
                except ValueError:
                    count = float(raw_count)
                counters.append(
                    WebCounterValue(
                        canonical_field=f"{prefix}.{_snake(counter_type)}",
                        label=f"{category}: {counter_type}",
                        count=count,
                        category=category,
                        source_path=f"{source}[Type={counter_type}]",
                        subject_type=subject_type,
                        subject_id=subject_id,
                        subject_name=subject_name,
                        subject_name_source="counter" if subject_type and subject_name else None,
                    )
                )

        total = info.get("TotalCounterList", {})
        if isinstance(total, dict):
            append_list(
                total.get("TotalCounter", total.get("Counter")),
                category="Total",
                prefix="counter.total" if subject_type is None else f"counter.{subject_type}.total",
                source=f"{source_root}.TotalCounterList.Counter",
            )

        paper = info.get("PaperSheetCounter", {})
        if isinstance(paper, dict):
            for key, color in (
                ("BlackCounterList", "black"),
                ("FullColorCounterList", "full_color"),
                ("DoubleColorCounterList", "single_two_color"),
            ):
                group = paper.get(key, {})
                if not isinstance(group, dict):
                    continue
                item_key = key.removesuffix("List")
                append_list(
                    group.get(item_key, group.get("Counter")),
                    category=f"Paper size {color}",
                    prefix=f"counter.paper.{color}",
                    source=f"{source_root}.PaperSheetCounter.{key}.{item_key}",
                )

        for list_key, category, prefix in (
            ("CopyCounterList", "Copy", "counter.copy"),
            ("PrintCounterList", "Print", "counter.print"),
            ("ScanFaxCounterList", "Scan/Fax", "counter.scan_fax"),
        ):
            group = info.get(list_key, {})
            if isinstance(group, dict):
                subject_prefix = (
                    prefix if subject_type is None else prefix.replace("counter", f"counter.{subject_type}", 1)
                )
                append_list(
                    group.get(list_key.removesuffix("List"), group.get("Counter")),
                    category=category,
                    prefix=subject_prefix,
                    source=f"{source_root}.{list_key}.Counter",
                )
        return counters


def _xml_local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _xml_object(element: ET.Element) -> object:
    children = list(element)
    if not children:
        return (element.text or "").strip()
    grouped: dict[str, list[object]] = {}
    for child in children:
        grouped.setdefault(_xml_local_name(child.tag), []).append(_xml_object(child))
    return {key: values[0] if len(values) == 1 else values for key, values in grouped.items()}


class LegacyWebConnectionCounterConnector:
    """Read the legacy XML Meter endpoint used by confirmed Production Print models."""

    def __init__(
        self,
        *,
        timeout: float = 5.0,
        tls_policy: TlsPolicy | None = None,
        session_factory=ReadOnlyWebConnectionSession,
        scheme: str = "http",
    ) -> None:
        self.timeout = timeout
        self.tls_policy = tls_policy or TlsPolicy()
        self.session_factory = session_factory
        self.scheme = scheme

    def collect_result(self, host: str, *, scheme: str | None = None) -> WebCounterCollection:
        session = self.session_factory(
            host,
            timeout=self.timeout,
            tls_policy=self.tls_policy,
            scheme=scheme or self.scheme,
        )
        try:
            # Legacy Web Connection rejects a direct counter request until the
            # normal entry page has created its short-lived browser session.
            # This is read-only and mirrors opening Web Connection before the
            # Meter page; without it the device returns DirectAccessError even
            # when no other user is signed in.
            session.get_bytes("index.html")
            counters = self.parse_xml(session.get_bytes("system_counter.xml"))
            return WebCounterCollection(
                tuple(counters),
                "web_connection_legacy_xml_public",
                WebAuthState.PUBLIC,
            )
        finally:
            session.clear()

    @staticmethod
    def parse_xml(payload: bytes) -> list[WebCounterValue]:
        lowered = payload.decode("utf-8", errors="ignore").casefold()
        if "another user session" in lowered:
            raise WebConnectionSessionBusyError(
                "Web Connection session กำลังถูกใช้งาน; ยังไม่สรุปว่าเครื่อง offline หรือไม่รองรับ"
            )
        if "directaccesserror" in lowered:
            raise WebConnectionError(
                "Web Connection ปฏิเสธการเปิด Meter โดยตรง; ต้องเริ่ม Web session ก่อน"
            )
        if re.match(r"^[\s\ufeff]*(?:<!doctype\s+html\b|<html\b)", lowered):
            if re.search(r"""location\.replace\s*\(\s*['"]/wcd/index\.html\?access=""", lowered):
                error = WebConnectionError(
                    "Web Connection กลับไปหน้าเริ่มต้น ยังไม่ได้ยอดมิเตอร์ โปรดลองอีกครั้งภายหลัง"
                )
                error.diagnostic_code = "web_session_redirect"
                raise error
            error = WebConnectionError(
                "Web Connection ส่งหน้า HTML กลับมาแทนรายงาน XML จึงอ่านยอดรวมเครื่อง (aggregate Total Meter) ไม่ได้"
            )
            error.diagnostic_code = "response_invalid"
            raise error
        try:
            root = ET.fromstring(payload)
        except ET.ParseError as err:
            raise WebConnectionError("Legacy Web Connection คืน XML ไม่ถูกต้อง") from err
        candidates = [
            element
            for element in root.iter()
            if _xml_local_name(element.tag) in {"UserCounterInfo", "CounterInfo", "MeterCounterInfo"}
        ]
        # Some Production Print firmware omits the UserCounterInfo wrapper and
        # places aggregate counter lists directly below MFP.  Parse the wrapper
        # first when present, then bounded known alternatives and finally the
        # root.  Acceptance still requires aggregate Total Meter, so an
        # unrelated XML page cannot be mistaken for a valid counter response.
        candidates.append(root)
        for info_element in candidates:
            info = _xml_object(info_element)
            if not isinstance(info, dict):
                continue
            counters = WebConnectionCounterConnector._parse_counter_info(info)
            if any(counter.canonical_field == "counter.total.total" for counter in counters):
                return counters
        raise WebConnectionError("Legacy Web Connection ไม่คืน aggregate Total Meter")


class LegacyAuthenticatedWebConnectionCounterConnector(LegacyWebConnectionCounterConnector):
    """Use one bounded legacy Admin session, then always request logout and clear cookies."""

    def collect_with_credential(
        self,
        host: str,
        credential: AdminCredential,
        *,
        scheme: str = "https",
    ) -> WebCounterCollection:
        session = self.session_factory(
            host,
            timeout=self.timeout,
            tls_policy=self.tls_policy,
            scheme=scheme,
        )
        session_owned = False
        result: WebCounterCollection | None = None
        failure: Exception | None = None
        try:
            session.prepare_legacy_admin_login()
            login_response = session.post_session_form(
                "login.cgi",
                self._legacy_login_fields(credential),
            )
            self._raise_for_legacy_login_response(login_response)
            counters = self._parse_authenticated_xml(
                session.get_bytes("a_system_counter.xml")
            )
            # A valid aggregate counter response is the first unambiguous
            # proof that this connector owns the Administrator session.  Never
            # send a server-side logout for a rejected/busy/ambiguous session,
            # because some legacy firmware has only one global Admin session.
            session_owned = True
            result = WebCounterCollection(
                tuple(counters),
                "web_connection_legacy_xml_admin",
                WebAuthState.ADMIN,
            )
        except WebConnectionCertificateError as err:
            failure = err
        except WebConnectionTlsError as err:
            failure = err
        except WebConnectionSessionBusyError as err:
            failure = err
        except WebConnectionAuthenticationError as err:
            failure = err
        except WebConnectionError as err:
            # A counter endpoint, XML parser or network failure after login is
            # not evidence that the password was rejected.  Preserve the real
            # category so the Wizard never asks for a customer password when
            # the printer is merely busy or its counter page failed.
            failure = err
        finally:
            if session_owned:
                try:
                    session.post_session_form("a_user.cgi", {"func": "PSL_ACO_LGO", "h_token": ""})
                except WebConnectionError:
                    if failure is None:
                        failure = WebConnectionError("อ่าน Meter ได้แต่ logout legacy Admin session ไม่สำเร็จ")
                    else:
                        failure.add_note("Legacy Administrator logout request failed; local cookies were cleared")
            session.clear()
        if failure is not None:
            raise failure
        if result is None:  # pragma: no cover - defensive guard
            raise WebConnectionError("ไม่ได้ผลลัพธ์จาก legacy Administrator session")
        return result

    @staticmethod
    def _raise_for_legacy_login_response(payload: bytes) -> None:
        """Classify only explicit legacy login-page responses without retaining payloads."""

        if not payload:
            return
        lowered = payload.decode("utf-8", errors="ignore").casefold()
        if "another user session" in lowered:
            raise WebConnectionSessionBusyError(
                "Web Connection กำลังถูกใช้งาน กรุณา Logout หน้าเครื่องพิมพ์แล้วลองอีกครั้ง"
            )
        if "directaccesserror" in lowered:
            raise WebConnectionError(
                "Legacy Web Connection ไม่สร้าง Administrator context หลังเปิดหน้าล็อกอิน"
            )
        explicit_rejection = any(
            marker in lowered
            for marker in (
                "authentication failed",
                "incorrect password",
                "invalid password",
                "login failed",
                "password error",
            )
        )
        form_actions = [
            quoted or unquoted
            for quoted, unquoted in re.findall(
                r"<form\b[^>]*\baction\s*=\s*(?:['\"]([^'\"]+)['\"]|([^\s>]+))",
                lowered,
            )
        ]
        returned_login_form = (
            any(urlsplit(action).path.rsplit("/", 1)[-1] == "login.cgi" for action in form_actions)
            and re.search(
                r"<input\b[^>]*(?:type|name)\s*=\s*['\"]?password\b",
                lowered,
            )
            is not None
        )
        if explicit_rejection or returned_login_form:
            raise WebConnectionAuthenticationError(
                "Legacy Administrator ปฏิเสธการเข้าสู่ระบบ",
                diagnostic_code=('password_rejected' if any(marker in lowered for marker in ('incorrect password', 'invalid password', 'password error')) else 'auth_rejected'),
            )

    @classmethod
    def _parse_authenticated_xml(cls, payload: bytes) -> list[WebCounterValue]:
        """Parse Admin XML while keeping context errors separate from session contention."""

        lowered = payload.decode("utf-8", errors="ignore").casefold()
        if "another user session" in lowered:
            raise WebConnectionSessionBusyError(
                "Web Connection กำลังถูกใช้งาน กรุณา Logout หน้าเครื่องพิมพ์แล้วลองอีกครั้ง"
            )
        return cls.parse_xml(payload)

    @staticmethod
    def _legacy_login_fields(credential: AdminCredential) -> dict[str, str]:
        return {
            "func": "PSL_LP1_LOG",
            "AuthType": "MiddleServer",
            "TrackType": "",
            "ExtSvType": "0",
            "PswcForm": "HtmlFlash",
            "Mode": "",
            "publicuser": "",
            "username": "",
            "password": credential.password,
            "AuthorityType": "",
            "R_ADM": "AdminAdmin",
            "ExtServ": "0",
            "ViewMode": "",
            "BrowserMode": "",
            "Lang": "En",
            "trackname": "",
            "trackpassword": "",
        }


class AuthenticatedWebConnectionCounterConnector(WebConnectionCounterConnector):
    """Open one Administrator session, read counters, and always log out and clear cookies."""

    def __init__(self, *, read_user_registration: bool = False, read_track_registration: bool = False,
                 mono_950i_model: str = "", **kwargs) -> None:
        super().__init__(**kwargs)
        self.read_user_registration = read_user_registration
        self.read_track_registration = read_track_registration
        self.mono_950i_model = mono_950i_model

    def collect_with_credential(self, host: str, credential: AdminCredential) -> WebCounterCollection:
        session = self.session_factory(
            host,
            timeout=self.timeout,
            tls_policy=self.tls_policy,
            scheme=self.scheme,
        )
        login_attempted = False
        result: WebCounterCollection | None = None
        failure: Exception | None = None
        try:
            session.prepare_admin_login()
            common = session.get("api/AppReqGetCustomData/_A-00-00001")
            login_attempted = True
            session.post_session_form("login.cgi", self._login_fields(common, credential))
            common = session.get("api/AppReqGetCustomData/_A-00-00001")
            if _nested(common, "MFP.LoginMode") != "Admin":
                raise WebConnectionAuthenticationError(
                    "Administrator login ไม่สำเร็จ; แอปจะไม่ลองรหัสซ้ำอัตโนมัติเพื่อลดความเสี่ยง account lockout"
                )
            counters = self.read_device_counters(session)
            missing_exports: list[str] = []
            directory = {}
            attributed, warnings = self._collect_attributed(session, common, missing_exports, directory)
            counters.extend(attributed)
            schema_version = "komi.meter.reading.v1"
            if is_950i_model(self.mono_950i_model) and attributed:
                mapped, mapping_warnings, changed = self._map_mono_user_totals(session, counters, common)
                counters = mapped
                warnings.extend(mapping_warnings)
                if changed:
                    schema_version = MONO_950I_SCHEMA_VERSION
            result = WebCounterCollection(
                tuple(counters),
                "web_connection_admin_read_only",
                WebAuthState.ADMIN,
                tuple(warnings),
                schema_version=schema_version,
                missing_subject_exports=tuple(missing_exports),
                track_directory=tuple(directory.items()) if "Track" in missing_exports else (),
            )
        except Exception as err:
            failure = err
        finally:
            if login_attempted:
                try:
                    session.post_session_form("a_user.cgi", {"func": "PSL_ACO_LGO", "h_token": ""})
                except WebConnectionError:
                    if failure is None:
                        failure = WebConnectionError("อ่าน Meter ได้แต่ logout Administrator session ไม่สำเร็จ")
                    else:
                        failure.add_note("Administrator logout request failed; local cookies were cleared")
            session.clear()
        if failure is not None:
            raise failure
        if result is None:  # pragma: no cover - defensive guard
            raise WebConnectionError("ไม่ได้ผลลัพธ์จาก Administrator session")
        return result

    def _map_mono_user_totals(
        self, session: ReadOnlyWebConnectionSession, counters: list[WebCounterValue], common: dict[str, object],
    ) -> tuple[list[WebCounterValue], list[str], bool]:
        is_color = _nested(common, "MFP.isColor", None)
        if not (is_color is False or (type(is_color) is str and is_color == "False")):
            return counters, ["950i: ยังไม่ยืนยัน isColor=False; ไม่แทน Total ผู้ใช้ด้วย BW"], False
        try:
            template = session.get_bytes(MONO_950I_TEMPLATE_PATH)
            template_hash = hashlib.sha256(template).hexdigest()
            del template
        except (TypeError, ValueError, WebConnectionError) as error:
            return counters, [f"950i: ตรวจหลักฐาน Counter template ไม่สำเร็จ ({type(error).__name__}); คง Total ที่ยังไม่ยืนยัน"], False
        mapped = map_950i_user_totals(counters, model=self.mono_950i_model,
                                      is_color=is_color, template_sha256=template_hash)
        return list(mapped.counters), list(mapped.warnings), mapped.changed

    @staticmethod
    def _login_fields(common: dict[str, object], credential: AdminCredential) -> dict[str, str]:
        # Administrator is selected by R_ADM.  C450i firmware rejects later
        # Import/Export operations when the display account name is also sent
        # as username, even though the initial login appears successful.
        return {
            "func": "PSL_LP1_LOG",
            "AuthType": str(_nested(common, "MFP.AuthSetting.AuthMode.AuthType", "")),
            "TrackType": "",
            "ExtSvType": "0",
            "PswcForm": "",
            "Mode": "",
            "publicuser": "",
            "username": "",
            "password": credential.password,
            "AuthorityType": "",
            "R_ADM": "AdminAdmin",
            "ExtServ": "0",
            "ViewMode": "",
            "BrowserMode": "",
            "Lang": "",
            "trackname": "",
            "trackpassword": "",
        }

    def _collect_attributed(
        self,
        session: ReadOnlyWebConnectionSession,
        common: dict[str, object],
        missing_exports: list[str] | None = None,
        track_directory: dict[str, str] | None = None,
    ) -> tuple[list[WebCounterValue], list[str]]:
        counters: list[WebCounterValue] = []
        warnings: list[str] = []
        token = str(_nested(common, "MFP.Token", ""))
        raw_auth_type = _nested(common, "MFP.AuthSetting.AuthMode.AuthType", None)
        raw_track_type = _nested(common, "MFP.AuthSetting.TrackMode.TrackType", None)
        auth_type = str(raw_auth_type or "None")
        track_type = str(raw_track_type or "None")
        if auth_type not in {"", "None"}:
            endpoint = "api/AppReqGetAuthCounter"
            stage = "User counter metadata"
            try:
                max_user = self._bounded_max(_nested(common, "MFP.MaxUserNW2", 100))
                stage = "User counter request"
                payload = session.post_json(
                    endpoint,
                    {
                        "UserCounterListCondition": {
                            "UserType": "User",
                            "ObtainCondition": {"Type": "IndexList", "IndexRange": {"Start": 1, "End": max_user}},
                        },
                        "Token": token,
                    },
                )
                stage = "User counter response"
                user_counters = self._parse_attributed_payload(payload, "user")
                if self.read_user_registration and user_counters:
                    user_counters, identity_warnings = self._attach_registered_user_names(
                        session, user_counters, token=token, max_user=max_user, auth_type=auth_type,
                    )
                    warnings.extend(identity_warnings)
                counters.extend(user_counters)
                if not user_counters:
                    if missing_exports is not None:
                        missing_exports.append("User")
                    warnings.append(EMPTY_SUBJECT_DIRECTORY["User"])
            except (TypeError, ValueError, WebConnectionError) as error:
                if missing_exports is not None and (
                    isinstance(error, WebConnectionUnsupportedError)
                    or (stage == "User counter response" and isinstance(error, (TypeError, ValueError)))
                ):
                    missing_exports.append("User")
                warnings.append(self._attribution_warning(error, "User", endpoint, stage, auth_type))
        if track_type not in {"", "None"}:
            endpoint = "api/AppReqGetTrackCounterInfo"
            stage = "Account Track counter metadata"
            try:
                max_track = self._bounded_max(_nested(common, "MFP.MaxTrack", 100))
                registered = {}
                if (self.read_track_registration and token and track_type != "Password"
                        and auth_type != "DeviceAndExtServer"):
                    try:
                        registered = self._track_registration(session, token, max_track)
                        if track_directory is not None:
                            track_directory.update(registered)
                    except (TypeError, ValueError, WebConnectionError, OSError):
                        # A directory is optional. Do not persist the response, exception
                        # text, credentials or a previous read's names on failure.
                        warnings.append("Account Track Registration: อ่านทะเบียนไม่ได้ เก็บยอดตามรหัสจากเครื่อง")
                stage = "Account Track counter request"
                payload = session.post_json(
                    endpoint,
                    {
                        "TrackCounterListCondition": {
                            "TrackType": "Private",
                            "ObtainCondition": {"Type": "IndexList", "IndexRange": {"Start": 1, "End": max_track}},
                            "BackUp": "false",
                        },
                        "Token": token,
                    },
                )
                stage = "Account Track counter response"
                account_counters = self._parse_attributed_payload(payload, "account")
                if registered:
                    account_counters = self._attach_track_names(account_counters, registered)
                counters.extend(account_counters)
                if not account_counters:
                    if missing_exports is not None:
                        missing_exports.append("Track")
                    warnings.append(EMPTY_SUBJECT_DIRECTORY["Track"])
            except (TypeError, ValueError, WebConnectionError) as error:
                if missing_exports is not None and (
                    isinstance(error, WebConnectionUnsupportedError)
                    or (stage == "Account Track counter response" and isinstance(error, (TypeError, ValueError)))
                ):
                    missing_exports.append("Track")
                warnings.append(self._attribution_warning(error, "Account Track", endpoint, stage, track_type))
        if auth_type in {"", "None"} and track_type in {"", "None"}:
            if (isinstance(raw_auth_type, str) and raw_auth_type in {"", "None"}
                    and isinstance(raw_track_type, str) and raw_track_type in {"", "None"}):
                warnings.append(PUBLIC_USER_DISABLED_MARKER)
            else:
                warnings.append("อ่าน Total Meter สำเร็จ แต่ยังยืนยันสถานะ User Authentication และ Account Track ไม่ได้")
        return counters, warnings

    @staticmethod
    def _track_registration(session, token: str, max_track: int) -> dict[str, str]:
        """C450i Web Connection, Account Track Registration (003_002_TRA000).

        Request private entries in the UI's 50-slot ranges in the existing
        admin session. Only the explicit TrackID/TrackName pair may leave here.
        """
        names = {}
        for start in range(1, max_track + 1, 50):
            end = min(start + 49, max_track)
            payload = session.post_json("api/AppReqGetTrackSetting", {
                "TrackListCondition": {
                    "TrackType": "Private",
                    "ObtainCondition": {"Type": "IndexList", "IndexRange": {"Start": start, "End": end}},
                    "BackUp": "false",
                },
                "Token": token,
            })
            if _nested(payload, "MFP.Result.ResultInfo") != "Ack":
                raise ValueError("Unconfirmed registration response")
            listing = _nested(payload, "MFP.TrackList")
            if not isinstance(listing, dict):
                raise ValueError("Missing registration list")
            size = listing.get("ArraySize")
            rows = listing.get("Track", [])
            if isinstance(rows, dict):
                rows = [rows]
            if not isinstance(rows, list) or str(len(rows)) != str(size) or len(rows) > end - start + 1:
                raise ValueError("Invalid registration page")
            for row in rows:
                if not isinstance(row, dict) or row.get("TrackType", "Private") != "Private":
                    raise ValueError("Unexpected registration entry")
                raw, name = row.get("TrackID"), row.get("TrackName")
                sid = str(raw)
                if (type(raw) not in (str, int) or not re.fullmatch(r"[0-9]{1,12}", sid)
                        or not start <= int(sid) <= end or sid in names):
                    raise ValueError("Invalid or ambiguous registration ID")
                if (not isinstance(name, str) or not name.strip() or len(name) > 2048
                        or not name.isprintable()):
                    raise ValueError("Missing registration name")
                names[sid] = name.strip()
            if len(rows) < 50:
                break
        return names

    @staticmethod
    def _attach_track_names(counters, names):
        from .subject_identity import counter_name_is_placeholder

        # A concurrent rename or disagreement must not replace what the
        # counter endpoint actually returned. Never join by order or total.
        by_name = {}
        for sid, name in names.items():
            # Keep text exact, including leading zeroes. A malformed directory
            # is never resolved by the order of its entries.
            by_name[name] = sid if name not in by_name else None
        conflicts = set()
        for row in counters:
            if row.subject_type != "account" or not row.subject_id or counter_name_is_placeholder(row):
                continue
            if names.get(row.subject_id) != row.subject_name:
                conflicts.update((row.subject_id, by_name.get(row.subject_name)))
        result = []
        for row in counters:
            sid = row.subject_id or by_name.get(row.subject_name)
            if (row.subject_type == "account" and sid in names and sid not in conflicts
                    and by_name[names[sid]] == sid):
                row = replace(row, subject_id=sid, subject_name=names[sid], subject_name_source="registration")
            result.append(row)
        return result

    @staticmethod
    def _registered_user_names(payload: dict[str, object]) -> dict[str, str]:
        """Project only the directly paired identity fields; never retain auth settings."""
        if not isinstance(payload, dict) or not isinstance(payload.get("MFP"), dict):
            raise ValueError("User Registration response ไม่มี MFP object")
        if _nested(payload, "MFP.Result.ResultInfo") != "Ack":
            raise WebConnectionAttributionRejectedError("User Registration response ไม่ยืนยัน Ack")
        raw = _nested(payload, "MFP.AuthUserSettingList.AuthUserSetting", None)
        if isinstance(raw, dict):
            raw = [raw]
        if not isinstance(raw, list) or any(not isinstance(item, dict) for item in raw):
            raise ValueError("User Registration response ไม่มีรายการที่รองรับ")
        names: dict[str, str] = {}
        for item in raw:
            sid, name = item.get("AuthNo"), item.get("UserName")
            if (not isinstance(sid, str) or not re.fullmatch(r"[0-9]{1,12}", sid)
                    or not isinstance(name, str) or not name.strip()
                    or item.get("UserType") != "User"):
                raise ValueError("User Registration identity ไม่ครบหรือชนิดไม่ตรง")
            if sid in names:
                raise ValueError("User Registration มีเลขบัญชีซ้ำ; ไม่เลือกชื่อแทนกัน")
            names[sid] = name.strip()
        return names

    def _attach_registered_user_names(
        self, session: ReadOnlyWebConnectionSession, counters: list[WebCounterValue],
        *, token: str, max_user: int, auth_type: str,
    ) -> tuple[list[WebCounterValue], list[str]]:
        from .subject_identity import counter_name_is_placeholder

        needed = {str(item.subject_id) for item in counters
                  if item.subject_type == "user" and item.subject_id
                  and counter_name_is_placeholder(item)}
        if not needed:
            return counters, []
        if auth_type != "Device":
            return counters, ["User Registration: ยังไม่ยืนยันการจับคู่ชื่อใน AuthType นี้; คงเลขบัญชีจากเครื่อง"]
        if any(not re.fullmatch(r"[0-9]{1,12}", sid) or not 1 <= int(sid) <= max_user for sid in needed):
            return counters, ["User Registration: เลขบัญชีอยู่นอกช่วงที่ยืนยัน; คงเลขบัญชี ไม่เดาช่วงค้นหา"]
        start, end = min(map(int, needed)), max(map(int, needed))
        # This request/response shape is verified in the device's normal
        # User Registration UI and an authorized 950i/Device read. Only names
        # for already observed identities are used. No positional fallback,
        # authentication backup or persistent name cache is involved.
        endpoint = "api/AppReqGetUserAuthSetting"
        try:
            payload = session.post_json(endpoint, {
                "UserListCondition": {
                    "UserType": "User",
                    "ObtainCondition": {"Type": "IndexList", "IndexRange": {"Start": start, "End": end}},
                    "BackUp": "false",
                },
                "Token": token,
            })
            names = self._registered_user_names(payload)
            # Drop the full registration response promptly; it may contain
            # unrelated authentication fields that must not reach diagnostics.
            del payload
        except (TypeError, ValueError, WebConnectionError) as error:
            # Never log an exception message or response from a registration
            # request: retain only the safe error classification and endpoint.
            return counters, [
                "User Registration: อ่านคู่เลขบัญชี/ชื่อไม่สำเร็จ; คงเลขบัญชีจากเครื่อง "
                f"({type(error).__name__}; POST {endpoint})"
            ]
        conflicts = {str(item.subject_id) for item in counters
                     if item.subject_type == "user" and str(item.subject_id) in needed
                     and str(item.subject_id) in names
                     and not counter_name_is_placeholder(item)
                     and str(item.subject_name).strip() != names[str(item.subject_id)]}
        enriched = [replace(item, subject_name=names[str(item.subject_id)], subject_name_source="registration")
                    if item.subject_type == "user" and str(item.subject_id) in needed
                    and str(item.subject_id) in names and str(item.subject_id) not in conflicts
                    and counter_name_is_placeholder(item)
                    else item for item in counters]
        warnings = []
        if conflicts:
            warnings.append("User Registration: ชื่อบางเลขบัญชีขัดแย้งกับข้อมูล Counter; คงชื่อจาก Counter ไม่แก้ทับ")
        if needed - names.keys():
            warnings.append("User Registration: บางเลขบัญชีไม่มีชื่อที่ยืนยัน; คงเลขบัญชี ไม่ใช้ลำดับแถวแทน")
        return enriched, warnings

    @staticmethod
    def _attribution_warning(
        error: Exception, subject: str, endpoint: str, stage: str, auth_type: str,
    ) -> str:
        """Keep partial-read failures copyable without guessing firmware support."""
        from services.support_diagnostics import Diagnostic, diagnose

        if not getattr(error, "diagnostic_endpoint", ""):
            error.diagnostic_endpoint = f"POST {endpoint}"
        error.diagnostic_mode = "Admin"
        diagnostic = diagnose(error)
        if isinstance(error, (TypeError, ValueError)):
            # These values came from printer metadata/JSON, not user input.
            diagnostic = Diagnostic("response_invalid", diagnostic.evidence)
        mode_key = "AuthType" if subject == "User" else "TrackType"
        mode_value = auth_type if re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", auth_type) else "[non-code value]"
        diagnostic = Diagnostic(diagnostic.code, (*diagnostic.evidence, f"{mode_key}={mode_value}"))
        return (
            f"อ่าน Total Meter สำเร็จ แต่ข้อมูล {subject} counter ยังไม่พร้อม\n"
            + diagnostic.report(stage=stage, target=getattr(error, "diagnostic_endpoint", ""))
        )

    @staticmethod
    def _bounded_max(value: object) -> int:
        return max(1, min(int(value), 1000))

    @classmethod
    def _parse_attributed_payload(cls, payload: dict[str, object], subject_type: str) -> list[WebCounterValue]:
        if not isinstance(payload, dict) or not isinstance(payload.get("MFP"), dict):
            raise ValueError("Attribution response ไม่คืน MFP object")
        result_info = _nested(payload, "MFP.Result.ResultInfo")
        if result_info is not None and result_info != "Ack":
            # Record only a protocol code, never the response body or fields
            # that might contain credentials, tokens, or subject identities.
            result_code = (
                result_info if isinstance(result_info, str)
                and re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", result_info)
                else "[non-code result]"
            )
            raise WebConnectionAttributionRejectedError(
                f"Web Connection attribution counter ถูกปฏิเสธ: ResultInfo={result_code}"
            )
        list_key = "AuthCounterList" if subject_type == "user" else "TrackCounterList"
        item_key = "AuthCounter" if subject_type == "user" else "TrackCounter"
        items = _as_list(_nested(payload, f"MFP.{list_key}.{item_key}", []))
        counters: list[WebCounterValue] = []
        for item in items:
            if subject_type == "user":
                subject_id = str(item.get("AuthNo", ""))
                fields = ("UserName", "AuthUserName")
            else:
                subject_id = str(item["TrackID"]) if item.get("TrackID") is not None else ""
                fields = ("TrackName", "TrackInfo")
            # รับชื่อจากช่องชื่อเท่านั้น ค่า null หรือโครงสร้างข้อมูลไม่ใช่ชื่อ
            subject_name = next((str(item[k]).strip() for k in fields
                                 if type(item.get(k)) in (str, int) and str(item[k]).strip()), "")
            counters.extend(
                cls._parse_counter_info(
                    item,
                    source_root=f"MFP.{list_key}.{item_key}[{subject_id}]",
                    subject_type=subject_type,
                    subject_id=subject_id,
                    subject_name=subject_name,
                )
            )
        return counters
