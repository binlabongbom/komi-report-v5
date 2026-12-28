"""Resolve display names from the selected report evidence, without database reads."""

import json
from dataclasses import dataclass, replace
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


def printer_user_key(slot, identity, kind, subject_id):
    # ไม่แปลงรหัสเป็นจำนวนเต็ม เช่น 001 กับ 1 อาจเป็นคนละบัญชี
    return json.dumps(["source", kind, slot, identity, subject_id], ensure_ascii=False, separators=(",", ":"))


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
        names[key] = (prefer_subject_name(subject_id, "", name), rank)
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
    split_by_device: bool = False
    verified_numeric: frozenset = frozenset()

    def by_printer(self):
        """ใช้หลักฐานชื่อชุดเดิม เปลี่ยนเฉพาะวิธีแบ่งแถวในรายงาน"""
        return replace(self, split_by_device=True)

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
        if self.split_by_device:
            group = printer_user_key(*key)
        elif key in self.pending:
            # ชื่อที่ยังต้องตรวจไม่ใช้จับคู่ข้ามบัญชีหรือข้ามเครื่อง แม้สะกดเหมือนกัน
            group = f"pending:{key!r}"
        elif key in self.verified_numeric or not subject_name_is_placeholder(subject_id, name):
            # รวมเฉพาะตัวสะกดตรงกัน ชื่อ AT1 และ at1 แยกกันตามหน้าตั้งค่าของเครื่อง
            group = f"{kind}:name:{name}"
        else:
            group = f"{kind}:slot:{slot}:device:{identity}:id:{subject_id}"
        result = group, name
        if cache is not None and key in self.names:
            cache[key] = result
        return result


def build_subject_name_index(subjects, raw_records, *, checkpoint=None, registration=None):
    """Keep the latest real name for each exact subject on a physical printer.

    A slot-only legacy record may join one known identity only when the entire
    selected evidence has no competing physical printer in that slot. Real
    names can still share a presentation row; placeholders cannot establish
    an identity across slots or printer replacements.
    """
    names, identities, physical = {}, {}, {}
    pending = set()
    id_only_usage = set()
    current_labels = {}
    window_names = {}
    verified_numeric = {}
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
            if source_rank and registration is not None:
                label = registration.label_for(record)
                if label:
                    current_labels[key] = label
            if any(getattr(w, "id_print_usage", 0) for w in getattr(record, "account_windows", ())):
                id_only_usage.add(key)
                if source_rank and kind == "account" and getattr(record, "current_account_label", None):
                    current_labels[key] = record.current_account_label
            if getattr(record, "account_window", None) or getattr(record, "account_windows", ()):
                pending.add(key)
            name = str(getattr(record, "subject_name", "") or "").strip()
            observed = _name_observation(record)
            if getattr(record, "confirmed_numeric_name", False) and name.isdecimal():
                rank = (str(observed)[:10], source_rank)
                if key not in verified_numeric or rank >= verified_numeric[key][1]:
                    verified_numeric[key] = name, rank
            # คงศูนย์นำหน้าเฉพาะชื่อเลขที่พบในหลักฐานของช่วงเดียวกัน
            # รหัสสำรองที่เติมศูนย์เองไม่ยืนยันชื่อ และไม่ใช้รวมข้ามเครื่อง
            if name.isdecimal() and key in pending:
                windows = getattr(record, "account_windows", ()) or (getattr(record, "account_window", None),)
                rank = (str(observed)[:10], source_rank)
                if any(getattr(w, "name", None) == name for w in windows):
                    if key not in window_names or rank >= window_names[key][1]:
                        window_names[key] = (name, rank)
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
    for key, (name, rank) in window_names.items():
        slot, identity, kind, subject_id = key
        if identity == f"slot:{slot}":
            identity = slot_identities.get(slot, identity)
        target = slot, identity, kind, subject_id
        if rank >= resolved[target][1]:
            resolved[target] = name, rank
    verified = set()
    for key, (name, rank) in verified_numeric.items():
        slot, identity, kind, subject_id = key
        if identity == f"slot:{slot}":
            identity = slot_identities.get(slot, identity)
        target = slot, identity, kind, subject_id
        if rank >= resolved[target][1]:
            resolved[target] = name, rank
            verified.add(target)
    # A historical label is not proof of who printed on a later ID-only interval.
    for key in id_only_usage:
        resolved[key] = key[-1], None
        verified.discard(key)
    # This is a display label for this exact snapshot. A pending allocation
    # stays isolated even if its current account is now known by name.
    for key, name in current_labels.items():
        resolved[key] = name, None
        if name.isdecimal():
            verified.add(key)
    return SubjectNameIndex({key: value[0] for key, value in resolved.items()}, slot_identities,
                            frozenset(isolated), verified_numeric=frozenset(verified))
