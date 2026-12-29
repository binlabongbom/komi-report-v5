"""Read-only proof for grouped report days. Never used to authorize billing."""

import hashlib
import json
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction
from typing import NamedTuple

from database import report_read_checkpoint, report_read_components
from services.web_observations import TRACK_REGISTRATION, VERIFIED_NUMERIC_NAMES, _json

DROP = "lower_counter_or_clock_conflict"
UNREVIEWED = "counter_without_reviewed_baseline"
SUBJECT_HOLDS = {DROP, "counter_baseline_review_required", "selected_counter_missing_on_observed_days"}
INTERVAL_PREFIX = "พบช่วง "


class EpochHistory(NamedTuple):
    points: dict
    drops: set
    timestamps: dict
    account_names: dict
    neighbors: dict
    user_names: dict | None = None
    added_accounts: frozenset = frozenset()
    # (ชนิด, ID) -> รอบก่อนพบและรอบแรกที่พบ เฉพาะเมื่อยอดเก่าไม่มีส่วนเหลือ
    new_starts: dict | None = None
    # เวลาอ่านซ้ำหรือความน่าเชื่อถือของตัวเลขไม่พอ ใช้ยืนยันศูนย์รายวันไม่ได้
    uncertain_readings: frozenset = frozenset()
    # อ่านเลข ID ที่ตรงกับชื่อจริงได้ต่อเมื่อการอ่านระบุที่มาของชื่อโดยตรง
    verified_numeric_at: frozenset = frozenset()
    incomplete_for_names: frozenset = frozenset()
    registration_labels: dict | None = None

    def allowed_holds(self, key):
        # ยอมรับคำเตือนเรื่องฐานเฉพาะตัวนับบัญชีที่ตรวจย้อนถึงรอบแรกได้
        return SUBJECT_HOLDS | {UNREVIEWED} if key in self.added_accounts else SUBJECT_HOLDS


def read_neighbors(observed):
    # ใช้รอบอ่านทั้งหมด รวมรอบที่ไม่มีบัญชีนี้ และนับเวลาที่ซ้ำกันครั้งเดียว
    times = [None, *sorted(set(observed)), None]
    return {times[i]: (times[i - 1], times[i + 1]) for i in range(1, len(times) - 1)}


def _key(c):
    return (c["canonical_field"], c.get("subject_type") or "", c.get("subject_id") or "")


def _added_accounts(epoch, points):
    """แยกบัญชีใหม่ได้เมื่อพิสูจน์ได้ว่าทุกตัวนับที่เพิ่มมาจาก ID บัญชีใหม่เท่านั้น"""
    base = epoch["document"]["baseline_event"]["payload"]["reading"]["counters"]
    original = {_key(c) for c in base}
    added = frozenset(k for k in points if k[0].startswith("counter.") and k not in original)
    if not added:
        return added
    known_ids = {(kind, identity) for _, kind, identity in original if kind in {"account", "user"}}
    if any(kind not in {"account", "user"} or not identity or (kind, identity) in known_ids
           or not field.startswith(f"counter.{kind}.")
           for field, kind, identity in added):
        return frozenset()
    from services.slot_meter_continuity import validate_epoch
    validate_epoch(epoch)
    return added


def _new_starts(proof, incomplete):
    """พิสูจน์ยอดเปิดศูนย์จากยอดสะสมทุกหน้า ไม่ใช้แค่ชื่อที่เพิ่งปรากฏหรือผลต่างที่บังเอิญตรง"""
    meter = proof.points.get(("counter.total.total", "", ""), {})
    starts = {}
    for kind, names in (("user", proof.user_names), ("account", proof.account_names)):
        total = f"counter.{kind}.total.total"
        first_seen = {}
        totals = defaultdict(dict)
        candidates = set()
        for key, times in proof.timestamps.items():
            field, subject, identity = key
            if subject != kind:
                continue
            first_seen[identity] = min(times[0], first_seen.get(identity, times[0]))
            if field != total:
                continue
            for at in times:
                totals[at][identity] = proof.points[key][at]
            if key in proof.added_accounts and proof.points[key][times[0]] > 0:
                candidates.add(times[0])
        for at in candidates:
            before = proof.neighbors[at][0]
            if before not in totals or before in incomplete or at in incomplete:
                continue
            old, new = totals[before], totals[at]
            # ตรวจแยก User กับ Account ของ serial และ epoch เดียวกัน ห้ามบวกข้ามประเภท
            if (not old.keys() < new.keys() or not all(new) or sum(old.values()) != meter.get(before)
                    or sum(new.values()) != meter.get(at)
                    or any(new[i] < old[i] or names[i, before] is None or names[i, before] != names[i, at] for i in old)):
                continue
            for identity in new.keys() - old.keys():
                if first_seen[identity] == at and names.get((identity, at)) and new[identity] > 0:
                    starts[kind, identity] = before, at
    return starts


