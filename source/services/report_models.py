"""Immutable report presentation data prepared without Qt widgets."""
from collections import defaultdict
from concurrent.futures import CancelledError
from dataclasses import dataclass
from time import sleep
from types import MappingProxyType

from services.report_display import distinct_printer_labels
from services.report_operation_breakdown import breakdown_from_raw_records, raw_operation_label
from services.report_raw_identity import raw_device_key
from services.report_subject_names import build_subject_name_index
from services.roaming_report import report_usage


def freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze(item) for item in value)
    if isinstance(value, set):
        return frozenset(value)
    return value


def cooperate(cancelled, index=0):
    if cancelled is not None and index % 1024 == 0:
        if cancelled.is_set():
            raise CancelledError()
        sleep(.001)


@dataclass(frozen=True)
class RawCell:
    total: float
    needs_review: bool
    account_windows: tuple = ()


@dataclass(frozen=True)
class RawTable:
    headers: tuple
    rows: tuple


def raw_type_key(record):
    return tuple(str(getattr(record, name, "")) for name in ("canonical_field", "label", "source_path"))


def raw_display_label(raw_type, all_types):
    field, label, source_path = raw_type
    base = label or field or "Unknown"
    duplicate = sum((other[1] or other[0] or "Unknown") == base for other in all_types) > 1
    return f"{base} [{source_path}]" if duplicate and source_path else base


def build_legacy_raw_tables(records, devices, *, cancelled=None):
    """Index deltas once. Identity/source records remain intact in the snapshot.

    Cells intentionally sum period deltas (including a replaced printer), as
    the previous tables did. Absolute meters from different serials are never
    summed here. Missing cells remain None, distinct from a measured zero.
    """
    configured = {int(device.slot): device for device in devices}
    slots, names, types, columns, subjects, days = set(configured), {}, set(), set(), {}, set()
    subject_records, user_device_names = [], {}
    machine, users, daily = {}, {}, {}
    def add(bucket, key, item):
        total, review, windows = bucket.get(key, (0.0, False, ()))
        if window := getattr(item, "account_window", None):
            windows += (window,)
        bucket[key] = (total + float(getattr(item, "delta_value", 0.0)),
                       review or bool(getattr(item, "needs_review", False)), windows)
    for index, item in enumerate(records):
        cooperate(cancelled, index)
        slot = int(item.device_slot)
        slots.add(slot)
        name = str(getattr(item, "device_name_snapshot", "") or "").strip()
        if name:
            names.setdefault(slot, name)
        raw_type = raw_type_key(item)
        if getattr(item, "subject_type", ""):
            subject_records.append(item)
            device = raw_device_key(item)
            serial = str(item.device_serial_snapshot or "").strip()
            suffix = f" · ••••{serial[-4:]}" if serial else ""
            user_device_names.setdefault(device, f"Slot {slot + 1} · {name or f'MFP {slot + 1}'}{suffix}")
            columns.add((*device, *raw_type))
        else:
            types.add(raw_type)
            days.add(item.record_date)
            add(machine, (slot, raw_type), item)
            add(daily, (item.record_date, slot, raw_type), item)
    slots = tuple(sorted(slots))
    names = {slot: f"Slot {slot + 1} · {names.get(slot) or getattr(configured.get(slot), 'name', '') or f'MFP {slot + 1}'}" for slot in slots}
    types = tuple(sorted(types, key=lambda item: (item[1].casefold(), item[0], item[2])))
    columns = tuple(sorted(columns, key=lambda item: (item[0], item[1], item[3].casefold(), item[2], item[4])))
    # Match Excel's name resolution and grouping while retaining a physical
    # device in every cell key. Slot reuse cannot duplicate a subject's total.
    name_index = build_subject_name_index((), subject_records, checkpoint=lambda index: cooperate(cancelled, index))
    presentations = {}
    for index, item in enumerate(subject_records):
        cooperate(cancelled, index)
        group, name = name_index.presentation(item, cache=presentations)
        subjects[group] = (name, str(item.subject_type))
        add(users, (group, raw_device_key(item), raw_type_key(item)), item)
    def cell(bucket, key):
        value = bucket.get(key)
        return RawCell(*value) if value is not None else None
    machine_rows = tuple((
        "—" if raw_operation_label(kind[0], kind[1]) == "ไม่พบข้อมูลแยกประเภท" else raw_operation_label(kind[0], kind[1]),
        raw_display_label(kind, types), *(cell(machine, (slot, kind)) for slot in slots)
    ) for kind in types)
    user_rows = []
    for index, group in enumerate(sorted(subjects, key=lambda key: subjects[key][0].casefold())):
        cooperate(cancelled, index)
        name, kind = subjects[group]
        user_rows.append((f"{name} ({kind})", *(cell(users, (group, (slot, identity), (field, label, path))) for slot, identity, field, label, path in columns)))
    user_types = tuple(item[2:] for item in columns)
    user_headings = tuple(f"{user_device_names[(slot, identity)]} · {raw_operation_label(field, label)} · {raw_display_label((field, label, path), user_types)}"
                          for slot, identity, field, label, path in columns)
    daily_columns = tuple(sorted(machine, key=lambda item: (item[0], item[1][1].casefold(), item[1][0])))
    def headings(items):
        kinds = tuple(item[1:] for item in items)
        return tuple(f"{names[slot]} · {raw_operation_label(field, label)} · {raw_display_label((field, label, path), kinds)}" for slot, field, label, path in items)
    daily_rows = tuple((day.strftime("%d/%m/%Y"), *(cell(daily, (day, slot, kind)) for slot, kind in daily_columns)) for day in sorted(days))
    return (
        RawTable(("กลุ่มงาน", "ประเภท Counter (ชื่อจากเครื่อง)", *(names[slot] for slot in slots)), machine_rows),
        RawTable(("ผู้ใช้ / Account", *user_headings), tuple(user_rows)),
        RawTable(("วันที่", *headings(tuple((slot, *kind) for slot, kind in daily_columns))), daily_rows),
    )


