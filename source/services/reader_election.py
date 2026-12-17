"""Demand-driven reader selection among independently verified members.

No heartbeat, membership inference or clock comparison. A live incumbent stays
in charge. Cold starts and competing remote claims use a stable member order.
This is availability-oriented election, not consensus: partitions may both read.
Transport calls must have bounded timeouts and authenticate the responder.
"""
import math
import uuid
from dataclasses import dataclass
from threading import RLock
from time import monotonic

from services.reader_jobs import ReadScope, VerifiedReader, _text


@dataclass(frozen=True)
class ReaderPresence:
    member_id: str
    boot_id: str
    scope: ReadScope
    ready: bool
    incumbent: bool


class ReaderUnavailable(ConnectionError):
    """No verified reachable member can currently own this Slot."""
    diagnostic_code = 'reader_unavailable'


class ReaderElection:
    def __init__(self, *, member_id, authorize, members, current_scope, ready, probe):
        _text(member_id)
        if not all(callable(value) for value in (authorize, members, current_scope, ready, probe)):
            raise TypeError("Verified membership, scope, readiness and transport providers are required")
        self.member_id = member_id
        self.authorize, self.members = authorize, members
        self.current_scope, self.ready, self.probe = current_scope, ready, probe
        self.boot_id = uuid.uuid4().hex
        self._lock = RLock()
        self._owners = {}
        self._partial = {}
        self._terms = {}

    def _authorize(self, member_id, scope):
        expected = scope.document()
        member = self.authorize(member_id, scope.slot)
        if (not isinstance(member, VerifiedReader) or member.member_id != member_id
                or member.scope.document() != expected
                or self.current_scope(scope.slot).document() != expected):
            raise PermissionError("Reader membership or shared Slot changed")
        return member

    def presence(self, requester, scope):
        """Authenticated endpoint: return local state only, never probe peers.

        Keeping this endpoint free of recursive elections avoids A waiting for
        B while B waits for A during simultaneous requests.
        """
        self._authorize(requester, scope)
        self._authorize(self.member_id, scope)
        is_ready = self.ready(scope.slot)
        if type(is_ready) is not bool:
            raise ValueError("Reader readiness must be boolean")
        with self._lock:
            owner = self._owners.get(scope.slot)
            # เมื่อแจ้งเครื่องคู่ว่าไม่พร้อม ต้องปล่อยสิทธิ์เดิมด้วย แม้ยังใช้โปรเซสเดิม
            if not is_ready and owner is not None and owner[1] == self.member_id:
                self.invalidate(scope.slot)
            incumbent = is_ready and owner == (scope.document(), self.member_id, self.boot_id)
        return ReaderPresence(self.member_id, self.boot_id, scope, is_ready, incumbent)

    def authority_term(self, slot):
        """รอบสิทธิ์ต่อช่อง ใช้กันงานที่เริ่มก่อนพักหรือส่งต่อหน้าที่"""
        with self._lock:
            return self._terms.setdefault(slot, 0)

    def invalidate(self, slot=None):
        """Discard decisions on scope/lifecycle changes, without network work."""
        with self._lock:
            if slot is None:
                self._owners.clear()
                self._partial.clear()
            else:
                self._owners.pop(slot, None)
                self._partial.pop(slot, None)
            for key in tuple(self._terms) if slot is None else (slot,):
                self._terms[key] = self._terms.get(key, 0) + 1

    def select(self, scope, *, cancelled=lambda: False, timeout=15, clock=monotonic):
        """Called only for a scheduled/manual request or explicit reconnect.

        Retry one transport failure immediately. Authorization/protocol errors
        are not retried or downgraded to offline. Never hold the state lock over
        network I/O. Transport authenticates the member, boot and full scope.
        """
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Invalid reader selection timeout")
        deadline = clock() + timeout
        def check():
            if cancelled():
                from concurrent.futures import CancelledError
                raise CancelledError()
            return clock() < deadline
        return self._select(scope, cancelled, check, confirm=frozenset())

    def _select(self, scope, cancelled, check, *, confirm):
        self._authorize(self.member_id, scope)
        term = self.authority_term(scope.slot)
        candidates = set(self.members(scope.slot)) | {self.member_id}
        for member in candidates:
            _text(member)
        found, exhausted, unreachable = [], False, False
        answered = set()
        # Observe this PC before spending the budget on offline members. A
        # large approved roster must not stop an available local collector.
        # เมื่อทั้งสองฝั่งกำลังปล่อยสิทธิ์ คำตอบแรกอาจถูกสร้างก่อนอีกฝั่งปล่อย
        # ตรวจการตอบกลับเฉพาะคู่ที่สิทธิ์ซ้อนก่อน แล้วจึงตัดสินจากรอบเดียวกันทั้งหมด
        pending = set(confirm)
        ordered = [self.member_id] + sorted(pending) + sorted(candidates - {self.member_id})
        for member in ordered:
            if not check():
                exhausted = True
                break
            self._authorize(member, scope)
            response = None
            for _ in range(2):
                if not check():
                    exhausted = True
                    break
                try:
                    response = (self.presence(self.member_id, scope) if member == self.member_id
                                else self.probe(member, scope))
                    break
                except (TimeoutError, ConnectionError):
                    pass
            self._authorize(member, scope)
            if response is None:
                if member in confirm:
                    raise ReaderUnavailable("Conflicting reader did not confirm its role")
                unreachable = True
                continue
            if (not isinstance(response, ReaderPresence) or response.member_id != member
                    or response.scope.document() != scope.document()
                    or type(response.ready) is not bool or type(response.incumbent) is not bool
                    or (response.incumbent and not response.ready)):
                raise ValueError("Invalid authenticated reader presence")
            _text(response.boot_id)
            if member in pending:
                pending.remove(member)
                continue
            answered.add(member)
            if response.ready:
                found.append(response)
        if cancelled():
            from concurrent.futures import CancelledError
            raise CancelledError()
        self._authorize(self.member_id, scope)
        if not found:
            self.invalidate(scope.slot)
            if exhausted:
                raise ReaderUnavailable("Reader selection time budget exhausted")
            raise ReaderUnavailable("No verified reader is ready")
        incumbents = [item for item in found if item.incumbent]
        # ถ้าเครื่องที่เพิ่งแจ้งว่าถือสิทธิ์หายไประหว่างยืนยัน ห้ามเดาว่าส่งต่อแล้ว
        if confirm and not confirm.issubset(answered):
            raise ReaderUnavailable("Conflicting reader did not confirm its role")
        claims = {item.member_id for item in incumbents}
        if len(claims) > 1 and self.member_id in claims:
            # เครื่องที่กลับจากหลับต้องปล่อยสิทธิ์เก่าก่อน หากทั้งคู่ปล่อยพร้อมกัน
            # ให้เลือกใหม่ด้วยลำดับปกติอีกครั้งเดียวภายในเวลาที่เหลือของรอบนี้
            with self._lock:
                if term != self.authority_term(scope.slot) or confirm:
                    raise ReaderUnavailable("Reader lifecycle changed during selection")
                self.invalidate(scope.slot)
            return self._select(scope, cancelled, check, confirm=claims - {self.member_id})
        chosen = min(incumbents or found, key=lambda item: item.member_id)
        self._authorize(chosen.member_id, scope)
        with self._lock:
            if term != self.authority_term(scope.slot):
                raise ReaderUnavailable("Reader lifecycle changed during selection")
            previous = self._owners.get(scope.slot)
            decision = (scope.document(), chosen.member_id, chosen.boot_id)
            if previous and previous[1] == self.member_id and previous != decision:
                self._terms[scope.slot] += 1
            self._owners[scope.slot] = decision
            self._partial[scope.slot] = exhausted or unreachable
        return chosen

    def partial(self, slot):
        """Status only: incomplete probing may mean partitioned coordination."""
        with self._lock:
            return self._partial.get(slot, False)

    def owns(self, scope):
        """Local fence, checked inside the durable grant transaction."""
        presence = self.presence(self.member_id, scope)
        return presence.ready and presence.incumbent

    def owner(self, scope):
        """Last decision for status display only; never a read permission."""
        with self._lock:
            owner = self._owners.get(scope.slot)
            return owner[1] if owner and owner[0] == scope.document() else None