def _registration_labels(names, registered, incomplete, zone):
    """Keep the directory label separate from the owner of earlier ID-only prints.

    A counter day that opened without a name remains ID-only for accounting.
    A single, consistent registration may label it, never certify its charges.
    Do not collapse conflicting names or incomplete observations.
    """
    groups = defaultdict(list)
    labels = {}
    for (sid, at), name in names.items():
        groups[sid, at.astimezone(zone).date()].append(at)
        if name and at in registered and at not in incomplete:
            labels[sid, at] = name
    for (sid, _), times in groups.items():
        if names[sid, min(times)] != "":
            continue
        named = [t for t in times if names[sid, t] != ""]
        if (named and all((sid, t) in labels for t in named)
                and len({labels[sid, t] for t in named}) == 1):
            for t in named:
                names[sid, t] = ""
    return labels


def history(conn, epoch, *, calendar_only=False, local_names_only=False):
    cache = report_read_components()
    key = ("group-report-evidence", conn.execute("pragma database_list").fetchone()[2],
           epoch["id"], calendar_only, local_names_only)
    if cache is not None and key in cache:
        return cache[key]
    result = _history(conn, epoch, calendar_only=calendar_only, local_names_only=local_names_only)
    if cache is not None:
        cache[key] = result
    return result


def _history(conn, epoch, *, calendar_only=False, local_names_only=False):
    # Do not substitute unbound peers, archived points or other serials.
    group = conn.execute("SELECT document FROM lan_peer_group").fetchone()
    origin = conn.execute("SELECT value FROM web_observation_state WHERE key='origin'").fetchone()
    if not origin:
        return None
    if local_names_only:
        # อ่านประวัติชื่อเครื่องเดียวได้เฉพาะเหตุการณ์ที่เครื่องนี้บันทึกเอง
        members = {"local": origin[0]}
    elif not group:
        return None
    else:
        local = json.loads(group[0])["local_installation_id"]
        members = dict(conn.execute("SELECT member_id,origin FROM lan_peer_members WHERE revoked=0"))
        if local not in members or members[local] != origin[0]:
            return None
        if calendar_only and len(set(members.values())) < 2:
            return None
    base = epoch["document"]["baseline_event"]
    anchor = base["payload"]
    points = defaultdict(dict)
    account_names, user_names, observed = {}, {}, set()
    incomplete = set()
    numeric_names = set()
    registered = set()
    uncertain = set()
    drops, sources, seen = set(), set(), set()
    # Hundreds of thousands of meter fields often carry just a few values.
    # Keep exact decimal parsing, but share repeated amounts only for this read.
    amounts = {}
    for event_id, source, stamp, raw in conn.execute(
        """
        SELECT w.event_id,w.origin_id,w.observed_at,w.document_json
        FROM slot_meter_assignments a LEFT JOIN web_observations w ON w.event_id=a.event_id
        WHERE a.epoch_id=? ORDER BY w.observed_at,w.event_id""",
        (epoch["id"],),
    ):
        report_read_checkpoint()
        if not raw or source not in members.values():
            return None
        event = json.loads(raw)
        p = event["payload"]
        if (
            event["id"] != event_id
            or hashlib.sha256(_json(p).encode()).hexdigest() != event_id
            or p["origin"] != source
            or p["observed_at"] != stamp
            or (event_id == base["id"] and event != base)
            or (event_id != base["id"] and p.get("meter_epoch_id", epoch["id"]) != epoch["id"])
            or (p["slot"], p["serial"]) != (anchor["slot"], anchor["serial"])
        ):
            return None
        seen.add(event_id)
        sources.add(source)
        at = datetime.fromisoformat(stamp)
        if at.tzinfo is None or at < datetime.fromisoformat(anchor["observed_at"]):
            return None
        # รอบเก่าที่ไม่มีสถานะยังใช้ตรวจมิเตอร์ได้ แต่ยืนยันยอดตั้งต้นผู้ใช้ใหม่ไม่ได้
        reading = p["reading"]
        source_name = str(reading.get("source") or "")
        if source_name.endswith(VERIFIED_NUMERIC_NAMES):
            numeric_names.add(at)
        if source_name.removesuffix(VERIFIED_NUMERIC_NAMES).endswith(TRACK_REGISTRATION):
            registered.add(at)
        if at in observed or reading.get("auth_state") != "admin":
            uncertain.add(at)
        if at in uncertain or reading.get("warnings") != []:
            incomplete.add(at)
        observed.add(at)
        for c in reading["counters"]:
            k = _key(c)
            if c.get("confidence") != "verified" or at in points[k]:
                incomplete.add(at)
                uncertain.add(at)
            if k[1] in ("account", "user"):
                # ผู้ใช้กับบัญชีอาจใช้เลขเดียวกัน แยกชื่อตามชนิดและรักษาตัวเล็กใหญ่
                labels = account_names if k[1] == "account" else user_names
                name = (c.get("subject_name") or "").strip()
                entry = (k[2], at)
                if labels.setdefault(entry, name) != name:
                    labels[entry] = None
            raw_count = str(c["count"])
            if raw_count not in amounts:
                amount = Fraction(raw_count)
                amounts[raw_count] = amount.numerator if amount.denominator == 1 else amount
            value = amounts[raw_count]
            if value < 0 or (at in points[k] and points[k][at] != value):
                return None  # A clock tie cannot prove which reading came last.
            points[k][at] = value
    if base["id"] not in seen:
        return None
    # ผู้รับอาจยังไม่เคยเป็นผู้อ่าน ใช้ประวัติกลุ่มตรวจวันและชื่อได้ตั้งแต่มีผู้อ่านคนแรก
    # สิทธิ์เทียบยอดจากหลายต้นทางและการจัดการยอดพักยังต้องผ่านเงื่อนไขเดิม
    if not local_names_only and not calendar_only and (len(sources) < 2 or origin[0] not in sources):
        return None
    timestamps = {}
    for k, values in points.items():
        report_read_checkpoint()
        times = timestamps[k] = sorted(values)
        if any(values[x] > values[y] for x, y in zip(times, times[1:], strict=False)):
            drops.add(k)
    registration_labels = {}
    if registered:
        from services.shared_report_index import epoch_calendar
        registration_labels = _registration_labels(account_names, registered, incomplete, epoch_calendar(conn, epoch))
    proof = EpochHistory(points, drops, timestamps, account_names, read_neighbors(observed), user_names,
                         _added_accounts(epoch, points), uncertain_readings=frozenset(uncertain),
                         registration_labels=registration_labels,
                         verified_numeric_at=frozenset(numeric_names), incomplete_for_names=frozenset(incomplete))
    return proof._replace(new_starts=_new_starts(proof, incomplete)) if proof.added_accounts else proof


