"""Resolve display names from the selected report evidence, without database reads."""

from dataclasses import dataclass
from datetime import date

from komi_snmp_profiler.subject_identity import prefer_subject_name, subject_name_is_placeholder


def reported_subject_id(value):
    """Return a printer ID verbatim. Legacy name-based keys are internal to history."""
    if value is None:
        return None
    text = str(value)
    return text if text.strip() and not text.strip().startswith("name:") else None


def reported_subject_ids(values):
    return tuple(sorted({sid for value in values if (sid := reported_subject_id(value)) is not None}))


def subject_device_identity(record):
    identity = str(getattr(record, "device_identity", "") or "").strip()
    serial = str(getattr(record, "device_serial_snapshot", "") or "").strip()
    return identity or (f"serial:{serial}" if serial else f"slot:{int(record.device_slot)}")


def _name_observation(record):
    # Compact Users evidence retains record_date, but not per-counter timestamps.
    # Use the same day resolution in the screen and export. latest_at reflects
    # an actual Subject observation; period_end may only be a requested boundary.
    return (getattr(record, "name_observed_on", None) or getattr(record, "latest_at", None)
            or getattr(record, "record_date", None)
            or getattr(record, "period_end", None) or "")


def _indexed_device_identity(record, slot, cache):
    evidence = (slot, str(getattr(record, "device_identity", "") or ""),
                str(getattr(record, "device_serial_snapshot", "") or ""))
    identity = cache.get(evidence)
    if identity is None:
        identity = subject_device_identity(record)
        cache[evidence] = identity
    return identity


def _keep_name(names, key, name, rank):
    subject_id = key[3]
    name = str(name or "").strip()
    previous = names.get(key)
    if previous is None:
        # เครื่องอาจส่งชื่อเลขที่มีศูนย์นำหน้า แสดงตามชื่อเดิมโดยไม่ใช้เป็นหลักฐานรวมข้ามเครื่อง
        padded = (name.isdecimal() and subject_id.isdecimal() and len(name) > len(subject_id)
                  and subject_name_is_placeholder(subject_id, name))
        names[key] = (name if padded else prefer_subject_name(subject_id, "", name), rank)
        return
    current, current_rank = previous
    if name == current:
        if rank > current_rank:
            names[key] = (current, rank)
        return
    placeholder = subject_name_is_placeholder(subject_id, name)
    current_placeholder = subject_name_is_placeholder(subject_id, current)
    if (current_placeholder and not placeholder) or (
        placeholder == current_placeholder and rank >= current_rank
    ):
        names[key] = (prefer_subject_name(subject_id, current, name), rank)


@dataclass(frozen=True)
class SubjectNameIndex:
    names: dict
    slot_identities: dict
    pending: frozenset = frozenset()

    def compatible_device_evidence(self, evidence):
        """Fill missing physical device-day keys from unambiguous legacy keys.

        Exact serial evidence wins. These are lookup aliases only: no amounts
        are added, and replacement printers never share a slot fallback.
        """
        for bucket in evidence:
            for (day, (slot, identity)), value in tuple(bucket.items()):
                if identity == f"slot:{slot}" and slot in self.slot_identities:
                    bucket.setdefault((day, (slot, self.slot_identities[slot])), value)
        return evidence

    def key(self, record):
        slot = int(record.device_slot)
        identity = subject_device_identity(record)
        if identity == f"slot:{slot}":
            identity = self.slot_identities.get(slot, identity)
        return slot, identity, str(record.subject_type), str(record.subject_id)

    def _name(self, record, key):
        try:
            return self.names[key]
        except KeyError:
            return prefer_subject_name(record.subject_id, "", getattr(record, "subject_name", ""))

    def name(self, record):
        return self._name(record, self.key(record))

    def group_key(self, record):
        return self.presentation(record)[0]

    def presentation(self, record, *, cache=None):
        """Resolve one display row, optionally reusing a report-local lookup.

        A resolved subject name is fixed for the selected snapshot, regardless
        of how many daily counters reference it. Only indexed names are cached:
        an unknown record may have a different fallback name on each call.
        """
        key = self.key(record)
        if cache is not None:
            cached = cache.get(key)
            if cached is not None:
                return cached
        slot, identity, kind, subject_id = key
        name = self._name(record, key)
        if key in self.pending:
            # ชื่อที่ยังต้องตรวจไม่ใช้จับคู่ข้ามบัญชีหรือข้ามเครื่อง แม้สะกดเหมือนกัน
            group = f"pending:{key!r}"
        elif not subject_name_is_placeholder(subject_id, name):
            group = f"{kind}:name:{name.casefold()}"
        else:
            group = f"{kind}:slot:{slot}:device:{identity}:id:{subject_id}"
        result = group, name
        if cache is not None and key in self.names:
            cache[key] = result
        return result


def build_subject_name_index(subjects, raw_records, *, checkpoint=None):
    """Keep the latest real name for each exact subject on a physical printer.

    A slot-only legacy record may join one known identity only when the entire
    selected evidence has no competing physical printer in that slot. Real
    names can still share a presentation row; placeholders cannot establish
    an identity across slots or printer replacements.
    """
    names, identities, physical = {}, {}, {}
    pending = set()
    for source_rank, records in ((1, subjects), (0, raw_records)):
        previous_witness = None
        for index, record in enumerate(records):
            if checkpoint is not None and index % 1024 == 0:
                checkpoint(index)
            slot = int(record.device_slot)
            identity = _indexed_device_identity(record, slot, physical)
            if identity != f"slot:{slot}":
                identities.setdefault(slot, set()).add(identity)
            kind = str(getattr(record, "subject_type", "") or "")
            subject_id = str(getattr(record, "subject_id", "") or "")
            if not kind or not subject_id:
                continue
            key = slot, identity, kind, subject_id
            if getattr(record, "account_window", None) or getattr(record, "account_windows", ()):
                pending.add(key)
            name = str(getattr(record, "subject_name", "") or "").strip()
            observed = _name_observation(record)
            # Native dates and strings compare exactly as their day text does.
            # Equal datetime instants can carry different local calendar dates;
            # normalize other representations before considering a duplicate.
            if type(observed) not in (date, str):
                observed = str(observed)[:10]
            witness = slot, identity, kind, subject_id, name, observed
            if witness == previous_witness:
                continue
            previous_witness = witness
            # Counter fields do not affect a name witness. Skip only adjacent
            # duplicates, retaining later A→B→A ties and every source record.
            _keep_name(names, key, name, (str(observed)[:10], source_rank))
    slot_identities = {slot: next(iter(values)) for slot, values in identities.items() if len(values) == 1}
    resolved, isolated = {}, set()
    for key, (name, rank) in names.items():
        slot, identity, kind, subject_id = key
        if identity == f"slot:{slot}":
            identity = slot_identities.get(slot, identity)
        target = slot, identity, kind, subject_id
        if key in pending:
            isolated.add(target)
        _keep_name(resolved, target, name, rank)
    return SubjectNameIndex({key: value[0] for key, value in resolved.items()}, slot_identities, frozenset(isolated))
