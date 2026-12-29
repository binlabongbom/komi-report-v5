"""Read shared journal usage through the ordinary reporting boundary.

Results are derived usage, not issued invoices. Immutable ledger/detail revisions
take priority; overlapping closed days are never summed with this projection.
"""
import hashlib
import json
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from datetime import date, datetime
from fractions import Fraction

from services.billing_periods import effective_billing_day
from services.pricing import price_change_dates
from services.roaming_report import (
    SUBJECT_HOLDS,
    UNREVIEWED,
    AccountWindow,
    account_day_names,
    account_windows,
    continuous_day_zero,
    first_print_usage,
    id_print_deltas,
    measured_from_zero,
    registered_account_runs,
)
from services.slot_meter_continuity import _number
from services.web_usage_projection import CounterPoint, UsageInterval, project_points

SHARED_REMARK = 'ข้อมูลจากหลักฐาน Web ที่ใช้ร่วมกัน'


@dataclass(frozen=True)
class SharedCounterDay:
    slot: int
    serial: str
    epoch_id: str
    day: date
    field: str
    subject_type: str | None
    subject_id: str | None
    metadata: dict
    opening: Fraction | None
    closing: Fraction | None
    delta: Fraction
    count: int
    first_at: str | None
    last_at: str | None
    evidence_ids: tuple[str, ...]
    remarks: tuple[str, ...]
    issues: tuple[str, ...]
    covered_days: tuple[date, ...]
    billing_safe: bool
    estimated: bool = False
    gaps: tuple[UsageInterval, ...] = ()
    account_window: AccountWindow | None = None
    observed_zero_origin: bool = False
    first_usage: Fraction = Fraction()
    registration_run: tuple[str, date] | None = None

    def for_display(self):
        # ใช้หลังตรวจเทียบกับแคชเท่านั้น ไม่แก้สถานะของบัญชีในฐานหรือสมุดรายวัน
        if not self.observed_zero_origin:
            return self
        notes = tuple(note for note in self.remarks if not self.account_window or note != self.account_window.note)
        # เก็บเวลาและค่าที่อ่านครั้งแรกไว้จริง เพิ่มเฉพาะหน้าที่เกิดก่อนรอบแรกครั้งเดียว
        return replace(self, issues=(), account_window=None, remarks=notes,
                       delta=self.delta + self.first_usage, first_usage=Fraction())


def _settled_device_gaps(conn, slots):
    bounds = {}
    placeholders = ','.join('?' for _ in slots)
    for slot, raw in conn.execute(f"""SELECT device_slot,
            json_extract(attestation_json, '$.reconciliation.settled_meter_gap')
        FROM billing_ledger
        WHERE device_slot IN ({placeholders}) AND entry_kind='posting'
          AND json_valid(attestation_json)""", slots):
        if raw:
            gap = json.loads(raw)
            bounds.setdefault((slot, gap['epoch']), []).append((
                datetime.fromisoformat(gap['start']), datetime.fromisoformat(gap['end']), gap['counters'],
            ))
    return bounds


def _observed_account_window(proof, key, item, name, note, allocated):
    """แสดงส่วนเพิ่มที่ค่าสูงสุดก่อนรีเซ็ตกลบไว้ เฉพาะวันที่อ่านบัญชีเดิมครบทุกครั้ง"""
    if not name or name != item['metadata']['subject_name'] or key not in proof.drops:
        return None
    # ตรวจจุดต้นและปลายกับประวัติจริงอีกครั้ง ค่าศูนย์ต้องมาจากตัวนับที่อ่านได้
    values = proof.points[key]
    first, last = item['first'], item['last']
    start, end = datetime.fromisoformat(first['at']), datetime.fromisoformat(last['at'])
    opening, closing = _number(first['value']), _number(last['value'])
    if start >= end or values.get(start) != opening or values.get(end) != closing:
        return None
    if closing - opening > allocated:
        # ใช้แทนยอดแสดงผล ไม่บวกซ้ำกับส่วนที่จัดสรรแล้วและไม่คิดราคาเพิ่ม
        return AccountWindow(name, closing - opening, note, reportable=True, preserve_allocation=True)
    return None


