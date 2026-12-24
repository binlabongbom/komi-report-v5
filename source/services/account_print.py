"""Cumulative Account Track snapshots for manual reads in the V5.3 database."""
from __future__ import annotations

import csv
import io
import json
import math
import re
import sqlite3
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from database import _open, get_db_path, read_only_connection
from i18n import tr
from komi_snmp_profiler.connectors import TlsPolicy, WebConnectionError
from komi_snmp_profiler.credential_store import CredentialStoreError
from komi_snmp_profiler.meter_export import MeterCountExportConnector, MeterExportTable, report_serial
from komi_snmp_profiler.models import MeterReading, WebAuthState
from services.counter_evidence import require_consistent_counters
from services.maintenance_admission import require_writer_admission
from services.runtime_snapshots import RuntimeCounterRow
from services.side_by_side import require_owned_database
from services.slot_epoch_store import SlotEpochStore
from services.snmp_probe import SnmpProbeError


def verify_report_serial(table: MeterExportTable, expected: str) -> None:
    reported = report_serial(table)
    if reported.casefold() != expected.strip().casefold():
        raise ValueError(tr("Serial ไม่ตรงกัน · ใน V5.3 {expected} · ในรายงาน {reported}",
                            "Serial mismatch · V5.3 {expected} · report {reported}").format(
                                expected=expected, reported=reported))


def print_counts(table: MeterExportTable) -> dict[str, int]:
    """Resolve the three actual column headings, including merged header cells."""
    if table.kind != "Track":
        raise ValueError("Account Track export required")
    rows = csv.reader(io.StringIO(table.raw_text), delimiter=table.delimiter)
    for row in rows:
        headings = [cell.strip().lstrip("\ufeff").casefold() for cell in row]
        if headings.count("account name") == 1:
            break
    else:
        raise ValueError("Account Name header missing")

    account = headings.index("account name")
    sections, fields = next(rows, []), next(rows, [])
    major = section = ""
    matches = []
    for i, (heading, subheading, column_label) in enumerate(zip(headings, sections, fields, strict=False)):
        if heading:
            major, section = heading, ""
        if subheading.strip():
            section = subheading.strip().casefold()
        if (major, section, column_label.strip().casefold()) == ("printer", "total", "total"):
            matches.append(i)
    if len(matches) != 1:
        raise ValueError("Expected one Printer / Total / Total column")

    column = matches[0]
    counts = {}
    for row in rows:
        if not any(cell.strip() for cell in row):
            continue
        if len(row) <= max(account, column):
            raise ValueError("Incomplete Account Track row")
        name, value = row[account].strip(), row[column].strip()
        if not name or name in counts:
            raise ValueError("Missing or duplicate account name")
        if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", value):
            raise ValueError("Invalid or missing Print counter")
        counts[name] = int(value.replace(",", ""))
    if not counts:
        raise ValueError("No Account Track rows")
    return counts


def _meter_epoch(path, device):
    with closing(read_only_connection(require_owned_database(path))) as db:
        return SlotEpochStore._head(db, device.slot)


def read_web_and_account_print(device, credential_store, path):
    if not (device.serial or "").strip():
        raise ValueError(tr("กรุณาระบุ Serial ของเครื่องใน V5.3 ก่อนซิงค์",
                            "Set the printer serial number in V5.3 before syncing."))
    credential = credential_store.load(device.host)
    if credential is None:
        raise WebConnectionError("กรุณาตั้งรหัส Administrator สำหรับเครื่องนี้ใน V5.3")
    policy = TlsPolicy(mode=device.tls_mode, fingerprint_sha256=device.tls_fingerprint)
    epoch = _meter_epoch(path, device)
    from services.raw_meter_archive import capture_downloads
    with capture_downloads(path, device, device.serial, getattr(device, "model", "")):
        table, counters = MeterCountExportConnector(tls_policy=policy).collect_track_and_web(device.host, credential)
    verify_report_serial(table, device.serial)
    counts = print_counts(table)
    if any(c.subject_type is not None or not math.isfinite(c.count) or c.count < 0 for c in counters):
        raise ValueError(tr("ตัวนับ Web ระดับเครื่องไม่ถูกต้อง", "Invalid device Web counters."))
    if not any(c.canonical_field == "counter.total.total" for c in counters):
        raise ValueError(tr("ไม่พบยอดรวม Web ของเครื่อง", "Missing device Web total."))
    web = MeterReading.create(device.host, list(counters), "web_connection_admin_read_only", WebAuthState.ADMIN)
    require_consistent_counters(web)
    return web, counts, epoch, dict(table.track_print)


