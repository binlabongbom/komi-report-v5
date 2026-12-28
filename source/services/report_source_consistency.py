"""Reconcile proven grouped subsets for display only. Refuse ambiguous totals."""

import json
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime, time, timedelta
from fractions import Fraction
from itertools import pairwise
from time import monotonic, sleep

from database import _open, report_read_checkpoint, report_read_components

_PERIOD_HOLDS = frozenset({"interval_crosses_billing_period", "interval_crosses_price_change"})


class ReportSourceAmbiguity(ValueError):
    diagnostic_code = "report_source_ambiguous"

    def __init__(self):
        super().__init__("Report total is not yet verified")

    @staticmethod
    def message(language):
        if language == "en":
            return "Meter data for this period is incomplete. Totals will update automatically when more data arrives."
        return "ข้อมูลมิเตอร์ช่วงนี้ยังไม่ครบ ระบบจะคำนวณยอดใหม่อัตโนมัติเมื่อได้รับข้อมูลเพิ่ม"


class GroupReportChanged(ReportSourceAmbiguity):
    diagnostic_code = "report_group_changed"


def _group_revision():
    """An epoch version also advances when a peer backfills an older reading."""
    with _open(commit=False) as conn:
        return tuple(conn.execute("""
            SELECT s.epoch_id, s.version, h.device_slot, (SELECT MAX(sequence) FROM web_observations)
            FROM slot_meter_epoch_state s LEFT JOIN slot_meter_heads h ON h.epoch_id = s.epoch_id
            ORDER BY s.epoch_id
        """))