def _record_identity(record) -> str:
    identity = str(getattr(record, "device_identity", "") or "").strip()
    return identity or f"slot:{int(getattr(record, 'device_slot', 0))}"


def is_unread_gap_counter(record) -> bool:
    """Keep allocation-only subject raw rows available for evidence, not category totals."""
    return bool(
        getattr(record, "is_subject", False) and not getattr(record, "sample_count", 0)
        and any(note.startswith("ยอดสะสมช่วงขาดการอ่าน:") for note in getattr(record, "remarks", ()))
    )


def build_user_rows(subjects, raw_counter_records, *, category_costs=(), cancelled=None, name_index=None):
    from services.report_user_costs import device_daily_evidence, subject_costs, subject_total_cost
    # Net/gross preparation may share this request's complete selected name
    # evidence. Never retain it across requests or reuse another scope's index.
    names = name_index if name_index is not None else build_subject_name_index(
        subjects, raw_counter_records, checkpoint=lambda index: cooperate(cancelled, index))
    evidence = names.compatible_device_evidence(
        device_daily_evidence(raw_counter_records, category_costs)) if category_costs else ({}, {})
    grouped: dict[str, dict] = {}
    subject_group_keys: dict[tuple[int, str, str, str], str] = {}
    for item in subjects:
        subject_name = names.name(item)
        slot = int(item.device_slot)
        key = names.group_key(item)
        source_key = names.key(item)
        subject_group_keys[source_key] = key
        row = grouped.setdefault(
            key,
            {
                "key": key,
                "name": subject_name or str(item.subject_id),
                "type": item.subject_type,
                "usage": 0.0,
                "print": 0.0,
                "copy": 0.0,
                "print_available": False,
                "copy_available": False,
                "latest": 0.0,
                "printers": defaultdict(float),
                "by_slot": defaultdict(
                    lambda: {
                        "print_a3_color": 0.0,
                        "print_a3_bw": 0.0,
                        "print_a4_color": 0.0,
                        "print_a4_bw": 0.0,
                        "print_other": 0.0,
                        "copy_a3_color": 0.0,
                        "copy_a3_bw": 0.0,
                        "copy_a4_color": 0.0,
                        "copy_a4_bw": 0.0,
                        "copy_other": 0.0,
                        "scan": 0.0,
                        "total": 0.0,
                        "cost": 0.0,
                        "print_available": False,
                        "copy_available": False,
                        "scan_available": False,
                        "cost_available": False,
                    }
                ),
                "review": False,
                "source_accounts": set(),
                "quantity_verified": True,
            },
        )
        identity = source_key[1]
        row["by_slot"][slot].setdefault("_unread_sources", set()).add(source_key)
        row["source_accounts"].add((slot, identity, str(item.subject_type), str(item.subject_id)))
        gaps = getattr(item, "gap_intervals", ())
        if gaps:
            row.setdefault("gap_intervals", set()).update(gaps)
            row["by_slot"][slot].setdefault("gap_intervals", set()).update(gaps)
        windows = getattr(item, "account_windows", ())
        if windows:
            # ยอดที่ยืนยันได้เฉพาะช่วงไม่ใช่ยอดรวมสำหรับกราฟ การคิดราคา หรือรายงานทั้งวัน
            row.setdefault("account_windows", []).extend(windows)
            row["by_slot"][slot].setdefault("account_windows", []).extend(windows)
        row["quantity_verified"] = row["quantity_verified"] and bool(
            getattr(item, "sample_count", 0) > 0 and item.latest_total is not None
            and not getattr(item, "incomplete_days", 0) and not item.needs_review
        )
        usage = report_usage(item)
        row["usage"] += usage
        if item.latest_total is not None:
            row["latest"] = max(row["latest"], float(item.latest_total))
        row["printers"][identity] += usage
        row["by_slot"][slot]["total"] += usage
        row["review"] = row["review"] or bool(item.needs_review)
        if item.needs_review:
            from services.roaming_report import INTERVAL_PREFIX
            for note in getattr(item, "warnings", ()):
                if note.startswith(INTERVAL_PREFIX):
                    row.setdefault("review_intervals", []).append(f"Slot {slot + 1} · {note}")

    raw_groups: dict[tuple[str, str, int, str], list[object]] = defaultdict(list)
    for index, item in enumerate(raw_counter_records):
        cooperate(cancelled, index)
        subject_type = str(getattr(item, "subject_type", "") or "")
        subject_id = str(getattr(item, "subject_id", "") or "")
        if not subject_type or not subject_id or is_unread_gap_counter(item):
            continue
        slot, identity, _, _ = names.key(item)
        raw_groups[(subject_type, subject_id, slot, identity)].append(item)
    for group_index, ((subject_type, subject_id, slot, identity), raw_records) in enumerate(raw_groups.items()):
        cooperate(cancelled, group_index)
        key = subject_group_keys.get((slot, identity, subject_type, subject_id))
        row = grouped.get(key)
        if row is None or row.get("account_windows"):
            continue
        breakdown = breakdown_from_raw_records(raw_records)
        slot_row = row["by_slot"][slot]
        slot_row["_unread_sources"].discard((slot, identity, subject_type, subject_id))
        amount = (subject_total_cost(breakdown, subject_costs(raw_records, (slot, identity), evidence))
                  if category_costs and (breakdown.print_total or breakdown.copy_total) else None)
        if breakdown.print_total + breakdown.copy_total == 0 and slot_row['total'] == 0:
            amount = 0.0
        slot_row['_cost_seen'] = True
        slot_row['_cost_missing'] = (slot_row.get('_cost_missing', False) or amount is None
            or any(getattr(record, 'needs_review', False) for record in raw_records))
        slot_row['cost'] += amount or 0.0
        if "available_fields" in slot_row:
            slot_row["available_fields"].intersection_update(breakdown.available_fields)
        else:
            slot_row["available_fields"] = set(breakdown.available_fields)
        for field in (
            "print_a3_color",
            "print_a3_bw",
            "print_a4_color",
            "print_a4_bw",
            "print_other",
            "copy_a3_color",
            "copy_a3_bw",
            "copy_a4_color",
            "copy_a4_bw",
            "copy_other",
            "scan",
        ):
            slot_row[field] += float(getattr(breakdown, field))
        for operation in ("print", "copy", "scan"):
            flag = operation + "_available"
            previous = slot_row.setdefault("_operation_evidence", {})
            previous[flag] = previous.get(flag, True) and getattr(breakdown, flag)
        row["print"] += breakdown.print_total
        row["copy"] += breakdown.copy_total
        if breakdown.print_available or breakdown.copy_available:
            row["printers"][identity] = max(
                row["printers"].get(identity, 0.0),
                breakdown.print_total + breakdown.copy_total,
            )
    for row in grouped.values():
        slots = row['by_slot'].values()
        for slot_row in slots:
            unread = slot_row.pop("_unread_sources", ())
            if unread:
                slot_row["available_fields"] = set()
            operation_evidence = slot_row.pop("_operation_evidence", {})
            for flag, known in operation_evidence.items():
                slot_row[flag] = known and not unread
            classified = sum(slot_row[f'{op}_{paper}_{color}'] for op in ('print', 'copy')
                             for paper in ('a3', 'a4') for color in ('color', 'bw'))
            complete = abs(classified - slot_row['total']) < 0.001
            seen = slot_row.pop('_cost_seen', False)
            missing = slot_row.pop('_cost_missing', True)
            slot_row['cost_available'] = (seen and not missing and not unread and complete and not row['review']
                and not slot_row['print_other'] and not slot_row['copy_other'])
            slot_row['cost'] = round(slot_row['cost'], 2)
        for flag in ("print_available", "copy_available"):
            row[flag] = bool(slots) and all(slot_row.get(flag, False) for slot_row in slots)
    return freeze(sorted(grouped.values(), key=lambda item: item["usage"], reverse=True))


