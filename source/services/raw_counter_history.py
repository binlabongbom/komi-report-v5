"""Exact, report-only daily history for every Web Connection counter.

The normal KOMI reports intentionally map supported counters into billing
categories.  The Legacy report has the opposite contract: retain the source
label, canonical key and value exactly as received so operators can inspect
model-specific counters such as A5 or Fax without inventing a mapping.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from datetime import date, datetime
from functools import lru_cache

from database import _open
from komi_snmp_profiler.models import MeterReading
from komi_snmp_profiler.subject_identity import counter_name_is_placeholder, prefer_subject_name
from services.counter_evidence import require_consistent_counters
from services.observation_time import compare_observation_time, observation_stamp
from services.roaming_report import AccountWindow


@dataclass(frozen=True)
class RawCounterDailyRecord:
    device_slot: int
    record_date: date
    canonical_field: str
    label: str
    source_path: str
    subject_type: str
    subject_id: str
    subject_name: str
    opening_value: float | None
    closing_value: float | None
    delta_value: float
    reset_count: int
    sample_count: int
    first_success: str | None
    last_success: str | None
    source_name: str
    device_name_snapshot: str
    device_serial_snapshot: str
    incomplete: bool
    pending_review: bool = False
    baseline_reviewed: bool = False
    remarks: tuple[str, ...] = ()
    account_window: AccountWindow | None = None

    @property
    def needs_review(self) -> bool:
        return bool(self.pending_review or self.baseline_reviewed or self.reset_count)

    @property
    def is_subject(self) -> bool:
        return bool(self.subject_type)


@dataclass(frozen=True)
class UsageMeterBaseline:
    """Absolute first meter for display only; never a usage or billing row."""

    device_slot: int
    observed_on: date
    total_meter: float
    device_name_snapshot: str = ""
    device_serial_snapshot: str = ""
    source: str = "raw_counter_history"
    opening_counters: tuple[tuple[str, float], ...] = ()

    def usage_values(self) -> dict[str, float | None]:
        from services.usage import default_usage_groups
        groups = default_usage_groups(dict(self.opening_counters))
        result = {"total": self.total_meter, "cost": None, "scan": groups.get("SCAN")}
        for operation in ("print", "copy"):
            for field, label in (("a3_color", "A3 Color"), ("a3_bw", "A3 B&W"),
                                 ("a4_color", "A4 Color"), ("a4_bw", "A4 B&W"), ("other", "Other size")):
                result[f"{operation}_{field}"] = groups.get(f"{label} ({operation.title()})")
        return result


def _non_negative_number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _serial_matches(current_serial: str, candidate_serial: str) -> bool:
    current = current_serial.strip().casefold()
    return not current or current == candidate_serial.strip().casefold()


def load_usage_meter_baselines(
    slots: tuple[int, ...] | list[int] | None = None,
) -> tuple[UsageMeterBaseline, ...]:
    """Load the first absolute Total Meter for each currently known Slot.

    Exact Raw Counter history is authoritative. Older databases created before
    Raw Counter history fall back to the immutable daily opening snapshot. A
    current Serial Number match prevents a replaced printer from inheriting the
    previous printer's absolute meter.
    """

    requested = None if slots is None else {int(slot) for slot in slots}
    with _open(commit=False) as connection:
        device_rows = connection.execute(
            "SELECT slot,name,serial FROM devices ORDER BY slot"
        ).fetchall()
        raw_rows = connection.execute(
            """SELECT device_slot,record_date,opening_value,
                      device_name_snapshot,device_serial_snapshot,first_success
               FROM daily_raw_counter_records
               WHERE canonical_field='counter.total.total' AND subject_type=''
               ORDER BY record_date,first_success,id"""
        ).fetchall()
        daily_rows = connection.execute(
            """SELECT device_slot,record_date,opening_json,source_json
               FROM daily_meter_records
               ORDER BY record_date,first_success,id"""
        ).fetchall()

    devices = {
        int(slot): (str(name or ""), str(serial or ""))
        for slot, name, serial in device_rows
        if requested is None or int(slot) in requested
    }
    if requested is not None:
        for slot in requested:
            devices.setdefault(slot, ("", ""))

    baselines: dict[int, UsageMeterBaseline] = {}
    anchors = {}
    for slot, record_date, opening, name, serial, first_success in raw_rows:
        slot = int(slot)
        if slot not in devices or slot in baselines:
            continue
        current_name, current_serial = devices[slot]
        candidate_serial = str(serial or "")
        if not _serial_matches(current_serial, candidate_serial):
            continue
        total = _non_negative_number(opening)
        if total is None:
            continue
        try:
            observed_on = date.fromisoformat(str(record_date)[:10])
        except ValueError:
            continue
        anchors[slot] = (record_date, candidate_serial, first_success)
        baselines[slot] = UsageMeterBaseline(
            device_slot=slot,
            observed_on=observed_on,
            total_meter=total,
            device_name_snapshot=str(name or current_name),
            device_serial_snapshot=candidate_serial or current_serial,
        )

    for slot, record_date, opening_json, source_json in daily_rows:
        slot = int(slot)
        if slot not in devices or slot in baselines:
            continue
        try:
            opening = json.loads(str(opening_json or "{}"))
            source = json.loads(str(source_json or "{}"))
        except (TypeError, json.JSONDecodeError):
            continue
        if not isinstance(opening, dict) or not isinstance(source, dict):
            continue
        identity = source.get("device_identity")
        identity = identity if isinstance(identity, dict) else {}
        current_name, current_serial = devices[slot]
        candidate_serial = str(identity.get("serial") or "")
        if not _serial_matches(current_serial, candidate_serial):
            continue
        total = _non_negative_number(opening.get("counter.total.total"))
        if total is None:
            continue
        try:
            observed_on = date.fromisoformat(str(record_date)[:10])
        except ValueError:
            continue
        baselines[slot] = UsageMeterBaseline(
            device_slot=slot,
            observed_on=observed_on,
            total_meter=total,
            device_name_snapshot=str(identity.get("name") or current_name),
            device_serial_snapshot=candidate_serial or current_serial,
            source="daily_meter_opening",
            opening_counters=tuple((key, number) for key, value in opening.items()
                                   if (number := _non_negative_number(value)) is not None),
        )

    # Match the Total opening's physical printer, date and first observation.
    # A field first discovered later must not be presented as an opening value.
    with _open(commit=False) as connection:
        for slot, (record_date, serial, first_success) in anchors.items():
            rows = connection.execute("""SELECT canonical_field,opening_value
                FROM daily_raw_counter_records WHERE device_slot=? AND record_date=?
                AND device_serial_snapshot=? AND subject_type='' AND first_success IS ?
                ORDER BY id""", (slot, record_date, serial, first_success)).fetchall()
            counters = {}
            for key, value in rows:
                number = _non_negative_number(value)
                if number is not None:
                    counters.setdefault(key, number)
            baselines[slot] = replace(baselines[slot], opening_counters=tuple(counters.items()))
    return tuple(baselines[slot] for slot in sorted(baselines))


def _subject_identity(counter) -> tuple[str, str, str]:
    subject_type = str(counter.subject_type or "").strip().lower()
    subject_name = str(counter.subject_name or "").strip()
    subject_id = str(counter.subject_id or "").strip()
    if subject_type and not subject_id:
        subject_id = f"name:{(subject_name or 'unknown').casefold()}"
    return subject_type, subject_id, subject_name


class RawCounterHistoryStore:
    """Upsert current-day exact counters without touching billing data."""

    def update_reading(
        self,
        slot: int,
        reading: MeterReading,
        *,
        at: datetime | None = None,
    ) -> int:
        require_consistent_counters(reading)
        stamp = at or datetime.fromisoformat(
            reading.collected_at.replace("Z", "+00:00")
        ).astimezone()
        stamp_text = observation_stamp(stamp)
        day = stamp.date().isoformat()
        with _open() as connection:
            connection.execute("BEGIN IMMEDIATE")
            device = connection.execute(
                "SELECT name,serial FROM devices WHERE slot=?", (slot,)
            ).fetchone()
            device_name, device_serial = device or (f"MFP {slot + 1}", "")
            device_serial = str(device_serial or "").strip()
            if not device_serial:
                raise ValueError(
                    "Raw Counter history requires printer Serial Number identity"
                )
            changed = 0
            from services.slot_cache_bridge import approved_baseline, bridge_raw_counter
            epoch = approved_baseline(connection, slot, reading, stamp)
            for counter in reading.counters:
                bridge_raw_counter(connection, epoch, slot, day, counter)
                subject_type, subject_id, subject_name = _subject_identity(counter)
                field = str(counter.canonical_field or "").strip()
                label = str(counter.label or field or "Unknown")
                value = float(counter.count)
                if not math.isfinite(value) or value < 0:
                    raise ValueError("Web counter must be finite and non-negative")
                existing = connection.execute(
                    """SELECT closing_value,delta_value,reset_count,sample_count,
                              last_success,counter_review_json,subject_name
                       FROM daily_raw_counter_records
                       WHERE device_slot=? AND record_date=? AND canonical_field=?
                         AND source_path=? AND subject_type=? AND subject_id=?
                         AND device_serial_snapshot=?""",
                    (
                        slot,
                        day,
                        field,
                        str(counter.source_path or ""),
                        subject_type,
                        subject_id,
                        device_serial,
                    ),
                ).fetchone()
                if existing is None:
                    previous_day = connection.execute(
                        """SELECT closing_value,counter_review_json,last_success,subject_name
                           FROM daily_raw_counter_records
                           WHERE device_slot=? AND record_date<? AND canonical_field=?
                             AND source_path=? AND subject_type=? AND subject_id=?
                             AND device_serial_snapshot=?
                           ORDER BY record_date DESC,last_success DESC
                           LIMIT 1""",
                        (
                            slot,
                            day,
                            field,
                            str(counter.source_path or ""),
                            subject_type,
                            subject_id,
                            device_serial,
                        ),
                    ).fetchone()
                    opening = float(previous_day[0]) if previous_day else value
                    review = json.loads(previous_day[1]) if previous_day else None
                    if (subject_type and previous_day and value >= opening and not review
                            and counter_name_is_placeholder(counter)):
                        subject_name = prefer_subject_name(subject_id, previous_day[3], subject_name)
                    from services.slot_cache_bridge import raw_baseline_after_gap
                    resolved = raw_baseline_after_gap(epoch, counter, previous_day[2] if previous_day else None)
                    if resolved:
                        opening, review = float(resolved['baseline']), None
                    if review:
                        initial_delta = 0.0
                        initial_resets = 0
                    elif value >= opening:
                        initial_delta = value - opening
                        initial_resets = 0
                    else:
                        initial_delta = 0.0
                        initial_resets = 1
                        review = {"before": opening, "after": value, "at": stamp_text}
                    connection.execute(
                        """INSERT INTO daily_raw_counter_records(
                               device_slot,record_date,canonical_field,label,source_path,
                               subject_type,subject_id,subject_name,opening_value,
                               closing_value,delta_value,reset_count,sample_count,
                               first_success,last_success,source_name,
                               device_name_snapshot,device_serial_snapshot,
                               incomplete,created_at,updated_at,counter_review_json,counter_resolutions_json
                           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            slot,
                            day,
                            field,
                            label,
                            str(counter.source_path or ""),
                            subject_type,
                            subject_id,
                            subject_name,
                            opening,
                            value,
                            initial_delta,
                            initial_resets,
                            1,
                            stamp_text,
                            stamp_text,
                            str(reading.source or ""),
                            str(device_name or f"MFP {slot + 1}"),
                            device_serial,
                            0,
                            stamp_text,
                            stamp_text,
                            json.dumps(review, sort_keys=True),
                            json.dumps([resolved] if resolved else [], sort_keys=True),
                        ),
                    )
                    changed += 1
                    continue

                closing, delta, resets, samples, last_success, review_json, previous_name = existing
                review = json.loads(review_json)
                try:
                    ordering = compare_observation_time(stamp, str(last_success))
                except (TypeError, ValueError):
                    ordering = 0
                if ordering < 0:
                    continue
                previous = float(closing)
                if ordering == 0:
                    continue
                if subject_type and value >= previous and not review and counter_name_is_placeholder(counter):
                    subject_name = prefer_subject_name(subject_id, previous_name, subject_name)
                if review:
                    next_delta = float(delta)
                    next_resets = int(resets)
                elif value >= previous:
                    next_delta = float(delta) + value - previous
                    next_resets = int(resets)
                else:
                    next_delta = float(delta)
                    next_resets = int(resets) + 1
                    review = {"before": previous, "after": value, "at": stamp_text}
                connection.execute(
                    """UPDATE daily_raw_counter_records
                       SET label=?,source_path=?,subject_name=?,closing_value=?,
                           delta_value=?,reset_count=?,sample_count=?,last_success=?,
                           source_name=?,device_name_snapshot=?,device_serial_snapshot=?,
                           updated_at=?,counter_review_json=?
                       WHERE device_slot=? AND record_date=? AND canonical_field=?
                         AND source_path=? AND subject_type=? AND subject_id=?
                         AND device_serial_snapshot=?""",
                    (
                        label,
                        str(counter.source_path or ""),
                        subject_name,
                        value,
                        next_delta,
                        next_resets,
                        int(samples) + 1,
                        stamp_text,
                        str(reading.source or ""),
                        str(device_name or f"MFP {slot + 1}"),
                        device_serial,
                        stamp_text,
                        json.dumps(review, sort_keys=True),
                        slot,
                        day,
                        field,
                        str(counter.source_path or ""),
                        subject_type,
                        subject_id,
                        device_serial,
                    ),
                )
                changed += 1
        return changed



