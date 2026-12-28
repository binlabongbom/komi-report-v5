from __future__ import annotations

import csv
import io
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from itertools import chain
from typing import Literal

from .connectors import (
    AuthenticatedWebConnectionCounterConnector,
    ReadOnlyWebConnectionSession,
    TlsPolicy,
    WebConnectionAuthenticationError,
    WebConnectionError,
    _nested,
)
from .credential_store import AdminCredential, CredentialStore
from .models import WebCounterValue

MeterExportKind = Literal["User", "Track"]

# ส่งเฉพาะไฟล์ที่ดาวน์โหลดเสร็จในงานอ่านนี้ ไม่ส่ง session หรือข้อมูลที่ใช้ร้องขอ
_download_sink = ContextVar("komi_meter_download_sink", default=None)


@contextmanager
def observe_meter_downloads(sink):
    token = _download_sink.set(sink)
    try:
        yield
    finally:
        _download_sink.reset(token)


@dataclass(frozen=True)
class MeterExportTable:
    kind: MeterExportKind
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    raw_text: str
    encoding: str
    delimiter: str
    track_print: tuple[tuple[str, int], ...] = ()


def decode_meter_text(payload: bytes) -> tuple[str, str]:
    text = ""
    encoding = ""
    # Some firmware omits the UTF-16 BOM. Its ASCII metadata then decodes as
    # valid UTF-8 containing NULs, so recognize the wide header first.
    encodings = ("utf-8-sig", "cp932", "shift_jis")
    if payload.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ("utf-16",)
    elif re.match(rb"(?:[\x20-\x7e]\x00){3}", payload):
        encodings = ("utf-16-le",)
    elif re.match(rb"(?:\x00[\x20-\x7e]){3}", payload):
        encodings = ("utf-16-be",)
    for candidate in encodings:
        try:
            text = payload.decode(candidate)
            encoding = candidate
            break
        except UnicodeError:
            continue
    if not encoding:
        text = payload.decode("latin-1")
        encoding = "latin-1"
    return text, encoding


