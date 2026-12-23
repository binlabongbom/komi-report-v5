"""Reconcile proven grouped subsets for display only. Refuse ambiguous totals."""

import json
from collections import defaultdict
from datetime import datetime, time, timedelta
from fractions import Fraction
from itertools import pairwise
from time import monotonic, sleep

from database import _open, report_read_checkpoint, report_read_components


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


class _PendingLocalSample(ReportSourceAmbiguity):
    """พบเหตุการณ์ Web ใหม่หนึ่งครั้งระหว่างบันทึกยอดรายวันของเครื่องนี้"""

    def __init__(self, key, count, stamp):
        super().__init__()
        self.key, self.count, self.stamp = key, count, stamp

    def committed(self):
        # ออกจากธุรกรรมที่พบความต่างก่อนรอ อ่านเฉพาะแถวเดิมและไม่ขออ่าน MFP ซ้ำ
        deadline = monotonic() + 2
        with _open(commit=False) as conn:
            while True:
                report_read_checkpoint()
                rows = conn.execute(
                    """SELECT sample_count,last_success FROM daily_raw_counter_records
                       WHERE device_slot=? AND device_serial_snapshot=? AND record_date=?
                       AND canonical_field=? AND subject_type=? AND subject_id=? LIMIT 2""",
                    self.key,
                ).fetchall()
                if len(rows) != 1:
                    return False
                count, last = rows[0]
                if count == self.count:
                    try:
                        return _stamp(last) == self.stamp
                    except (ValueError, AttributeError, OverflowError):
                        return False
                if count != self.count - 1 or monotonic() >= deadline:
                    return False
                sleep(.05)


def read_with_projection_retry(read, *, retry=None):
    """ลองใหม่ครั้งเดียวเมื่อข้อมูลรายวันตามทันรอบที่ขาด แล้วตรวจทุกเงื่อนไขใหม่"""
    try:
        return read()
    except _PendingLocalSample as pending:
        components = report_read_components()
        if components is None or not pending.committed():
            raise
        # ห้ามนำผลคำนวณบางส่วนก่อนบันทึกเสร็จมาปนกับการอ่านครั้งใหม่
        components.clear()
    return (read if retry is None else retry)()