def display_names(proof, zone, end):
    """ใช้ชื่อท้ายช่วงกับ ID ต่อเนื่องเท่านั้น โดยไม่เปลี่ยนจุดอ่านจริงหรือฐานคิดเงิน"""
    if not proof:
        return proof
    from komi_snmp_profiler.subject_identity import subject_name_is_placeholder

    # การลดลงของตัวนับย่อยอาจเป็นการสร้างบัญชีใหม่ด้วย ID เดิม
    first_drop = {}
    for key in proof.drops:
        _, kind, sid = key
        if kind in ("user", "account"):
            points = proof.points[key]
            for a, b in zip(proof.timestamps[key], proof.timestamps[key][1:], strict=False):
                if points[b] < points[a]:
                    first_drop[kind, sid] = min(first_drop.get((kind, sid), b), b)
                    break

    def project(kind, original):
        if not original:
            return original
        names = dict(original)
        total = f"counter.{kind}.total.total"
        for key, times in proof.timestamps.items():
            field, subject, sid = key
            if (field != total or subject != kind or not sid or sid.startswith("name:")):
                continue
            # เดินย้อนจากวันสิ้นสุด ไม่เอาการเปลี่ยนชื่อในอนาคตมาใส่รายงานเก่า
            last = label = None
            reset = first_drop.get((kind, sid))
            for at in reversed(times):
                if end and at.astimezone(zone).date() > end:
                    continue
                if reset and at >= reset:
                    continue  # หลังเลขตก ยังใช้ ID อย่างเดียวรับรองการเปลี่ยนชื่อไม่ได้
                name = original.get((sid, at))
                if (at in proof.incomplete_for_names or subject_name_is_placeholder(
                        sid, name, confirmed=at in proof.verified_numeric_at and bool(name and name.isdecimal()))):
                    last = None
                    continue
                if last is None or last != proof.neighbors[at][1]:
                    label = name
                names[sid, at] = label
                last = at
        return names

    return proof._replace(account_names=project("account", proof.account_names),
                          user_names=project("user", proof.user_names))


