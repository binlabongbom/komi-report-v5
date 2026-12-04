"""Executable safety model, NOT a production coordinator or durable service.

The model's RLock/Journal stands in for ONE externally hosted, linearizable,
durable transaction boundary. It is deliberately absent from runtime imports.
No SQLite schema, local database or production infrastructure is changed.
"""
from dataclasses import dataclass, field
from threading import RLock
import math


class Fenced(RuntimeError):
    pass


class Unavailable(ConnectionError):
    pass


@dataclass(frozen=True)
class Lease:
    scope: str
    member: str
    term: int
    sequence: int
    expires: float


@dataclass
class Journal:
    """Volatile lab stand-in; production requires durable consensus storage."""
    lock: object = field(default_factory=RLock)
    term: int = 0
    sequence: int = 0
    leases: dict = field(default_factory=dict)
    events: dict = field(default_factory=dict)
    latest_clock: float = 0
    available: bool = True


class Coordinator:
    def __init__(self, journal, *, clock, authorized):
        self.journal, self.clock = journal, clock
        self.authorized = frozenset(authorized)
        with journal.lock:
            if not journal.available:
                raise Unavailable('coordinator unavailable')
            # This must be a durable transaction BEFORE serving a new process.
            journal.term += 1
            journal.leases.clear()
            self.term = journal.term

    def _now(self):
        journal = self.journal
        if not journal.available:
            raise Unavailable('coordinator unavailable')
        if self.term != journal.term:
            raise Fenced('old coordinator process')
        now = self.clock()
        if not math.isfinite(now) or now < journal.latest_clock:
            raise Unavailable('coordinator clock invalid')
        journal.latest_clock = now
        return now

    def acquire(self, member, scope, *, ttl=30):
        if (member, scope) not in self.authorized:
            raise PermissionError('unapproved scope/member')
        if type(ttl) not in (int, float) or not math.isfinite(ttl) or not 0 < ttl <= 60:
            raise ValueError('invalid lease duration')
        with self.journal.lock:
            now = self._now()
            previous = self.journal.leases.get(scope)
            if previous is not None and now < previous.expires:
                raise Fenced('scope already owned')
            self.journal.sequence += 1
            lease = Lease(scope, member, self.term, self.journal.sequence, now + ttl)
            self.journal.leases[scope] = lease
            return lease

    def _validate(self, member, lease, now):
        if (member, lease.scope) not in self.authorized or member != lease.member:
            raise PermissionError('unapproved lease caller')
        if (self.journal.leases.get(lease.scope) != lease or lease.term != self.term
                or now >= lease.expires):
            raise Fenced('expired, replaced or forged lease')

    def validate(self, member, lease):
        with self.journal.lock:
            self._validate(member, lease, self._now())

    def renew(self, member, lease, *, ttl=30):
        if type(ttl) not in (int, float) or not math.isfinite(ttl) or not 0 < ttl <= 60:
            raise ValueError('invalid lease duration')
        with self.journal.lock:
            now = self._now()
            self._validate(member, lease, now)
            renewed = Lease(lease.scope, member, lease.term, lease.sequence, now + ttl)
            self.journal.leases[lease.scope] = renewed
            return renewed

    def commit(self, member, lease, observation_id, total, *, observed_at=None):
        if not isinstance(observation_id, str) or not observation_id or type(total) is not int or total < 0:
            raise ValueError('invalid observation')
        return self.commit_payload(member, lease, observation_id, (total, observed_at))

    def commit_payload(self, member, lease, observation_id, payload):
        with self.journal.lock:
            now = self._now()
            self._validate(member, lease, now)
            key = (lease.scope, observation_id)
            event = (lease.term, lease.sequence, member, *payload)
            previous = self.journal.events.get(key)
            if previous is not None:
                if previous[3:] != event[3:]:
                    raise Fenced('observation id conflicts')
                # After a lost ACK, a new owner may retry the same scheduled
                # observation. Preserve its original writer attribution.
                return previous
            # Validation and authoritative append are ONE transaction. A lease
            # checked earlier, then followed by an independent local write,
            # would leave a partition/paused-worker race and is not acceptable.
            self.journal.events[key] = event
            return event
