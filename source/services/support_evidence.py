"""หลักฐานที่ทีมช่วยเหลืออ่านได้โดยไม่ใช้สิทธิ์หรือข้อมูลเข้าสู่ระบบของเครื่องต้นทาง."""
from __future__ import annotations

import json
import math
import re
import sqlite3
import time
import unicodedata
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from services.support_diagnostics import safe_text
from services.web_observations import MAX_EVENT_BYTES, validate_event

# ตัดทั้งบรรทัดเมื่อพบชื่อช่องลับ เพราะค่าอาจมีช่องว่างหรือเป็นข้อความหลายส่วน
_PRIVATE = re.compile(
    r"(?i)password|passwd|passphrase|passcode|รหัสผ่าน|รหัสโรงงาน|รหัสแอดมิน|"
    r"authorization|bearer\b|cookie|credentials?|client[_ -]?secret|user[_ -]?name\s*[:=]|"
    r"private[_ -]?key|access[_ -]?key|api[_ -]?key|community|token|secret|"
    r"session[_ -]?(?:id|key)|\b(?:pwd|pin|otp|auth)\s*[:=]|\bbasic\s+[a-z0-9+/=]+|"
    r"\b(?:https?|ftp)://|\b(?:gh[pousr]_|github_pat_|sk-)[a-z0-9_-]+|"
    r"[a-z0-9+/=_-]{45,}|(?<!\d)\d{12,}(?!\d)"
)
_SETTING_LIMITS = {
    "snmp_interval_minutes": (1, 1440), "web_interval_minutes": (1, 1440),
    "peak_web_interval_minutes": (1, 1440), "log_retention_days": (1, 365),
    "billing_day": (1, 31), "autostart_enabled": (0, 1), "web_service_enabled": (0, 1),
}
_RANGE = timedelta(minutes=30)
_STATUS = {"online", "offline", "unknown", "pending", "error", "failed", "disabled"}


def redact(value: str) -> str:
    # NFKC แยกสระอำออกเป็นสองตัว ใช้ตรวจชื่อฟิลด์ลับเท่านั้นเพื่อรักษาข้อความไทยในภาพ
    text = str(value).replace("\x00", "").strip()
    normalized = unicodedata.normalize("NFKC", text).upper()
    if "-----BEGIN" in normalized or "-----END" in normalized:
        return "[removed]"
    output = []
    continued = False
    for line in text.splitlines():
        probe = unicodedata.normalize("NFKC", line)
        sensitive = bool(_PRIVATE.search(probe) or safe_text(probe) != probe or safe_text(line) != line)
        output.append("[removed]" if continued or sensitive else line)
        continued = bool((sensitive and probe.rstrip().endswith((":", "="))) or (continued and not probe.strip()))
    return "\n".join(output)


def label(text: str, limit: int = 100) -> str | None:
    if not isinstance(text, str) or not 0 < len(text) <= limit or not text.isprintable():
        return None
    return text if redact(text) == text and not any(ch in text for ch in "<>{}=") else None


def stamp(value):
    if not isinstance(value, str) or len(value) > 50:
        return None
    try:
        when = datetime.fromisoformat(value)
        if when.tzinfo is not None:
            return when
    except ValueError:
        pass
    return None


def within(when, target):
    return when is not None and abs(when - target) <= _RANGE


def numeric(value):
    return type(value) in (int, float) and 0 <= value <= 10**12 and math.isfinite(value)


def _counter(row, aliases, slot):
    get = row.get if isinstance(row, dict) else lambda key: getattr(row, key, None)
    field, value, kind = get("canonical_field"), get("count"), get("subject_type")
    if not (isinstance(field, str) and re.fullmatch(r"counter(?:\.[a-z0-9_]{1,40}){2,7}", field)
            and not _PRIVATE.search(field) and numeric(value) and kind in ("user", "account", "", None)):
        return None
    result = {"field": field, "value": value}
    if kind:
        # ใช้เลขลำดับเฉพาะ ZIP นี้ ไม่ส่งชื่อผู้ใช้ ID ดั้งเดิม หรือชื่อเครื่องพิมพ์
        key = (slot, kind, get("subject_id"))
        result["subject"] = kind
        if isinstance(key[-1], str) and key[-1]:
            result["alias"] = aliases.setdefault(key, len(aliases) + 1)
    return result


