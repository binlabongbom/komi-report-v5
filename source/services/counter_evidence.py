"""Validate semantic counter identity before a mutable projection is written."""
from komi_snmp_profiler.models import MeterReading


class ConflictingCounterEvidence(ValueError):
    diagnostic_code = "response_invalid"


def require_consistent_counters(reading: MeterReading) -> None:
    """A display name/source path cannot turn one counter into two readings.

    Equal aliases remain usable. Unequal values for one physical reading's
    canonical counter cannot establish an opening, closing or usage delta.
    The immutable observation journal owns the original response evidence.
    """
    values = {}
    for counter in reading.counters:
        field = str(counter.canonical_field or "").strip()
        if not field:
            continue
        kind = str(counter.subject_type or "").strip().lower()
        subject_id = str(counter.subject_id or "").strip() if kind else ""
        if kind and not subject_id:
            name = str(counter.subject_name or "").strip() or "Unknown"
            subject_id = "name:" + name.casefold()
        key = kind, subject_id, field
        if key in values and values[key] != counter.count:
            raise ConflictingCounterEvidence(
                f"Conflicting Web counter values for {field} ({kind or 'device'} {subject_id})"
            )
        values[key] = counter.count
