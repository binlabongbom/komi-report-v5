"""Fixture-only fenced adapter for BackgroundPollingCoordinator.shared_reads.

NOT installed, registered, trusted or imported by production. The caller supplies
an already member-bound lab channel. Only the external durable authority can
approve an observation; a local lease check never authorizes a local fallback.
"""
from concurrent.futures import CancelledError
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
from threading import Lock

from services.shared_web_read import SharedWebRead, SharedWebResult
from services.web_observations import validate_event
from roaming_fencing import Fenced, Lease, Unavailable
from roaming_projection import web_event
from roaming_restore_witness import canonical, write_record


@dataclass(frozen=True)
class LabGrant:
    scope: object
    lease: Lease
    key: str

    @property
    def job(self):
        return {"can_read": True}


class FencedCollectorLabAdapter:
    """The collector's existing prepare/finish_probe/collect boundary, in a lab.

    It deliberately does not implement production enrolment or settings loading.
    No file/env/DB flag can attach this adapter to an installed collector.
    """

    def __init__(self, *, member, scope, target, request, observations,
                 pending_directory, ttl=3):
        if not callable(request) or member not in target["origins"]:
            raise ValueError("Member-bound lab authority channel required")
        self.member, self.scope, self.request = member, scope, request
        self.target = json.loads(canonical(target))
        self.observations = observations
        self.pending_directory = Path(pending_directory)
        self.pending_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.ttl, self._lease, self._prepared = ttl, None, None
        self._lock = Lock()

    def current_scope(self, slot):
        if slot != self.scope.slot:
            raise PermissionError("Slot outside the approved lab scope")
        self.scope.document()
        return self.scope

    def _check(self, slot, cancelled):
        if cancelled():
            raise CancelledError()
        return self.current_scope(slot)

    def _call(self, operation, **fields):
        try:
            return self.request({"op": operation, **fields})
        except (OSError, EOFError, TimeoutError) as exc:
            raise Unavailable("Lab authority unavailable; no local fallback") from exc

    def prepare(self, slot, *, manual, request_id, cancelled=lambda: False, probe_only=False):
        scope = self._check(slot, cancelled)
        if type(manual) is not bool or type(probe_only) is not bool:
            raise ValueError("Explicit read kind required")
        try:
            if self._lease is None:
                raw = self._call("acquire", scope=scope.document(), ttl=self.ttl)
            else:
                raw = self._call("renew", lease=asdict(self._lease), ttl=self.ttl)
            self._lease = Lease(**raw)
            if (self._lease.scope, self._lease.member) != (scope.document(), self.member):
                raise PermissionError("Lab grant scope/member mismatch")
            key = self._call("next", lease=asdict(self._lease))
        except Fenced:
            self._lease = self._prepared = None
            return None  # No read and no local takeover while another lease owns it.
        self._check(slot, cancelled)
        if key is None:
            self._prepared = None
            return None
        if not isinstance(key, str) or not 1 <= len(key) <= 256:
            raise ValueError("Invalid authoritative observation key")
        self._prepared = LabGrant(scope, self._lease, key)
        return self._prepared

    def finish_probe(self, routed, *, request_web, cancelled=lambda: False):
        self._check(routed.scope.slot, cancelled)
        if routed is not self._prepared:
            raise PermissionError("Unknown prepared lab read")
        return routed if request_web else None

    def collect(self, slot, *, manual, request_id, read, printer_name,
                cancelled=lambda: False, prepared=None):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("Lab Slot read already active")
        try:
            scope = self._check(slot, cancelled)
            grant = prepared or self.prepare(slot, manual=manual, request_id=request_id, cancelled=cancelled)
            if grant is None:
                return None
            if (grant is not self._prepared or grant.scope.document() != scope.document()
                    or printer_name != self.target["printer_name"]):
                raise PermissionError("Prepared scope or target changed")
            reading = read()
            self._check(slot, cancelled)
            document = json.loads(canonical(reading.to_dict()))
            # Validate BEFORE quarantine or publication, but never call the
            # ordinary local record() or billing path before central append.
            web_event(scope.document(), self.target, self.member, grant.key, document)
            pending = {"format": "komi.lab.pending.v1", "state": "unacknowledged",
                       "scope": scope.document(), "key": grant.key,
                       "member": self.member, "reading": document}
            path = self.pending_directory / (hashlib.sha256(canonical(pending)).hexdigest() + ".json")
            write_record(path, pending)
            # The authority revalidates the lease under its serialized durable
            # append lock. Expiry/replacement DURING read() is rejected here.
            receipt = self._call("publish", lease=asdict(grant.lease), id=grant.key, reading=document)
            if (not isinstance(receipt, (tuple, list)) or len(receipt) != 5
                    or any(type(n) is not int or n < 1 for n in receipt[:2])
                    or receipt[2] not in self.target["origins"]):
                raise ValueError("Invalid lab append receipt")
            event = web_event(scope.document(), self.target, receipt[2], grant.key, document)
            if tuple(receipt[3:]) != (event["id"], event["payload"]["observed_at"]):
                raise ValueError("Append receipt does not bind the exact evidence")
            self._check(slot, cancelled)
            accepted = self.observations.receive([event], expected_slot=scope.slot,
                expected_serial=scope.serial, expected_epoch=scope.epoch_id)
            if tuple(accepted) != (event["id"],):
                raise ValueError("Local projection did not acknowledge the accepted evidence")
            path.unlink()
            return SharedWebResult(SharedWebRead._reading(event), event, True)
        finally:
            self._prepared = None
            self._lock.release()

    def sync_accepted(self):
        """Replay ONLY authoritative pages; quarantine is never a replay input."""
        scope = self.scope
        for offset in range(10000):
            page = self._call("page", scope=scope.document(), after=offset)
            if not isinstance(page, dict) or set(page) != {"event"}:
                raise ValueError("Invalid lab authoritative page")
            event = page["event"]
            if event is None:
                return offset
            validate_event(event)
            payload = event["payload"]
            if (payload["origin"] not in self.target["origins"].values()
                    or payload["reading"]["host"] != self.target["host"]
                    or payload["printer_name"] != self.target["printer_name"]):
                raise PermissionError("Authoritative page target changed")
            self.observations.receive([event], expected_slot=scope.slot,
                expected_serial=scope.serial, expected_epoch=scope.epoch_id)
        raise ValueError("Lab page budget exceeded")