@contextmanager
def consistent_copy(path: Path, cancelled):
    """อ่านชุดเดียวกันแม้ฐานใช้ WAL ไม่วางฐานเต็มไว้ในโฟลเดอร์ชั่วคราว."""
    deadline = time.monotonic() + 30

    def check(*_):
        if cancelled.is_set() or time.monotonic() > deadline:
            raise TimeoutError("snapshot")

    with closing(sqlite3.connect(":memory:")) as snapshot:
        snapshot.execute("PRAGMA temp_store=MEMORY")
        snapshot.execute("PRAGMA trusted_schema=OFF")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as reader:
            reader.execute("PRAGMA query_only=ON")
            reader.execute("PRAGMA trusted_schema=OFF")
            if reader.execute("PRAGMA page_count").fetchone()[0] * reader.execute(
                    "PRAGMA page_size").fetchone()[0] > 256 * 1024 * 1024:
                raise OverflowError("snapshot limit")
            reader.backup(snapshot, pages=128, progress=check, sleep=0.05)
        snapshot.execute("PRAGMA query_only=ON")
        snapshot.set_progress_handler(lambda: int(cancelled.is_set() or time.monotonic() > deadline), 5000)
        if snapshot.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise sqlite3.DatabaseError("snapshot")
        yield snapshot


def context(db, identifiers):
    info = {"settings": {}, "devices": []}
    for key, value in db.execute("SELECT key,value FROM settings WHERE key IN ("
                                 + ",".join("?" for _ in _SETTING_LIMITS) + ")", tuple(_SETTING_LIMITS)):
        low, high = _SETTING_LIMITS[key]
        if re.fullmatch(r"[0-9]{1,4}", str(value)) and low <= int(value) <= high:
            info["settings"][key] = int(value)
    for slot, model, enabled, status in db.execute(
            "SELECT slot,model,enabled,connection_status FROM devices ORDER BY slot"):
        if slot in range(3):
            info["devices"].append({"slot": slot + 1, "model": label(model), "enabled": bool(enabled),
                                    "status": status if status in _STATUS else "unknown"})
    if identifiers:
        data = db.execute("SELECT company_name,installation_id FROM v52_runtime_state WHERE singleton_id=1").fetchone()
        for index, key in enumerate(("company_name", "installation_id")):
            value = data[index] if data else None
            if not value:
                row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
                value = row[0] if row else None
            info[key] = label(value)
    return info


def web_and_ram(db, snapshots, at, nearest, missing):
    """ข้อมูลที่แปลงแล้วเท่านั้น ไม่บันทึก response, request, ชื่อ หรือ session."""
    normalized, aliases = [], {}
    for slot in range(3):
        identity = db.execute("""SELECT d.serial,h.epoch_id FROM devices d
                              LEFT JOIN slot_meter_heads h ON h.device_slot=d.slot WHERE d.slot=?""",
                              (slot,)).fetchone()
        if not identity or not identity[0]:
            if slot in snapshots and snapshots[slot]:
                missing.append(f"ram/{slot+1}/unknown_device")
            continue
        serial, epoch = identity
        base = """SELECT event_id,observed_at,document_json,device_serial
                  FROM web_observations WHERE device_slot=? AND archive_id IS NULL
                  AND length(document_json)<=? AND device_serial=?"""
        args = (slot, MAX_EVENT_BYTES, serial)
        selected = []
        if nearest:
            selected = db.execute(base + """ AND abs(julianday(observed_at)-julianday(?))<=0.5/24
                ORDER BY abs(julianday(observed_at)-julianday(?)), sequence DESC LIMIT 3""",
                                  (*args, at.isoformat(), at.isoformat())).fetchall()
        selection = "incident_window" if selected else "latest_available"
        if not selected:
            selected = db.execute(base + " ORDER BY julianday(observed_at) DESC,sequence DESC LIMIT 1", args)
        for event_id, observed, document, sn in selected:
            try:
                event = json.loads(document)
                validate_event(event)
                payload = event["payload"]
                if epoch and payload.get("meter_epoch_id") != epoch:
                    raise ValueError("different meter epoch")
                if (event_id, slot, observed, sn) != (
                        event["id"], payload["slot"], payload["observed_at"], payload["serial"]):
                    raise ValueError("mismatch")
                reading = payload["reading"]
                records = [_counter(row, aliases, slot) for row in reading["counters"]]
                counters = [r for r in records if r]
                if not counters:
                    raise ValueError("no supported counters")
                normalized.append(dict(source="web_observations", slot=slot + 1, selection=selection,
                                       observed_at=stamp(observed).isoformat(), event_id=event_id,
                                       collected_at=stamp(reading["collected_at"]).isoformat(),
                                       counters=counters, omitted=len(records)-len(counters)))
            except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
                missing.append(f"web/{slot+1}/invalid_or_unsupported")
        ram = snapshots.get(slot)
        if not ram:
            continue
        collected = stamp(ram.collected_at)
        if (not collected or slot != ram.device_slot or serial != ram.serial
                or (epoch and ram.epoch_id != epoch)):
            missing.append(f"ram/{slot+1}/unknown_time_or_device")
            continue
        rows = (*ram.web_rows, *ram.subject_rows)
        counters = [record for row in rows[:20000] if (record := _counter(row, aliases, slot))]
        if counters:
            normalized.append(dict(source="runtime_snapshots", slot=slot + 1,
                                   selection="incident_window" if nearest and within(collected, at) else "latest_available",
                                   collected_at=collected.isoformat(), counters=counters, omitted=len(rows)-len(counters)))
        else:
            missing.append(f"ram/{slot+1}/no_supported_counters")
    for source in ("web_observations", "runtime_snapshots"):
        if not any(row["source"] == source for row in normalized):
            missing.append(source + "/unavailable")
    return normalized