@dataclass(frozen=True)
class AccountWindow:
    name: str
    increase: Fraction | None
    note: str
    # แสดงเฉพาะผลต่างที่มีหลักฐานต่อเนื่องและชื่อเดียวกัน
    reportable: bool = False
    # วันที่อ่านครบหลังตัวนับเคยลด อาจมียอดจัดสรรบางส่วนอยู่แล้ว
    preserve_allocation: bool = False
    # ปริมาณตาม ID ซึ่งตรวจสอบกับ Print ของเครื่องแล้ว ไม่ยืนยันตัวบุคคลหรือราคา
    id_print_usage: int = 0


def id_print_deltas(proof, zone):
    """Reconcile ID-only prints, including a directory returning at an unchanged meter."""
    if not proof:
        return {}
    device = proof.points.get(("counter.total.total", "", ""), {})
    printed = proof.points.get(("counter.print.total", "", ""), {})
    by_time = defaultdict(dict)
    ambiguous = set()
    for (field, kind, sid), values in proof.points.items():
        if field == "counter.account.total.total" and kind == "account" and sid and not sid.startswith("name:"):
            last_label = {}
            for at in sorted(values):
                value = values[at]
                by_time[at][sid] = value
                before = proof.neighbors[at][0]
                day = at.astimezone(zone).date()
                name = proof.account_names.get((sid, at))
                previous = last_label.get(day)
                # A first named observation must corroborate the unchanged ID.
                # Do not cross a missing read, conflicting label, rename or reset.
                if (name is None or at in proof.uncertain_readings
                        or (before in values and values[before] > value)
                        or (name and (previous is None or at in proof.incomplete_for_names
                                     or before not in values
                                     or (not previous and values[before] != value)))
                        or (previous and previous != name)):
                    ambiguous.add((sid, day))
                last_label[day] = name
    usage = defaultdict(int)
    for at, current in by_time.items():
        before = proof.neighbors[at][0]
        previous = by_time.get(before)
        day = at.astimezone(zone).date()
        if (not previous or previous.keys() != current.keys() or before.astimezone(zone).date() != day
                or at in proof.uncertain_readings or before in proof.uncertain_readings
                or any(t not in device or t not in printed for t in (before, at))):
            continue
        # A reset, a missing ID or an excess over the physical meter cannot establish a split.
        changes = {sid: count - previous[sid] for sid, count in current.items()}
        if min(changes.values()) < 0 or sum(changes.values()) > device[at] - device[before]:
            continue
        print_delta = printed[at] - printed[before]
        if print_delta <= 0 or print_delta > device[at] - device[before]:
            continue
        candidates = {}
        for sid, amount in changes.items():
            if not amount or int(amount) != amount or (sid, day) in ambiguous:
                continue
            totals = proof.points.get(("counter.account.print.total", "account", sid), {})
            if at in totals and before in totals and totals[at] - totals[before] == amount:
                candidates[sid] = int(amount)
        if sum(candidates.values()) <= print_delta:
            for sid, amount in candidates.items():
                usage[sid, day] += amount
    return usage


