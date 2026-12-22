"""หลักฐานราคามิเตอร์กลุ่ม เก็บในคิวปรับปรุงรายงานเดิมโดยไม่ลงบัญชีซ้ำ"""

import hashlib
import json
import re
from datetime import UTC, date, datetime

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from services.peer_membership import _unbase

FORMAT = "komi.billing.meter-receipt.v1"

# เก็บต้นฉบับทุกฉบับไว้ตรวจย้อนหลัง แต่ส่งเฉพาะยอดสะสมล่าสุดของวันนั้น
# เรียงตามเวลาอ่านจริง ไม่ใช่ลำดับที่ข้อมูลมาถึง ถ้าเวลาเท่ากันให้ตรวจทั้งคู่
OUTBOX = """WITH ranked AS (
    SELECT a.sequence, dense_rank() OVER (
        PARTITION BY json_extract(a.document_json,'$.payload.group'),
                     json_extract(a.document_json,'$.payload.epoch'),
                     json_extract(a.document_json,'$.payload.slot'),
                     json_extract(a.document_json,'$.payload.day')
        ORDER BY json_extract(a.results_json,'$[0].charge.observed_at') DESC
    ) AS position
    FROM peer_billing_amendments a
    WHERE json_extract(a.document_json,'$.payload.format')=:receipt
), outgoing AS (
    SELECT * FROM peer_billing_amendments a
    WHERE json_extract(a.document_json,'$.payload.format')<>:receipt
    OR (a.sequence IN (SELECT sequence FROM ranked WHERE position=1)
        AND EXISTS (SELECT 1 FROM web_observations w
                    WHERE w.event_id=json_extract(a.document_json,'$.payload.event') AND w.archive_id IS NULL)
        AND NOT EXISTS (SELECT 1 FROM billing_ledger l
                        WHERE l.device_slot=json_extract(a.document_json,'$.payload.slot')
                        AND l.record_date=json_extract(a.document_json,'$.payload.day')))
) """


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def validate(document):
    if not isinstance(document, dict) or set(document) != {"id", "payload", "signature"}:
        raise ValueError("Invalid meter receipt envelope")
    p = document["payload"]
    if (not isinstance(p, dict) or set(p) != {
            "format", "group", "slot", "epoch", "serial", "day", "event", "proof", "charge"}
            or p["format"] != FORMAT or type(p["slot"]) is not int or p["slot"] not in range(3)
            or any(not isinstance(p[k], str) or not p[k].strip() or len(p[k]) > 256
                   for k in ("epoch", "serial", "day"))
            or any(not isinstance(p[k], str) or not re.fullmatch("[a-f0-9]{64}", p[k])
                   for k in ("group", "event", "proof", "charge"))
            or date.fromisoformat(p["day"]).isoformat() != p["day"] or document["id"] != _digest(p)):
        raise ValueError("Invalid meter receipt scope")
    _unbase(document["signature"], 64)
    return _json(document)


def _group(conn):
    row = conn.execute("SELECT document FROM lan_peer_group WHERE singleton=1").fetchone()
    return json.loads(row[0]) if row else None


def _evidence(conn, rows, day):
    from services.shared_billing import _verified_shared_deltas
    from services.web_observations import validate_event

    deltas = _verified_shared_deltas(rows, day)
    if not deltas or not deltas.get("counter.total.total") or any(
            not r.first_at or not r.last_at or r.gaps for r in rows):
        return None
    first = rows[0]
    start = min(r.first_at for r in rows)
    end = max(r.last_at for r in rows)
    # รวมเหตุการณ์กลางวันด้วย แม้ยอดไม่เปลี่ยน การเติมหรือถอนหลักฐานต้องตรวจใหม่
    candidates = conn.execute("""SELECT w.event_id,w.observed_at,w.origin_id,w.document_json
        FROM web_observations w JOIN slot_meter_assignments a ON a.event_id=w.event_id
        WHERE a.epoch_id=? AND w.device_slot=? AND w.device_serial=? AND w.archive_id IS NULL
        AND julianday(w.observed_at) BETWEEN julianday(?) AND julianday(?)""",
        (first.epoch_id, first.slot, first.serial, start, end))
    # SQLite ปัดเศษเป็นมิลลิวินาที และค่าที่ลงวินาทีเต็มอาจไม่มี .000000
    events = []
    for key, raw, origin, body in candidates:
        stamp = datetime.fromisoformat(raw).astimezone(UTC).isoformat(timespec="microseconds")
        if start <= stamp <= end:
            try:
                doc = json.loads(body)
                validate_event(doc)
                p = doc["payload"]
                if ((doc["id"], p["slot"], p["serial"], p["origin"]) != (key, first.slot, first.serial, origin)
                        or datetime.fromisoformat(p["observed_at"]) != datetime.fromisoformat(raw)):
                    return None
            except (ValueError, TypeError, KeyError):
                return None
            events.append((key, stamp, origin))
    events.sort(key=lambda item: (item[1], item[0]))
    if (not events or events[-1][1] != end or len(events) != max(r.count for r in rows)
            or len(events) > 1 and events[-2][1] == end):
        return None
    fields = sorted((r.field, str(r.opening), str(r.closing), str(r.delta), r.count,
                     r.first_at, r.last_at, sorted(r.evidence_ids)) for r in rows)
    return events[-1], _digest([fields, [row[0] for row in events]])


