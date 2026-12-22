"""Per-installation scheduling and authenticated peer maintenance checks."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from threading import Lock
from time import monotonic
from uuid import uuid4

from komi_version import APP_VERSION, RELEASE_LINE
from services.update_service import UpdateBlocked, _version
from services.web_observations import validate_event

PERIOD = 300


class Schedule:
    def __init__(self, clock=monotonic):
        self.clock = clock
        self.next_at = 0
        self.errors = 0

    def start(self):
        if self.clock() < self.next_at:
            return False
        self.next_at = self.clock() + PERIOD
        return True

    def finish(self, error=None):
        if error in ("github_unavailable", "github_access_limited"):
            self.errors = min(self.errors + 1, 4)
            self.next_at = self.clock() + min(3600, PERIOD * 2**self.errors)
        else:
            self.errors = 0

    def delay(self):
        return max(1, round(1000 * (self.next_at - self.clock())))


def need(condition):
    if not condition:
        raise UpdateBlocked("waiting_for_reader")


def recent_origin(node, scope, member, now, *, since=None):
    """Only a fresh committed device observation from the same serial and epoch counts."""
    origin = node.authorize_reader(member, scope.slot).observation_origin
    with closing(sqlite3.connect(node.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
        row = conn.execute(
            """SELECT observed_at, event_id, document_json FROM web_observations
            WHERE device_slot=? AND device_serial=? AND origin_id=? AND archive_id IS NULL
            ORDER BY julianday(observed_at) DESC, sequence DESC LIMIT 1""",
            (scope.slot, scope.serial, origin),
        ).fetchone()
    need(row and 0 <= (now - datetime.fromisoformat(row[0])).total_seconds() <= 600)
    if since is not None:
        need(datetime.fromisoformat(row[0]) >= since)
    event = json.loads(row[2])
    validate_event(event)
    payload = event["payload"]
    need(
        event["id"] == row[1]
        and payload["observed_at"] == row[0]
        and payload["origin"] == origin
        and payload["serial"] == scope.serial
        and payload.get("meter_epoch_id") == scope.epoch_id
    )
    need(
        any(
            c.get("canonical_field") == "counter.total.total" and type(c.get("count")) in (int, float)
            for c in payload["reading"]["counters"]
        )
    )
    return row[1]


class Maintenance:
    """ให้ผู้สมัครกับผู้อ่านปัจจุบันยืนยันร่วมกัน 2 จาก 2 หรือ 2 จาก 3 เครื่อง"""

    LEASE = 600
    WINDOW = 60

    def __init__(self, node, clock=monotonic):
        self.node = node
        self.clock = clock
        self.lock = Lock()
        self.wall = lambda: datetime.now(UTC)
        self.started_at = self.wall()
        self.version = APP_VERSION
        self.yield_until = 0
        self.previous_event = {}
        self.reserving = self.departing = False
        self.admission = None
        self.request_read = None
        self._requested = {}
        self._vote = None
        self._vote_start = 0
        self._offered = False
        self.promised_until = 0
        # เก็บเฉพาะสถานะการจอง ไม่บันทึกข้อมูลเครื่องหรือรหัสผ่าน
        self._marker = node.path.with_name(node.path.name + ".update-vote.json")
        if self._marker.exists():
            self._vote = ()
            self._vote_start = clock()
            self.promised_until = self._vote_start + self.LEASE

    def _available(self, key=None):
        now = self.clock()
        if self._vote is not None:
            need(now >= self._vote_start)
            if now >= self.promised_until:
                self._marker.unlink(missing_ok=True)
                self._vote = None
        need(not self.reserving and not self.departing)
        need(self._vote is None or self._vote == key or
             (self._offered and key is not None and self._vote[:2] == key[:2]))

    def _grant(self, key):
        from services.update_service import _write_json
        self._available(key)
        if not self._vote:
            _write_json(self._marker, {"reserved": True})
        self._vote = key
        self._vote_start = self.clock()
        self.promised_until = self._vote_start + self.LEASE

    def roster(self, slot):
        n = self.node
        known = set(n.access.members(slot)) | {n.member_id}
        # สิทธิ์หมดอายุหรือระบุสมาชิกไม่ครบต้องไม่ทำให้กลุ่มกลายเป็นเครื่องเดี่ยว
        approved = {c["document"]["member_id"] for c in n.access.contacts()}
        need(known == approved and 1 <= len(known) <= 3)
        return sorted(known)

    def _packet(self, scope, boot, token):
        return dict(slot=scope.slot, scope=scope.document(), boot=boot,
                    sender=self.node.election.boot_id, token=token, members=self.roster(scope.slot))

    def _accept(self, member, data, extra):
        n = self.node
        need(set(data) == {"slot", "scope", "boot", "sender", "token", "members"} | extra)
        slot = data["slot"]
        need(type(slot) is int and member != n.member_id)
        scope = n.current_scope(slot)
        need(scope.document() == data["scope"] and n.authorize_reader(member, slot).scope == scope)
        need(data["members"] == self.roster(slot) and member in data["members"])
        for field in ("sender", "token"):
            need(isinstance(data[field], str) and re.fullmatch(r"[0-9a-f]{32}", data[field]))
        p = n.election.presence(member, scope)
        need(p.ready and p.boot_id == data["boot"])
        return scope, p, (member, data["sender"], data["token"])

    def _queue_read(self, slot, purpose):
        # ใช้คิวอ่านจริงของโปรแกรม และจำกัดการขอซ้ำระหว่างรอผลจากคู่ทดสอบ
        with self.lock:
            key = (slot, purpose)
            now = self.clock()
            if not self.request_read or now < self._requested.get(key, 0):
                return
            self._requested[key] = now + 120
        self.request_read(slot)

    def proof(self, member, data):
        scope, p, key = self._accept(member, data, {"target", "purpose", "previous"})
        purpose = data["purpose"]
        need(purpose in {"guard", "prepare", "takeover"})
        need(_version(data["target"])[:2] == _version(RELEASE_LINE + ".0")[:2])
        if purpose != "guard":
            need(_version(self.version) >= _version(data["target"]))
        with self.lock:
            self._available(key)
            if purpose == "takeover":
                need(self._vote == key)
        if purpose == "takeover":
            self._queue_read(scope.slot, purpose)
            return {"queued": True}
        need(p.incumbent == (purpose == "guard"))
        try:
            event = recent_origin(self.node, scope, self.node.member_id, self.wall(), since=self.started_at)
            need(event != data["previous"])
        except UpdateBlocked:
            if not self.request_read:
                raise ValueError("Missing fresh peer evidence") from None
            self._queue_read(scope.slot, purpose)
            return {"event": None}
        return {"event": event}

    def _evidence(self, peer, scope, packet, target, purpose):
        previous = self.previous_event.get(scope.slot)
        response = self.node.client_for(peer).call(
            "peer.update_proof", dict(packet, target=target, purpose=purpose, previous=previous))
        need(response.get("event") and response["event"] != previous)
        event = recent_origin(self.node, scope, peer, self.wall())
        need(event == response["event"])
        return event

    def ready_to_take_over(self, member, data):
        scope, p, key = self._accept(member, data, {"event", "target"})
        need(not p.incumbent and _version(self.version) >= _version(data["target"]))
        need(recent_origin(self.node, scope, self.node.member_id, self.wall(), since=self.started_at) == data["event"])
        with self.lock:
            self._grant(key)
            self._offered = True
        return dict(data, ready=True)

    def _idle_jobs(self, slot):
        n = self.node
        with closing(sqlite3.connect(n.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            need(not db.execute(
                "SELECT 1 FROM reader_jobs WHERE device_slot=? AND phase='reading' AND authority_boot=? AND deadline>?",
                (slot, n.jobs._lease_id(slot), n.jobs.clock())).fetchone())

    def handoff(self, slots, target, idle):
        """ส่งงานเมื่ออีกเครื่องอัปเดตและมีหลักฐานอ่านได้จริงตั้งแต่เปิดโปรแกรมครั้งล่าสุด"""
        n = self.node
        need(slots and idle() and _version(target) > _version(self.version))
        with self.lock:
            self._available()
        token = uuid4().hex
        offers = []
        for slot in slots:
            scope = n.current_scope(slot)
            need(n.election.owns(scope))
            self._idle_jobs(slot)
            for peer in self.roster(slot):
                if peer == n.member_id:
                    continue
                try:
                    p = n._probe(peer, scope)
                except (TimeoutError, ConnectionError):
                    continue
                need(p.member_id == peer and p.scope == scope)
                if not p.ready or p.incumbent:
                    continue
                packet = self._packet(scope, p.boot_id, token)
                try:
                    event = self._evidence(peer, scope, packet, target, "prepare")
                except (TimeoutError, ConnectionError, ValueError, UpdateBlocked):
                    if len(packet["members"]) == 2:
                        raise
                    continue
                req = dict(packet, event=event, target=target)
                need(n.client_for(peer).call("peer.update_ready", req) == dict(req, ready=True))
                offers.append((peer, scope, packet, event))
                break
            else:
                raise UpdateBlocked("waiting_for_reader")
        need(len({peer for peer, *_ in offers}) == 1)
        with self.lock:
            self._available()
            need(idle())
            self.departing = True
        try:
            for peer, scope, packet, event in offers:
                self._idle_jobs(scope.slot)
                n.election.invalidate(scope.slot)
                elected = n.election.select(scope)
                need(elected.member_id == peer and elected.boot_id == packet["boot"])
                self.previous_event[scope.slot] = event
            # เครื่องรับต้องเลือกตัวเองและอ่านอีกครั้งก่อนยืนยันรอบถัดไป
            self.yield_until = self.clock() + 60
            for peer, _scope, packet, event in offers:
                result = n.client_for(peer).call("peer.update_proof",
                    dict(packet, target=target, purpose="takeover", previous=event))
                need(result == {"queued": True})
        finally:
            self.abort()

    def promise(self, member, data):
        scope, p, key = self._accept(member, data, {"event"})
        need(p.incumbent)
        need(recent_origin(self.node, scope, self.node.member_id, self.wall(), since=self.started_at) == data["event"])
        with self.lock:
            self._grant(key)
            self._offered = False
        return dict(data, reserved=True)

    def _guard(self, peer, scope, packet, target):
        n = self.node
        need(n.current_scope(scope.slot) == scope and self.roster(scope.slot) == packet["members"])
        need(n.election.owner(scope) == peer)
        p = n._probe(peer, scope)
        need(p.member_id == peer and p.boot_id == packet["boot"] and p.scope == scope and p.ready and p.incumbent)
        event = self._evidence(peer, scope, packet, target, "guard")
        req = dict(packet, event=event)
        need(n.client_for(peer).call("peer.update_guard", req) == dict(req, reserved=True))

    def begin(self, slots, target=APP_VERSION):
        n = self.node
        with self.lock:
            self._available()
            self.reserving = True
        try:
            need(slots)
            start = self.clock()
            token = uuid4().hex
            guards = {}
            for slot in slots:
                scope = n.current_scope(slot)
                peer = n.election.owner(scope)
                need(peer and peer != n.member_id)
                p = n._probe(peer, scope)
                packet = self._packet(scope, p.boot_id, token)
                need(peer in packet["members"])
                self._guard(peer, scope, packet, target)
                guards[slot] = (peer, scope, packet)
            need(len({(peer, packet["boot"]) for peer, scope, packet in guards.values()}) == 1)
            with self.lock:
                need(0 <= self.clock() - start < self.WINDOW)
                self.admission = (guards, start, target)
                self.departing = True
                self.reserving = False
        except Exception as exc:
            self.abort()
            raise UpdateBlocked("waiting_for_reader") from exc

    def valid(self):
        return bool(self.departing and self.admission and
                    0 <= self.clock() - self.admission[1] < self.WINDOW)

    def revalidate(self, slots):
        need(self.valid())
        guards, _, target = self.admission
        need(tuple(guards) == tuple(slots))
        for peer, scope, packet in guards.values():
            self._guard(peer, scope, packet, target)
        need(self.valid())

    def abort(self):
        with self.lock:
            self.admission = None
            self.reserving = self.departing = False
