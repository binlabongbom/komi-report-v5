"""Explicit first accounting of shared Web history; issued rows stay immutable.

Derived daily sources are labelled with their real evidence. Missing-day
allocations have no invented successful reads. Closed/legacy overlaps must use
the existing amendment workflow, never a second first posting.
"""
import hashlib
import json
from collections import defaultdict
from datetime import UTC, date, datetime
from pathlib import Path

from database import _open, config_write_transaction, get_db_path
from services.billing_ledger import _basis_points, _cents, _price_meter_charge, _source_hash, post_daily_record
from services.daily_cache import DailyCacheStore
from services.peer_change_events import committed, notify_local_change
from services.pricing import CostCategory, PricingRepository, quantity_first_amounts
from services.reconciliation import reconcile_web_counters
from services.shared_report_history import load_shared_counter_days

_AUTO_GAP_START = "automatic_gap_billing_since"
_TOTAL_METER = "counter.total.total"


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def _verified_shared_deltas(rows, day):
    if not rows or len({(row.serial, row.epoch_id) for row in rows}) != 1:
        return None
    if any(row.day != day or row.estimated or row.issues or not row.billing_safe
           or row.covered_days != (day,) or row.delta.denominator != 1 or row.delta < 0 for row in rows):
        return None
    deltas = {row.field: int(row.delta) for row in rows}
    if len(deltas) != len(rows) or not reconcile_web_counters(deltas).billing_safe:
        return None
    return deltas


def capture_shared_meter_charge(conn, slot: int, day: date, state: dict) -> dict | None:
    rows = load_shared_counter_days(conn, [slot], start=day, end=day, kind="device")
    return price_verified_day(conn, slot, day, state, rows)


def price_verified_day(conn, slot, day, state, rows):
    deltas = _verified_shared_deltas(rows, day)
    if deltas is None or rows[0].serial != state.get("device_identity", {}).get("serial"):
        return None
    for table in ("daily_meter_records", "billing_ledger", "report_archive_days"):
        if conn.execute(f"SELECT 1 FROM {table} WHERE device_slot=? AND record_date=? LIMIT 1",
                        (slot, day.isoformat())).fetchone():
            return None
    observed_at = max((row.last_at for row in rows if row.last_at), default=None)
    if observed_at is None:
        return None
    charge = _price_meter_charge(
        conn, slot, day, deltas,
        {row.field: (row.metadata["label"], row.metadata["source_path"]) for row in rows}, observed_at,
    )
    if charge is not None:
        charge["shared_epoch"] = rows[0].epoch_id
        charge["shared_serial"] = rows[0].serial
    return charge


def recorded_shared_meter_charge(state: dict, rows, day: date) -> dict | None:
    charge = state.get("recorded_meter_charge")
    if not isinstance(charge, dict) or not rows:
        return None
    if (charge.get("shared_epoch"), charge.get("shared_serial")) != (rows[0].epoch_id, rows[0].serial):
        return None
    deltas = _verified_shared_deltas(rows, day)
    if deltas is not None and charge.get("delta_hash") == _source_hash(deltas):
        return charge
    return None


def _post_reviewed_row(conn, slot, row, *, actor, reason, digest):
    stamp = datetime.now(UTC).isoformat()
    source = {**row['source'], 'review': {'actor': actor, 'reason': reason, 'digest': digest}}
    record_id = conn.execute('''INSERT INTO daily_meter_records(device_slot,record_date,opening_json,closing_json,
        delta_json,category_json,source_json,first_success,last_success,sample_count,error_count,incomplete,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,0,0,?) RETURNING id''',
        (slot, row['day'], _json(row['opening']), _json(row['closing']), _json(row['delta']),
         _json(row['categories']), _json(source), row['first_success'], row['last_success'], row['sample_count'], stamp)).fetchone()[0]
    ledger_id = post_daily_record(record_id, connection=conn)
    actual = conn.execute('SELECT entry_kind,gross_cents,net_cents FROM billing_ledger WHERE id=?', (ledger_id,)).fetchone()
    if actual != ('posting', row['gross_cents'], row['net_cents']):
        raise ValueError('ยอดบัญชีไม่ตรงกับรายการที่ตรวจ')
    return ledger_id