@dataclass
class PrinterCardReading:
    epoch: str | None
    web: MeterReading | None = None
    counts: dict[str, int] | None = None
    track_print: dict[str, int] | None = None
    status: dict | None = None
    status_at: str = ""
    notes: list[str] = field(default_factory=list)


def read_printer_card(device, credential_store, path, probe, preferred_oid):
    reading = PrinterCardReading(_meter_epoch(path, device))
    try:
        web, counts, web_epoch, reading.track_print = read_web_and_account_print(device, credential_store, path)
    except (WebConnectionError, CredentialStoreError, ValueError, OSError) as exc:
        reading.notes.append(f"Web / Account Track · {exc}")
    else:
        if web_epoch != reading.epoch:
            raise ValueError(tr("รอบมิเตอร์เปลี่ยนระหว่างซิงค์", "Meter epoch changed during sync."))
        reading.web, reading.counts = web, counts

    try:
        result = probe.read(device.host, preferred_oid=preferred_oid)
    except (SnmpProbeError, OSError):
        reading.notes.append(tr("อ่าน SNMP รอบนี้ไม่ได้", "SNMP unavailable this reading"))
    else:
        if not result.serial.strip() or result.serial.strip().casefold() != device.serial.strip().casefold():
            reading.notes.append(tr("ยืนยัน Serial จาก SNMP ไม่ได้", "SNMP serial could not be verified"))
        else:
            reading.status_at = datetime.now(UTC).isoformat()
            toner = dict(result.toner)
            paper = [tray.to_cache() for tray in result.paper_trays]
            reading.status = dict(total=result.total, toner=toner, paper=paper, alerts=list(result.paper_alerts))
            missing = [key for key in "CYMK" if key not in toner]
            if missing:
                reading.notes.append(tr("ไม่มีค่าหมึก ", "Toner levels unavailable for ") + ", ".join(missing))
            if not paper:
                reading.notes.append(tr("ไม่พบข้อมูลถาดกระดาษ", "Paper tray data unavailable"))
    return reading


def save_snapshot(path, device, stamp, counts, *, web=None, epoch=None, status=None, status_at=None, track_print=None):
    """Check the still-selected device and commit the complete validated report once."""
    if require_owned_database(path) != require_owned_database(get_db_path()):
        raise ValueError("The selected V5.3 database has changed")
    require_writer_admission(path)
    with _open() as db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute(
            "SELECT host, serial, model, credential_ref, tls_mode, tls_fingerprint, enabled "
            "FROM devices WHERE slot=?", (device.slot,),
        ).fetchone()
        expected = (device.host, device.serial, device.model, device.credential_ref,
                    device.tls_mode, device.tls_fingerprint, 1)
        if current is None or tuple(current) != expected:
            raise ValueError("Printer configuration changed during the read")
        if ((web is not None or status is not None) and SlotEpochStore._head(db, device.slot) != epoch
                or web is not None and (web.host != device.host or web.collected_at != stamp)):
            raise ValueError(tr("เครื่องหรือรอบมิเตอร์เปลี่ยนระหว่างซิงค์", "Printer or meter epoch changed during sync."))
        if status is not None:
            db.execute(
                "INSERT INTO synced_printer_status (slot, host, serial, epoch_id, observed_at, status_json) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(slot, host, serial) DO UPDATE SET "
                "epoch_id=excluded.epoch_id, observed_at=excluded.observed_at, status_json=excluded.status_json "
                "WHERE synced_printer_status.epoch_id IS NOT excluded.epoch_id "
                "OR excluded.observed_at >= synced_printer_status.observed_at",
                (device.slot, device.host, device.serial, epoch, status_at,
                 json.dumps(status, ensure_ascii=False, allow_nan=False)),
            )
        if counts is None:
            return
        payload = json.dumps(counts, ensure_ascii=False, separators=(",", ":"))
        web_json = json.dumps(web.to_dict()["counters"], ensure_ascii=False, allow_nan=False) if web is not None else None
        db.execute(
            "INSERT INTO account_print_snapshots (slot, host, serial, observed_at, counts_json, web_json, web_epoch_id, track_print_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (device.slot, device.host, device.serial, stamp, payload, web_json, epoch,
                                                  json.dumps(track_print) if track_print else None),
        )


