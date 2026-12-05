"""Read-only presentation of trusted interval evidence, never meter admission.

No protected persistent witness exists in production. Peer acknowledgements,
import dates, cached errors, reconnect state and the wall clock cannot supply
its bounds. The provider is closed and has no settings/env/file selector.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import sqlite3

from i18n import tr
from services.reader_jobs import ReadScope

TIMES = ('last_verified_at', 'first_failure_at', 'reconnected_at', 'reviewed_at', 'covered_through_at')


@dataclass(frozen=True)
class IntervalWitness:
    scope: ReadScope
    episode: str
    revision: int
    phase: str
    last_verified_at: str | None = None
    first_failure_at: str | None = None
    reconnected_at: str | None = None
    reviewed_at: str | None = None
    covered_through_at: str | None = None
    pending: int | None = None
    coverage_complete: bool = False


def verified_interval_witnesses(conn):
    """Dormant protected provider; no real issuer/storage/lineage is approved.

    A future provider must authenticate persistent witnesses, scope/registration,
    clock provenance and monotonic recovery state before returning typed values.
    Tests replace this function with a synthetic persistent fixture reader.
    """
    return ()


def _time(value):
    if not isinstance(value, str):
        raise ValueError('Not an established timestamp')
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError('Interval evidence requires an explicit timezone')
    return stamp


def unavailable():
    return {'state': 'unavailable', 'slot': None, 'pending': None,
            **{name: None for name in TIMES}}


def present(witness):
    """Validate only the presentation contract; this is not witness verification."""
    if not isinstance(witness, IntervalWitness):
        return unavailable()
    try:
        witness.scope.document()
        if (type(witness.episode) is not str or not 1 <= len(witness.episode) <= 256
                or type(witness.revision) is not int or witness.revision < 1
                or witness.phase not in {'healthy', 'outage', 'reconnected', 'reviewed', 'incomplete'}
                or type(witness.coverage_complete) is not bool
                or witness.pending is not None and (type(witness.pending) is not int or not 0 <= witness.pending < 2**63)):
            return unavailable()
        values = {name: getattr(witness, name) for name in TIMES}
        stamps = {name: _time(value) for name, value in values.items() if value is not None}
        ordered = [stamps[name] for name in TIMES[:4] if name in stamps]
        if ordered != sorted(ordered):
            return unavailable()
        if ('covered_through_at' in stamps and 'reviewed_at' in stamps
                and stamps['covered_through_at'] > stamps['reviewed_at']):
            return unavailable()
        state = witness.phase
        reviewed = (state in {'healthy', 'reviewed'} and len(stamps) == len(TIMES) and witness.pending == 0
                    and witness.coverage_complete and stamps['covered_through_at'] >= stamps['reconnected_at'])
        has_gap = any((witness.first_failure_at, witness.reconnected_at, witness.reviewed_at))
        if state == 'healthy' and not (witness.last_verified_at and witness.covered_through_at
                and witness.pending == 0 and witness.coverage_complete
                and stamps['covered_through_at'] >= stamps['last_verified_at'] and (not has_gap or reviewed)):
            state = 'incomplete'
        if state == 'reviewed' and not reviewed:
            state = 'incomplete'
        if not reviewed:
            values['reviewed_at'] = None  # A review attempt is not completed attribution.
        return {'state': state, 'slot': witness.scope.slot, 'pending': witness.pending, **values}
    except (AttributeError, TypeError, ValueError, OverflowError):
        return unavailable()


def load_attribution_status(conn):
    """Only a typed, protected provider can supply dates; legacy SQL is ignored."""
    try:
        witnesses = verified_interval_witnesses(conn)
        if not isinstance(witnesses, tuple) or not 1 <= len(witnesses) <= 3:
            return [unavailable()]
        rows = [present(w) for w in witnesses]
        slots = [row['slot'] for row in rows]
        if None in slots or len(slots) != len(set(slots)):
            return [unavailable()]
        return rows
    except (OSError, ValueError, TypeError, sqlite3.Error):
        return [unavailable()]


def render_attribution_status(rows):
    """Native plain text, translated on the UI thread; no current-time fallback."""
    unknown = tr('ยังไม่ทราบ', 'Unknown')
    phases = {
        'unavailable': tr('หลักฐานขอบเขตเวลายังไม่ครบ · ยังยืนยันช่วงเวลาไม่ได้', 'Interval evidence is incomplete; verified time bounds are unavailable'),
        'healthy': tr('ยืนยันถึงจุดข้อมูลที่ระบุ · ไม่ใช่การตรวจออนไลน์', 'Verified through the stated point; not a live check'),
        'outage': tr('หยุดรับรองยอดระหว่างรอตัวกลาง', 'Attribution held while awaiting the authority'),
        'reconnected': tr('เชื่อมต่อกลับแล้ว · ยังไม่ยืนยันยอดช่วงที่ขาด', 'Reconnected; attribution for the gap is not yet verified'),
        'reviewed': tr('ตรวจหลักฐานและยอดช่วงที่ขาดครบแล้ว', 'Gap evidence and attribution have been reviewed and caught up'),
        'incomplete': tr('หลักฐานขอบเขตเวลาหรือการระบุยอดยังไม่ครบ', 'Interval bounds or attribution evidence remain incomplete'),
    }
    def date_text(value):
        if value is None:
            return unknown
        try:
            return _time(value).astimezone(timezone(timedelta(hours=7))).strftime('%d/%m/%Y %H:%M:%S') + ' UTC+07:00'
        except (TypeError, ValueError, OverflowError):
            return unknown
    text = [tr('สถานะช่วงยอด Roaming', 'Roaming attribution coverage')]
    for row in rows or [unavailable()]:
        prefix = f"Slot {row['slot'] + 1} · " if row['slot'] is not None else ''
        text.append(prefix + phases.get(row['state'], phases['unavailable']))
        text.append(tr('ยืนยันล่าสุด: {last} · พบการขัดข้องครั้งแรก: {failure}',
                       'Last verified: {last} · First detected failure: {failure}').format(
                           last=date_text(row['last_verified_at']), failure=date_text(row['first_failure_at'])))
        text.append(tr('เชื่อมต่อกลับ: {connection} · ตรวจยอดครบ: {review}',
                       'Reconnected: {connection} · Attribution reviewed: {review}').format(
                           connection=date_text(row['reconnected_at']), review=date_text(row['reviewed_at'])))
        text.append(tr('ยืนยันความครอบคลุมถึง: {coverage} · ผลอ่านรอตรวจยอด: {pending}',
                       'Coverage verified through: {coverage} · Attribution samples pending: {pending}').format(
                           coverage=date_text(row['covered_through_at']),
                           pending=unknown if row['pending'] is None else str(row['pending'])))
    text.append(tr('การเชื่อมต่อกลับหรือจำนวนรอส่งเป็นศูนย์ยังไม่ยืนยันยอดครบ · ข้อมูลเก่าหรือนำเข้าไม่ใช้เดาขอบเขตเวลา',
                   'Reconnection or an empty delivery queue does not confirm attribution. Legacy/imported records do not establish interval bounds.'))
    text.append(tr('เวลาขัดข้องคือเวลาที่ตรวจพบครั้งแรก ไม่ใช่การยืนยันเวลาเริ่มขัดข้องจริง',
                   'Failure time is the first detected failure, not a confirmed physical outage onset.'))
    return '\n'.join(text)