def _restore_settled_endpoints(by_time, gaps, field, issues):
    if not by_time:
        return ()
    first, last = min(by_time), max(by_time)
    covered = []
    for start, end, counters in gaps:
        pair = counters.get(field)
        if pair is None or end < first or start > last:
            continue
        covered.append((start, end))
        # A late sample may split an interval, including on the recovery day.
        # Keep the original settlement boundary so only later usage remains.
        for stamp, value in zip((start, end), pair, strict=False):
            if stamp in by_time and by_time[stamp][0] != value:
                issues.add('same_time_counter_conflict')
            by_time.setdefault(stamp, (Fraction(value), set()))
    return covered


def load_shared_counter_days(conn, slots, *, start=None, end=None, kind='all', graph=False, report_only=False):
    """Use compact summaries and, for mixed reports, check available observations.

    Follow accepted heads and their parents. An orphan competing epoch cannot
    introduce a second usage stream. Every counter is reduced independently;
    names, paths and arrival times are not counter identities.
    """
    from database import report_read_checkpoint, report_read_components
    report_read_checkpoint()
    cache = report_read_components()
    key = ('shared-counter-days', report_only, conn.execute('PRAGMA database_list').fetchone()[2], tuple(sorted(slots)), start, end, kind, graph)
    if cache is not None and key in cache:
        return cache[key]
    result = _load_shared_counter_days(conn, slots, start=start, end=end, kind=kind, graph=graph, report_only=report_only)
    if cache is not None:
        cache[key] = result
    return result


