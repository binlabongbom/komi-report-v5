"""One observation notice from the collecting computer, never from replay."""
from contextlib import closing
from datetime import datetime
import json

from database import read_only_connection
from i18n import tr
from komi_snmp_profiler.subject_identity import subject_name_is_placeholder
from services.web_observations import VERIFIED_NUMERIC_NAMES, validate_event


def _subjects(reading):
    if reading["auth_state"] != "admin" or reading["warnings"]:
        return {}
    verified = reading["source"].endswith(VERIFIED_NUMERIC_NAMES)
    rows, excluded = {}, set()
    for c in reading["counters"]:
        key = kind, sid = c["subject_type"], c["subject_id"]
        if kind not in {"account", "user"} or not sid or sid.startswith("name:"):
            continue
        name = (c["subject_name"] or "").strip()
        first, amounts = rows.setdefault(key, (name, {}))
        field = c["canonical_field"]
        if (field in amounts or c["confidence"] != "verified" or name != first
                or subject_name_is_placeholder(sid, name, confirmed=verified and name.isdecimal())):
            excluded.add(key)
        amounts[field] = c["count"]
    return {key: row for key, row in rows.items() if key not in excluded}


def committed_renames(path, event):
    """Check the last two committed reads, including a previous reader on the same epoch."""
    p = event["payload"]
    current = _subjects(p["reading"])
    if not current:
        return ()
    with closing(read_only_connection(path)) as conn:
        origin = conn.execute("SELECT value FROM web_observation_state WHERE key='origin'").fetchone()
        if not origin or origin[0] != p["origin"]:
            return ()
        recent = conn.execute("""
            SELECT w.event_id, w.observed_at, w.origin_id, w.document_json
            FROM web_observations w
            LEFT JOIN slot_meter_assignments a ON a.event_id=w.event_id
            LEFT JOIN slot_meter_heads h ON h.device_slot=w.device_slot
            WHERE w.device_slot=? AND w.device_serial=? AND a.epoch_id IS h.epoch_id
              AND h.epoch_id IS ?
            ORDER BY julianday(w.observed_at) DESC, w.sequence DESC LIMIT 3""",
            (p["slot"], p["serial"], p.get("meter_epoch_id"))).fetchall()
        if (len(recent) < 2 or recent[0][0] != event["id"] or not recent[1][3]
                or recent[0][3] != validate_event(event)):
            return ()
        if recent[1][2] != origin[0] and not conn.execute(
                "SELECT 1 FROM lan_peer_members WHERE revoked=0 AND origin=?", (recent[1][2],)).fetchone():
            return ()
    before = json.loads(recent[1][3])
    validate_event(before)
    previous = before["payload"]
    if ((before["id"], previous["observed_at"], previous["origin"]) != recent[1][:3]
            or (previous["slot"], previous["serial"]) != (p["slot"], p["serial"])):
        return ()
    end, start, *earlier = [datetime.fromisoformat(row[1]) for row in recent]
    if end <= start or (earlier and earlier[0] >= start):
        return ()
    old = _subjects(previous["reading"])
    notices = []
    for key, (name, amounts) in current.items():
        kind, sid = key
        prior, values = old.get(key, ("", {}))
        field = f"counter.{kind}.total.total"
        if (not prior or name == prior or field not in amounts or field not in values
                or any(amounts[k] < values[k] for k in amounts.keys() & values.keys())):
            continue
        notices.append((p["printer_name"] or f"MFP {p['slot']+1}", kind, sid, prior, name,
                        start, end, values[field], amounts[field]))
    return tuple(notices)


def notice_text(changes):
    lines = []
    for printer, kind, sid, old, new, before, after, opening, closing in changes:
        what = tr("ผู้ใช้", "User") if kind == "user" else tr("บัญชี", "Account")
        lines.append(f"{printer} · {what} {sid} · {old} → {new}")
        start = before.astimezone().strftime("%d/%m/%Y %H:%M:%S")
        end = after.astimezone().strftime("%d/%m/%Y %H:%M:%S")
        lines.append(f"{start} → {end}")
        pages = "page" if closing - opening == 1 else "pages"
        lines.append(tr(f"มิเตอร์ {opening:,} → {closing:,} · รวมช่วงนี้ {closing-opening:,} หน้า",
                        f"Counter {opening:,} → {closing:,} · Interval total {closing-opening:,} {pages}"))
    lines.append(tr("เก็บประวัติเดิมและนับต่อในชื่อใหม่", "History retained. Usage continues under the new name."))
    return "\n".join(lines)
