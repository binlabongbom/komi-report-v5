"""เก็บ TXT แรกที่ปลอดภัยต่อเครื่อง/ชนิด/ชั่วโมง จากการดาวน์โหลดตามปกติเท่านั้น."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import unicodedata
import zipfile
from contextlib import closing, contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from komi_snmp_profiler.meter_export import decode_meter_text, observe_meter_downloads
from services.local_support_files import atomic_write, local_path
from services.shared_report_index import epoch_calendar

DEFAULT_DAYS = 60
MAX_EXPORT = 8 * 1024 * 1024
CACHE_LIMIT = 512 * 1024 * 1024
DISK_RESERVE = 1024**3
_FORMAT = "komi.meter-txt.v1"
_NAME = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}[+-]\d{4})-([0-9a-f]{32})-(User|Track)\.zip")
_PRIVATE = re.compile(
    r"password|passwd|pwd\b|รหัสผ่าน|パスワード|密码|密碼|passphrase|passcode|"
    r"session|cookie|credential|authorization|accesskey|apikey|token|secret|"
    r"bearer|privatekey|community|csrf|xsrf|soap|-----begin|"
    r"login|authkey|authenticationkey|(?:^|\b)(?:pin|otp)(?:$|\b)|https?:|<|>|\{|\}|"
    r"^http/|useragent:|content(?:length|type|disposition):|xauth|setcookie|"
    r"\b[a-z0-9+/=]{64,}\b", re.I,
)
_LOCK = threading.RLock()
_problems: dict[Path, str] = {}
log = logging.getLogger(__name__)


def _root(database):
    # แยกข้อมูลตามผู้ใช้ Windows และตำแหน่งฐาน ไม่มีการซิงก์ต้นฉบับไปยังสมาชิกอื่น
    home = Path(os.environ["LOCALAPPDATA"]) if os.name == "nt" else Path.home() / ".cache"
    identity = os.path.normcase(str(local_path(Path(database))))
    return local_path(home / ("KOMI-Meter-" + hashlib.sha256(identity.encode()).hexdigest()[:24]))


def _private_dir(root):
    if not root.exists():
        # Python 3.14 บน Windows ให้สิทธิ์เฉพาะผู้ใช้ปัจจุบันและผู้ดูแลเครื่องด้วยโหมดนี้
        root.mkdir(mode=0o700, exist_ok=True)
    return local_path(root)


def _notice(database, reason):
    key = Path(database)
    if _problems.get(key) != reason:
        _problems[key] = reason
        log.warning("Raw meter archive incomplete", extra={"event": "raw_cache_warning", "operation": reason})


def warning(database):
    return _problems.get(Path(database), "")


def retention_days(database):
    try:
        policy = local_path(_root(database) / "days.txt")
        if not policy.exists():
            return DEFAULT_DAYS
        raw = policy.read_bytes() if policy.stat().st_size <= 3 else b""
        if raw.isdigit() and 1 <= int(raw) <= 365:
            return int(raw)
        raise ValueError("invalid retention")
    except (ValueError, KeyError, OSError):
        _notice(database, "policy_unavailable")
        return None


def save_retention(database, days):
    if type(days) is not int or not 1 <= days <= 365:
        raise ValueError("invalid retention")
    with _LOCK:
        atomic_write(_private_dir(_root(database)) / "days.txt", str(days).encode("ascii"), replace=True)


def _name(when, serial, kind):
    device = hashlib.sha256(serial.strip().casefold().encode()).hexdigest()[:32]
    return f"{when:%Y-%m-%dT%H%z}-{device}-{kind}.zip"


def _unsafe(text):
    reduced = unicodedata.normalize("NFKC", text).casefold()
    if any(unicodedata.category(c) in {"Cc", "Cf"} and c not in "\t\r\n" for c in reduced):
        return True
    return bool(_PRIVATE.search(reduced) or _PRIVATE.search(re.sub(r"[ _.\-]+", "", reduced)))


def _identify(payload, kind, serial):
    """ตรวจส่วนหัวแยกจาก parser รายงาน เพื่อเก็บไฟล์ได้แม้รูปแบบตัวนับอ่านไม่ได้."""
    if kind not in ("User", "Track") or not isinstance(payload, bytes) or not 0 < len(payload) <= MAX_EXPORT:
        raise ValueError("invalid export")
    text, encoding = decode_meter_text(payload)
    if _unsafe(text):
        raise ValueError("sensitive export")
    identities = {"user", "user name"} if kind == "User" else {"account", "account name", "account track name"}
    for delimiter in ("\t", ",", ";"):
        reported = []
        for row in csv.reader(io.StringIO(text[:65536]), delimiter=delimiter):
            if len(row) < 2:
                continue
            title = row[0].strip().casefold().rstrip(".:")
            if title in {"serial no", "serial number"}:
                reported.extend(cell.strip().casefold() for cell in row[1:] if cell.strip())
            if title in identities and re.search(r"\b(total|counter|copy|print|printer|scan|fax|color)\b",
                                                " ".join(row[1:]), re.I):
                if reported and reported != [serial.strip().casefold()]:
                    raise ValueError("serial mismatch")
                return encoding
    raise ValueError("not a Meter Count table")


def _valid_device(slot, serial, model, host):
    return (type(slot) is int and 0 <= slot <= 2 and isinstance(serial, str)
            and re.fullmatch(r"[A-Za-z0-9._-]{1,100}", serial)
            and isinstance(host, str) and re.fullmatch(r"[A-Za-z0-9_.:\-]{1,253}", host)
            and isinstance(model, str) and len(model) <= 140 and model.isprintable()
            and not _unsafe(" ".join((host, serial, model))))


def _report_timestamp(database, slot, serial, at):
    # ปฏิทินเดียวกับรายงานของกลุ่ม อ่านเฉพาะฐานเดิมและไม่สร้างไฟล์ฐานใหม่
    with closing(sqlite3.connect(local_path(Path(database)).as_uri() + "?mode=ro", uri=True, timeout=0.3)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        row = db.execute("""SELECT e.document_json FROM slot_meter_heads h
                            LEFT JOIN slot_meter_epochs e ON e.id=h.epoch_id WHERE h.device_slot=?""",
                         (slot,)).fetchone()
        if row is None:
            return at.astimezone(), "local"
        epoch = json.loads(row[0])
        if epoch["document"]["baseline_event"]["payload"]["serial"].casefold() != serial.casefold():
            raise ValueError("meter identity changed")
        zone = epoch_calendar(db, epoch)
        if zone is None:
            raise ValueError("no calendar")
        return at.astimezone(zone), "group"


def _record(root, filename, *, content=True):
    if not _NAME.fullmatch(filename):
        raise ValueError("not a meter archive")
    target = local_path(root / filename)
    if target.stat().st_size > MAX_EXPORT + 65536:
        raise ValueError("large archive")
    with zipfile.ZipFile(target) as archive:
        entries = archive.infolist()
        if (len(entries) != 2 or entries[0].filename != "receipt.json" or entries[0].file_size > 4096
                or not 0 < entries[1].file_size <= MAX_EXPORT):
            raise ValueError("unrecognized archive")
        record = json.loads(archive.read(entries[0]))
        if (not isinstance(record, dict) or set(record) != {
                "format", "report_day", "calendar", "downloaded_at", "slot", "host", "serial", "model",
                "kind", "bytes", "encoding", "sha256"} or record["format"] != _FORMAT
                or record["calendar"] not in ("group", "local") or record["kind"] not in ("User", "Track")
                or type(record["slot"]) is not int or not _valid_device(
                    record["slot"] - 1, record["serial"], record["model"], record["host"])
                or record["bytes"] != entries[1].file_size
                or entries[1].filename != "Meter-" + record["kind"] + ".txt"):
            raise ValueError("invalid receipt")
        when = datetime.fromisoformat(record["downloaded_at"])
        if (when.tzinfo is None or when.date().isoformat() != record["report_day"]
                or filename != _name(when, record["serial"], record["kind"])):
            raise ValueError("invalid record time")
        if not content:
            return record, None
        data = archive.read(entries[1])
        if (hashlib.sha256(data).hexdigest() != record["sha256"]
                or _identify(data, record["kind"], record["serial"]) != record["encoding"]):
            raise ValueError("invalid meter TXT")
        return record, data


def load_record(database, filename):
    return _record(_root(database), filename)


def _own_entries(root):
    if root.exists():
        with os.scandir(root) as entries:
            for file in entries:
                if _NAME.fullmatch(file.name) and file.is_file(follow_symlinks=False):
                    yield file


def available(database, *, at=None, latest=False):
    """ส่งเฉพาะข้อมูลที่ใช้เลือกไฟล์ ไม่ส่งชื่อเครื่องหรือ Serial ในรายการหน้าจอ."""
    result = []
    try:
        root = _root(database)
        # อ่านสารบัญ ZIP เฉพาะรอบที่เลือก ไม่เปิดไฟล์หลายพันชุดย้อนหลัง 60 วัน
        candidates = {}
        for file in _own_entries(root):
            hour, identity, kind = _NAME.fullmatch(file.name).groups()
            if at is not None:
                try:
                    if not timedelta(0) <= at - datetime.fromisoformat(hour) < timedelta(hours=1):
                        continue
                except ValueError:
                    continue
            key = (identity, kind) if latest or at else file.name
            candidates[key] = max(candidates.get(key, ""), file.name)
        for name in candidates.values():
            try:
                receipt, _ = _record(root, name, content=False)
                result.append((name, {k: receipt[k] for k in (
                    "slot", "kind", "report_day", "downloaded_at", "bytes", "sha256")}))
            except Exception:
                _notice(database, "unreadable_cache")
    except Exception:
        _notice(database, "storage_unavailable")
    return sorted(result, key=lambda item: item[1]["downloaded_at"], reverse=True)


def maintain(database, *, now=None):
    """หมดอายุเมื่อพ้นจำนวนวันรายงานที่กำหนด ตรวจชนิดเนื้อหาและ SHA ก่อนลบทุกครั้ง."""
    try:
        with _LOCK:
            root = _root(database)
            days = retention_days(database)
            if not days or not root.exists():
                return
            at = now or datetime.now(UTC)
            for entry in _own_entries(root):
                try:
                    if date.fromisoformat(entry.name[:10]) > at.date() - timedelta(days=days - 1):
                        continue
                    file = root / entry.name
                    receipt, _ = _record(root, file.name, content=False)
                    when = datetime.fromisoformat(receipt["downloaded_at"])
                    if (at.astimezone(when.tzinfo).date() - when.date()).days < days:
                        continue
                    before = file.stat()
                    _record(root, file.name)
                    if local_path(file).stat() == before:
                        file.unlink()
                except Exception:
                    _notice(database, "cleanup_incomplete")
    except Exception:
        _notice(database, "storage_unavailable")


def _write(database, device, serial, model, kind, payload, at):
    if not _valid_device(device.slot, serial, model, device.host):
        raise ValueError("invalid scope")
    when, calendar = _report_timestamp(database, device.slot, serial, at)
    day = when.date().isoformat()
    name = _name(when, serial, kind)
    with _LOCK:
        root = _root(database)
        target = local_path(root / name)
        if target.exists():
            # ชั่วโมงนี้ได้ชุดแรกแล้ว ห้ามเขียนทับแม้เปิดโปรแกรมใหม่
            _record(root, name, content=False)
            return
        encoding = _identify(payload, kind, serial)
        metadata = dict(format=_FORMAT, report_day=day, calendar=calendar, downloaded_at=when.isoformat(),
                        slot=device.slot+1, host=device.host, serial=serial, model=model, kind=kind,
                        bytes=len(payload), encoding=encoding, sha256=hashlib.sha256(payload).hexdigest())
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("receipt.json", json.dumps(metadata, ensure_ascii=False).encode())
            archive.writestr(f"Meter-{kind}.txt", payload)
        blob = buf.getvalue()
        _private_dir(root)
        maintain(database, now=at)
        used = sum(file.stat(follow_symlinks=False).st_size for file in _own_entries(root))
        if used + len(blob) > CACHE_LIMIT or shutil.disk_usage(root).free - len(blob) < DISK_RESERVE:
            _notice(database, "insufficient_space")
            return
        try:
            atomic_write(target, blob)
        except FileExistsError:
            # มีการเปิดโปรแกรมครั้งที่สองระหว่างเขียน
            _record(root, name, content=False)


@contextmanager
def capture_downloads(database, device, serial, model):
    """รับ bytes ก่อน parse แต่เลื่อนการเขียนไปหลังจบ session และไม่เปลี่ยนผลอ่าน."""
    pending = {}

    def remember(kind, payload):
        if kind in ("User", "Track") and kind not in pending:
            if isinstance(payload, bytes) and 0 < len(payload) <= MAX_EXPORT:
                pending[kind] = (payload, datetime.now(UTC))
            else:
                _notice(database, "invalid_size")

    try:
        with observe_meter_downloads(remember):
            yield
    finally:
        for kind, (payload, at) in pending.items():
            try:
                _write(database, device, serial, model or "", kind, payload, at)
            except (ValueError, csv.Error):
                _notice(database, "unsupported_or_sensitive")
            except Exception:
                _notice(database, "storage_unavailable")