def _load_shared_counter_days(conn, slots, *, start, end, kind, graph, report_only=False):
    from database import report_read_checkpoint
    if not slots:
        return ()
    placeholders = ','.join('?' for _ in slots)
    epochs = conn.execute(f'''WITH RECURSIVE chain(id) AS (
        SELECT epoch_id FROM slot_meter_heads WHERE device_slot IN ({placeholders})
        UNION SELECT e.parent_id FROM slot_meter_epochs e JOIN chain c ON c.id=e.id
        WHERE e.parent_id IS NOT NULL)
        SELECT e.id,e.device_slot,e.document_json,s.issues_json FROM chain c
        JOIN slot_meter_epochs e ON e.id=c.id JOIN slot_meter_epoch_state s ON s.epoch_id=e.id''', list(slots)).fetchall()
    cfg = conn.execute("SELECT value FROM settings WHERE key='billing_day'").fetchone()
    billing_day = effective_billing_day(cfg[0] if cfg else None)
    prices = {}
    result = []
    settled_gaps = _settled_device_gaps(conn, slots) if kind == 'device' else {}
    for epoch_id, slot, raw_epoch, raw_issues in epochs:
        report_read_checkpoint()
        epoch = json.loads(raw_epoch)
        anchor = epoch['document']['baseline_event']['payload']
        serial = anchor['serial']
        column = 'device_json' if kind == 'device' else 'document_json'
        clauses, parameters = ['epoch_id=?'], [epoch_id]
        if start is not None:
            clauses.append('record_date>=?')
            parameters.append(start.strftime('%Y-%m') + '-01')
        if end is not None:
            clauses.append('record_date<=?')
            parameters.append(end.strftime('%Y-%m') + '-31')
        summary_rows = [(d, raw, 0) for d, raw in conn.execute(
            f'SELECT record_date,{column} FROM shared_report_days WHERE {" AND ".join(clauses)} ORDER BY record_date', parameters)]
        # Whole months outside the selected window provide previous maxima and
        # the next actual point. No daily detail for those months is decoded.
        for bound, operator, position in ((start, '<', -1), (end, '>', 1)):
            if bound is not None:
                summary_rows.extend((d, raw, position) for d, raw in conn.execute(
                    f'SELECT record_date,{column} FROM shared_report_months WHERE epoch_id=? AND record_date {operator} ? ORDER BY record_date',
                    (epoch_id, bound.strftime('%Y-%m'))))
        summary_rows.sort(key=lambda row: row[0])
        if not summary_rows:
            continue
        web_days, counters, schemas = set(), {}, set()
        billing_safe = True
        digest = hashlib.sha256()
        epoch_issues = set(json.loads(raw_issues))
        from services.roaming_report import DROP, history
        proof = None
        if report_only and (DROP in epoch_issues or UNREVIEWED in epoch_issues or kind != 'device'):
            proof = history(conn, epoch)
            if DROP in epoch_issues and proof and proof.drops and all(k[1] for k in proof.drops):
                epoch_issues.remove(DROP)
        from services.shared_report_index import epoch_calendar
        zone = epoch_calendar(conn, epoch)
        # เมื่อมีผู้ส่งรายเดียว ให้ทั้งสองเครื่องตรวจชื่อจากเหตุการณ์ชุดเดียวกัน
        # หลักฐานนี้ไม่ปลดสถานะพักยอดของเครื่องหรือยืนยันการเรียกเก็บ
        names_proof = proof
        if report_only and (kind != 'device' or UNREVIEWED in epoch_issues) and proof is None:
            names_proof = history(conn, epoch, calendar_only=True)
        # ธงในฐานเป็นของทั้งรอบการตั้งค่า รายงานแยกตามบัญชีจากข้อมูลที่ตรวจแล้ว
        # ส่วนการยืนยันยอดเรียกเก็บยังต้องตรวจธงเดิมของทั้งรอบเสมอ
        added_accounts = frozenset()
        if UNREVIEWED in epoch_issues and names_proof and names_proof.added_accounts:
            added_accounts = names_proof.added_accounts
            epoch_issues.remove(UNREVIEWED)
        original_names = names_proof
        id_prints = id_print_deltas(original_names, zone) if kind == 'subject' and report_only else {}
        runs = registered_account_runs(original_names, zone, end) if kind == 'subject' and report_only else {}
        if report_only and kind != 'device':
            from services.roaming_report import display_names
            if names_proof is None and not conn.execute("SELECT 1 FROM lan_peer_group").fetchone():
                local = history(conn, epoch, local_names_only=True)
                if local:
                    # การอนุมัติวันเริ่มเก็บและยอดย้อนหลังยังใช้เงื่อนไขเดิมของกลุ่ม
                    names_proof = local._replace(added_accounts=frozenset(), new_starts={})
            names_proof = display_names(names_proof, zone, end)
        day_names = account_day_names(names_proof, zone)
        user_day_names = account_day_names(names_proof, zone, "user")
        offset = int(zone.utcoffset(None).total_seconds())
        unindexed_days = conn.execute('''SELECT DISTINCT date(w.observed_at,?)
            FROM slot_meter_assignments a JOIN web_observations w ON w.event_id=a.event_id
            LEFT JOIN shared_report_events s ON s.epoch_id=a.epoch_id AND s.event_id=a.event_id
            WHERE a.epoch_id=? AND s.event_id IS NULL''', (f'{offset} seconds', epoch_id)).fetchall()
        if unindexed_days:
            epoch_issues.add('shared_report_index_incomplete')
            # Known archived Web days are not days without any Web reading.
            web_days.update(date.fromisoformat(row[0]) for row in unindexed_days)
        for day_text, raw, position in summary_rows:
            report_read_checkpoint()
            data = json.loads(raw)
            digest.update(raw.encode())
            web_days.update(date.fromisoformat(d) for d in data['days'])
            schemas.update(data['schemas'])
            billing_safe &= data.get('billing_safe', False)
            epoch_issues.update(data['issues'])
            for key, item in data['counters'].items():
                day = date.fromisoformat(day_text) if position == 0 else datetime.fromisoformat(
                    item['last' if position < 0 else 'first']['at']).date()
                field, subject_type, subject_id = json.loads(key)
                if kind == 'device' and subject_type is not None:
                    continue
                if kind == 'subject' and (subject_type not in {'user', 'account', 'track'}
                        or field != f'counter.{subject_type}.total.total'):
                    continue
                counters.setdefault(key, []).append((day, item, data['count']))
        if len(schemas) > 1:
            epoch_issues.add('normalization_schema_changed')
        if slot not in prices:
            prices[slot] = price_change_dates(conn, slot)
        changes = prices[slot]
        for key, days in counters.items():
            report_read_checkpoint()
            field, subject_type, subject_id = json.loads(key)
            by_time, details, issues = {}, {}, set(epoch_issues)
            counter = (field, subject_type, subject_id)
            if counter in added_accounts:
                issues.add(UNREVIEWED)
            labels = user_day_names if subject_type == 'user' else day_names
            windows = account_windows(names_proof, counter, zone, day_names=labels)
            initial_usage = first_print_usage(names_proof, counter, zone)
            zero_days = measured_from_zero(names_proof, counter, zone, initial_usage)
            if proof and (field, subject_type or '', subject_id or '') in proof.drops:
                issues.add(DROP)
            dates = [day for day, _, _ in days]
            first_index = bisect_left(dates, start) if start is not None else 0
            last_index = bisect_right(dates, end) if end is not None else len(days)
            high_before = Fraction()
            # Preserve the maximum before the selected window without replaying
            # its intervals or fabricating a new reading at the window boundary.
            for _, item, _ in days[:first_index]:
                high_before = max(high_before, _number(item['high']['value']))
            selected_indexes = set(range(max(0, first_index - 1), min(len(days), last_index + 1)))
            for index, (day, item, observed_count) in enumerate(days):
                issues.update(item['issues'])
                if index not in selected_indexes:
                    continue
                details[day] = item
                if item['count'] < observed_count:
                    issues.add('selected_counter_missing_on_observed_days')
                selected_points = ('last',) if index < first_index else ('first',) if index >= last_index else ('first', 'high', 'last')
                for which in selected_points:
                    p = item[which]
                    stamp = datetime.fromisoformat(p['at'])
                    previous = by_time.get(stamp)
                    value = _number(p['value'])
                    if previous is None or value > previous[0]:
                        by_time[stamp] = (value, {p['id']})
                    elif value == previous[0]:
                        previous[1].add(p['id'])
            covered = _restore_settled_endpoints(by_time, settled_gaps.get((slot, epoch_id), ()), field, issues)
            points = tuple(CounterPoint(at, value, tuple(sorted(ids))) for at, (value, ids) in sorted(by_time.items()))
            projection = project_points(points, epoch_id=epoch_id, web_days=web_days, issues=issues,
                billing_day=billing_day, price_change_dates=changes,
                revision_data={'epoch': epoch_id, 'counter': key, 'summaries': digest.hexdigest(),
                               'start': str(start), 'end': str(end), 'billing_day': billing_day,
                               'price_dates': [d.isoformat() for d in changes]}, opening_high=high_before)
            daily = {}
            for interval in projection.intervals:
                if any(left <= interval.start.at and interval.end.at <= right for left, right in covered):
                    continue
                allocation_days = interval.empty_days if graph and interval.empty_days else (interval.allocation_day,)
                amount = interval.amount / len(allocation_days)
                for day in allocation_days:
                    bucket = daily.setdefault(day, [Fraction(), set(), set(), set(), False, set(), []])
                    bucket[0] += amount
                    if interval.remark:
                        bucket[1].add(interval.remark)
                    bucket[2].update(interval.holds)
                    bucket[3].update(interval.start.evidence_ids + interval.end.evidence_ids)
                    bucket[4] |= bool(graph and interval.empty_days)
                    bucket[5].update((*interval.empty_days, interval.end.at.date()))
                    if kind == 'device' and not graph and interval.empty_days:
                        bucket[6].append(interval)
                if report_only and kind == 'subject' and interval.empty_days and interval.amount > 0:
                    # Expose the whole evidence interval wherever it overlaps the
                    # filter. A context-only row must not allocate any pages.
                    left, right = interval.start.at.date(), interval.end.at.date()
                    first = max(left, start) if start else left
                    last = min(right, end) if end else right
                    if first <= last:
                        context_day = min(last, max(first, interval.allocation_day))
                        bucket = daily.setdefault(context_day, [Fraction(), set(), set(), set(), False, set(), []])
                        bucket[1].add(interval.remark)
                        bucket[3].update(interval.start.evidence_ids + interval.end.evidence_ids)
                        bucket[5].update((*interval.empty_days, right))
                        bucket[6].append(interval)
            # Include actual first readings even at zero usage; a used printer's
            # opening meter is a baseline, never a new usage charge.
            for day in details:
                daily.setdefault(day, [Fraction(), set(), set(), set(), False, {day}, []])
            for day, (amount, remarks, holds, evidence, estimated, covered_days, gaps) in sorted(daily.items()):
                if (start is not None and day < start) or (end is not None and day > end):
                    continue
                item = details.get(day)
                # Allocation-only rows use the interval's next real metadata;
                # they never invent an opening/closing read or sample timestamp.
                metadata_item = item or next((entry for d, entry, _ in days if d > day), days[-1][1])
                metadata = metadata_item['metadata']
                registration_run = None
                # An allocation-only day has no roster of its own. A registration
                # from a later read must not move a gap into a named bucket.
                if report_only and kind == 'subject' and not item and original_names and subject_type == 'account':
                    observed = datetime.fromisoformat(metadata_item['last']['at'])
                    if (subject_id, observed) in (original_names.registration_labels or {}):
                        metadata = dict(metadata, subject_name="")
                if report_only and kind == 'subject' and original_names and item and subject_type == 'account':
                    at = datetime.fromisoformat(item['last']['at'])
                    label = original_names.account_names.get((subject_id, at))
                    registered = (original_names.registration_labels or {}).get((subject_id, at))
                    if subject_id in runs:
                        first_seen, last_seen = runs[subject_id]
                        if first_seen <= datetime.fromisoformat(item['first']['at']) <= at <= last_seen:
                            registration_run = (epoch_id, last_seen.astimezone(zone).date())
                    if registered:
                        metadata = dict(metadata, current_account_label=registered)
                    elif (label and counter not in original_names.drops and at not in original_names.incomplete_for_names
                            and (not label.isdecimal() or at in original_names.verified_numeric_at)):
                        metadata = dict(metadata, current_account_label=label)
                if (names_proof and item and subject_type in ('account', 'user')
                        and (metadata.get('subject_name') or '').isdecimal()
                        and datetime.fromisoformat(item['last']['at']) in names_proof.verified_numeric_at):
                    metadata = dict(metadata, confirmed_numeric_name=True)
                flags = holds | set(projection.issues) | issues
                closing = _number(item['high']['value']) if item else None
                # ผูกช่วงที่อ่านได้กับวันและบัญชีจริงเท่านั้น ยอดตามบัญชีเรียกเก็บยังคงเดิม
                window = windows.get(day) if item else None
                if window:
                    # อนุญาตเฉพาะช่องว่างของบัญชี อย่าผ่อนข้อจำกัดของดัชนีหรือหลักฐานอื่น
                    holds_allowed = names_proof.allowed_holds(counter) if names_proof else SUBJECT_HOLDS
                    if window.reportable and (not billing_safe or flags - holds_allowed):
                        window = replace(window, reportable=False)
                    by_id = id_prints.get((subject_id, day), 0) if subject_type == "account" else 0
                    if (by_id and not window.reportable and not window.preserve_allocation
                            and billing_safe and not estimated and not (flags - holds_allowed)
                            and by_id <= _number(item['last']['value']) - _number(item['first']['value'])):
                        window = replace(window, id_print_usage=by_id,
                                         note="นับเฉพาะหน้าพิมพ์ที่ยืนยันตาม ID ภายในวัน ไม่ใช้ชื่อปัจจุบันยืนยันผู้พิมพ์ย้อนหลังหรือคิดเงิน")
                    closing = _number(item['last']['value'])
                    remarks = remarks | {window.note}
                elif proof and subject_type and DROP in flags and item:
                    from services.roaming_report import interval_note
                    # The high watermark still determines conserved usage. It
                    # must not be presented as the last observed account value.
                    closing = _number(item['last']['value'])
                    note = interval_note(proof.points.get((field, subject_type, subject_id), {}), day, zone)
                    if note:
                        remarks = remarks | {note}
                        # account_windows แยกวันที่เปลี่ยนชื่อ รีเซ็ต หรือขาดรอบออกไปก่อนแล้ว
                        if (kind == 'subject' and subject_type == 'account' and subject_id
                                and billing_safe and flags <= SUBJECT_HOLDS and not estimated
                                and covered_days == {day} and item['count'] >= 2):
                            window = _observed_account_window(
                                proof, (field, subject_type, subject_id), item,
                                day_names.get((subject_id, day)), note, amount)
                # จุดตั้งต้นศูนย์ที่ยืนยันแล้วใช้แสดงผลเท่านั้น
                # ต้องไม่ใช้แทนช่องที่หายไป หรือข้ามการรีเซ็ต/ชื่อเปลี่ยน/การพักยอด
                complete_day = item and billing_safe and not estimated and not gaps and covered_days == {day}
                observed_zero_origin = bool(
                    complete_day and flags <= {UNREVIEWED, 'selected_counter_missing_on_observed_days'}
                    and day in zero_days and zero_days[day] == (datetime.fromisoformat(item['last']['at']), closing)
                    and (closing > 0 or amount == 0)
                )
                # ธงการรีเซ็ตเก่ายังคงอยู่ที่ต้นทางและวันเดิม ยืนยันเฉพาะศูนย์ที่อ่านครบในวันที่แสดง
                if (complete_day and not observed_zero_origin and closing == amount == 0
                        and flags <= SUBJECT_HOLDS and (flags or window)):
                    observed_zero_origin = continuous_day_zero(original_names, counter, zone, day, item)
                first_usage = Fraction()
                if (observed_zero_origin and initial_usage
                        and day == names_proof.timestamps[counter][0].astimezone(zone).date()):
                    observed_zero_origin = (datetime.fromisoformat(item['first']['at']) == names_proof.timestamps[counter][0]
                                            and _number(item['first']['value']) == initial_usage
                                            and amount + initial_usage == closing)
                    if observed_zero_origin:
                        first_usage = initial_usage
                result.append(SharedCounterDay(slot, serial, epoch_id, day, field, subject_type, subject_id,
                    metadata, _number(item['first']['value']) if item else None,
                    closing, amount,
                    item['count'] if item else 0, item['first']['at'] if item else None,
                    item['last']['at'] if item else None,
                    tuple(sorted(evidence | ({item['first']['id'], item['high']['id'], item['last']['id']} if item else set()))),
                    tuple(sorted({SHARED_REMARK} | remarks)), tuple(sorted(flags)), tuple(sorted(covered_days)),
                    billing_safe, estimated, tuple(gaps), window, observed_zero_origin, first_usage, registration_run))
    return tuple(result)


