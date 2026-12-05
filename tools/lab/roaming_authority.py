"""Durable single-host roaming authority for the synthetic process lab.

Only the authority owns the local directory. Its exclusive OS lock and serial
request loop cover validation plus durable commit. Workers receive a channel
bound by the launcher to one member. The TLS adapter independently binds pinned certificates to members.
"""
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
import json
from multiprocessing.connection import wait
from threading import RLock
from time import monotonic
from uuid import uuid4

from roaming_fencing import Coordinator, Fenced, Journal, Lease, Unavailable
from roaming_restore_witness import (
    RestoreWitness, canonical, digest, locked, provision_directory, read_record,
    replace_snapshot, write_record,
)


def save(directory, state):
    write_record(directory / "ledger.json", state, replace=replace_snapshot)


def initialize(directory, *, witness_directory=None):
    """Provision new lab state only. A restore must reuse its original witness."""
    witness = RestoreWitness(directory, witness_directory)
    provision_directory(directory)
    state = {"lineage": uuid4().hex, "term": 0, "work": {}}
    save(directory, state)
    witness.initialize(digest(state))


@contextmanager
def open_authority(directory, authorized, *, web_targets=None, witness_directory=None, interval_clock=None):
    # One active registered scope per company/device/epoch. Two settings/Slot
    # aliases must not obtain independent leases for the same physical history.
    identities = set()
    for document in web_targets or {}:
        from services.reader_jobs import ReadScope
        scope = ReadScope(**json.loads(document))
        identity = (scope.company_id, scope.serial, scope.epoch_id)
        if scope.document() != document or identity in identities:
            raise ValueError("Overlapping or noncanonical Web authority scopes")
        identities.add(identity)
    witness = RestoreWitness(directory, witness_directory)
    with locked(directory), locked(witness.directory) as owner:
        witness.owner = owner
        store = _DurableAuthority(directory, authorized, web_targets or {}, witness, interval_clock)
        try:
            yield store
        finally:
            store.leases.journal.available = False


