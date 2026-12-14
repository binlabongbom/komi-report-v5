"""Local audit trail. Reading a day never polls a printer or posts a charge."""
from __future__ import annotations

import json
import logging
import sqlite3
import zlib
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path

from database import _open, get_db_path, report_read_checkpoint
from services.sync_schedule import build_daily_timeline, schedule_policy
from services.timeline_gaps import Gap, find_gaps, minute_of_day
from services.web_observations import WebObservationStore, validate_event

log = logging.getLogger(__name__)
PLAN_KEYS = ("sync_schedule_windows", "work_start", "work_end", "snmp_interval_minutes",
             "web_interval_minutes", "peak_web_interval_minutes")
SETTINGS = {
    **dict.fromkeys(PLAN_KEYS, "schedule"),
    "shared_setup": "setup", "price_history": "pricing", "billing_day": "billing",
    "pricing_mode": "pricing", "waste_paper_pct": "waste", "web_service_enabled": "network",
    "close_to_tray": "preferences", "log_retention_days": "preferences",
    "autostart_enabled": "autostart", "ui_language": "language", "v52_registration_mode": "registration",
    "db_path": "storage",
}
KINDS = {
    "snmp": "snmp", "snmp_error": "snmp", "web": "web", "web_error": "web",
    "user": "user", "db_error": "db", "db_snapshot": "db", "db_web": "db",
    "db_day": "db", "db_ledger": "db", "minimize": "window", "tray": "window",
    "restore": "window", "open": "app", "close": "app", "handoff": "app",
    "web_access": "settings", "password": "settings", "parser": "settings",
    **dict.fromkeys(SETTINGS.values(), "settings"),
}


def record_event(kind, device=None, *, at=None, amount=None, path=None):
    """Only fixed event types and numeric evidence. Never store responses or errors."""
    try:
        if kind not in KINDS and kind != "web_due":
            raise ValueError("Unknown activity")
        stamp = (at or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="microseconds")
        active_path = get_db_path().resolve()
        if path is not None and Path(path).resolve() != active_path:
            return
        # Do not contend with collection, or create a new file during shutdown.
        with closing(sqlite3.connect(active_path.as_uri() + "?mode=rw", uri=True, timeout=0.2)) as db, db:
            db.execute("INSERT INTO activity_timeline(at_utc,kind,slot,serial,printer,amount) VALUES(?,?,?,?,?,?)",
                       (stamp, kind, getattr(device, "slot", None), getattr(device, "serial", ""),
                        getattr(device, "name", ""), None if amount is None else int(amount)))
    except (sqlite3.Error, OSError, ValueError, TypeError, OverflowError):
        log.warning("Timeline event unavailable (%s)", kind)


@dataclass(frozen=True)
class Mark:
    at: datetime
    kind: str
    slot: int | None = None
    serial: str = ""
    printer: str = ""
    amount: int | None = None
    reference: str = ""

    @property
    def lane(self):
        return KINDS[self.kind]

    @property
    def minute(self):
        return self.at.hour * 60 + self.at.minute + self.at.second / 60 + self.at.microsecond / 60_000_000

    @property
    def identity(self):
        return None if self.slot is None else (self.slot, self.serial)


@dataclass(frozen=True)
class Band:
    start: float
    end: float
    mode: str
    snmp: str
    web: str
    snmp_minutes: int = 0
    periodic_web_minutes: int = 0


@dataclass(frozen=True)
class AuditDay:
    day: date
    devices: dict
    bands: tuple[Band, ...]
    marks: tuple[Mark, ...]
    incomplete: bool = False
    first_capture: datetime | None = None
    gaps: tuple[Gap, ...] = ()