def _blocked_source_days(conn, rows, kind, blocked):
    """Include a resumed read just outside the selected report window.

    A legacy Monday row may already contain the entire weekend delta. Selecting
    Sunday alone must not bypass that overlap guard and charge it again.
    """
    if not rows:
        return set()
    slots = sorted({r.slot for r in rows})
    start = min(d for r in rows for d in r.covered_days).isoformat()
    end = max(d for r in rows for d in r.covered_days).isoformat()
    placeholders = ','.join('?' for _ in slots)
    if kind == 'raw':
        query = f'''SELECT device_slot,device_serial_snapshot,canonical_field,subject_type,subject_id,record_date
            FROM daily_raw_counter_records WHERE device_slot IN ({placeholders}) AND record_date BETWEEN ? AND ?'''
        for slot, serial, field, subject, subject_id, day in conn.execute(query, [*slots, start, end]):
            blocked.setdefault((slot, serial, field, subject or None, subject_id or None), set()).add(date.fromisoformat(day))
    else:
        query = f'''SELECT device_slot,source_json,subject_type,subject_id,record_date FROM daily_subject_records
            WHERE device_slot IN ({placeholders}) AND record_date BETWEEN ? AND ?'''
        from services.subject_history import _source_identity
        for slot, raw, subject, subject_id, day in conn.execute(query, [*slots, start, end]):
            serial = _source_identity(raw, slot)[2]
            blocked.setdefault((slot, serial, subject, subject_id), set()).add(date.fromisoformat(day))
    # Closed archived detail is an overlap boundary without unpacking its file.
    return {(slot, date.fromisoformat(day)) for slot, day in conn.execute(f'''
        SELECT device_slot,record_date FROM report_archive_days WHERE kind=?
        AND device_slot IN ({placeholders}) AND record_date BETWEEN ? AND ?''', [kind, *slots, start, end])}