def registered_account_runs(proof, zone, end):
    """Bound display subtotals to an uninterrupted Track ID ending in a real registration.

    A missing name may interrupt the label history without interrupting the ID.
    Never bridge a missing account, conflicting reading, reset or a lost counter.
    This does not establish an opening amount or make an interval billable.
    """
    if not proof or not proof.registration_labels:
        return {}
    latest = max((at for at in proof.neighbors if end is None or at.astimezone(zone).date() <= end),
                 default=None)
    physical = {part: proof.points.get((f"counter.{part}.total", "", ""), {})
                for part in ("total", "print")}
    fields = defaultdict(dict)
    for (field, kind, sid), values in proof.points.items():
        if kind == "account" and sid and not sid.startswith("name:"):
            fields[sid][field] = values
    runs = {}
    for sid, counters in fields.items():
        current = proof.registration_labels.get((sid, latest))
        if not current or not {"counter.account.total.total", "counter.account.print.total"} <= counters.keys():
            continue
        totals = {part: counters[f"counter.account.{part}.total"] for part in physical}
        report_read_checkpoint()
        after = None
        at = latest
        changed = False
        while at is not None:
            name = proof.account_names.get((sid, at))
            if name is None or at in proof.uncertain_readings:
                break
            if any(at not in v or (after is not None and v[at] > v[after]) for v in counters.values()):
                break
            if any(at not in meter or (after is not None and
                   totals[part][after] - totals[part][at] > meter[after] - meter[at])
                   for part, meter in physical.items()):
                break
            label = proof.registration_labels.get((sid, at)) or name
            if label:
                if at in proof.incomplete_for_names or (label.isdecimal() and at not in proof.verified_numeric_at):
                    break
                if label != current:
                    changed = True
            after, at = at, proof.neighbors[at][0]
        if changed:
            runs[sid] = after, latest
    return runs


def report_usage(record):
    """ยอดแสดงผลเท่านั้น คงยอดจัดสรรและหลักฐานเรียกเก็บเดิมไว้"""
    observed = getattr(record, "observed_usage", None)
    usage = float(record.period_usage) if observed is None else observed
    # Adjacent same-day pages were never in the allocated gap or the named usage.
    by_id = sum(getattr(w, "id_print_usage", 0) for w in getattr(record, "account_windows", ()))
    return max(0.0, usage - getattr(record, "allocated_gap_usage", 0.0)) + by_id


def usage_evidence(record):
    """คงยอดตัวเลขของ API เดิม แต่แยกศูนย์ที่อ่านได้จากช่วงที่ยังระบุยอดไม่ได้"""
    amount = report_usage(record)
    windows = getattr(record, "account_windows", ())
    available = bool(amount or not windows or verified_zero(windows))
    interval = windows[0].increase if not available and len(windows) == 1 else None
    return amount, available, interval or None


def account_day_names(proof, zone, kind="account"):
    # แม้รอบที่ขาดตัวนับรวมก็อาจพบชื่อบัญชีจากตัวนับย่อย
    names = {}
    if proof:
        labels = proof.user_names if kind == "user" else proof.account_names
        for (account, at), name in (labels or {}).items():
            key = (account, at.astimezone(zone).date())
            if names.setdefault(key, name) != name:
                names[key] = None
    return names


def first_print_usage(proof, key, zone):
    """นับยอดที่เกิดก่อนพบ ID ครั้งแรกเฉพาะช่วงที่พิสูจน์ได้ภายในวันรายงานเดียวกัน"""
    if not proof or key not in proof.added_accounts or not proof.new_starts:
        return 0
    field, kind, identity = key
    pair = proof.new_starts.get((kind, identity))
    if not pair or not field.startswith((f"counter.{kind}.total.", f"counter.{kind}.print.", f"counter.{kind}.copy.")):
        return 0
    before, first = pair
    if proof.timestamps[key][0] != first or before.astimezone(zone).date() != first.astimezone(zone).date():
        return 0
    amount = proof.points[key][first]
    total = proof.points[f"counter.{kind}.total.total", kind, identity][first]
    return amount if amount <= total else 0


