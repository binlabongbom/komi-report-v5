"""Read-only Account Track labels for a particular observed counter snapshot."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import Mapping

from komi_snmp_profiler.meter_export import subject_export_counters


def _timestamp(value):
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("Account observation needs a time zone")
    return moment


@dataclass(frozen=True)
class RegistrationLabels:
    slot: int
    serial: str
    epoch: str
    observed_at: datetime
    registered_at: datetime
    labels: Mapping[str, tuple[str, int]]

    def label_for(self, record):
        """Attach a current label only; never reinterpret an earlier counter."""
        if (record.subject_type != "account" or record.device_slot != self.slot
                or getattr(record, "device_serial_snapshot", "") != self.serial
                or getattr(record, "device_identity", "") != f"serial:{self.serial}"
                or getattr(record, "epoch_id", self.epoch) != self.epoch):
            return None
        pair = self.labels.get(str(record.subject_id))
        if not pair or getattr(record, "latest_total", None) != pair[1]:
            return None
        try:
            if _timestamp(record.latest_at) == self.observed_at:
                return pair[0]
        except (ValueError, TypeError, AttributeError):
            pass
        return None


def match_registration(rows, *, slot, serial, epoch, registered_at, observation,
                       export, downloaded_at):
    """Join explicit Registration No./Account Name pairs, never ordinals or amounts.

    The caller supplies a trusted registration capture from this printer and
    epoch. A matching named export at the exact read corroborates each pair.
    Missing columns or contradictory pairs cannot be used to name a counter.
    """
    if (not serial or not epoch or slot != observation["slot"] or serial != observation["serial"]
            or epoch != observation["meter_epoch_id"] or export.kind != "Track"):
        raise ValueError("Account registration source mismatch")
    at = _timestamp(observation["observed_at"])
    captured = _timestamp(registered_at)
    # Only a same-hour registration preview supported by a contemporaneous
    # export. It is never cached or applied to a subsequent observation.
    if (abs(at - _timestamp(downloaded_at)) > timedelta(seconds=30)
            or abs(captured - at) >= timedelta(hours=1)):
        raise ValueError("Account registration outside the observation window")
    rows = iter(rows)
    if tuple(next(rows, ())) != ("No.", "Account Name"):
        raise ValueError("Explicit registration columns required")
    by_id, seen = {}, set()
    for sid, name in rows:
        if (not isinstance(sid, str) or not sid.isascii() or not sid.isdecimal()
                or not isinstance(name, str) or not name.strip() or name != name.strip()
                or not name.isprintable() or sid in by_id or name in seen):
            raise ValueError("Missing or ambiguous registration")
        by_id[sid] = name
        seen.add(name)
    fields = {"counter.account.print.total", "counter.account.total.total", "counter.account.copy.total"}
    named, numbered, conflicts = {}, {}, set()
    for row in subject_export_counters(export, serial):
        if row.subject_name in seen and row.canonical_field in fields:
            named[row.subject_name, row.canonical_field] = (row.count, row.subject_id)
    for counter in observation["reading"]["counters"]:
        sid, field = counter.get("subject_id"), counter["canonical_field"]
        if counter.get("subject_type") != "account" or sid not in by_id:
            continue
        if counter.get("subject_name") not in ("", None, by_id[sid]):
            conflicts.add(sid)
        if field in fields:
            if (sid, field) in numbered:
                conflicts.add(sid)
            numbered[sid, field] = counter["count"]
    labels = {}
    for sid, name in by_id.items():
        if sid in conflicts:
            continue
        for field in fields:
            count, embedded_id = named.get((name, field), (None, None))
            if (embedded_id not in (None, sid) or count is None
                    or numbered.get((sid, field)) != count):
                break
        else:
            labels[sid] = (name, numbered[sid, "counter.account.total.total"])
    return RegistrationLabels(slot, serial, epoch, at, captured, MappingProxyType(labels))