class _DurableAuthority:
    """One authority service with a serialized command loop."""

    def __init__(self, directory, authorized, web_targets, witness, interval_clock=None):
        self.web_targets = web_targets
        self.directory = directory
        self._state_lock = RLock()
        self.witness = witness
        self.interval_clock = interval_clock  # Lab-only corroborated clock, never the wall clock.
        self.state = read_record(directory / "ledger.json")
        self.checkpoint = digest(self.state)
        self.witness.reopen(self.checkpoint)
        journal = Journal(term=self.state["term"])
        for scope, jobs in self.state["work"].items():
            for key, value in jobs.items():
                if value is not None:
                    journal.events[scope, key] = tuple(value)
        self.leases = Coordinator(journal, clock=monotonic, authorized=authorized)
        self.state["term"] = self.leases.term
        self.persist()

    def persist(self):
        try:
            next_checkpoint = digest(self.state)
            self.witness.require(self.checkpoint)
            self.witness.record(self.checkpoint, next_checkpoint)
            save(self.directory, self.state)
            self.witness.record(next_checkpoint)
            self.checkpoint = next_checkpoint
        except (OSError, Fenced):
            # A failed sync has an uncertain outcome. Stop serving from this
            # process; re-open the on-disk state under a new term to recover.
            self.leases.journal.available = False
            raise

    def _schedule(self, scope, key):
        if scope not in {s for _, s in self.leases.authorized}:
            raise PermissionError("scope not authorized")
        if not isinstance(key, str) or not 1 <= len(key) <= 256:
            raise ValueError("invalid scheduled observation ID")
        jobs = self.state["work"].setdefault(scope, {})
        if key not in jobs:
            jobs[key] = None
            self.persist()
        return key

    def request(self, member, request):
        # TLS requests may run concurrently with the scheduler and other TLS
        # workers. Keep validation, persistence and readback in one section.
        with self._state_lock:
            return self._request(member, request)

    def _request(self, member, request):
        if not self.leases.journal.available:
            raise Unavailable("authority storage unavailable")
        try:
            self.witness.require(self.checkpoint)
        except (OSError, Fenced):
            self.leases.journal.available = False
            raise
        operation = request["op"]
        if member is None:
            if operation == "schedule":
                return self._schedule(request["scope"], request["id"])
            if operation == "inspect":
                return json.loads(canonical(self.state))
            raise PermissionError("invalid control action")
        if operation.startswith('interval_'):
            from roaming_interval_witness import handle
            return handle(self, member, request)
        if operation == "page":
            scope, offset = request["scope"], request["after"]
            if (member, scope) not in self.leases.authorized or scope not in self.web_targets:
                raise PermissionError("unapproved observation scope")
            pages = self.state.get("web_events", {}).get(scope, [])
            if type(offset) is not int or not 0 <= offset <= len(pages):
                raise ValueError("invalid observation offset")
            return {"event": pages[offset] if offset < len(pages) else None}
        if operation == "acquire":
            return asdict(self.leases.acquire(member, request["scope"], ttl=request["ttl"]))
        token = Lease(**request["lease"])
        if operation == "renew":
            return asdict(self.leases.renew(member, token, ttl=request["ttl"]))
        self.leases.validate(member, token)
        jobs = self.state["work"].get(token.scope, {})
        if operation == "next":
            return next((key for key in sorted(jobs) if jobs[key] is None), None)
        if operation not in {"commit", "publish"}:
            raise ValueError("unknown operation")
        key = request["id"]
        if key not in jobs:
            raise Fenced("observation was not scheduled")
        if operation == "publish":
            from roaming_projection import web_event
            if token.scope not in self.web_targets:
                raise PermissionError("no approved Web target")
            writer = member if jobs[key] is None else jobs[key][2]
            event = web_event(token.scope, self.web_targets[token.scope], writer, key, request["reading"])
            receipt = self.leases.commit_payload(member, token, key, (event["id"], event["payload"]["observed_at"]))
            if jobs[key] is None:
                jobs[key] = list(receipt)
                self.state.setdefault("web_events", {}).setdefault(token.scope, []).append(event)
                if 'interval_events' in self.state:
                    from roaming_interval_witness import accepted
                    try:
                        accepted(self, member, token.scope, key, event)
                    except Exception:
                        # An uncertain in-memory append must never be served or
                        # acknowledged; reopen the witnessed durable frontier.
                        self.leases.journal.available = False
                        raise
                self.persist()
            return receipt
        if token.scope in self.web_targets:
            raise ValueError("enrolled Web target requires full meter evidence")
        # A missed poll can be read later. Keep the actual sample time apart
        # from the requested window; no replay backdates the new sample.
        timestamp = datetime.fromisoformat(request["observed_at"])
        if timestamp.tzinfo is None:
            raise ValueError("observation time requires a timezone")
        observed = timestamp.astimezone(UTC).isoformat()
        event = self.leases.commit(member, token, key, request["total"], observed_at=observed)
        if jobs[key] is None:
            jobs[key] = list(event)
            self.persist()
        return event


def serve(directory, control, members, scope, web_targets=None):
    """Serve inherited one-way OS pipes. Never listen on a network interface."""
    endpoints = {control[0]: (None, control[1])}
    for member, (incoming, outgoing) in members:
        endpoints[incoming] = member, outgoing
    try:
        with open_authority(directory, [(member, scope) for member, _ in members], web_targets=web_targets) as authority:
            control[1].send_bytes(canonical({"ready": True}))
            while control[0] in endpoints:
                for connection in wait(endpoints):
                    member, peer = endpoints[connection]
                    try:
                        payload = connection.recv_bytes(16384)
                    except (EOFError, OSError):
                        del endpoints[connection]
                        continue
                    try:
                        response = {"result": authority.request(member, json.loads(payload))}
                    except (Fenced, Unavailable, PermissionError, ValueError, TypeError, KeyError) as exc:
                        response = {"error": type(exc).__name__}
                    try:
                        peer.send_bytes(canonical(response))
                    except (BrokenPipeError, OSError):
                        # The client may have died after persistence, before ACK.
                        del endpoints[connection]
    except (OSError, Fenced, ValueError, TypeError, KeyError):
        try:
            control[1].send_bytes(canonical({"error": "Unavailable"}))
        except OSError:
            pass
    finally:
        for reader, writer in [control, *(pair for _, pair in members)]:
            reader.close()
            writer.close()