def continuous_day_zero(proof, key, zone, day, item):
    """ศูนย์ของรหัสเดียวตั้งแต่รอบสุดท้ายวันก่อนถึงทุกรอบวันนี้ แม้เคยรีเซ็ตในอดีต"""
    field, kind, identity = key
    total = f"counter.{kind}.total.total", kind, identity
    if (not proof or kind not in {"account", "user"} or not identity or total not in proof.drops
            or not field.startswith(f"counter.{kind}.") or item["count"] < 2):
        return False
    # ยอดประกอบใน Excel ต้องมีทั้งจุดอ่านของตัวเองและยอดรวมเป็นศูนย์ตรงกัน
    totals = proof.points[total]
    values = proof.points.get(key, {})
    names = (proof.user_names if kind == "user" else proof.account_names) or {}
    last = datetime.fromisoformat(item["last"]["at"])
    name = names.get((identity, last))
    # ไม่มีชื่อก็ยืนยันเลขศูนย์ของ ID บนเครื่องนี้ได้ แต่ไม่เอาไปจับคู่กับคนอื่น
    if name is None or last not in proof.neighbors:
        return False
    after = proof.neighbors[last][1]
    if after and after.astimezone(zone).date() == day:
        return False
    at = last
    for index in range(item["count"]):
        if (at is None or at.astimezone(zone).date() != day or at in proof.uncertain_readings
                or totals.get(at) != 0 or values.get(at) != 0 or names.get((identity, at)) != name):
            return False
        if index + 1 == item["count"] and at != datetime.fromisoformat(item["first"]["at"]):
            return False
        at = proof.neighbors[at][0]
    return (at is not None and at.astimezone(zone).date() == day - timedelta(days=1)
            and at not in proof.uncertain_readings and totals.get(at) == values.get(at) == 0
            and names.get((identity, at)) == name)


def measured_from_zero(proof, key, zone, initial_usage=0):
    """จุดตั้งต้นศูนย์ที่อ่านได้หรือพิสูจน์ได้ และมีหลักฐานต่อเนื่องจนจบรอบของวัน"""
    _, kind, identity = key
    if not proof or kind not in {"account", "user"} or not identity:
        return {}
    times = proof.timestamps.get(key)
    if not times or proof.points[key][times[0]] != initial_usage:
        return {}
    labels = proof.user_names if kind == "user" else proof.account_names
    name = (labels or {}).get((identity, times[0]))
    if name is None:
        return {}
    # ชื่อว่างใช้แสดงศูนย์ของรหัสบนเครื่องนี้ได้ แต่ยังระบุผู้ใช้ของยอดบวกไม่ได้
    days = {}
    previous = None
    for at in times:
        before, after = proof.neighbors[at]
        value = proof.points[key][at]
        if ((previous is not None and (before != previous or value < proof.points[key][previous]))
                or labels.get((identity, at)) != name or (not name and value)):
            break
        day = at.astimezone(zone).date()
        if after is None or day != after.astimezone(zone).date():
            days[day] = (at, value)
        previous = at
    return days


def verified_named_segments(proof, key, times):
    """รับเฉพาะผลต่างที่ปลายทั้งสองมีชื่อเดียวกัน รอบไร้ชื่อต้องมีค่าเท่าเดิม"""
    if key[1] != "account" or not key[2] or len(times) < 2:
        return None
    values = proof.points.get(key, {})
    names = proof.account_names
    previous = times[0]
    name = names.get((key[2], previous))
    if not name or previous not in values:
        return None
    blank_seen = named_pair = False
    segments = []
    first = previous
    for at in times[1:]:
        observed = names.get((key[2], at))
        # ค่าว่างคือเครื่องส่งเฉพาะเลขบัญชี ส่วน None คือชื่อขัดกันหรือไม่มีรอบ
        if observed not in ("", name) or at not in values or proof.neighbors[at][0] != previous:
            return None
        if values[at] < values[previous]:
            return None
        if not observed or not names[key[2], previous]:
            if values[at] != values[previous]:
                return None
            if values[previous] > values[first]:
                segments.append((first, previous, values[first], values[previous]))
            blank_seen = True
            first = at
        else:
            named_pair = True
            if values[at] == values[first]:
                first = at
        previous = at
    if not blank_seen:
        return None
    if values[previous] > values[first]:
        segments.append((first, previous, values[first], values[previous]))
    increase = sum(end - start for _, _, start, end in segments)
    note = "บางรอบมีเพียง ID ข้อมูลชื่อและยอดรายวันยังไม่ครบ แสดงเฉพาะช่วงที่ยืนยันชื่อได้"
    details = "\n".join([note, *(_note(*part) for part in segments)])
    # ศูนย์ต้องมาจากรอบติดกันที่มีชื่อทั้งคู่ ห้ามแทนค่าที่ยังขาดด้วยศูนย์
    return AccountWindow(name, increase if named_pair else None, details, reportable=named_pair)