def _verify(conn, document, group, origin):
    validate(document)
    p = document["payload"]
    if not group or p["group"] != group["group_id"]:
        raise ValueError("Meter receipt group mismatch")
    # ตรวจด้วยกุญแจของต้นทางการอ่านที่กลุ่มเคยรับรอง ไม่ใช้กุญแจที่ผู้ส่งแนบมา
    rows = conn.execute("""SELECT document FROM lan_peer_members WHERE origin=?
        UNION ALL SELECT document FROM lan_evidence_origins WHERE origin=?""", (origin, origin))
    keys = {d["public_key"] for (raw,) in rows for d in (json.loads(raw)["document"],)
            if d["origin"] == origin and d["group_id"] == p["group"]}
    if len(keys) != 1:
        raise ValueError("Missing or conflicting meter receipt origin")
    try:
        Ed25519PublicKey.from_public_bytes(_unbase(keys.pop(), 32)).verify(
            _unbase(document["signature"], 64), _json(p).encode())
    except InvalidSignature as exc:
        raise ValueError("Invalid meter receipt signature") from exc


def _derive(conn, slot, day, serial):
    from services.shared_billing import price_verified_day
    from services.shared_report_history import load_shared_counter_days

    # ใช้หลักฐานชุดเดียวกับหน้ารายงาน แยกการลดลงเฉพาะบัญชีออกจากมิเตอร์รวม
    # การปิดยอดจริงยังใช้การตรวจแบบเต็มของ SharedBillingService เสมอ
    rows = load_shared_counter_days(conn, [slot], start=day, end=day, kind="device", report_only=True)
    evidence = _evidence(conn, rows, day)
    group = _group(conn)
    if not evidence or not group:
        return None
    charge = price_verified_day(conn, slot, day, {"device_identity": {"serial": serial}}, rows)
    if charge is None:
        return None
    (event, _, origin), proof = evidence
    payload = dict(format=FORMAT, group=group["group_id"], slot=slot, day=day.isoformat(),
                   epoch=rows[0].epoch_id, serial=serial, event=event, proof=proof, charge=_digest(charge))
    return payload, charge, group, origin


def _store(conn, document, charge):
    # เก็บราคาที่เครื่องนี้คำนวณและตรวจตรงกันแล้ว ไม่สร้าง posting หรือบวก delta
    conn.execute("""INSERT INTO peer_billing_amendments
        (amendment_id,document_json,results_json,created_at) VALUES(?,?,?,?)""",
        (document["id"], validate(document), _json([{"kind": FORMAT, "charge": charge}]),
         datetime.now(UTC).isoformat()))


def receive(conn, document):
    validate(document)
    p = document["payload"]
    local = _derive(conn, p["slot"], date.fromisoformat(p["day"]), p["serial"])
    if not local or local[0] != p:
        raise ValueError("Meter evidence or accounting differs")
    _, charge, group, origin = local
    _verify(conn, document, group, origin)
    _store(conn, document, charge)


def valid_result(document, results):
    return (isinstance(results, list) and len(results) == 1 and isinstance(results[0], dict)
            and results[0].get("kind") == FORMAT and isinstance(results[0].get("charge"), dict)
            and _digest(results[0]["charge"]) == document["payload"]["charge"])


def _receipts(conn, slot, day):
    return conn.execute("""SELECT amendment_id,document_json,results_json FROM peer_billing_amendments
        WHERE json_extract(document_json,'$.payload.format')=?
        AND json_extract(document_json,'$.payload.slot')=? AND json_extract(document_json,'$.payload.day')=?""",
        (FORMAT, slot, day.isoformat())).fetchall()


def resolve(conn, rows, day, cached, state):
    """หลักฐานที่ยืนยันแล้วต้องยังตรงประวัติจริงทุกครั้งที่แสดงหรือปิดยอด"""
    first = rows[0]
    saved = _receipts(conn, first.slot, day)
    group = _group(conn)
    if not saved and (not group or not cached):
        return cached
    proof = _evidence(conn, rows, day)
    if not proof:
        return None
    (event, stamp, origin), fingerprint = proof
    if cached and (not _eligible(state, cached) or cached.get("observed_at") != stamp
                   or state.get("device_identity", {}).get("serial") != first.serial):
        cached = None
    accepted = {}
    for key, raw, result in saved:
        try:
            doc, results = json.loads(raw), json.loads(result)
            p = doc["payload"]
            if (p["serial"], p["epoch"], p["event"]) != (first.serial, first.epoch_id, event):
                continue
            if doc["id"] != key or p["proof"] != fingerprint or not valid_result(doc, results):
                return None
            _verify(conn, doc, group, origin)
            accepted[p["charge"]] = results[0]["charge"]
        except (ValueError, KeyError, TypeError):
            return None
    if not accepted:
        if cached:
            from services.shared_billing import price_verified_day
            if cached == price_verified_day(conn, first.slot, day, state, rows):
                return cached
        return None
    if len(accepted) != 1 or (cached and _digest(cached) not in accepted):
        return None
    return next(iter(accepted.values()))