def read_group_report(load):
    """Keep one group revision across independent read-only SQLite queries."""
    report_read_checkpoint()
    revision = _group_revision()
    try:
        result = load(revision)
    except ReportSourceAmbiguity as exc:
        # A new committed receipt can invalidate the preceding local checks.
        if revision != _group_revision():
            raise GroupReportChanged() from exc
        raise
    report_read_checkpoint()
    if revision != _group_revision():
        raise GroupReportChanged()
    return result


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
    """อ่านใหม่ทั้งชุดครั้งเดียวเมื่อมีข้อมูลกลุ่มเพิ่มหรือการบันทึกรายวันเสร็จ"""
    try:
        return read()
    except GroupReportChanged:
        components = report_read_components()
        if components is None:
            raise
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
            from services.roaming_report import display_names
            self.identity_proof = display_names(proof, zone, None)
            for stamp in sorted(proof.neighbors):
                self.by_day[stamp.astimezone(zone).date()].append(stamp)
            self.local_times = sorted(_stamp(s) for s, in conn.execute(
                """SELECT w.observed_at FROM slot_meter_assignments a
                   JOIN web_observations w ON w.event_id=a.event_id
                   WHERE a.epoch_id=? AND w.origin_id=? AND w.archive_id IS NULL""",
                (epoch["id"], origin),
            ))
        self.group_dates = tuple(self.by_day)

    def _observed_span(self, earlier, current):
        """ตรวจทุกวันที่สมาชิกอ่านคั่นระหว่างรอบของเครื่องนี้ตามปฏิทินกลุ่ม"""
        left = bisect_left(self.group_dates, earlier)
        right = bisect_right(self.group_dates, current)
        days = self.group_dates[left:right]
        if (not days or days[0] != earlier or days[-1] != current
                or any(earlier.isoformat() <= d <= current.isoformat() for d in self.frozen)):
            raise ReportSourceAmbiguity()
        # วันปิดเครื่องไม่มีจุดอ่าน ไม่สร้างวันหรือยอดขึ้นเอง
        # ส่วนต่างข้ามวันว่างยังต้องผ่าน _verified_gap และตรวจยอดรายวันด้านล่าง
        for prev_day, next_day in pairwise(days):
            if self.proof.neighbors[self.by_day[next_day][0]][0] != self.by_day[prev_day][-1]:
                raise ReportSourceAmbiguity()
        return days

    def _setup_opening(self, resolutions, key, opening):
        """ตรวจฐานของเครื่องที่เพิ่งรับช่วงครั้งแรกกับเหตุการณ์ในตัวช่วยตั้งค่า"""
        doc = self.epoch["document"]
        base = doc["baseline_event"]
        at = base["payload"]["observed_at"]
        return (
            doc["operation"] == "initial" and doc["actor"] == "setup_wizard"
            and self.proof.points.get(key, {}).get(_stamp(at)) == opening
            and resolutions == [{
                "epoch_id": self.epoch["id"], "baseline_event": base["id"], "baseline": opening,
                "observed_at": at, "actor": doc["actor"], "reason": doc["reason"],
            }]
        )

    def spans_other_date(self, first):
        """วันกลุ่มนี้มีจุดอ่านที่ตกในแคชอีกวันของเครื่องนี้หรือไม่"""
        times = self.by_day.get(first.date())
        return bool(times) and any(
            t.astimezone(first.tzinfo).date() != first.date() for t in (times[0], times[-1])
        )

    def _group_days(self, slot, left, right, shared, start, end):
        # อ่านวันข้างเคียงเพื่อตรวจหลักฐานเท่านั้น ไม่ขยายช่วงที่ผู้ใช้เลือก
        if not ((start and left < start) or (end and right > end)):
            return shared
        from services.shared_report_history import load_shared_counter_days
        if (left, right) not in self.extra:
            self.extra[left, right] = _shared_index(load_shared_counter_days(
                self.conn, [slot], start=left, end=right, report_only=True))
        return self.extra[left, right]

    def _same_name(self, key, name, times, *, local_end=None):
        _, kind, identity = key
        labels = self.proof.user_names if kind == "user" else self.proof.account_names
        if labels is None:
            return False
        if all(labels.get((identity, at)) == name for at in times):
            return True
        # ชื่อในแคชต้องตรงกับจุดอ่านสุดท้ายบนเครื่องนั้นจริง ก่อนเทียบชื่อที่เปลี่ยนในวันกลุ่ม
        # คงการตรวจเวลา ตัวนับ รหัสและยอดรวมทุกจุดตามเดิม ไม่ยืมชื่อจากรอบไร้ชื่อ
        if not name or local_end is None or labels.get((identity, local_end)) != name:
            return False
        aliases = self.identity_proof.user_names if kind == "user" else self.identity_proof.account_names
        current = aliases.get((identity, local_end))
        return bool(current and all(aliases.get((identity, at)) == current for at in times))

    def _account_suffix(self, key, times, name, witness, local_end):
        """ต้นวันมีเฉพาะมิเตอร์รวม ใช้เฉพาะช่วงบัญชีที่มีชื่อตรงกันต่อเนื่องจนจบวัน"""
        values = self.proof.points[key]
        window = witness.account_window
        if (key[1] != "account" or key in self.proof.drops
                or "selected_counter_missing_on_observed_days" not in witness.issues
                or not window or window.preserve_allocation):
            raise ReportSourceAmbiguity()
        index = next((i for i, at in enumerate(times) if at in values), len(times))
        observed = times[index:]
        if (not observed or any(at not in values for at in observed)
                or any((key[2], at) in self.proof.account_names for at in times[:index])):
            raise ReportSourceAmbiguity()
        # รอบแรกของบัญชีใหม่ที่ส่งมาเฉพาะ ID พิสูจน์ได้เพียงค่าดิบ
        # ให้ตรวจเวลาและจำนวนตัวอย่างต่อ แต่คงสถานะรอตรวจ ไม่ตั้งยอดเปิดเป็นศูนย์
        if (key in self.proof.added_accounts and observed[0] == self.proof.timestamps[key][0]
                and self._id_only_day(key, name, observed, window, local_end)):
            return observed
        if (len(observed) < 2 or not name or window.name != name or not window.reportable
                or not self._same_name(key, name, observed)
                or window.increase != values[observed[-1]] - values[observed[0]]):
            raise ReportSourceAmbiguity()
        return observed

    def _verified_gap(self, slot, serial, key, before, first, amount, shared, start, end):
        """ยอดช่วงปิดเครื่องต้องลงในช่วงขาดการอ่านเพียงครั้งเดียว ไม่ใช่ยอดวันกลับมา"""
        prior = before.astimezone(self.zone).date()
        current = first.astimezone(self.zone).date()
        gap_day = current - timedelta(days=1)
        if (self.proof.neighbors[first][0] != before or gap_day <= prior
                or any(prior.isoformat() <= d <= current.isoformat() for d in self.frozen)):
            return False
        index = self._group_days(slot, gap_day, gap_day, shared, start, end)
        rows = index.get((serial, gap_day.isoformat(), *key), ())
        if len(rows) != 1:
            return False
        gap = rows[0]
        # คำเตือนเรื่องทะเบียนอาจมาจากวันเก่าที่เครื่องให้เฉพาะยอดรวม
        # ตรวจเฉพาะส่วนต่างดิบที่มีปลายทั้งสองครบในกลุ่ม ไม่ปลดธงชื่อหรือราคา
        allowed = _PERIOD_HOLDS
        if key[1] == "account" and key not in self.proof.drops:
            from services.roaming_report import UNREVIEWED
            if (before in self.proof.uncertain_readings or first in self.proof.uncertain_readings
                    or self.proof.points[key].get(before) is None or self.proof.points[key].get(first) is None):
                return False
            allowed = allowed | {"selected_counter_missing_on_observed_days"}
            if key in self.proof.added_accounts:
                allowed = allowed | {UNREVIEWED}
        return (gap.epoch_id == self.epoch["id"] and gap.billing_safe and not gap.estimated
                and not gap.count and gap.opening is None and gap.closing is None
                and gap.first_at is None and gap.last_at is None and not gap.gaps and not gap.account_window
                and not set(gap.issues) - allowed and gap.delta == amount
                and len(gap.covered_days) == (current - prior).days
                and gap.covered_days[0] == prior + timedelta(days=1) and gap.covered_days[-1] == current)

    def _day_delta(self, key, start, first, low, high, name, *, id_only, gap_check, local_end):
        """ตรวจส่วนเพิ่มที่จุดแรกกับจุดสุดท้ายของวันกลุ่มก่อนหน้าเท่านั้น"""
        before = self.proof.neighbors[start][0]
        if (before is None or key in self.proof.drops
                or (key in self.proof.added_accounts and first == self.proof.timestamps[key][0])):
            return high - low
        previous = self.proof.points[key].get(before)
        if previous == low:
            return high - low
        prior_day = before.astimezone(self.zone).date()
        if previous is None or previous > low or prior_day.isoformat() in self.frozen:
            raise ReportSourceAmbiguity()
        # ตัวเลขของรอบไร้ชื่อใช้ตรวจความต่อเนื่องได้เท่านั้น ห้ามยกเป็นยอดบัญชี
        registered_close = (
            key[1] == "account" and not id_only and bool(name)
            and (self.proof.registration_labels or {}).get((key[2], before)) == name
            and self.proof.account_names.get((key[2], first)) == name
        )
        if key[1] and not registered_close and not self._same_name(
                key, "" if id_only else name, (before, first), local_end=local_end):
            raise ReportSourceAmbiguity()
        if first.astimezone(self.zone).date() != prior_day + timedelta(days=1):
            if not gap_check(before, first, low - previous):
                raise ReportSourceAmbiguity()
            return high - low
        return high - previous

    def _carried_account_label(self, key, name, first):
        """ตรวจว่าชื่อในแคชมาจากรอบของเครื่องนี้จริง โดยไม่ใช้ชื่อนั้นระบุเจ้าของยอด"""
        if not name:
            return False
        values = self.proof.points[key]
        labels = self.proof.account_names
        current = first
        # เดินย้อนประวัติเครื่องพิมพ์ใน epoch เดียวกัน รวมรอบของสมาชิกที่รับช่วง
        # หากขาดจุดอ่าน เปลี่ยนชื่อ หรือตัวนับลดลง จะเชื่อมกับป้ายชื่อเดิมไม่ได้
        while (before := self.proof.neighbors[current][0]) is not None:
            label = labels.get((key[2], before))
            if (label not in ("", name) or before not in values
                    or before in self.proof.uncertain_readings or values[before] > values[current]):
                return False
            if label == name and before in self.local_times:
                return True
            current = before
        return False

    def _historical_label_only(self, key, name, first):
        """ป้ายเก่าก่อนขาดทะเบียนต้องไม่กลายเป็นชื่อผู้รับยอดในวันใหม่"""
        if key in self.proof.drops or not name:
            return False
        labels = self.proof.account_names
        i = bisect_left(self.local_times, first)
        if not i:
            return False
        prior = self.local_times[i - 1]
        # มีหลักฐานจากเครื่องนี้ตั้งแต่วันก่อนแล้วว่าเหลือเพียง ID
        if (prior.astimezone(self.zone).date() >= first.astimezone(self.zone).date()
                or prior not in self.proof.points[key] or labels.get((key[2], prior)) != ""):
            return False
        times = self.proof.timestamps[key]
        for index in range(bisect_left(times, first) - 1, -1, -1):
            at = times[index]
            label = labels.get((key[2], at))
            if at in self.proof.uncertain_readings or label is None:
                return False
            if label:
                return label == name and at in self.local_times
        return False

    def _id_only_day(self, key, name, times, window, local_end):
        # แคชอาจเก็บ ID เป็นป้ายแทนชื่อเมื่อไม่เคยพบชื่อจริง ตรวจทุกเหตุการณ์
        # ในกลุ่มก่อนรับเฉพาะยอดดิบ โดยยังบังคับให้ช่วงบัญชีนี้รอตรวจ
        _, kind, identity = key
        return (
            kind == "account" and bool(identity)
            and window is not None and not window.name and window.increase is None
            and not window.reportable and not window.preserve_allocation
            and all(self.proof.account_names.get((identity, at)) == "" for at in times)
            # ชื่อเก่าที่แคชไว้ข้ามเที่ยงคืนเป็นเพียงป้ายแสดงผล วันกลุ่มนี้ยังรอตรวจ
            and (name in ("", identity)
                 or (self.proof.registration_labels or {}).get((identity, local_end)) == name
                 or self._carried_account_label(key, name, times[0])
                 or self._historical_label_only(key, name, times[0]))
        )

    def reconcile_day(self, slot, row, first, last, shared, start, end):
        from services.roaming_report import DROP, verified_named_segments

        (day, field, kind, identity, opening, closing, delta, _, _, resets,
         review, incomplete, resolutions, samples, name) = row
        key = field, kind, identity
        local_day = first.date()
        left, right = first.astimezone(self.zone).date(), last.astimezone(self.zone).date()
        # หนึ่งวันในเครื่องอาจคร่อมสองวันกลุ่ม หรืออยู่คนละวันทั้งแถว
        # ขณะเดียวกันสมาชิกอีกเครื่องอาจอ่านต่อในวันกลุ่มที่ตรงกับวันที่เลือกแล้ว
        dates = {left, right}
        if (not start or local_day >= start) and (not end or local_day <= end) and self.by_day.get(local_day):
            dates.add(local_day)
        if (not self.proof or not self.local_times or first > last
                or first.utcoffset() != last.utcoffset() or last.date() != local_day
                or local_day.isoformat() != day
                or max(left, right, local_day) - min(left, right, local_day) > timedelta(days=1)
                or {day, left.isoformat(), right.isoformat()} & self.frozen
                or incomplete or resets):
            raise ReportSourceAmbiguity()
        midnight = datetime.combine(local_day, time.min, first.tzinfo)
        a = bisect_left(self.local_times, midnight)
        b = bisect_left(self.local_times, midnight + timedelta(days=1))
        serial = self.epoch["document"]["baseline_event"]["payload"]["serial"]
        if (samples >= 1 and b - a == samples + 1 and self.local_times[a] == first
                and self.local_times[b - 2] == last < self.local_times[b - 1]):
            raise _PendingLocalSample((slot, serial, day, *key), b - a, self.local_times[b - 1])
        if (samples < 1 or b - a != samples or self.local_times[a] != first
                or self.local_times[b - 1] != last):
            raise ReportSourceAmbiguity()

        points = self.proof.points.get(key, {})
        opening, closing, delta = _number(opening), _number(closing), _number(delta)
        resolved = json.loads(resolutions)
        # การส่งต่อทำให้ค่าเปิดจากครั้งก่อนของเครื่องนี้อาจต่างจากจุดแรกของกลุ่ม
        # ยอมรับเฉพาะจุดอ่านของตัวเองที่อยู่ติดกัน หรือฐานตั้งต้นที่ตรงกันทุกช่อง
        if resolved != []:
            if a or not self._setup_opening(resolved, key, opening):
                raise ReportSourceAmbiguity()
            previous = _stamp(self.epoch["document"]["baseline_event"]["payload"]["observed_at"])
        elif points.get(self.local_times[a - 1] if a else first) != opening:
            raise ReportSourceAmbiguity()
        else:
            previous = self.local_times[a - 1] if a else first
        # ระหว่างพักเครื่อง สมาชิกอื่นอาจมียอดวันก่อนที่รวมอยู่ในส่วนต่างของแคชนี้
        # ตรวจวันนั้นด้วย โดยไม่คัดลอกยอดไปยังวันเริ่มอ่านใหม่
        if points.get(first) != opening:
            earlier = previous.astimezone(self.zone).date()
            # เทียบทุกวันในประวัติร่วม รวมวันที่มีเพียงเครื่องอื่นอ่านสำเร็จ
            # เลือกยอดจากกลุ่มตามช่วงที่ขอ ไม่ใช้ผลต่างสะสมในเครื่องมาบวกอีก
            dates.update(self._observed_span(earlier, left))
        shared = self._group_days(slot, min(dates), max(dates), shared, start, end)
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
        if held and name == "" and self.proof.account_names.get((identity, last)) == "":
            comparison_name = self.proof.account_names.get((identity, first))
        if (increase < 0 or (delta != increase and not (held and delta == 0))
                or points.get(first) is None or points[first] < opening or points.get(last) != closing):
            raise ReportSourceAmbiguity()
        chosen = None
        peer_hold = False
        all_days_flagged = True

        def gap_check(before, first_read, amount):
            return self._verified_gap(slot, serial, key, before, first_read, amount, shared, start, end)

        for date_key in sorted(dates):
            candidates = shared.get((serial, date_key.isoformat(), *key), ())
            times = self.by_day[date_key]
            if len(candidates) != 1 or not times:
                raise ReportSourceAmbiguity()
            witness = candidates[0]
            start_of_day = times[0]
            # ตรวจยอดดิบเทียบกับวันก่อนแยกจากช่วงที่แสดงในช่องบัญชี
            # ไม่ให้หน้าที่เกิดก่อนทราบชื่อถูกคิดเป็นยอดของบัญชีนั้น
            missing_at_start = start_of_day not in points
            if missing_at_start:
                times = self._account_suffix(key, times, comparison_name, witness, last)
            # ใช้จุดแรกและสุดท้ายของวันกลุ่มตามบันทึกจริง ไม่แบ่งผลต่างของแคชตามเวลา
            # วันที่ไม่มีจุดจริงไม่สร้างยอดศูนย์ ส่วนยอดข้ามเส้นแบ่งที่พิสูจน์ไม่ได้ยังถูกกันไว้
            low, high = points.get(times[0]), points.get(times[-1])
            if low is None or high is None:
                raise ReportSourceAmbiguity()
            id_only = self._id_only_day(key, comparison_name, times, witness.account_window, last)
            expected = self._day_delta(key, start_of_day, times[0], low, high, comparison_name,
                                       id_only=id_only, gap_check=gap_check, local_end=last)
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
            if witness.account_window is not None and not id_only and not missing_at_start:
                partial = verified_named_segments(self.proof, key, times)
                if (partial is None or partial != witness.account_window
                        or partial.name != comparison_name or (partial.increase or 0) != high - low):
                    raise ReportSourceAmbiguity()
            if (witness.epoch_id != self.epoch["id"] or not witness.billing_safe
                    or witness.estimated or witness.gaps
                    or witness.covered_days != (date_key,) or witness.count != len(times)
                    or _stamp(witness.first_at) != times[0] or _stamp(witness.last_at) != times[-1]
                    or (witness.delta != expected and not withheld)
                    or witness.opening != low or witness.closing != high):
                raise ReportSourceAmbiguity()
            for t0, t1 in pairwise(times):
                v0, v1 = points.get(t0), points.get(t1)
                if v0 is None or v1 is None or v1 < v0:
                    raise ReportSourceAmbiguity()
            # การยืนยันจำนวนหน้าไม่ใช่การอนุมัติราคา ส่งต่อธงพักรอบบิลและราคาทุกครั้ง
            other_issues = set(witness.issues) - _PERIOD_HOLDS
            if kind == "user":
                # หลักฐานผู้ใช้ต้องครบทุกจุด ไม่มีการยืมชื่อหรือสถานะของบัญชีเลขเดียวกัน
                if (not identity or not comparison_name or other_issues or hold is not None
                        or key in self.proof.drops or not self._same_name(key, comparison_name, times, local_end=last)):
                    raise ReportSourceAmbiguity()
            elif kind:
                if (kind != "account" or not identity or (not comparison_name and not id_only)
                        or other_issues - self.proof.allowed_holds(key)
                        or (not id_only and partial is None and not self._same_name(
                            key, comparison_name, times, local_end=last))):
                    raise ReportSourceAmbiguity()
                # คงคำเตือนเดิมของบัญชีไว้ ห้ามสรุปว่าได้รับการตรวจแล้ว
                if hold is not None and (
                    not isinstance(hold, dict) or key not in self.proof.drops or DROP not in witness.issues
                    or _stamp(hold["at"]) >= self.by_day[left][0]
                ):
                    raise ReportSourceAmbiguity()
            elif other_issues or hold is not None or key in self.proof.drops:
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
            # กลุ่มอาจมีผู้ส่งเพียงคนเดียว ทั้งผู้ส่งและผู้รับต้องใช้ปฏิทินกลุ่ม
            # เครื่องเดี่ยวที่ไม่มีสมาชิกอื่นยังอ่านประวัติท้องถิ่นตามเดิม
            if not mixed and not conn.execute("""
                SELECT 1 FROM lan_peer_group
                WHERE (SELECT COUNT(DISTINCT origin) FROM lan_peer_members WHERE revoked=0) > 1
            """).fetchone():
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
                proof = history(conn, epoch, calendar_only=not mixed)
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
                    candidates = shared.get(k, [])
                    shifted = any(t.astimezone(zone).date().isoformat() != day for t in (first, last))
                    split_day = False
                    if not shifted and first.utcoffset() != zone.utcoffset(None):
                        # แคชนี้อาจเริ่มหลังเที่ยงคืนทั้งสองฝั่ง แต่วันกลุ่มได้เริ่มนับจาก
                        # อีกแคชแล้ว ต้องตรวจตั้งแต่จุดแรกของกลุ่มแม้เพิ่งรับหน้าที่อ่าน
                        if calendar is None:
                            calendar = _CalendarProof(conn, epoch, local_origin, proof, zone, frozen)
                        split_day = calendar.spans_other_date(first)
                    if not mixed and not shifted and not split_day:
                        # เมื่อวันตรงกันอยู่แล้ว เก็บแคชเดิม ยกเว้นต้องส่งต่อสถานะรอตรวจ
                        if not any(
                            w.account_window or _PERIOD_HOLDS.intersection(w.issues) for w in candidates
                        ):
                            continue
                    if shifted:
                        if calendar is None:
                            calendar = _CalendarProof(conn, epoch, local_origin, proof, zone, frozen)
                        witness = calendar.reconcile_day(slot, row, first, last, shared, start, end)
                        if stored_inside:
                            replacements[(slot, *k)] = witness
                        continue
                    if len(candidates) == 1 and proof and day not in frozen and not incomplete:
                        w = candidates[0]
                        # ถ้าแถวอยู่ในวันกลุ่มเดียว ให้ตรวจส่วนที่เครื่องนี้อ่านได้ก่อน
                        # รอบที่อ่านเฉพาะมิเตอร์รวมไม่ถือเป็นตัวอย่างของทุกบัญชี
                        if accepts_local(
                            w, proof, epoch, (field, kind, identity), first, last, _number(opening),
                            _number(closing), _number(delta), json.loads(resolutions or "[]"),
                            held=bool(resets or json.loads(review or "null"))
                        ):
                            replacements[(slot, *k)] = w
                            continue
                        # เมื่อเครื่องสำรองรับช่วงเป็นรอบแรกของวัน ค่าเปิดในเครื่องนี้อาจ
                        # เป็นค่าจุดแรกของกลุ่ม แต่ผลต่างเริ่มที่รอบสุดท้ายของเมื่อวาน
                        # ให้ตัวตรวจวันเทียบจำนวนตัวอย่าง เวลาและชื่อก่อนเลือกยอดกลุ่ม
                        joined_at_open = (
                            w.opening is not None and not w.issues and not w.account_window
                            and not resets and json.loads(review or "null") is None
                            and json.loads(resolutions or "[]") == [] and _stamp(w.first_at) == first
                            and _number(opening) == w.opening > w.closing - w.delta
                        )
                        if joined_at_open:
                            if calendar is None:
                                calendar = _CalendarProof(conn, epoch, local_origin, proof, zone, frozen)
                            joined_at_open = bool(calendar.local_times and calendar.local_times[0] == first)
                        prior = proof.neighbors.get(_stamp(w.first_at), (None,))[0] if w.first_at else None
                        after_gap = prior and w.day - prior.astimezone(zone).date() > timedelta(days=1)
                        if (w.opening is not None and not resets
                                and (split_day or joined_at_open or after_gap or _number(opening) < w.opening
                                     or _PERIOD_HOLDS.intersection(w.issues))):
                            # รับช่วงหลังสมาชิกอื่นอ่านข้ามเที่ยงคืน แถวในแคชอาจเริ่ม
                            # หลังเส้นแบ่ง แต่ค่าเปิดยังอยู่ก่อนยอดที่เกิดในวันก่อน
                            if calendar is None:
                                calendar = _CalendarProof(conn, epoch, local_origin, proof, zone, frozen)
                            replacements[(slot, *k)] = calendar.reconcile_day(slot, row, first, last, shared, start, end)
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