def account_windows(proof, key, zone, *, day_names=None):
    """แยกเฉพาะวันซึ่งนำยอดจากชื่อหรือรอบก่อนหน้ามารวมไม่ได้"""
    if not proof or key[1] not in {"account", "user"} or not key[2]:
        return {}
    names = proof.user_names if key[1] == "user" else proof.account_names
    if not names:
        return {}
    if day_names is None:
        day_names = account_day_names(proof, zone, key[1])
    values = proof.points.get(key, {})
    windows = {}
    previous = None
    times = proof.timestamps.get(key, ())
    for index, at in enumerate(times):
        day = at.astimezone(zone).date()
        name = names.get((key[2], at))
        value = values[at]
        before, after = proof.neighbors[at]
        new_day = previous is None or previous.astimezone(zone).date() != day
        previous_name = names.get((key[2], previous))
        # The previous day's ID-only interval stays unassigned, but the actual
        # closing registration is valid evidence for the next opening pair.
        if new_day and key[1] == "account" and previous_name == "" and name:
            previous_name = (proof.registration_labels or {}).get((key[2], previous), "")
        changed = previous is not None and (
            not name or name != previous_name or value < values[previous]
        )
        skipped = previous is not None and before != previous
        if new_day:
            day_start = index
            # อ่าน ID ใหม่ครั้งแรกยังไม่มียอดเปิด แม้ตรงกับการอ่านรอบแรกของวัน
            gap = ((previous is None and key in proof.added_accounts)
                   or (before is not None and before.astimezone(zone).date() == day))
            # ปัญหาของวันก่อนยังต้องเตือน แต่ไม่ตัดช่วงที่อ่านครบภายในวันใหม่
            boundary = changed or skipped
            ambiguous = not name or day_names.get((key[2], day)) != name
            segments = []
            # เริ่มช่วงด้วยเวลาและค่าจากรอบเดียวกันเสมอ รวมถึงรอบแรกของวัน
            first, opening = at, value
        elif changed or skipped:
            if values[previous] > opening:
                segments.append((first, previous, opening, values[previous]))
            gap = gap or skipped
            ambiguous = ambiguous or changed
            first, opening = at, value
        elif value == opening:
            first = at
        previous = at
        if index + 1 < len(times) and times[index + 1].astimezone(zone).date() == day:
            continue
        gap = gap or (after is not None and after.astimezone(zone).date() == day)
        if not (boundary or ambiguous or gap):
            continue

        if ambiguous and not gap and not boundary:
            partial = verified_named_segments(proof, key, times[day_start:index + 1])
            if partial is not None:
                windows[day] = partial
                continue

        # รวมเฉพาะผลต่างในช่วงที่ติดกัน ไม่ลบข้ามรอบหาย ชื่อใหม่ หรือการรีเซ็ต
        increase = value - opening if name and value > opening else None
        if increase is not None:
            segments.append((first, at, opening, value))
        if gap and not ambiguous and segments:
            increase = sum(end - start for _, _, start, end in segments)
            note = "\n".join(_note(*part) for part in segments)
            windows[day] = AccountWindow(name, increase, note, reportable=True)
        else:
            note = (_note(first, at, opening, value) if increase is not None else
                    "ข้อมูลบัญชีขาดช่วงหรือเปลี่ยนชื่อ ยังไม่ยืนยันยอดรายวัน")
            windows[day] = AccountWindow(name or "", increase, note)
    return windows


def verified_zero(windows):
    return bool(windows) and all(w.reportable and w.increase == 0 for w in windows)


def window_label(windows, *, english=False, numeric=False):
    if verified_zero(windows):
        return 0 if numeric else "0"
    # ค่าเป็นข้อความเพื่อไม่ให้ Excel รวมยอดช่วงนี้เป็นยอดรายวันโดยอัตโนมัติ
    if len(windows) == 1 and windows[0].increase:
        return ("Interval +" if english else "ช่วง +") + str(windows[0].increase)
    return "Unknown" if english else "ยังระบุไม่ได้"