def raw_records(conn, slots, *, start=None, end=None, existing=()):
    from services.raw_counter_history import RawCounterDailyRecord
    from services.web_evidence_report import review_labels
    rows = load_shared_counter_days(conn, slots, start=start, end=end, report_only=True)
    if not rows:
        return ()
    blocked = {}
    for r in existing:
        blocked.setdefault((r.device_slot, r.device_serial_snapshot, r.canonical_field,
                            r.subject_type or None, r.subject_id or None), set()).add(r.record_date)
    archived = _blocked_source_days(conn, rows, 'raw', blocked)
    return tuple(RawCounterDailyRecord(
        device_slot=r.slot, record_date=r.day, canonical_field=r.field,
        label=r.metadata['label'], source_path=r.metadata['source_path'],
        subject_type=r.subject_type or '', subject_id=r.subject_id or '',
        subject_name=(r.account_window.name or r.subject_id) if r.account_window else r.metadata['subject_name'] or '',
        account_window=r.account_window,
        opening_value=float(r.opening) if r.opening is not None else None,
        closing_value=float(r.closing) if r.closing is not None else None,
        delta_value=float(r.delta), reset_count=0, sample_count=r.count,
        first_success=r.first_at, last_success=r.last_at, source_name='shared-web',
        device_name_snapshot=r.metadata['printer_name'], device_serial_snapshot=r.serial,
        incomplete=bool(r.issues or r.account_window), pending_review=bool(r.issues or r.account_window),
        remarks=r.remarks + ((review_labels(r.issues),) if r.issues else ()),
    ) for r in map(SharedCounterDay.for_display, rows) if not any((r.slot, d) in archived for d in r.covered_days)
        if not blocked.get((r.slot, r.serial, r.field, r.subject_type, r.subject_id), set()).intersection(r.covered_days))