def _eligible(state, frozen):
    if (not isinstance(frozen, dict) or not frozen.get("shared_epoch")
            or frozen["shared_epoch"] != state.get("slot_epoch")
            or not isinstance(state.get("device_identity"), dict) or not state["device_identity"].get("serial")
            or not state.get("last_success") or any(state.get(k) for k in (
                "resets", "counter_review", "counter_resolutions", "identity_conflict", "out_of_order",
                "cache_corruption", "unsafe_reconciliation_seen", "finalization_conflict"))):
        return False
    try:
        return datetime.fromisoformat(state["last_success"]) == datetime.fromisoformat(frozen["observed_at"])
    except (KeyError, TypeError, ValueError):
        return False


def issue(conn, identity, slot, day, state):
    """ย้ายเฉพาะหลักฐานที่พิสูจน์ได้ว่าเครื่องนี้อ่านเองและบันทึกราคานั้นจริง"""
    from services.daily_cache import DailyCacheStore

    DailyCacheStore._validate_state(state, slot=slot, day=day)
    frozen = state.get("recorded_meter_charge")
    if not _eligible(state, frozen):
        return False
    if conn.execute("""SELECT 1 FROM peer_billing_amendments
        WHERE json_extract(document_json,'$.payload.format')=?
        AND json_extract(document_json,'$.payload.charge')=?
        AND json_extract(document_json,'$.payload.slot')=?
        AND json_extract(document_json,'$.payload.day')=?""",
        (FORMAT, _digest(frozen), slot, day.isoformat())).fetchone():
        return False
    local = _derive(conn, slot, day, state["device_identity"]["serial"])
    if not local:
        return False
    payload, charge, group, origin = local
    if (identity.installation_id != group["local_installation_id"] or _json(charge) != _json(frozen)
            or not conn.execute("SELECT 1 FROM lan_peer_members WHERE member_id=? AND origin=? AND revoked=0",
                                (identity.installation_id, origin)).fetchone()):
        return False
    if conn.execute("SELECT 1 FROM peer_billing_amendments WHERE amendment_id=?", (_digest(payload),)).fetchone():
        return False
    doc = dict(id=_digest(payload), payload=payload, signature=identity.sign(_json(payload).encode()))
    _verify(conn, doc, group, origin)
    _store(conn, doc, charge)
    return True


class ReceiptPublisher:
    """ย้ายหลักฐานเดิมเมื่อเริ่มซิงก์ และตรวจไฟล์ที่เปลี่ยนหลังการอ่านรอบใหม่"""

    def __init__(self, service, identity):
        self.service = service
        self.identity = identity
        self.seen = {}

    def collect(self, check, *, reconnect=False):
        from database import report_read_database
        from services.daily_cache import DailyCacheStore

        if self.identity is None:
            return False
        if reconnect:
            self.seen.clear()
        root = self.service.path.parent / "runtime-cache"
        if root.is_symlink() or root.resolve().parent != self.service.path.parent.resolve():
            return False
        candidates = []
        for slot in range(3):
            folder = root / f"device-{slot + 1}"
            for path in folder.glob("????-??-??.json"):
                if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
                    continue
                stat = path.stat()
                stamp = (stat.st_mtime_ns, stat.st_size)
                if self.seen.get(path) != stamp:
                    candidates.append((path, slot, stamp))
        for path, slot, stamp in sorted(candidates, reverse=True)[:8]:
            check()
            try:
                day = date.fromisoformat(path.stem)
                # อ่านเท่านั้น ห้ามกักหรือลบไฟล์แคชจากงานส่งหลักฐาน
                state = json.loads(path.read_bytes())
                DailyCacheStore._validate_state(state, slot=slot, day=day)
            except (ValueError, TypeError, UnicodeError):
                self.seen[path] = stamp
                continue
            charge = state.get("recorded_meter_charge")
            if isinstance(charge, dict) and charge.get("shared_epoch"):
                # ค่อยขอล็อกเมื่อบันทึก ถ้าประวัติเปลี่ยนระหว่างตรวจให้รอซิงก์รอบถัดไป
                with report_read_database(self.service.path), self.service._connection() as conn:
                    issue(conn, self.identity, slot, day, state)
                    check()
            self.seen[path] = stamp
        return len(candidates) > 8
