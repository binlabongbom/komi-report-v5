"""Reconcile proven grouped subsets for display only. Refuse ambiguous totals."""

import json
from datetime import datetime, time, timedelta
from fractions import Fraction

from database import _open, report_read_checkpoint


class ReportSourceAmbiguity(ValueError):
    diagnostic_code = "report_source_ambiguous"

    def __init__(self):
        super().__init__("Report total is not yet verified")

    @staticmethod
    def message(language):
        if language == "en":
            return (
                "Total not yet verified\nMeter sources cannot yet be compared. "
                "Ask an administrator to review the dates and sources before exporting."
            )
        return "ยังยืนยันยอดรวมไม่ได้\nข้อมูลมิเตอร์ยังเทียบกันไม่ได้ โปรดให้ผู้ดูแลตรวจช่วงวันที่และแหล่งข้อมูลก่อนส่งออก"


def _stamp(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Observation timezone unavailable")
    return result


def _number(value):
    if value is None or isinstance(value, bool):
        raise ValueError("Counter value unavailable")
    return Fraction(str(value))


def require_comparable_report_sources(slots, start=None, end=None):
    """Refuse post-baseline source ambiguity only within the requested scope.

    Pure local/standalone history is unchanged. Stored history and ledger amounts are never rewritten. No provider/config flag authorizes shared promotion.
    Missing shared details in a *proven mixed scope* cannot silently become zero.
    """
    from services.shared_report_history import load_shared_counter_days
    from services.shared_report_index import epoch_calendar

    replacements = {}
    selected = set(slots)
    if not selected:
        return
    with _open(commit=False) as conn:
        conn.execute("BEGIN")
        origin = conn.execute("SELECT value FROM web_observation_state WHERE key='origin'").fetchone()
        local_origin = origin[0] if origin and origin[0] else None
        heads = conn.execute("""SELECT h.device_slot,e.document_json FROM slot_meter_heads h
            JOIN slot_meter_epochs e ON e.id=h.epoch_id""").fetchall()
        for slot, raw_epoch in heads:
            if slot not in selected:
                continue
            report_read_checkpoint()
            epoch = json.loads(raw_epoch)
            anchor = epoch["document"]["baseline_event"]["payload"]
            serial = anchor["serial"]
            origins = conn.execute(
                """WITH RECURSIVE chain(id) AS (
                SELECT ? UNION SELECT e.parent_id FROM slot_meter_epochs e JOIN chain c ON e.id=c.id
                WHERE e.parent_id IS NOT NULL)
                SELECT DISTINCT w.origin_id FROM chain c JOIN slot_meter_assignments a ON a.epoch_id=c.id
                JOIN web_observations w ON w.event_id=a.event_id
                WHERE w.device_serial=?""",
                (epoch["id"], serial),
            ).fetchall()
            mixed = any(row[0] != local_origin for row in origins) if local_origin else len(origins) > 1
            if not mixed:
                continue
            # This proves stored mixed sources, not membership, authority or trust.
            try:
                zone = epoch_calendar(conn, epoch)
                baseline = _stamp(anchor["observed_at"])
                lower = datetime.combine(start, time.min, zone) if start else None
                upper = datetime.combine(end + timedelta(days=1), time.min, zone) if end else None
                clauses, parameters = ["device_slot=?", "device_serial_snapshot=?"], [slot, serial]
                if start:
                    clauses.append("record_date>=?")
                    parameters.append((start - timedelta(days=2)).isoformat())
                if end:
                    clauses.append("record_date<=?")
                    parameters.append((end + timedelta(days=2)).isoformat())
                local = conn.execute(
                    """SELECT record_date,canonical_field,subject_type,subject_id,
                    opening_value,closing_value,delta_value,first_success,last_success,reset_count,
                    counter_review_json,incomplete,counter_resolutions_json FROM daily_raw_counter_records WHERE """
                    + " AND ".join(clauses),
                    parameters,
                ).fetchall()
                from services.roaming_report import accepts_local, history
                proof = history(conn, epoch)
                frozen = set()
                if proof:
                    for table in ("billing_ledger", "daily_meter_records", "report_archive_days", "report_detail_revisions"):
                        frozen.update(d for d, in conn.execute(
                            f"SELECT record_date FROM {table} WHERE device_slot=?", (slot,)))
                shared = None
                seen = set()
                for index, row in enumerate(local):
                    if index % 256 == 0:
                        report_read_checkpoint()
                    day, field, kind, identity, opening, closing, delta, first, last, resets, review, incomplete, resolutions = row
                    first, last = _stamp(first), _stamp(last)
                    if last < baseline:
                        continue  # Wholly pre-baseline history keeps its existing contract.
                    stored_inside = (start is None or day >= start.isoformat()) and (
                        end is None or day <= end.isoformat()
                    )
                    time_inside = (lower is None or last >= lower) and (upper is None or first < upper)
                    if not stored_inside and not time_inside:
                        continue
                    if (
                        first > last
                        or first.astimezone(zone).date().isoformat() != day
                        or last.astimezone(zone).date().isoformat() != day
                    ):
                        raise ReportSourceAmbiguity()
                    if local_origin is None:
                        raise ReportSourceAmbiguity()  # Multiple durable origins, binding unavailable.
                    if shared is None:
                        shared = {}
                        for r in load_shared_counter_days(conn, [slot], start=start, end=end, report_only=True):
                            k = (r.serial, str(r.day), r.field, r.subject_type or "", r.subject_id or "")
                            shared.setdefault(k, []).append(r)
                    k = (serial, day, field, kind, identity)
                    if k in seen:
                        # A second local path cannot consume the same shared delta.
                        raise ReportSourceAmbiguity()
                    seen.add(k)
                    candidates = shared.get(k, [])
                    if len(candidates) == 1 and proof and day not in frozen and not incomplete:
                        w = candidates[0]
                        if accepts_local(
                            w, proof, epoch, (field, kind, identity), first, last, _number(opening),
                            _number(closing), _number(delta), json.loads(resolutions or "[]"),
                            held=bool(resets or json.loads(review or "null"))
                        ):
                            replacements[(slot, *k)] = w
                            continue
                    if len(candidates) != 1 or resets or json.loads(review or "null") or incomplete:
                        raise ReportSourceAmbiguity()
                    (witness,) = candidates
                    if (
                        witness.issues
                        or witness.count < 1
                        or witness.estimated
                        or _stamp(witness.first_at) != first
                        or _stamp(witness.last_at) != last
                        or (_number(witness.opening), _number(witness.closing), _number(witness.delta))
                        != (_number(opening), _number(closing), _number(delta))
                    ):
                        raise ReportSourceAmbiguity()
            except (ValueError, TypeError, KeyError, OverflowError, AttributeError) as error:
                if isinstance(error, ReportSourceAmbiguity):
                    raise
                raise ReportSourceAmbiguity() from error
    return replacements