@lru_cache(maxsize=256)
def _review_metadata(review_json, resolutions_json):
    """Reuse immutable flags for repeated review metadata, never row values."""
    pending = json.loads(review_json) is not None
    resolutions = json.loads(resolutions_json)
    reviewed = any(item.get('format') != 'komi.report.detail-amendment.v1' for item in resolutions)
    remarks = tuple(dict.fromkeys(note for item in resolutions
        if item.get('format') == 'komi.report.detail-amendment.v1'
        for note in ('ฉบับแก้ไขจากหลักฐาน Web', *item.get('remarks', []))))
    return pending, reviewed, remarks


def iter_raw_counter_rows(connection, slots, columns, *, period_start=None, period_end=None):
    """Select effective Raw evidence with one archive/revision precedence rule.

    Callers choose columns, but both full Raw and compact Users reads include
    the identity fields needed to replace superseded rows correctly.
    """
    clauses: list[str] = []
    parameters: list[object] = []
    if slots:
        placeholders = ",".join("?" for _ in slots)
        clauses.append(f"device_slot IN ({placeholders})")
        parameters.extend(int(slot) for slot in slots)
    if period_start is not None:
        clauses.append("record_date>=?")
        parameters.append(period_start.isoformat())
    if period_end is not None:
        clauses.append("record_date<=?")
        parameters.append(period_end.isoformat())
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    rows = connection.execute("SELECT " + ",".join(columns) + " FROM daily_raw_counter_records" + where
                              + " ORDER BY device_slot,device_serial_snapshot,canonical_field,source_path,subject_type,subject_id,record_date,id",
                              tuple(parameters))
    from services.report_detail_archive import ReportDetailArchive
    archived = ReportDetailArchive().details(connection, "raw", slots, start=period_start, end=period_end)
    from services.report_detail_amendment import iter_effective_rows
    for row, _period in iter_effective_rows(connection, 'raw', rows, columns, archived, slots,
                                          start=period_start, end=period_end):
        yield row