def parse_meter_export(payload: bytes, kind: MeterExportKind) -> MeterExportTable:
    """Decode and parse a firmware-dependent Meter Count export without writing it to disk."""
    text, encoding = decode_meter_text(payload)
    if not text.strip():
        raise WebConnectionError("Meter Count export ไม่มีข้อมูล")

    sample = text[:8192]
    # Metadata, grouped headings and data rows need not have equal widths.
    # Prefer the labelled heading when csv.Sniffer cannot use a regular shape.
    for delimiter in ("\t", ",", ";"):
        if any(len(row) > 1 and row[0].strip().casefold() in {"user name", "account name", "account track name"}
               for row in csv.reader(io.StringIO(sample), delimiter=delimiter)):
            break
    else:
        try:
            delimiter = csv.Sniffer().sniff(sample, delimiters="\t,;").delimiter
        except csv.Error:
            delimiter = "\t"
    parsed = [tuple(cell.strip() for cell in row) for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    parsed = [row for row in parsed if any(row)]
    if not parsed:
        raise WebConnectionError("Meter Count export ไม่มีแถวข้อมูล")

    width = max(len(row) for row in parsed)
    first = parsed[0]
    columns = tuple(
        first[index] if index < len(first) and first[index] else f"Column {index + 1}"
        for index in range(width)
    )
    rows = tuple(tuple(row[index] if index < len(row) else "" for index in range(width)) for row in parsed[1:])
    return MeterExportTable(kind, columns, rows, text, encoding, delimiter)


def subject_name_map(table: MeterExportTable) -> dict[str, str]:
    """จับคู่ชื่อกับ ID ที่ระบุในแถวเดียวกันเท่านั้น ลำดับแถวอาจเปลี่ยนได้"""

    rows = (table.columns, *table.rows)
    expected_headings = {"user name", "user"} if table.kind == "User" else {"account name", "account track name", "account"}
    id_labels = {"user id", "auth no", "authno"} if table.kind == "User" else {"account id", "track id", "trackid"}
    for header_index, header in enumerate(rows):
        name_columns = [i for i, cell in enumerate(header) if cell.strip().casefold() in expected_headings]
        id_columns = [i for i, cell in enumerate(header) if cell.strip().casefold() in id_labels]
        if name_columns and id_columns:
            break
    else:
        return {}
    if len(name_columns) != 1 or len(id_columns) != 1:
        return {}
    name_column, id_column = name_columns[0], id_columns[0]
    names: dict[str, str] = {}
    for row in rows[header_index + 1 :]:
        name = row[name_column].strip() if name_column < len(row) else ""
        sid = row[id_column].strip() if id_column < len(row) else ""
        if not name and not sid:
            continue
        if not name or not sid or sid in names:
            return {}
        names[sid] = name
    return names


def report_serial(table: MeterExportTable) -> str:
    """Only metadata before the identity heading can identify the printer."""
    serial = ""
    for row in csv.reader(io.StringIO(table.raw_text), delimiter=table.delimiter):
        cells = [cell.strip().lstrip("\ufeff") for cell in row]
        if any(cell.casefold() in {"user name", "account name", "account track name"} for cell in cells):
            break
        if not cells or cells[0].casefold().rstrip(".:") not in {"serial no", "serial number"}:
            continue
        values = [cell for cell in cells[1:] if cell]
        if serial or len(values) != 1:
            raise ValueError("Ambiguous Serial metadata in meter export")
        serial = values[0]
    if not serial:
        raise ValueError("Serial missing from meter export")
    return serial


def subject_export_counters(table: MeterExportTable, expected_serial: str) -> list[WebCounterValue]:
    """Read explicitly labelled cumulative counters; never use row position as an ID."""
    if report_serial(table).casefold() != expected_serial.strip().casefold():
        raise ValueError("Meter export Serial mismatch")
    user = table.kind == "User"
    kind = "user" if user else "account"
    name_labels = {"user name"} if user else {"account name", "account track name"}
    id_labels = {"user id", "auth no", "authno"} if user else {"account id", "track id", "trackid"}
    rows = iter((table.columns, *table.rows))
    for header in rows:
        if header[0].strip().casefold() in name_labels:
            break
    else:
        raise ValueError("Missing subject name heading")
    subheaders = []
    for first in rows:
        if first[0].strip():
            break
        if len(subheaders) == 2 or any(cell.strip().isdigit() for cell in first):
            raise ValueError("Unexpected subject export header or missing subject name")
        subheaders.append(first)
    else:
        raise ValueError("Empty subject export")

    columns = {}
    id_column = None
    major = section = ""
    flat_fields = {
        "print": "print.total", "printer": "print.total", "print total": "print.total",
        "printer total": "print.total", "copy": "copy.total", "copy total": "copy.total",
        "scan": "scan_fax.scan_total", "scans": "scan_fax.scan_total", "scan total": "scan_fax.scan_total",
    }
    for i, cell in enumerate(header):
        heading = cell.strip().casefold()
        if heading:
            major, section = heading, ""
        if heading in id_labels:
            if id_column is not None:
                raise ValueError("Ambiguous subject ID heading")
            id_column = i
        sub = subheaders[0][i].strip().casefold() if subheaders else ""
        leaf = subheaders[1][i].strip().casefold() if len(subheaders) == 2 else ""
        if sub:
            section = sub
        field = None
        grouped_total = section == "total" and (leaf == "total" or (len(subheaders) == 1 and sub == "total"))
        if major in {"total counter", "total"} and (grouped_total or (heading and not section and not leaf)):
            field = "total.total"
        elif major in {"printer", "print", "copy"} and grouped_total:
            field = "copy.total" if major == "copy" else "print.total"
        # C450i repeats "Scans" under both Total and Large Size. Only the
        # cumulative total is comparable with the device counter.
        elif major in {"scan / fax", "scan/fax"} and (
                (section in {"", "total"} and leaf == "scans")
                or (len(subheaders) == 1 and sub == "scans")):
            field = "scan_fax.scan_total"
        elif not subheaders:
            field = flat_fields.get(heading)
        if field:
            if field in columns:
                raise ValueError("Ambiguous cumulative counter heading")
            columns[field] = i
    if not columns:
        raise ValueError("No supported cumulative counter headings")

    counters = []
    names, ids = set(), set()
    for row in chain((first,), rows):
        name = row[0].strip()
        sid = row[id_column].strip() if id_column is not None else None
        if not name or len(name) > 2048 or (id_column is None and name.casefold() in names):
            raise ValueError("Missing or ambiguous subject name")
        if id_column is not None and (not sid or len(sid) > 2048 or sid in ids):
            raise ValueError("Missing or duplicate subject ID")
        names.add(name.casefold())
        ids.add(sid)
        for field, index in columns.items():
            value = row[index].strip()
            if value.casefold() in {"", "-", "—", "n/a"}:
                continue
            if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", value):
                raise ValueError("Invalid subject export counter")
            count = int(value.replace(",", ""))
            if count > 2**63 - 1:
                raise ValueError("Subject counter exceeds the supported range")
            counters.append(WebCounterValue(f"counter.{kind}.{field}", field, count, table.kind,
                f"Meter Count export/{table.kind}/{field}", subject_type=kind, subject_id=sid,
                subject_name=name, subject_name_source="export"))
    if not counters:
        raise ValueError("No measured subject counters in meter export")
    return counters


class MeterCountExportConnector:
    """Download the Web Connection Meter Count PC export into memory and always clean its session."""

    def __init__(
        self,
        *,
        timeout: float = 8.0,
        tls_policy: TlsPolicy | None = None,
        verify_tls: bool | None = None,
        max_polls: int = 30,
        session_factory=ReadOnlyWebConnectionSession,
    ) -> None:
        self.timeout = timeout
        self.tls_policy = tls_policy or TlsPolicy(mode="system" if verify_tls is not False else "insecure")
        self.max_polls = max_polls
        self.session_factory = session_factory

    def collect(self, host: str, credential: AdminCredential, kind: MeterExportKind) -> MeterExportTable:
        table, _ = self._collect(host, credential, kind, read_web=False)
        return table

    def collect_track_and_web(self, host: str, credential: AdminCredential):
        return self._collect(host, credential, "Track", read_web=True)

    def _collect(self, host: str, credential: AdminCredential, kind: MeterExportKind, *,
                 read_web: bool) -> tuple[MeterExportTable, tuple[WebCounterValue, ...]]:
        if kind not in {"User", "Track"}:
            raise ValueError("Meter export kind ไม่ถูกต้อง")
        session = self.session_factory(host, timeout=self.timeout, tls_policy=self.tls_policy)
        login_attempted = False
        export_started = False
        token = ""
        failure: Exception | None = None
        table: MeterExportTable | None = None
        device_counters = ()
        track_print = ()
        try:
            session.prepare_admin_login()
            common = session.get("api/AppReqGetCustomData/_A-00-00001")
            login_attempted = True
            session.post_session_form(
                "login.cgi",
                AuthenticatedWebConnectionCounterConnector._login_fields(common, credential),
            )
            common = session.get("api/AppReqGetCustomData/_A-00-00001")
            if _nested(common, "MFP.LoginMode") != "Admin":
                raise WebConnectionAuthenticationError("Administrator login ไม่สำเร็จ; ไม่ลองรหัสซ้ำอัตโนมัติ")
            self._ensure_feature(common, kind)
            if read_web:
                device_counters = tuple(AuthenticatedWebConnectionCounterConnector.read_device_counters(session))
                track_print = self._track_print(session, common)
            token = str(_nested(common, "MFP.Token", ""))
            session.prepare_meter_export(token)
            export_started = True
            status = session.post_temporary_export(
                "api/AppReqSetCustomMessage/_000_002_IMP003",
                {
                    "h_token": token,
                    "func": "PSL_AS_CNL_EXP",
                    "AS_CNL_R_SEL": kind,
                    "AS_CL_R_EX": "on",
                    "SMB_H_CHOOSE_TYPE": "",
                    "SMB_H_HOST_NAME": "",
                    "SMB_H_USER_NAME": "",
                    "SMB_H_FILE_PATH": "",
                    "SMB_H_FILE_TITLE": "",
                },
            )
            ready = self._wait_until_ready(session, status)
            download_path = str(_nested(ready, "MFP.UserCgiName", ""))
            payload = session.download_temporary_export(
                download_path,
                {
                    "func": str(_nested(ready, "MFP.CgiName", "")),
                    "h_token": token,
                    "cginame1": str(_nested(ready, "MFP.UserCgiNameNormal", "")),
                    "cginame2": download_path,
                    "H_BAK": "0",
                    "H_TAB": "",
                    "H_DLV": str(_nested(ready, "MFP.CustomParam", "")),
                },
            )
            sink = _download_sink.get()
            if sink is not None:
                try:
                    sink(kind, payload)
                except Exception:
                    # งานวินิจฉัยล้มเหลวต้องไม่ข้ามการ parse, cleanup หรือ logout
                    pass
            table = replace(parse_meter_export(payload, kind), track_print=track_print)
        except Exception as err:
            failure = err
        finally:
            if export_started:
                try:
                    session.post_temporary_export(
                        "api/AppReqSetCustomMessage/_000_002_IMP014",
                        {"func": "PSL_AS_CLR_IMP", "h_token": token},
                    )
                except (WebConnectionError, ValueError):
                    if failure is None:
                        failure = WebConnectionError("รับ Meter export แล้ว แต่ล้าง temporary export ไม่สำเร็จ")
                    else:
                        failure.add_note("temporary Meter export cleanup failed")
            if login_attempted:
                try:
                    session.post_session_form("a_user.cgi", {"func": "PSL_ACO_LGO", "h_token": ""})
                except WebConnectionError:
                    if failure is None:
                        failure = WebConnectionError("รับ Meter export แล้ว แต่ logout ไม่สำเร็จ")
                    else:
                        failure.add_note("Administrator logout failed")
            session.clear()
        if failure is not None:
            raise failure
        if table is None:  # pragma: no cover - defensive guard
            raise WebConnectionError("ไม่ได้รับ Meter Count export")
        return table, device_counters

    @staticmethod
    def _track_print(session, common):
        """Read each private TrackID together with its explicit Printer Total in this session."""
        try:
            limit = AuthenticatedWebConnectionCounterConnector._bounded_max(_nested(common, "MFP.MaxTrack", 100))
            payload = session.post_json("api/AppReqGetTrackCounterInfo", {"TrackCounterListCondition": {
                "TrackType": "Private", "ObtainCondition": {"Type": "IndexList", "IndexRange": {"Start": 1, "End": limit}},
                "BackUp": "false"}, "Token": _nested(common, "MFP.Token", "")})
            counters = AuthenticatedWebConnectionCounterConnector._parse_attributed_payload(payload, "account")
        except (WebConnectionError, ValueError, TypeError):
            return ()
        values = {}
        for counter in counters:
            if counter.canonical_field != "counter.account.print.total":
                continue
            sid = counter.subject_id
            if not sid or not sid.isdecimal() or sid in values or type(counter.count) is not int or counter.count < 0:
                return ()
            values[sid] = counter.count
        return tuple(values.items())

    @staticmethod
    def _ensure_feature(common: dict[str, object], kind: MeterExportKind) -> None:
        path = "MFP.AuthSetting.AuthMode.AuthType" if kind == "User" else "MFP.AuthSetting.TrackMode.TrackType"
        if str(_nested(common, path, "None")) in {"", "None"}:
            label = "User Authentication" if kind == "User" else "Account Track"
            raise WebConnectionError(f"เครื่องนี้ยังไม่ได้เปิด {label}")

    def _wait_until_ready(
        self,
        session: ReadOnlyWebConnectionSession,
        status: dict[str, object],
    ) -> dict[str, object]:
        for _attempt in range(self.max_polls + 1):
            if self._is_ready(status):
                return status
            result_info = _nested(status, "Result.ResultInfo")
            if result_info is None:
                result_info = _nested(status, "MFP.Result.ResultInfo")
            if result_info not in {None, "", "Ack"}:
                raise WebConnectionError(f"เครื่องปฏิเสธ Meter export: {result_info}")
            redirect = str(_nested(status, "MFP.RedirectUrl", ""))
            if redirect not in ReadOnlyWebConnectionSession.TEMP_PROGRESS_PATHS:
                raise WebConnectionError("เครื่องไม่คืนสถานะ Meter export ที่รองรับ")
            interval_ms = min(max(int(_nested(status, "MFP.Interval", 0)), 0), 2000)
            if interval_ms:
                time.sleep(interval_ms / 1000)
            status = session.post_export_progress(redirect)
        raise WebConnectionError("Meter Count export ใช้เวลานานเกินกำหนด")

    @staticmethod
    def _is_ready(status: dict[str, object]) -> bool:
        items = _nested(status, "MFP.Message.Item", [])
        if isinstance(items, dict):
            items = [items]
        return isinstance(items, list) and any(
            isinstance(item, dict) and item.get("#text") == "ReadyToDownload" for item in items
        )


class MeterExportReader:
    def __init__(
        self,
        credential_store: CredentialStore,
        *,
        connector: MeterCountExportConnector | None = None,
    ) -> None:
        self.credential_store = credential_store
        self.connector = connector or MeterCountExportConnector()

    def read(self, host: str, kind: MeterExportKind) -> MeterExportTable:
        credential = self.credential_store.load(host)
        if credential is None:
            raise WebConnectionError("ไม่พบ Administrator credential")
        return self.connector.collect(host, credential, kind)