@dataclass
class _CardRead:
    path: Path
    connection: sqlite3.Connection | None = None


_card_read = ContextVar("card_read", default=None)


@contextmanager
def card_read_scope(path):
    """Share one lazy read-only snapshot for the current device refresh only."""
    scope = _CardRead(Path(path).absolute())
    token = _card_read.set(scope)
    try:
        yield
    finally:
        _card_read.reset(token)
        if scope.connection is not None:
            scope.connection.close()


@contextmanager
def _card_connection(path):
    scope = _card_read.get()
    if scope is None or Path(path).absolute() != scope.path:
        with closing(read_only_connection(require_owned_database(path))) as connection:
            yield connection
        return
    if scope.connection is None:
        connection = read_only_connection(require_owned_database(path))
        try:
            connection.execute("BEGIN")
        except Exception:
            connection.close()
            raise
        scope.connection = connection
    yield scope.connection


def latest_print_report(path, device, *, period=None):
    date_clause = "AND date(observed_at, 'localtime') BETWEEN ? AND ? " if period else ""
    with _card_connection(path) as db:
        row = db.execute(
            "SELECT observed_at, counts_json, track_print_json FROM account_print_snapshots "
            "WHERE slot=? AND host=? AND serial=? AND web_epoch_id IS "
            "(SELECT epoch_id FROM slot_meter_heads WHERE device_slot=?) " + date_clause + "ORDER BY observed_at DESC LIMIT 1",
            (device.slot, device.host, device.serial, device.slot, *(period or ())),
        ).fetchone()
    return (row[0], json.loads(row[1]), json.loads(row[2]) if row[2] else {}) if row else None


def latest_synced_status(path, device):
    with _card_connection(path) as db:
        row = db.execute(
            "SELECT observed_at, status_json FROM synced_printer_status WHERE slot=? AND host=? AND serial=? "
            "AND epoch_id IS (SELECT epoch_id FROM slot_meter_heads WHERE device_slot=?)",
            (device.slot, device.host, device.serial, device.slot),
        ).fetchone()
    return (row[0], json.loads(row[1])) if row else None


def latest_synced_web(path, device):
    with _card_connection(path) as db:
        row = db.execute(
            "SELECT observed_at, web_json FROM account_print_snapshots "
            "WHERE slot=? AND host=? AND serial=? AND web_json IS NOT NULL "
            "AND web_epoch_id IS (SELECT epoch_id FROM slot_meter_heads WHERE device_slot=?) "
            "ORDER BY observed_at DESC LIMIT 1", (device.slot, device.host, device.serial, device.slot),
        ).fetchone()
    if row is None:
        return None
    counters = tuple(RuntimeCounterRow(c["canonical_field"], c["label"], c["count"], c["source_path"])
                     for c in json.loads(row[1]))
    return row[0], counters


def snapshot_times(path, device):
    with closing(read_only_connection(require_owned_database(path))) as db:
        return [row[0] for row in db.execute(
            "SELECT observed_at FROM account_print_snapshots "
            "WHERE slot=? AND host=? AND serial=? ORDER BY observed_at DESC",
            (device.slot, device.host, device.serial),
        )]


def latest_account_print(path, device):
    with closing(read_only_connection(require_owned_database(path))) as db:
        row = db.execute(
            "SELECT observed_at, counts_json FROM account_print_snapshots "
            "WHERE slot=? AND host=? AND serial=? ORDER BY observed_at DESC LIMIT 1",
            (device.slot, device.host, device.serial),
        ).fetchone()
    return (row[0], json.loads(row[1])) if row else None


def load_snapshot_with_previous(path, device, stamp):
    """Fetch a selected observation and its immediate predecessor in one SQLite read."""
    with closing(read_only_connection(require_owned_database(path))) as db:
        rows = db.execute(
            "SELECT observed_at, counts_json FROM account_print_snapshots "
            "WHERE slot=? AND host=? AND serial=? AND observed_at<=? "
            "ORDER BY observed_at DESC LIMIT 2", (device.slot, device.host, device.serial, stamp),
        ).fetchall()
    if not rows or rows[0][0] != stamp:
        return {}, None
    previous = json.loads(rows[1][1]) if len(rows) == 2 else None
    return json.loads(rows[0][1]), previous


def load_snapshot(path, device, stamp):
    counts, _previous = load_snapshot_with_previous(path, device, stamp)
    return counts