def _missing_gap_notes(conn, slots, start, end, visible, replacements):
    """เก็บหมายเหตุวันที่ไม่มีตัวอย่าง แม้วันกลับมาอ่านจะมีแถวในเครื่องแล้ว"""
    from services.report_source_consistency import ReportSourceAmbiguity, require_comparable_report_sources
    from services.shared_report_history import load_shared_counter_days
    from services.web_evidence_report import review_labels

    if not slots or not conn.execute("SELECT 1 FROM daily_raw_counter_records LIMIT 1").fetchone():
        return
    seen = {(r.device_slot, r.device_serial_snapshot, r.record_date, r.canonical_field,
             r.subject_type, r.subject_id) for r in visible}
    later = {}
    for r in load_shared_counter_days(conn, slots, start=start, end=end, report_only=True):
        # ห้ามนำยอดจัดสรรหรือค่ามิเตอร์จากแถวที่ถูกกันไว้กลับมารวมอีก
        if (r.count or r.delta or r.first_at or r.last_at or r.opening is not None or r.closing is not None
                or r.estimated or r.gaps or r.account_window or not r.remarks or len(r.covered_days) < 2):
            continue
        left, resume = r.covered_days[0], r.covered_days[-1]
        field = (r.field, r.subject_type or "", r.subject_id or "")
        key = (r.slot, r.serial, r.day, *field)
        if r.day not in r.covered_days[:-1] or key in seen:
            continue
        # เมื่อเลือกเฉพาะวันว่าง ตรวจหลักฐานวันถัดไปด้วยกฎเดิมโดยไม่เพิ่มวันลงรายงาน
        proof = replacements
        if end and resume > end:
            scope = (r.slot, resume)
            if scope not in later:
                try:
                    later[scope] = require_comparable_report_sources([r.slot], resume, resume)
                except ReportSourceAmbiguity:
                    later[scope] = None
            proof = later[scope]
        peer = (proof or {}).get((r.slot, r.serial, resume.isoformat(), *field))
        if (not peer or peer.epoch_id != r.epoch_id or not peer.count or peer.covered_days != (resume,)
                or conn.execute("""SELECT 1 FROM report_archive_days WHERE kind='raw'
                    AND device_slot=? AND record_date BETWEEN ? AND ?""",
                    (r.slot, left.isoformat(), resume.isoformat())).fetchone()
                or conn.execute("""SELECT 1 FROM daily_raw_counter_records
                    WHERE device_slot=? AND device_serial_snapshot=? AND canonical_field=?
                    AND subject_type=? AND subject_id=? AND record_date>=? AND record_date<?""",
                    (r.slot, r.serial, *field, left.isoformat(), resume.isoformat())).fetchone()):
            continue
        seen.add(key)
        yield RawCounterDailyRecord(
            device_slot=r.slot, record_date=r.day, canonical_field=r.field, label=r.metadata["label"],
            source_path=r.metadata["source_path"], subject_type=field[1], subject_id=field[2],
            subject_name=r.metadata["subject_name"] or "", opening_value=None, closing_value=None,
            delta_value=0.0, reset_count=0, sample_count=0, first_success=None, last_success=None,
            source_name="shared-web", device_name_snapshot=r.metadata["printer_name"], device_serial_snapshot=r.serial,
            incomplete=bool(r.issues), pending_review=bool(r.issues),
            remarks=r.remarks + ((review_labels(r.issues),) if r.issues else ()),
        )