def _verified_gap(rows):
    if not rows or any(len(row.gaps) != 1 for row in rows):
        return None
    first = rows[0].gaps[0]
    counters = {}
    for row in rows:
        gap = row.gaps[0]
        if (row.issues or not row.billing_safe or row.estimated or gap.holds
                or (gap.start.at, gap.end.at, gap.empty_days) != (first.start.at, first.end.at, first.empty_days)
                or row.delta != gap.amount or gap.amount != gap.end.value - gap.start.value
                or not gap.start.evidence_ids or not gap.end.evidence_ids
                or gap.start.value.denominator != 1 or gap.end.value.denominator != 1):
            return None
        counters[row.field] = [int(gap.start.value), int(gap.end.value)]
    if _TOTAL_METER not in counters or len(counters) != len(rows):
        return None
    return {'epoch': rows[0].epoch_id, 'start': first.start.at.isoformat(),
            'end': first.end.at.isoformat(), 'counters': counters}


class SharedBillingService:
    def __init__(self, *, today=date.today):
        self.path = Path(get_db_path()).resolve()
        self.today = today

    def _preview(self, conn, slot, start, end, *, gap_rows=None, today=None):
        if type(slot) is not int or slot not in range(3) or not isinstance(start, date) or not isinstance(end, date) or not 0 <= (end-start).days <= 92:
            raise ValueError('เลือก Slot และช่วงวันที่ไม่เกิน 93 วัน')
        rows = (load_shared_counter_days(conn, [slot], start=start, end=end, kind='device')
                if gap_rows is None else gap_rows)
        groups = {}
        for row in rows:
            groups.setdefault(row.day, []).append(row)
        cfg = dict(conn.execute('SELECT key,value FROM settings'))
        policy = {k: cfg.get(k, d) for k, d in (('billing_day','25'), ('waste_paper_pct','0'), ('pricing_mode','shared'))}
        pricing = PricingRepository()
        cache = DailyCacheStore()
        ready, blocked = [], []
        today = today or self.today()
        for day, items in sorted(groups.items()):
            if not any(r.delta for r in items):
                continue
            reasons = {flag for r in items for flag in r.issues}
            if day >= today:
                reasons.add('day_not_closed')
            if len({(r.serial, r.epoch_id) for r in items}) != 1:
                reasons.add('multiple_slot_epochs')
            if not all(r.billing_safe for r in items):
                reasons.add('unverified_web_totals')
            if any(r.delta.denominator != 1 or r.delta < 0 for r in items):
                reasons.add('non_integer_or_negative_usage')
            covered = sorted({d.isoformat() for r in items for d in r.covered_days} | {day.isoformat()})
            placeholders = ','.join('?' for _ in covered)
            for table in ('daily_meter_records', 'billing_ledger', 'report_archive_days'):
                if conn.execute(f'SELECT 1 FROM {table} WHERE device_slot=? AND record_date IN ({placeholders}) LIMIT 1', [slot, *covered]).fetchone():
                    reasons.add('existing_account_or_legacy_source')
            delta = {r.field: int(r.delta) for r in items if r.delta.denominator == 1}
            if not reconcile_web_counters(delta).billing_safe:
                reasons.add('usage_totals_not_reconciled')
            state = (cache.load(slot, day) or {}) if gap_rows is None else {}
            charge = recorded_shared_meter_charge(state, items, day)
            if gap_rows is None and not reasons:
                from services.group_meter_receipts import resolve
                charge = resolve(conn, items, day, charge, state)
            price_row = conn.execute('SELECT 1 FROM price_history WHERE device_slot=? AND effective_date<=? LIMIT 1', (slot, day.isoformat())).fetchone()
            if charge is None and (not price_row or policy['pricing_mode'] == 'deferred'):
                reasons.add('missing_price')
            if reasons:
                blocked.append({'day': day.isoformat(), 'reasons': sorted(reasons)})
                continue
            first = items[0]
            source = {'kind':'shared-web-reviewed', 'epoch':first.epoch_id,
                'evidence_ids': sorted({key for r in items for key in r.evidence_ids}),
                'covered_days': covered, 'remarks': sorted({s for r in items for s in r.remarks}),
                'reconciliation': {'billing_safe': True, 'basis': 'verified_shared_web_projection'},
                'device_identity': {'serial':first.serial, 'name':first.metadata['printer_name'], 'host':first.metadata['host']}}
            if charge is not None:
                categories, cents = charge["category"], charge["price_cents"]
                gross, net = charge["gross_cents"], charge["net_cents"]
                source["recorded_meter_charge"] = charge
            else:
                categories = {key: category.value for key, category in pricing.get_categories(
                    slot, day, {r.field: (r.metadata['label'], r.metadata['source_path']) for r in items},
                ).items()}
                prices = pricing.get_prices(slot, day)
                cents = {c.value: _cents(prices.price(c)) for c in CostCategory}
                discount = _basis_points(float(policy['waste_paper_pct']))
                gross, net, _audit = quantity_first_amounts(delta, categories, cents, discount)
            ready.append({'day':day.isoformat(), 'delta':delta, 'categories':categories, 'prices':cents,
                'gross_cents':gross, 'net_cents':net,
                'source':source,
                'opening': {r.field:int(r.opening) for r in items if r.opening is not None and r.opening.denominator == 1},
                'closing': {r.field:int(r.closing) for r in items if r.closing is not None and r.closing.denominator == 1},
                'first_success': min((r.first_at for r in items if r.first_at), default=None),
                'last_success': max((r.last_at for r in items if r.last_at), default=None),
                'sample_count': max(r.count for r in items)})
        body = {'path':str(self.path), 'slot':slot, 'start':start.isoformat(), 'end':end.isoformat(),
                'policy':policy, 'ready':ready, 'blocked':blocked}
        return {**body, 'digest': hashlib.sha256(_json(body).encode()).hexdigest()}

    def enable_automatic_gaps(self, today: date) -> None:
        """Only automate gaps allocated from this installation's first enabled day."""
        with _open(commit=False) as conn:
            if conn.execute('SELECT 1 FROM web_observation_state WHERE key=?', (_AUTO_GAP_START,)).fetchone():
                return
        with _open() as conn:
            conn.execute('INSERT OR IGNORE INTO web_observation_state VALUES(?,?)',
                         (_AUTO_GAP_START, today.isoformat()))

    def _automatic_gap_plan(self, conn, today, allowed):
        marker = conn.execute('SELECT value FROM web_observation_state WHERE key=?', (_AUTO_GAP_START,)).fetchone()
        if marker is None:
            return []
        fleet = conn.execute('''SELECT d.slot,d.host,d.serial,h.epoch_id FROM devices d
            LEFT JOIN slot_meter_heads h ON h.device_slot=d.slot WHERE d.enabled=1 ORDER BY d.slot''').fetchall()
        if not fleet or any(not serial or not epoch for _, _, serial, epoch in fleet):
            return []
        if allowed is not None and frozenset((slot, host, serial) for slot, host, serial, _ in fleet) != allowed:
            return []
        candidates = conn.execute('''WITH readings AS (
            SELECT d.slot, r.record_date,
                   lag(r.record_date) OVER (PARTITION BY d.slot ORDER BY r.record_date) AS before_gap
            FROM devices d JOIN slot_meter_heads h ON h.device_slot=d.slot
            JOIN shared_report_days r ON r.epoch_id=h.epoch_id
            WHERE d.enabled=1 AND r.record_date<=?
              AND r.record_date>=COALESCE((SELECT max(prior.record_date)
                    FROM shared_report_days prior WHERE prior.epoch_id=h.epoch_id
                      AND prior.record_date<=?), ?)
        ), gaps AS (
            SELECT slot, before_gap, record_date AS resumed, date(record_date, '-1 day') AS allocated
            FROM readings WHERE julianday(record_date)-julianday(before_gap)>1
        )
        SELECT slot,before_gap,resumed,allocated FROM gaps g WHERE allocated>=?
          AND NOT EXISTS (SELECT 1 FROM daily_meter_records
                          WHERE device_slot=g.slot AND record_date=g.allocated)
          AND NOT EXISTS (SELECT 1 FROM billing_ledger
                          WHERE device_slot=g.slot AND record_date=g.allocated)
        ORDER BY before_gap,resumed,slot''', (today.isoformat(), marker[0], marker[0], marker[0])).fetchall()
        if not candidates:
            return []
        current = {slot: (host, serial, epoch) for slot, host, serial, epoch in fleet}
        opening_day = min(date.fromisoformat(before) for _, before, _, _ in candidates)
        reports = load_shared_counter_days(conn, tuple(current), start=opening_day, end=today, kind='device')
        by_device = defaultdict(list)
        by_day = defaultdict(list)
        for row in reports:
            if current[row.slot] != (row.metadata['host'], row.serial, row.epoch_id):
                continue
            by_device[row.slot].append(row)
            by_day[row.slot, row.day].append(row)
        windows = []
        for slot, before, resumed, allocated in candidates:
            start, end = date.fromisoformat(before), date.fromisoformat(resumed)
            entry = (slot, date.fromisoformat(allocated))
            if windows and start < windows[-1][1]:
                first, last, entries = windows[-1]
                entries.append(entry)
                windows[-1] = (first, max(last, end), entries)
            else:
                windows.append((start, end, [entry]))
        plan = []
        for start, end, group in windows:
            if not all(self._fleet_evidence_covers(by_device[slot], start, end) for slot in current):
                continue
            entries = []
            for slot, day in group:
                rows = by_day[slot, day]
                if not any(row.delta for row in rows):
                    continue
                gap = _verified_gap(rows)
                if gap is None:
                    break
                review = self._preview(conn, slot, day, day, gap_rows=rows, today=today)
                if not review['ready'] or review['blocked']:
                    break
                row, = review['ready']
                row['source']['reconciliation']['settled_meter_gap'] = gap
                row['source']['remarks'] = [
                    'ยอดสะสมข้ามวันจากผลอ่าน Web ที่ตรวจสอบแล้ว ระบบลงบัญชีอัตโนมัติหลังตรวจครบทุกเครื่อง'
                ]
                entries.append((slot, row, _source_hash(row['source'])))
            else:
                plan.extend(entries)
        return plan

    @staticmethod
    def _fleet_evidence_covers(rows, start, end):
        observations = [row.day for row in rows if row.field == _TOTAL_METER and row.count]
        return (bool(observations) and min(observations) <= start and max(observations) >= end
                and all(row.billing_safe and not row.issues and not row.estimated
                        for row in rows if start <= row.day <= end))

    def post_verified_gaps(self, today: date, *, allowed=None):
        """Post a complete fleet's recovered gaps through the regular ledger."""
        with _open(commit=False) as conn:
            conn.execute('BEGIN')
            if not self._automatic_gap_plan(conn, today, allowed):
                return ()
        with config_write_transaction() as conn:
            plan = self._automatic_gap_plan(conn, today, allowed)
            posted = tuple((slot, row['day'], _post_reviewed_row(
                conn, slot, row, actor='system:verified-meter-gap',
                reason='ตรวจหลักฐานมิเตอร์ครบทุกเครื่องหลังกลับมาอ่านได้', digest=digest,
            )) for slot, row, digest in plan)
        if posted:
            committed(self.path)
        return posted

    def preview(self, slot, start, end):
        with _open(commit=False) as conn:
            conn.execute('BEGIN')
            return self._preview(conn, slot, start, end)

    @notify_local_change
    def confirm(self, review, *, actor, reason):
        if (Path(get_db_path()).resolve() != self.path or review.get('path') != str(self.path)
                or not isinstance(actor, str) or not 1 <= len(actor.strip()) <= 256
                or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 300):
            raise ValueError('ต้องระบุผู้ยืนยันและเหตุผลในฐานข้อมูลที่ตรวจไว้')
        body = {k:v for k,v in review.items() if k != 'digest'}
        if hashlib.sha256(_json(body).encode()).hexdigest() != review.get('digest'):
            raise ValueError('รายการตรวจถูกเปลี่ยน กรุณาตรวจใหม่')
        key = 'shared_billing:' + review['digest']
        with config_write_transaction() as conn:
            receipt = conn.execute('SELECT new_value FROM config_log WHERE config_key=?', (key,)).fetchone()
            if receipt:
                saved = json.loads(receipt[0])
                if (saved['actor'], saved['reason']) != (actor.strip(), reason.strip()):
                    raise ValueError('คำยืนยันซ้ำต้องใช้เหตุผลเดิม')
                return saved['ledger_ids']
            current = self._preview(conn, review['slot'], date.fromisoformat(review['start']), date.fromisoformat(review['end']))
            if current != review:
                raise ValueError('หลักฐาน ราคา หรือบัญชีเปลี่ยนหลังตรวจ กรุณาตรวจใหม่')
            if not review['ready']:
                raise ValueError('ไม่มีรายการใหม่ที่พร้อมลงบัญชี')
            stamp = datetime.now(UTC).isoformat()
            ids = [_post_reviewed_row(conn, review['slot'], row, actor=actor.strip(),
                                      reason=reason.strip(), digest=review['digest']) for row in review['ready']]
            conn.execute('INSERT INTO config_log(config_key,old_value,new_value,changed_at) VALUES(?,?,?,?)',
                (key, '', _json({'actor':actor.strip(), 'reason':reason.strip(), 'ledger_ids':ids}), stamp))
            return ids
