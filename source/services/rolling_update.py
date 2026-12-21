"""Per-installation scheduling and authenticated two-peer maintenance checks."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from threading import Lock
from time import monotonic

from komi_version import APP_VERSION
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
            ORDER BY julianday(observed_at) DESC LIMIT 1""",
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
    """Two peers cannot promise to stay online and request maintenance concurrently."""

    def __init__(self, node, clock=monotonic):
        self.node = node
        self.clock = clock
        self.lock = Lock()
        self.promised_until = 0
        self.yield_until = 0
        self.previous_event = {}
        self.reserving = False
        self.wall = lambda: datetime.now(UTC)
        self.started_at = self.wall()
        self.version = APP_VERSION
        self.admission = None
        self.departing = False

    def ready_to_take_over(self, member, data):
        n = self.node
        slot = data.get("slot")
        need(type(slot) is int and set(data) == {"slot", "boot", "event", "target"})
        scope = n.current_scope(slot)
        n.authorize_reader(member, slot)
        need(set(n.access.members(slot)) | {n.member_id} == {member, n.member_id} and member != n.member_id)
        need(_version(self.version) >= _version(data["target"]))
        need(recent_origin(n, scope, n.member_id, self.wall(), since=self.started_at) == data["event"])
        with self.lock:
            p = n.election.presence(member, scope)
            need(not self.departing and not self.reserving and p.ready and p.boot_id == data["boot"])
            need(not n.election.partial(slot))
            self.promised_until = self.clock() + 600
            return dict(data, ready=True)

    def handoff(self, slots, target, idle):
        """Offer one idle incumbent slot. Retain service unless a verified peer can take over."""
        n = self.node
        need(len(slots) == 1 and idle())
        slot = slots[0]
        need(_version(target) > _version(self.version))
        scope = n.current_scope(slot)
        need(n.election.owns(scope) and not n.election.partial(slot))
        others = set(n.access.members(slot)) - {n.member_id}
        need(len(others) == 1)
        peer = others.pop()
        p = n._probe(peer, scope)
        need(p.ready and p.member_id == peer and p.scope == scope and not p.incumbent)
        event = recent_origin(n, scope, peer, self.wall())
        req = dict(slot=slot, boot=p.boot_id, event=event, target=target)
        answer = n.client_for(peer).call("peer.update_ready", req)
        need(answer == dict(req, ready=True))
        with self.lock:
            need(not self.reserving and not self.departing and self.clock() >= self.promised_until)
            need(idle() and n.election.owns(scope) and not n.election.partial(slot))
            self.departing = True
        try:
            with closing(sqlite3.connect(n.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
                need(
                    not db.execute(
                        "SELECT 1 FROM reader_jobs WHERE device_slot=? AND phase='reading'", (slot,)
                    ).fetchone()
                )
            n.election.invalidate(slot)
            elected = n.election.select(scope)
            need(elected.member_id == peer and elected.boot_id == p.boot_id and not n.election.partial(slot))
            # Give the other peer one election window. No installer starts
            # until a subsequent independent round confirms live ownership.
            self.previous_event[slot] = event
            self.yield_until = self.clock() + 30
        finally:
            self.abort()

    def promise(self, member, data):
        n = self.node
        slot = data.get("slot")
        need(type(slot) is int and set(data) == {"slot", "boot", "event"})
        scope = n.current_scope(slot)
        n.authorize_reader(member, slot)
        need(set(n.access.members(slot)) | {n.member_id} == {member, n.member_id} and member != n.member_id)
        need(recent_origin(n, scope, n.member_id, self.wall(), since=self.started_at) == data["event"])
        with self.lock:
            p = n.election.presence(member, scope)
            need(
                not self.departing
                and not self.reserving
                and p.incumbent
                and p.ready
                and p.boot_id == data["boot"]
                and not n.election.partial(slot)
            )
            self.promised_until = self.clock() + 600
            return {"boot": p.boot_id, "event": data["event"], "reserved": True}

    def begin(self, slots):
        n = self.node
        with self.lock:
            need(not self.reserving and not self.departing and self.clock() >= self.promised_until)
            self.reserving = True
        try:
            need(slots)
            pair = set()
            start = self.clock()
            scope_set = {}
            for slot in slots:
                scope = n.current_scope(slot)
                scope_set[slot] = scope
                peer = n.election.owner(scope)
                need(peer and peer != n.member_id and not n.election.partial(slot))
                need(set(n.access.members(slot)) | {n.member_id} == {peer, n.member_id})
                p = n._probe(peer, scope)
                need(p.member_id == peer and p.scope == scope and p.ready and p.incumbent)
                event = recent_origin(n, scope, peer, self.wall())
                need(self.previous_event.get(slot) != event)
                answer = n.client_for(peer).call("peer.update_guard", dict(slot=slot, boot=p.boot_id, event=event))
                need(answer == dict(boot=p.boot_id, event=event, reserved=True))
                pair.add((peer, p.boot_id))
            need(len(pair) == 1)
            with self.lock:
                for slot in slots:
                    need(n.election.owner(n.current_scope(slot)) == peer and not n.election.partial(slot))
                need(self.clock() - start < 60)
                self.admission = (peer, p.boot_id, scope_set, start)
                self.departing = True
                self.reserving = False
        except Exception as exc:
            self.abort()
            raise UpdateBlocked("waiting_for_reader") from exc

    def revalidate(self, slots):
        """Keep the reservation through backup. Reject a replacement peer or a stale lease."""
        n = self.node
        with self.lock:
            need(self.departing and self.admission)
            peer, boot, scopes, start = self.admission
        need(tuple(scopes) == tuple(slots) and self.clock() - start < 60)
        for slot, scope in scopes.items():
            need(n.current_scope(slot) == scope and n.election.owner(scope) == peer and not n.election.partial(slot))
            need(set(n.access.members(slot)) | {n.member_id} == {peer, n.member_id})
            p = n._probe(peer, scope)
            need(p.member_id == peer and p.boot_id == boot and p.scope == scope and p.ready and p.incumbent)
            event = recent_origin(n, scope, peer, self.wall())
            need(self.previous_event.get(slot) != event)
            reply = n.client_for(peer).call("peer.update_guard", dict(slot=slot, boot=boot, event=event))
            need(reply == dict(boot=boot, event=event, reserved=True))
        need(self.clock() - start < 60)

    def abort(self):
        with self.lock:
            self.admission = None
            self.reserving = False
            self.departing = False