def load_raw_counter_history(
    slots: tuple[int, ...] | list[int] | None = None,
    *,
    period_start: date | None = None,
    period_end: date | None = None,
) -> tuple[RawCounterDailyRecord, ...]:
    return _counter_history(slots, period_start, period_end, shared_only=False)


def shared_counter_history(slots, period_start, period_end):
    """Return None for the local fast path. Validate a mixed projection just once."""
    return _counter_history(slots, period_start, period_end, shared_only=True)


def _counter_history(slots, period_start, period_end, *, shared_only):
    from services.report_source_consistency import require_comparable_report_sources
    selected = slots
    if selected is None:
        with _open(commit=False) as connection:
            selected = [row[0] for row in connection.execute('SELECT slot FROM devices')]
    replacements = require_comparable_report_sources(selected, period_start, period_end)
    if shared_only and not replacements:
        return None
    columns = ("device_slot", "record_date", "canonical_field", "label", "source_path",
        "subject_type", "subject_id", "subject_name", "opening_value", "closing_value", "delta_value",
        "reset_count", "sample_count", "first_success", "last_success", "source_name", "device_name_snapshot",
        "device_serial_snapshot", "incomplete", "counter_review_json", "counter_resolutions_json")
    with _open(commit=False) as connection:
        connection.execute("BEGIN")
        rows = iter_raw_counter_rows(connection, slots, columns,
                                     period_start=period_start, period_end=period_end)
        original = tuple(
            RawCounterDailyRecord(
                device_slot=int(row[0]),
                record_date=date.fromisoformat(str(row[1])),
                canonical_field=str(row[2]),
                label=str(row[3]),
                source_path=str(row[4]),
                subject_type=str(row[5]),
                subject_id=str(row[6]),
                subject_name=str(row[7]),
                opening_value=float(row[8]) if row[8] is not None else None,
                closing_value=float(row[9]) if row[9] is not None else None,
                delta_value=float(row[10]),
                reset_count=int(row[11]),
                sample_count=int(row[12]),
                first_success=str(row[13]) if row[13] is not None else None,
                last_success=str(row[14]) if row[14] is not None else None,
                source_name=str(row[15]),
                device_name_snapshot=str(row[16]),
                device_serial_snapshot=str(row[17]),
                incomplete=bool(row[18]),
                pending_review=metadata[0],
                baseline_reviewed=metadata[1],
                remarks=metadata[2],
            )
            for row in rows
            for metadata in (_review_metadata(row[19], row[20]),)
        )
    if replacements:
        from services.roaming_report import project_record
        original = tuple(projected for r in original
                         if (projected := project_record(r, replacements)) is not None)
    from services.shared_report_history import raw_records
    with _open(commit=False) as connection:
        selected_slots = list(slots) if slots is not None else [r[0] for r in connection.execute('SELECT slot FROM devices')]
        shared = raw_records(connection, selected_slots, start=period_start, end=period_end, existing=original)
        notes = tuple(_missing_gap_notes(connection, selected_slots, period_start, period_end,
                                         (*original, *shared), replacements))
    return tuple(sorted((*original, *shared, *notes), key=lambda r: (
        r.record_date, r.device_slot, r.subject_type, r.subject_name, r.canonical_field)))