def _combined(record, name: str) -> float:
    return float(getattr(record, name, 0) or 0) + float(
        getattr(record, f"provisional_{name}", 0) or 0
    )


def _record_total(record) -> float:
    explicit = _combined(record, "total")
    if explicit:
        return explicit
    return sum(
        _combined(record, name)
        for name in ("a3_color", "a4_color", "a3_bw", "a4_bw")
    )


def _operation_total(record, operation: str) -> float:
    return sum(
        _combined(record, f"{operation}_{suffix}")
        for suffix in ("a3_color", "a3_bw", "a4_color", "a4_bw", "other")
    )


def _operation_available(record, operation: str) -> bool:
    return bool(getattr(record, f"{operation}_available", False)) or any(
        _combined(record, f"{operation}_{suffix}")
        for suffix in ("a3_color", "a3_bw", "a4_color", "a4_bw", "other")
    )


def _record_name(record, devices_by_slot: dict[int, object]) -> str:
    snapshot = str(getattr(record, "device_name_snapshot", "") or "").strip()
    slot = int(getattr(record, "device_slot", 0))
    device = devices_by_slot.get(slot)
    return snapshot or str(getattr(device, "name", "") or f"MFP {slot + 1}")


def build_printer_rows(records, devices):
    devices_by_slot = {int(device.slot): device for device in devices}
    grouped: dict[str, dict] = {}
    for record in records:
        key = _record_identity(record)
        slot = int(record.device_slot)
        device = devices_by_slot.get(slot)
        row = grouped.setdefault(
            key,
            {
                "key": key,
                "slot": slot,
                "name": _record_name(record, devices_by_slot),
                "device": device,
                "color": 0.0,
                "bw": 0.0,
                "print": 0.0,
                "copy": 0.0,
                "print_available": False,
                "copy_available": False,
                "scan": 0.0,
                "total": 0.0,
                "net_cost": 0.0,
                "gross_cost": 0.0,
                "cost_available": True,
                "review": False,
            },
        )
        row["color"] += sum(_combined(record, name) for name in ("a3_color", "a4_color"))
        row["bw"] += sum(_combined(record, name) for name in ("a3_bw", "a4_bw"))
        row["print"] += _operation_total(record, "print")
        row["copy"] += _operation_total(record, "copy")
        row["print_available"] = row["print_available"] or _operation_available(
            record, "print"
        )
        row["copy_available"] = row["copy_available"] or _operation_available(
            record, "copy"
        )
        row["scan"] += _combined(record, "scan")
        row["total"] += _record_total(record)
        row["net_cost"] += _combined(record, "net_cost")
        row["gross_cost"] += _combined(record, "gross_cost")
        row["cost_available"] &= not record.provisional_days or record.provisional_cost_available
        row["review"] = row["review"] or bool(record.held_days or record.incomplete_days) or not row['cost_available']
    labels = distinct_printer_labels({(row["slot"], key): row["name"] for key, row in grouped.items()})
    for key, row in grouped.items():
        row["name"] = labels[row["slot"], key]
    return freeze(sorted(grouped.values(), key=lambda item: item["total"], reverse=True))