def _local(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone()


def _bands(day, active, edits):
    """Undo later changes, clipping each plan at the instant the next one took effect."""
    end = 1440
    result = []
    for stamp, key, previous in [*sorted(edits, key=lambda row: row[0], reverse=True), (None, None, None)]:
        start = (min(1440, (stamp.replace(tzinfo=None) - datetime.combine(day, time())).total_seconds() / 60)
                 if stamp else 0)
        if start < end:
            policy = schedule_policy(active.get)
            rows = build_daily_timeline(policy, snmp_minutes=max(1, int(active.get("snmp_interval_minutes") or 5)),
                                        now=datetime.combine(day, time()))
            result.extend(Band(max(start, r.start_minute), min(end, r.end_minute), r.mode, r.snmp, r.web,
                               r.snmp_minutes, r.periodic_web_minutes)
                          for r in rows if r.end_minute > start and r.start_minute < end)
        if key:
            if previous is None:
                active.pop(key, None)
            else:
                active[key] = previous
        end = start
    return tuple(sorted(result, key=lambda band: band.start))


@lru_cache(maxsize=2048)
def _summary(path, event_id):
    # Cache only small validated summaries, never account names or full reports.
    with _open(commit=False) as db:
        raw, archive = db.execute("SELECT document_json,archive_id FROM web_observations WHERE event_id=?",
                                  (event_id,)).fetchone()
    event = json.loads(WebObservationStore(path)._document(event_id, raw, archive))
    validate_event(event)
    if event["id"] != event_id:
        raise ValueError("Mismatched evidence")
    payload = event["payload"]
    rows = payload["reading"]["counters"]
    users = {(c["subject_type"], c["subject_id"] or c["subject_name"]) for c in rows if c["subject_type"]}
    return (payload["printer_name"], sum(c["subject_type"] is None for c in rows), len(users))


def load_day(day: date, *, now=None) -> AuditDay:
    now = (now or datetime.now()).astimezone()
    midnight = datetime.combine(day, time()).astimezone()
    tomorrow = datetime.combine(day + timedelta(days=1), time()).astimezone()
    bounds = tuple(t.astimezone(UTC).isoformat() for t in (midnight, tomorrow))
    marks, devices, edits = {}, {}, []
    enabled, events, saved, fleet_edits = {}, {}, {}, []
    incomplete = False

    def add(mark):
        if mark.at.date() != day:
            return
        # A read and its durable observation refer to the same instant. DB
        # writes use their own commit evidence and may fall on a different day.
        reference = mark.reference if mark.lane == "db" else ""
        marks[mark.at, mark.kind, mark.identity, reference] = mark
        if mark.identity is not None:
            devices.setdefault(mark.identity, mark.printer or mark.serial or f"#{mark.slot + 1}")

    with _open(commit=False) as db:
        first = db.execute("SELECT min(at_utc) FROM activity_timeline").fetchone()[0]
        for slot, serial, name, active_device in db.execute("SELECT slot,serial,name,enabled FROM devices ORDER BY slot"):
            devices[slot, serial] = name
            if active_device:
                enabled[slot, serial] = name
        # Carry the previous poll across midnight and allow a just-due reply
        # to cross into tomorrow. Only selected-day marks are displayed.
        history_bounds = ((midnight.astimezone(UTC) - timedelta(days=1)).isoformat(),
                          (tomorrow.astimezone(UTC) + timedelta(minutes=1)).isoformat())
        for at, kind, slot, serial, name, amount in db.execute(
                "SELECT at_utc,kind,slot,serial,printer,amount FROM activity_timeline "
                "WHERE at_utc>=? AND at_utc<? ORDER BY at_utc", history_bounds):
            instant = _local(at)
            if kind in ("snmp", "web", "user", "web_due"):
                evidence = events.setdefault((slot, serial), {})
                evidence.setdefault(kind, []).append(minute_of_day(day, instant))
                if kind in ("web", "user") and instant.date() == day:
                    evidence.setdefault("readings", {})[instant] = name
            if kind in KINDS:
                add(Mark(instant, kind, slot, serial, name, amount))
        active = dict(db.execute("SELECT key,value FROM settings WHERE key IN (?,?,?,?,?,?)", PLAN_KEYS))
        for key, stamp, old, old_fleet in db.execute(
                "SELECT config_key,changed_at,CASE WHEN config_key IN (?,?,?,?,?,?) THEN old_value "
                "WHEN (config_key='shared_setup' OR config_key LIKE 'peer_setup_review:%') AND json_valid(old_value) "
                "THEN json_extract(old_value,'$.settings') END, "
                "CASE WHEN (config_key='shared_setup' OR config_key LIKE 'peer_setup_review:%') AND json_valid(old_value) "
                "THEN json_extract(old_value,'$.devices') END "
                "FROM config_log WHERE changed_at >= ? ORDER BY id DESC",
                (*PLAN_KEYS, (day - timedelta(days=1)).isoformat())):
            if not key or not stamp:
                continue
            kind = SETTINGS.get(key)
            if key.startswith(("price_", "multiplier_")):
                kind = "pricing"
            elif key.startswith(("peer_setup_review:", "machine_name_", "machine_type_")):
                kind = "setup"
            elif key.startswith("parser_"):
                kind = "parser"
            if not kind:
                continue  # e.g. shared_billing receipts are not setting edits
            try:
                at = _local(stamp)
            except ValueError:
                incomplete = True
                continue
            if key in PLAN_KEYS and at >= midnight:
                edits.append((at, key, old))
            elif (key == "shared_setup" or key.startswith("peer_setup_review:")) and at >= midnight:
                previous = json.loads(old or "{}")
                edits.extend((at, k, previous[k]) for k in PLAN_KEYS if k in previous)
                fleet = {(d["slot"], d.get("serial", "")): d["name"] for d in json.loads(old_fleet or "[]")}
                fleet_edits.append((at, fleet))
                if at.date() == day:
                    for identity, name in fleet.items():
                        devices.setdefault(identity, name)
            add(Mark(at, kind))
        # Reading time and DB insertion time are separate. SQLite julianday
        # rounds to ms, so include the edges and apply exact local bounds above.
        observations = db.execute("""
            SELECT event_id,device_slot,device_serial,observed_at,recorded_at FROM web_observations
            WHERE (julianday(observed_at) BETWEEN julianday(?) AND julianday(?))
               OR (recorded_at>=? AND recorded_at<?)""", bounds + bounds).fetchall()
        for slot, serial, stamp, web, accounts in db.execute(
                "SELECT slot,serial,observed_at,web_json,counts_json FROM account_print_snapshots "
                "WHERE julianday(observed_at) BETWEEN julianday(?) AND julianday(?)", bounds):
            at = _local(stamp)
            name = devices.get((slot, serial), serial)
            saved.setdefault((slot, serial), set()).add(at)
            try:
                n_web, n_users = len(json.loads(web or "[]")), len(json.loads(accounts))
                if n_web:
                    add(Mark(at, "web", slot, serial, name, n_web))
                if n_users:
                    add(Mark(at, "user", slot, serial, name, n_users))
            except (ValueError, TypeError):
                incomplete = True
        for kind, sql in (
            ("db_day", "SELECT device_slot,created_at,record_date,json_extract(source_json,'$.device_identity.serial') "
                       "FROM daily_meter_records WHERE julianday(created_at) BETWEEN julianday(?) AND julianday(?)"),
            ("db_ledger", "SELECT device_slot,created_at,record_date,device_serial_snapshot "
                          "FROM billing_ledger WHERE julianday(created_at) BETWEEN julianday(?) AND julianday(?)"),
        ):
            for slot, stamp, date_key, serial in db.execute(sql, bounds):
                add(Mark(_local(stamp), kind, slot, serial or "", devices.get((slot, serial), serial or ""),
                         reference=date_key))
    for event_id, slot, serial, observed, stored in observations:
        report_read_checkpoint()
        saved.setdefault((slot, serial), set()).add(_local(observed))
        name = devices.get((slot, serial), serial)
        try:
            name, n_web, n_users = _summary(get_db_path(), event_id)
            at = _local(observed)
            if n_web:
                if first and at.date() == day:
                    events.setdefault((slot, serial), {}).setdefault("web", []).append(minute_of_day(day, at))
                add(Mark(at, "web", slot, serial, name, n_web, event_id[:10]))
            if n_users:
                add(Mark(at, "user", slot, serial, name, n_users, event_id[:10]))
        except (OSError, ValueError, KeyError, TypeError, zlib.error):
            incomplete = True
        add(Mark(_local(stored), "db_web", slot, serial, name, reference=event_id[:10]))
    bands = _bands(day, active, edits)
    first_capture = _local(first) if first else None
    for evidence in events.values():
        evidence["web"] = sorted(set(evidence.get("web", ())))
    gaps = find_gaps(day, bands, now=now, first=first_capture, enabled=enabled,
                     fleet_edits=fleet_edits, events=events, saved=saved)
    for gap in gaps:
        devices.setdefault(gap.identity, gap.printer)
    return AuditDay(day, devices, bands, tuple(sorted(marks.values(), key=lambda m: m.at)),
                    incomplete, first_capture, gaps)