def accepts_local(witness, proof, epoch, key, first, last, opening, closing, delta, resolutions, *, held=False):
    """Only reconcile a local subset proven by observations in this same epoch."""
    if (
        not proof
        or witness.epoch_id != epoch["id"]
        or witness.estimated
        or witness.count < 1
        or not witness.billing_safe
        or witness.covered_days != (witness.day,)
    ):
        return False
    points = proof.points.get(key, {})
    if first not in points or last not in points or points[last] != closing:
        return False
    start = datetime.fromisoformat(witness.first_at)
    stop = datetime.fromisoformat(witness.last_at)
    if not (start <= first <= last <= stop and start in points and points.get(stop) == witness.closing):
        return False
    dropped = key in proof.drops
    if witness.issues and (not key[1] or not set(witness.issues) <= proof.allowed_holds(key)):
        return False
    if dropped or held:
        if not (key[1] and dropped and DROP in witness.issues):
            return False
        # A newly joined reader may first see an account after a decrease.
        # Its own first reading is only evidence for a pending account.
        return (
            opening == points[first]
            or opening == witness.opening
            or any(at < first and value == opening for at, value in points.items())
        )
    if closing - opening != delta or closing > witness.closing or delta < 0:
        return False
    reference = witness.closing - witness.delta
    # Monotone counters use the previous reading. Reuse the sorted index
    # instead of replaying the entire epoch per day in a long export.
    times = proof.timestamps[key]
    prior = points[times[max(0, bisect_left(times, start) - 1)]]
    if reference != prior:
        return False
    if opening == reference:
        return True
    # A reader joining mid-day may have no wizard resolution. Its own first
    # real observation is a valid subset only after a proven shared opening.
    if not resolutions and first > start and opening == points[first] and opening > reference:
        return True
    # A reviewed setup opening can predate the first locally collected day.
    base = epoch["document"]["baseline_event"]
    return (
        epoch["document"].get("actor") == "setup_wizard"
        and epoch["document"].get("operation") == "initial"
        and any(
            r.get("actor") == "setup_wizard"
            and r.get("epoch_id") == epoch["id"]
            and r.get("baseline_event") == base["id"]
            and r.get("baseline") == opening
            and points.get(datetime.fromisoformat(base["payload"]["observed_at"])) == opening
            and opening <= reference
            for r in resolutions
        )
    )


def project_record(row, replacements):
    from dataclasses import replace

    from services.web_evidence_report import review_labels

    key = (
        row.device_slot,
        row.device_serial_snapshot,
        row.record_date.isoformat(),
        row.canonical_field,
        row.subject_type,
        row.subject_id,
    )
    if key not in replacements:
        return row
    r = replacements[key]
    if r is None:
        # กลุ่มบันทึกจุดช่วงเช้าในวันก่อนแล้ว ไม่ทำสำเนาไปยังวันใหม่
        return None
    r = r.for_display()
    pending = bool(r.issues or r.account_window)
    return replace(
        row,
        # เก็บจุดเปิดที่อ่านจริงให้ตรงกับฝั่งรับ แม้ผลต่างมีส่วนจากครั้งสุดท้ายของวันก่อน
        opening_value=float(r.opening),
        subject_name=(r.account_window.name or r.subject_id) if r.account_window else row.subject_name,
        account_window=r.account_window,
        closing_value=float(r.closing),
        delta_value=float(r.delta),
        sample_count=r.count,
        first_success=r.first_at,
        last_success=r.last_at,
        source_name="shared-web",
        incomplete=pending,
        pending_review=pending,
        baseline_reviewed=False,
        remarks=r.remarks + ((review_labels(r.issues),) if r.issues else ()),
    )


def interval_note(points, day, zone):
    """Describe the latest uninterrupted rise without claiming a daily total."""
    readings = sorted((at.astimezone(zone), n) for at, n in points.items() if at.astimezone(zone).date() == day)
    if len(readings) < 2:
        return
    start = 0
    for index in range(1, len(readings)):
        if readings[index][1] < readings[index - 1][1]:
            start = index
    first, opening = readings[start]
    last, closing = readings[-1]
    if closing > opening:
        first = max(t for t, v in readings[start:] if v == opening)
        return _note(first, last, opening, closing)


def _note(first, last, opening, closing):
    return (
        f"{INTERVAL_PREFIX}{first.astimezone():%d/%m/%Y %H:%M:%S}–{last.astimezone():%H:%M:%S %z} "
        f"{opening} → {closing} (+{closing - opening}) ยังไม่ยืนยันยอดรายวัน"
    )