def subject_records(conn, slots, *, start=None, end=None, existing=()):
    from services.subject_history import SubjectDailyRecord
    from services.web_evidence_report import review_labels
    rows = load_shared_counter_days(conn, slots, start=start, end=end, kind='subject', report_only=True)
    if not rows:
        return ()
    blocked = {}
    for r in existing:
        blocked.setdefault((r.device_slot, r.device_serial_snapshot, r.subject_type, r.subject_id), set()).add(r.record_date)
    archived = _blocked_source_days(conn, rows, 'subject', blocked)
    return tuple(SubjectDailyRecord(
        device_slot=r.slot, record_date=r.day, subject_type=r.subject_type,
        subject_id=r.subject_id, subject_name=(r.account_window.name if r.account_window else r.metadata['subject_name']) or r.subject_id,
        opening_total=float(r.opening) if r.opening is not None else None,
        closing_total=float(r.closing) if r.closing is not None else None,
        delta_total=float(r.delta) if not r.account_window or r.account_window.preserve_allocation else 0.0,
        reset_count=0,
        missing_baseline='counter_without_reviewed_baseline' in r.issues,
        sample_count=r.count, first_success=r.first_at, last_success=r.last_at,
        incomplete=bool(r.issues or r.account_window), warnings=r.remarks + ((review_labels(r.issues),) if r.issues else ()),
        account_window=r.account_window,
        confirmed_numeric_name=r.metadata.get('confirmed_numeric_name', False),
        current_account_label=r.metadata.get('current_account_label'),
        registration_run=r.registration_run,
        gap_intervals=tuple(
            (gap.start.at.isoformat(), gap.end.at.isoformat(), float(gap.amount), r.serial)
            for gap in r.gaps
        ),
        allocated_gap_usage=sum(float(gap.amount) for gap in r.gaps if gap.allocation_day == r.day),
        device_identity=f'serial:{r.serial}', device_name_snapshot=r.metadata['printer_name'],
        device_serial_snapshot=r.serial,
    ) for r in map(SharedCounterDay.for_display, rows) if not any((r.slot, d) in archived for d in r.covered_days)
        if not blocked.get((r.slot, r.serial, r.subject_type, r.subject_id), set()).intersection(r.covered_days))