def _stamp(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Observation timezone unavailable")
    return result


def _number(value):
    if value is None or isinstance(value, bool):
        raise ValueError("Counter value unavailable")
    return Fraction(str(value))


def _shared_index(rows):
    index = {}
    for row in rows:
        key = (row.serial, str(row.day), row.field, row.subject_type or "", row.subject_id or "")
        index.setdefault(key, []).append(row)
    return index


class _CalendarProof:
    """เทียบวันจากแคชกับปฏิทินกลุ่มด้วยรอบอ่านจริง ไม่ย้ายยอดข้ามวัน"""

    def __init__(self, conn, epoch, origin, proof, zone, frozen):
        self.conn, self.epoch, self.proof = conn, epoch, proof
        self.zone, self.frozen = zone, frozen
        self.by_day = defaultdict(list)
        self.local_times = []
        self.extra = {}
        if proof and origin:
            for stamp in sorted(proof.neighbors):
                self.by_day[stamp.astimezone(zone).date()].append(stamp)
            self.local_times = sorted(_stamp(s) for s, in conn.execute(
                """SELECT w.observed_at FROM slot_meter_assignments a
                   JOIN web_observations w ON w.event_id=a.event_id
                   WHERE a.epoch_id=? AND w.origin_id=? AND w.archive_id IS NULL""",
                (epoch["id"], origin),
            ))

    def reconcile_day(self, slot, row, first, last, shared, start, end):
        from bisect import bisect_left

        from services.roaming_report import DROP, SUBJECT_HOLDS, verified_named_segments
        from services.shared_report_history import load_shared_counter_days

        (day, field, kind, identity, opening, closing, delta, _, _, resets,
         review, incomplete, resolutions, samples, name) = row
        key = field, kind, identity
        local_day = first.date()
        left, right = first.astimezone(self.zone).date(), last.astimezone(self.zone).date()
        # ก่อนเที่ยงคืนของกลุ่ม แคชวันใหม่อาจมีเพียงจุดเดิมของวันก่อน
        # ใช้เป็นหลักฐานเท่านั้น ห้ามสร้างยอดหรือวันใหม่จากข้อมูลชุดเดียวกัน
        early_only = left == right == local_day - timedelta(days=1)
        if (not self.proof or not self.local_times or first > last
                or first.utcoffset() != last.utcoffset() or last.date() != local_day
                or local_day.isoformat() != day
                or (not early_only and (local_day not in (left, right)
                                       or right != left + timedelta(days=1)))
                or {day, left.isoformat(), right.isoformat()} & self.frozen
                or incomplete or resets or json.loads(resolutions) != []):
            raise ReportSourceAmbiguity()
        midnight = datetime.combine(local_day, time.min, first.tzinfo)
        a = bisect_left(self.local_times, midnight)
        b = bisect_left(self.local_times, midnight + timedelta(days=1))
        serial = self.epoch["document"]["baseline_event"]["payload"]["serial"]
        if (samples >= 1 and b - a == samples + 1 and self.local_times[a] == first
                and self.local_times[b - 2] == last < self.local_times[b - 1]):
            raise _PendingLocalSample((slot, serial, day, *key), b - a, self.local_times[b - 1])
        if (samples < (1 if early_only else 2) or b - a != samples or self.local_times[a] != first
                or self.local_times[b - 1] != last):
            raise ReportSourceAmbiguity()

        # วันข้างเคียงนอกตัวกรองใช้พิสูจน์เท่านั้น ไม่เพิ่มช่วงส่งออกหรือคิดยอดซ้ำ
        if (start and left < start) or (end and right > end):
            if (left, right) not in self.extra:
                self.extra[left, right] = _shared_index(load_shared_counter_days(
                    self.conn, [slot], start=left, end=right, report_only=True))
            shared = self.extra[left, right]
        points = self.proof.points.get(key, {})
        opening, closing, delta = _number(opening), _number(closing), _number(delta)
        # ตัวอ่านรายงานถือว่าทุกค่าที่ไม่ใช่ null ยังติดการตรวจ แม้เป็น {} หรือ false
        hold = json.loads(review)
        # บัญชีที่ติดการทบทวนตั้งแต่วันก่อนอาจพัก delta ไว้ที่ศูนย์
        # ต้องผ่านเงื่อนไขการคงคำเตือนทั้งสองวันด้านล่างเสมอ
        increase = closing - opening
        dropped_account = kind == "account" and key in self.proof.drops
        held = dropped_account and hold is not None
        comparison_name = (name or "").strip()
        # หลังรีเซ็ต แคชใช้ชื่อจากรอบสุดท้ายแม้เครื่องให้เพียง ID ขณะที่ฝั่งรับยังมีชื่อเดิม
        # เทียบกับชื่อที่อ่านได้จริงตอนต้นช่วงเท่านั้น รอบไร้ชื่อต้องผ่านการตรวจทีละคู่ด้านล่าง
        if held and name == "" and not early_only and self.proof.account_names.get((identity, last)) == "":
            comparison_name = self.proof.account_names.get((identity, first))
        if early_only and (increase or delta):
            raise ReportSourceAmbiguity()
        if (increase < 0 or (delta != increase and not (held and delta == 0))
                or points.get(first) != opening or points.get(last) != closing):
            raise ReportSourceAmbiguity()
        chosen = None
        peer_hold = False
        all_days_flagged = True
        for date_key in ((left,) if early_only else (left, right)):
            candidates = shared.get((serial, date_key.isoformat(), *key), ())
            times = self.by_day[date_key]
            if len(candidates) != 1 or not times:
                raise ReportSourceAmbiguity()
            witness = candidates[0]
            # วันก่อนอาจมียอดของตัวเองได้เมื่อทั้งสองจุดอยู่ก่อนเที่ยงคืนท้องถิ่น
            # ช่วงเช้าที่เหลือต้องคงที่จนถึงเที่ยงคืนของกลุ่ม
            low = closing if date_key > local_day else opening
            if date_key < local_day and times[0] < midnight:
                low = witness.opening
            high = opening if date_key < local_day else closing
            # เครื่องที่ไม่เคยอ่านช่วงรีเซ็ตอาจบันทึกส่วนต่างเต็มจำนวน
            # ยอมรับเฉพาะศูนย์ที่กลุ่มพักไว้เมื่อมียอดสูงเดิมและคำเตือนครบทุกวัน
            all_days_flagged = all_days_flagged and DROP in witness.issues
            withheld = (dropped_account and high > low and witness.delta == 0
                        and (date_key < local_day or delta == 0
                             or (hold is None and date_key == local_day and delta == high - low))
                        and any(t < self.by_day[left][0] and n >= high for t, n in points.items()))
            if withheld and hold is None:
                peer_hold = True
            # การมีข้อมูลแค่จุดต้นและปลายพิสูจน์ไม่ได้ว่าระหว่างนั้นไม่มีการรีเซ็ต
            # ตรวจหลักฐานจากจุดดิบซ้ำก่อนใช้ยอดแสดงผล ไม่มีการเติมชื่อให้รอบที่ขาด
            partial = None
            if witness.account_window is not None:
                partial = verified_named_segments(self.proof, key, times)
                if (partial is None or partial != witness.account_window
                        or partial.name != comparison_name or (partial.increase or 0) != high - low):
                    raise ReportSourceAmbiguity()
            if (witness.epoch_id != self.epoch["id"] or not witness.billing_safe
                    or witness.estimated or witness.gaps
                    or witness.covered_days != (date_key,) or witness.count != len(times)
                    or _stamp(witness.first_at) != times[0] or _stamp(witness.last_at) != times[-1]
                    or (witness.delta != high - low and not withheld)
                    or witness.opening != low or witness.closing != high
                    or points.get(times[0]) != low or points.get(times[-1]) != high):
                raise ReportSourceAmbiguity()
            for t0, t1 in pairwise(times):
                v0, v1 = points.get(t0), points.get(t1)
                previous_use = date_key < local_day and t1 < midnight
                local_use = date_key == local_day and first <= t0 < t1 <= last
                if (v0 is None or v1 is None or v1 < v0
                        or (v1 > v0 and not (previous_use or local_use))):
                    raise ReportSourceAmbiguity()
            if kind:
                if (kind != "account" or not identity or not comparison_name
                        or set(witness.issues) - SUBJECT_HOLDS
                        or (partial is None and any(
                            self.proof.account_names.get((identity, at)) != comparison_name for at in times))):
                    raise ReportSourceAmbiguity()
                # คงคำเตือนเดิมของบัญชีไว้ ห้ามสรุปว่าได้รับการตรวจแล้ว
                if hold is not None and (
                    not isinstance(hold, dict) or key not in self.proof.drops or DROP not in witness.issues
                    or _stamp(hold["at"]) >= self.by_day[left][0]
                ):
                    raise ReportSourceAmbiguity()
            elif witness.issues or hold is not None or key in self.proof.drops:
                raise ReportSourceAmbiguity()
            if date_key == local_day:
                chosen = witness
        if peer_hold and not all_days_flagged:
            raise ReportSourceAmbiguity()
        # None หมายถึงจุดของวันก่อนที่มีในประวัติกลุ่มแล้ว ไม่มีแถวของวันนี้
        return chosen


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
                    counter_review_json,incomplete,counter_resolutions_json,sample_count,subject_name
                    FROM daily_raw_counter_records WHERE """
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
                calendar = None
                seen = set()
                for index, row in enumerate(local):
                    if index % 256 == 0:
                        report_read_checkpoint()
                    day, field, kind, identity, opening, closing, delta, first, last, resets, review, incomplete, resolutions = row[:13]
                    first, last = _stamp(first), _stamp(last)
                    if last < baseline:
                        continue  # Wholly pre-baseline history keeps its existing contract.
                    stored_inside = (start is None or day >= start.isoformat()) and (
                        end is None or day <= end.isoformat()
                    )
                    time_inside = (lower is None or last >= lower) and (upper is None or first < upper)
                    if not stored_inside and not time_inside:
                        continue
                    if first > last:
                        raise ReportSourceAmbiguity()
                    if local_origin is None:
                        raise ReportSourceAmbiguity()  # Multiple durable origins, binding unavailable.
                    if shared is None:
                        shared = _shared_index(load_shared_counter_days(
                            conn, [slot], start=start, end=end, report_only=True))
                    k = (serial, day, field, kind, identity)
                    if k in seen:
                        # A second local path cannot consume the same shared delta.
                        raise ReportSourceAmbiguity()
                    seen.add(k)
                    if any(t.astimezone(zone).date().isoformat() != day for t in (first, last)):
                        if calendar is None:
                            calendar = _CalendarProof(conn, epoch, local_origin, proof, zone, frozen)
                        witness = calendar.reconcile_day(slot, row, first, last, shared, start, end)
                        if stored_inside:
                            replacements[(slot, *k)] = witness
                        continue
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