def _date(when):
    parsed = stamp(when)
    return parsed.isoformat() if parsed else None


def snapshot_bytes(db, metadata, target):
    """สร้างฐานวิเคราะห์ใหม่จากคอลัมน์ที่อนุญาต ไม่ serialize สำเนาต้นทางแม้ลบช่องลับแล้ว."""
    with closing(sqlite3.connect(":memory:")) as clean:
        clean.executescript("""
            CREATE TABLE settings(key TEXT PRIMARY KEY,value INTEGER);
            CREATE TABLE devices(slot INTEGER PRIMARY KEY,model TEXT,enabled INTEGER,connection_status TEXT);
            CREATE TABLE daily_raw_counter_records(
                device_slot INTEGER,record_date TEXT,canonical_field TEXT,opening_value REAL,closing_value REAL,
                delta_value REAL,reset_count INTEGER,sample_count INTEGER,first_success TEXT,last_success TEXT,
                incomplete INTEGER);
        """)
        clean.executemany("INSERT INTO settings VALUES (?,?)", metadata["settings"].items())
        clean.executemany("INSERT INTO devices VALUES (?,?,?,?)", (
            (d["slot"], d["model"], int(d["enabled"]), d["status"]) for d in metadata["devices"]))
        # รวมเฉพาะตัวนับของเครื่อง ไม่คัดลอกข้อมูลส่วนบุคคลหรือ JSON ที่อาจมีข้อมูลยืนยันตัวตน
        days = [(target.date() + timedelta(days=i)).isoformat() for i in (-1, 0, 1)]
        rows = db.execute("""SELECT device_slot,record_date,canonical_field,opening_value,closing_value,
                          delta_value,reset_count,sample_count,first_success,last_success,incomplete
                          FROM daily_raw_counter_records r WHERE record_date IN (?,?,?) AND subject_type=''
                          AND EXISTS(SELECT 1 FROM devices d WHERE d.slot=r.device_slot AND
                              d.serial<>'' AND d.serial=r.device_serial_snapshot)
                          ORDER BY record_date,device_slot,canonical_field LIMIT 10001""", days)
        limited = False
        count = 0
        for i, (slot, day, field, *values) in enumerate(rows):
            if i == 10000:
                limited = True
                break
            if (slot in range(3) and _counter({"canonical_field": field, "count": 0}, {}, slot)
                    and all(numeric(n) for n in values[:5]) and values[-1] in (0, 1)):
                clean.execute("INSERT INTO daily_raw_counter_records VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                              (slot + 1, day, field, *values[:5], _date(values[5]), _date(values[6]), values[7]))
                count += 1
            else:
                limited = True
        clean.commit()
        if clean.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise sqlite3.DatabaseError("invalid projection")
        return clean.serialize(), limited, count
