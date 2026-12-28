"""Create a safe, user-facing Excel export for the Reports workspace."""

from __future__ import annotations

import json
import os
import re
import tempfile
import unicodedata
from collections import defaultdict
from concurrent.futures import CancelledError
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from time import monotonic, sleep

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from database import _open, get_waste_paper_pct
from services.device_config import DeviceConfig
from services.monthly_history import MonthlyUsage
from services.pricing import PricingRepository, provisional_quantity_cost
from services.raw_counter_history import RawCounterDailyRecord
from services.report_account_print import PrintColumn
from services.report_display import distinct_printer_labels, format_report_timestamp
from services.report_export_options import ALL_REPORT_SECTIONS, REPORT_SECTIONS, validate_sections
from services.report_operation_breakdown import (
    breakdown_from_raw_records,
    raw_operation_label,
)
from services.report_period_policy import EXPORT_YEARS, validate_report_period
from services.report_public_users import build_public_user_rows
from services.report_raw_identity import raw_device_identity as _raw_device_identity
from services.report_raw_identity import raw_device_key as _raw_device_key
from services.report_subject_names import (
    SubjectNameIndex,
    build_subject_name_index,
    reported_subject_ids,
    subject_device_identity,
)
from services.report_user_costs import (
    device_daily_evidence as _device_daily_evidence,
)
from services.report_user_costs import (
    subject_costs as _allocate_subject_costs,
)
from services.report_user_costs import (
    subject_total_cost as _subject_total_cost,
)
from services.subject_history import SubjectPeriodUsage

NAVY = "123262"
BLUE = "1677C8"
TEAL = "0E7490"
PURPLE = "7C3AED"
PALE = "EAF2F8"
LINE = "D9E2EA"
MUTED = "56677A"
WHITE = "FFFFFF"

_EXCEL_FORMULA_PREFIXES = frozenset("=+-@")
_ILLEGAL_XML_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x0c\x0e-\x1f]")
_export_control = ContextVar('excel_export_control', default=(None, None))
_last_ui_yield = ContextVar('excel_export_last_ui_yield', default=0.0)
_export_language = ContextVar('excel_export_language', default='th')

EXCEL_FONT = "Prompt"
BODY_FONT = Font(name=EXCEL_FONT, size=10)
# Fix the calendar, separators and digits even when Excel uses Thai regional settings.
EXCEL_DATE = '[$-409]dd"/"mm"/"yyyy'
EXCEL_COUNT = '[$-409]#,##0'
EXCEL_AMOUNT = '[$-409]#,##0.00'


def _export_text(thai: str, english: str) -> str:
    return english if _export_language.get() == 'en' else thai


def _counter_heading(text: str) -> str:
    # Used only for the authored OPERATION_FIELDS and OPERATION_DEVICE_SUBHEADERS.
    if _export_language.get() == 'en':
        for thai, english in (
            ("ค่าใช้จ่ายรวม", "Total cost"), ("รวมหน้า", "Total pages"), ("รวม", "total"),
            ("ขาวดำ", "B&W"), ("สี", "color"), ("(หน้า)", "(pages)"), ("(บาท)", "(THB)"),
        ):
            text = text.replace(thai, english)
    return text


def _operation_heading(field: str, label: str) -> str:
    operation = raw_operation_label(field, label)
    if operation == "ไม่พบข้อมูลแยกประเภท":
        return _export_text(operation, "Operation unavailable")
    return operation


def _note_row(sheet, row, values):
    for column, value in enumerate(values, 1):
        cell = _set_cell_value(sheet, row, column, value)
        cell.font = BODY_FONT
        if isinstance(value, date):
            cell.number_format = EXCEL_DATE


def _checkpoint(percent=None, message=''):
    cancelled, progress = _export_control.get()
    # CPU-heavy Python loops can repeatedly reacquire the GIL before Qt's
    # Python event filters run on Windows. Leave a brief, bounded opportunity
    # for the GUI to handle input, in addition to moving the work off-thread.
    now = monotonic()
    if cancelled is not None and now - _last_ui_yield.get() >= 0.02:
        sleep(0.001)
        _last_ui_yield.set(monotonic())
    if cancelled is not None and cancelled.is_set():
        raise CancelledError()
    if percent is not None and progress is not None:
        progress(percent, message)
    if cancelled is not None and cancelled.is_set():
        raise CancelledError()

CATEGORY_FIELDS = (
    ("a4_color", "A4 สี"),
    ("a4_bw", "A4 ขาวดำ"),
    ("a3_color", "A3 สี"),
    ("a3_bw", "A3 ขาวดำ"),
)

OPERATION_FIELDS = (
    ("print_a4_color", "Print A4 สี", "a4_color", "print"),
    ("print_a4_bw", "Print A4 ขาวดำ", "a4_bw", "print"),
    ("print_a3_color", "Print A3 สี", "a3_color", "print"),
    ("print_a3_bw", "Print A3 ขาวดำ", "a3_bw", "print"),
    ("print_other", "Print Other", "", "print"),
    ("copy_a4_color", "Copy A4 สี", "a4_color", "copy"),
    ("copy_a4_bw", "Copy A4 ขาวดำ", "a4_bw", "copy"),
    ("copy_a3_color", "Copy A3 สี", "a3_color", "copy"),
    ("copy_a3_bw", "Copy A3 ขาวดำ", "a3_bw", "copy"),
    ("copy_other", "Copy Other", "", "copy"),
)
OPERATION_DEVICE_SUBHEADERS = tuple(
    item
    for _field, label, _cost_field, _operation in OPERATION_FIELDS
    for item in (f"{label} (หน้า)", f"{label} (บาท)")
) + ("Scan", "Print รวม", "Copy รวม", "รวมหน้า", "ค่าใช้จ่ายรวม (บาท)")


@dataclass(frozen=True)
class DailyCategoryCost:
    """Net cost allocated to paper categories for one device-day."""

    device_slot: int
    device_identity: str
    record_date: date
    a4_color: float = 0.0
    a4_bw: float = 0.0
    a3_color: float = 0.0
    a3_bw: float = 0.0
    unallocated: float = 0.0
    available: bool = True

    @property
    def total(self) -> float:
        return round(
            self.a4_color
            + self.a4_bw
            + self.a3_color
            + self.a3_bw
            + self.unallocated,
            2,
        )


@dataclass(frozen=True)
class CloudReportsExportData:
    """Report data that is safe to save outside the local KOMI database."""

    selected_records: tuple[MonthlyUsage, ...]
    selected_daily_records: tuple[MonthlyUsage, ...]
    usage_daily_records: tuple[MonthlyUsage, ...]
    monthly_records: tuple[MonthlyUsage, ...]
    subjects: tuple[SubjectPeriodUsage, ...]
    devices: tuple[DeviceConfig, ...]
    period: tuple[str, str] | None
    last_sync_at: str | None
    generated_at: datetime
    include_waste_adjustment: bool = True
    category_costs: tuple[DailyCategoryCost, ...] = ()
    raw_counter_records: tuple[RawCounterDailyRecord, ...] = ()
    sections: tuple[str, ...] = ALL_REPORT_SECTIONS
    include_public_users: bool = False
    print_by_printer: bool = False
    account_print_columns: tuple[PrintColumn, ...] = ()
    subject_name_index: SubjectNameIndex | None = None


@dataclass(frozen=True)
class _DeviceColumn:
    slot: int
    identity: str
    label: str

    @property
    def key(self) -> tuple[int, str]:
        return self.slot, self.identity


def suggested_cloud_reports_filename(at: datetime | None = None) -> str:
    stamp = (at or datetime.now().astimezone()).strftime("%Y%m%d_%H%M%S")
    return f"KOMI_Reports_{stamp}.xlsx"


def _allocate_category_total(target, basis):
    """Conserve the recorded total, with the existing final-category remainder."""
    allocated = {field: 0.0 for field, _label in CATEGORY_FIELDS}
    total_basis = sum(basis.values())
    if not target or total_basis <= 0:
        return allocated, target
    nonzero = [field for field, _label in CATEGORY_FIELDS if basis.get(field, 0) > 0]
    remaining = target
    for field in nonzero[:-1]:
        amount = round(target * basis[field] / total_basis, 2)
        allocated[field] = amount
        remaining -= amount
    allocated[nonzero[-1]] = round(remaining, 2)
    return allocated, 0.0


def _frozen_daily_category_costs(records, include_waste_adjustment):
    """Read final ledger evidence per source, never mutable historical prices."""
    if not records:
        return {}
    slots = sorted({record.device_slot for record in records})
    first = min(record.period_start for record in records).isoformat()
    last = max(record.period_end for record in records).isoformat()
    placeholders = ','.join('?' for _ in slots)
    with _open(commit=False) as conn:
        rows = conn.execute(f"""SELECT source_daily_record_id,entry_kind,device_slot,
            device_identity,record_date,delta_json,category_json,price_cents_json,
            gross_cents,net_cents,attestation_json FROM billing_ledger
            WHERE device_slot IN ({placeholders}) AND record_date BETWEEN ? AND ?
              AND source_daily_record_id IS NOT NULL ORDER BY id""", (*slots, first, last)).fetchall()
    latest = {}
    for row in rows:
        latest[row[0]] = row
    result = {}
    for row in latest.values():
        _source, kind, slot, identity, day, deltas_raw, categories_raw, prices_raw, gross, net, audit_raw = row
        if kind not in {'posting', 'replacement'}:
            continue
        key = (slot, identity, date.fromisoformat(day))
        amounts = result.setdefault(key, {field: 0.0 for field, _label in CATEGORY_FIELDS})
        amounts.setdefault('unallocated', 0.0)
        target = (net if include_waste_adjustment else gross) / 100
        basis = {field: 0 for field, _label in CATEGORY_FIELDS}
        try:
            deltas, categories, prices, audit = map(json.loads, (deltas_raw, categories_raw, prices_raw, audit_raw))
            if audit.get('billing_safe') is not True:
                raise ValueError('Manual amounts have no automatic price attribution')
            for counter, quantity in deltas.items():
                category = categories[counter]
                if category in basis:
                    rate = prices[category]
                    if type(quantity) is not int or quantity < 0 or type(rate) is not int or rate < 0:
                        raise ValueError('Invalid frozen quantity or price')
                    basis[category] += quantity * rate
            quantity_pricing = audit.get('quantity_pricing', {})
            net_by_category = quantity_pricing.get('category_net_cents')
            if include_waste_adjustment and isinstance(net_by_category, dict):
                if (set(net_by_category) != set(basis) or
                        any(type(v) is not int or v < 0 for v in net_by_category.values()) or
                        sum(net_by_category.values()) != net):
                    raise ValueError('Invalid frozen category amounts')
                allocated = {field: value / 100 for field, value in net_by_category.items()}
                unallocated = 0.0
            else:
                allocated, unallocated = _allocate_category_total(target, basis)
        except (ValueError, TypeError, KeyError, AttributeError):
            allocated, unallocated = {}, target
        for field, amount in allocated.items():
            amounts[field] += amount
        amounts['unallocated'] += unallocated
    return result


def build_daily_category_costs(
    records: tuple[MonthlyUsage, ...],
    *,
    pricing: PricingRepository | None = None,
    include_waste_adjustment: bool = True,
) -> tuple[DailyCategoryCost, ...]:
    """Use frozen ledger prices for posted costs; live prices only for provisional usage."""
    frozen = _frozen_daily_category_costs(records, include_waste_adjustment)
    provisional = [record for record in records if record.provisional_days]
    prices_by_day = (pricing or PricingRepository()).get_prices_for_days(
        (record.device_slot, record.period_start) for record in provisional) if provisional else {}
    result = []
    cost_field = 'net_cost' if include_waste_adjustment else 'gross_cost'
    for record in records:
        key = record.device_slot, _record_identity(record), record.period_start
        captured = frozen.get(key, {})
        target = round(float(getattr(record, cost_field)), 2)
        allocated = {field: captured.get(field, 0.0) for field, _label in CATEGORY_FIELDS}
        unallocated = captured.get('unallocated', 0.0)
        for category, gross, net in record.recorded_category_cents:
            if category in allocated:
                allocated[category] += (net if include_waste_adjustment else gross) / 100
        # If the supplied report lacks matching immutable provenance, do not
        # fabricate a rate from current prices or another printer's identity.
        if round(sum(allocated.values()) + unallocated, 2) != target:
            allocated = {field: 0.0 for field, _label in CATEGORY_FIELDS}
            unallocated = target
        if record.provisional_days:
            prices = prices_by_day[(record.device_slot, record.period_start)]
            basis = {field: provisional_quantity_cost(
                        {field: float(getattr(record, f'provisional_{field}'))}, {field: field}, prices,
                        get_waste_paper_pct())[1 if include_waste_adjustment else 0]
                     for field, _label in CATEGORY_FIELDS}
            provisional_amounts, remainder = _allocate_category_total(
                round(float(getattr(record, f'provisional_{cost_field}')), 2), basis)
            for field, amount in provisional_amounts.items():
                allocated[field] += amount
            unallocated += remainder
        result.append(DailyCategoryCost(
            device_slot=record.device_slot, device_identity=_record_identity(record),
            record_date=record.period_start, unallocated=round(unallocated, 2),
            available=_cost_available(record), **{field: round(value, 2) for field, value in allocated.items()}))
    return tuple(result)


def export_cloud_reports_xlsx(
    target: str | Path,
    report: CloudReportsExportData,
    *, cancelled=None, progress=None, language="th",
) -> Path:
    """Publish only a complete workbook; cancellation/errors preserve old files."""
    validate_sections(report.sections)
    if report.period is not None:
        validate_report_period(*map(date.fromisoformat, report.period), years=EXPORT_YEARS)
    destination = Path(target).expanduser()
    if destination.suffix.casefold() != '.xlsx':
        destination = destination.with_suffix('.xlsx')
    last_percent = 0
    def monotonic_progress(percent, message):
        nonlocal last_percent
        last_percent = max(last_percent, min(100, int(percent)))
        if progress is not None:
            progress(last_percent, message)
    token = _export_control.set((cancelled, monotonic_progress))
    language_token = _export_language.set(language)
    temporary = None
    try:
        _checkpoint(0, _export_text('กำลังเตรียมรายงาน…', 'Preparing report…'))
        destination.parent.mkdir(parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(prefix='.komi-export-', suffix='.xlsx', dir=destination.parent)
        os.close(descriptor)
        temporary = Path(name)
        _write_report_workbook(temporary, report)
        _checkpoint(99, _export_text('กำลังบันทึกไฟล์…', 'Saving workbook…'))
        os.replace(temporary, destination)
        return destination
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        _export_language.reset(language_token)
        _export_control.reset(token)


def _write_report_workbook(target, report):
    sections = validate_sections(report.sections)
    destination = Path(target).expanduser()
    if destination.suffix.casefold() != ".xlsx":
        destination = destination.with_suffix(".xlsx")
    destination.parent.mkdir(parents=True, exist_ok=True)

    records = tuple(report.selected_daily_records or report.selected_records)
    cost_field = "net_cost" if report.include_waste_adjustment else "gross_cost"
    cost_note = (
        _export_text("ค่าใช้จ่ายหลังคิด % กระดาษเสียตาม Billing Ledger", "Net cost after the paper-waste adjustment")
        if report.include_waste_adjustment
        else _export_text("ค่าใช้จ่ายก่อนหักกระดาษเสีย", "Gross cost before the paper-waste adjustment")
    )
    costs = report.category_costs or (build_daily_category_costs(
        records,
        include_waste_adjustment=report.include_waste_adjustment,
    ) if any(key in sections for key in ('printers', 'users', 'daily')) else ())
    devices = _device_columns(report, records)
    period_text = _period_text(report.period)

    workbook = Workbook()
    workbook.remove(workbook.active)
    gaps = sorted({
        (subject.device_slot + 1, subject.subject_type, subject.subject_id,
         subject.subject_name, start, end, amount, serial)
        for subject in report.subjects if 'users' in sections
        for start, end, amount, serial in getattr(subject, "gap_intervals", ())
    })
    if gaps:
        sheet = workbook.create_sheet(_export_text("ยอดช่วงขาดการอ่าน", "Reading gaps"))
        _note_row(sheet, 1, ["Slot", "Serial", _export_text("ประเภท", "Type"),
            _export_text("รหัส", "ID"), _export_text("ชื่อ", "Name"),
            _export_text("อ่านก่อนขาดช่วง", "Last read before gap"),
            _export_text("กลับมาอ่าน", "First read after gap"),
            _export_text("หน้าที่ยังระบุวันไม่ได้", "Pages without a confirmed day")])
        for row, (slot, kind, sid, name, start, end, amount, serial) in enumerate(gaps, 2):
            _checkpoint()
            _note_row(sheet, row, [slot, serial, kind, sid, name, format_report_timestamp(start),
                                   format_report_timestamp(end), amount])
        sheet.freeze_panes = "A2"
        for column in "BCDEFGH":
            sheet.column_dimensions[column].width = 27
    detail_notes = [record for record in report.raw_counter_records if record.remarks]
    if detail_notes:
        # Local history can sort by a cached name that the other reader never received.
        # Use the identifiers shown on this sheet and keep IDs such as "001" as text.
        detail_notes.sort(key=lambda r: (
            r.record_date, r.device_slot, r.device_serial_snapshot, r.subject_id,
            r.canonical_field, r.last_success or "", r.remarks,
        ))
        notes = workbook.create_sheet(_export_text('หมายเหตุรายละเอียด', 'Counter notes'))
        _note_row(notes, 1, ['Slot', 'Serial', _export_text('วันลงยอด', 'Posting date'), _export_text('ตัวนับ', 'Counter'),
                          _export_text('รหัสผู้ใช้/บัญชี', 'User/account ID'), _export_text('อ่านสำเร็จจริงล่าสุด', 'Last successful read'),
                          _export_text('หมายเหตุ', 'Notes')])
        for row, record in enumerate(detail_notes, 2):
            _checkpoint()
            last_read = (
                format_report_timestamp(record.last_success, keep_seconds=True)
                if record.last_success else _export_text("ไม่มีจุดอ่านในวันนี้", "No reading on this day")
            )
            _note_row(notes, row, [
                record.device_slot + 1, record.device_serial_snapshot, record.record_date,
                record.canonical_field, record.subject_id, last_read, "\n".join(record.remarks),
            ])
        notes.freeze_panes = 'A2'
        for column in ('B', 'C', 'E', 'F'):
            notes.column_dimensions[column].width = 26
        notes.column_dimensions['D'].width = 40
        notes.column_dimensions['G'].width = 100
    noted_records = [record for record in records if record.remarks]
    if noted_records:
        all_amended = all(any(note.startswith('ฉบับแก้ไข') for note in r.remarks) for r in noted_records)
        notes = workbook.create_sheet(_export_text('หมายเหตุฉบับแก้ไข', 'Amendment notes') if all_amended else _export_text('หมายเหตุรายงาน', 'Report notes'))
        _note_row(notes, 1, ["Slot", "Serial", _export_text("เริ่มช่วง", "Period start"), _export_text("สิ้นสุดช่วง", "Period end"), _export_text("หมายเหตุ", "Notes")])
        for row, record in enumerate(noted_records, 2):
            _checkpoint()
            _note_row(notes, row, [record.device_slot + 1, record.device_serial_snapshot,
                              record.period_start, record.period_end, "\n".join(record.remarks)])
        notes.freeze_panes = "A2"
        notes.column_dimensions["B"].width = 24
        notes.column_dimensions["C"].width = notes.column_dimensions["D"].width = 16
        notes.column_dimensions["E"].width = 100
    writers = {
        'printers': lambda sheet: _write_machine_sheet(
            sheet, records, costs, devices, period_text, cost_field=cost_field, cost_note=cost_note),
        'users': lambda sheet: _write_user_sheet(
            sheet, report.subjects, devices, period_text, report.raw_counter_records, costs, cost_note=cost_note,
            public_records=records if report.include_public_users else (),
            print_columns=report.account_print_columns, print_by_printer=report.print_by_printer,
            name_index=report.subject_name_index),
        'daily': lambda sheet: _write_daily_sheet(
            sheet, records, costs, devices, period_text, cost_field=cost_field, cost_note=cost_note),
        'legacy_printers': lambda sheet: _write_legacy_machine_sheet(
            sheet, report.raw_counter_records, report.devices, period_text),
        'legacy_users': lambda sheet: _write_legacy_user_sheet(
            sheet, report.raw_counter_records, report.devices, period_text),
        'legacy_daily': lambda sheet: _write_legacy_daily_sheet(
            sheet, report.raw_counter_records, report.devices, period_text),
    }
    titles = {key: _export_text(thai, english) for key, thai, english in REPORT_SECTIONS}
    for index, key in enumerate(sections):
        title = titles[key]
        _checkpoint(10 + index * 75 // len(sections), _export_text(f'กำลังสร้าง {title}…', f'Preparing {title}…'))
        writers[key](workbook.create_sheet(title, index))

    workbook.calculation.fullCalcOnLoad = True
    workbook.calculation.forceFullCalc = True
    _checkpoint(90, _export_text('กำลังเขียนไฟล์ Excel…', 'Writing Excel workbook…'))
    try:
        workbook.save(destination)
    finally:
        workbook.close()
    return destination


def _raw_type(record: RawCounterDailyRecord) -> tuple[str, str, str]:
    """Keep exact model counters distinct when their labels collide."""

    return record.canonical_field, record.label, record.source_path


def _raw_display_label(
    raw_type: tuple[str, str, str],
    all_types: tuple[tuple[str, str, str], ...],
) -> str:
    field, label, source_path = raw_type
    base = label or field or "Unknown"
    duplicate = sum(
        1 for item in all_types if (item[1] or item[0] or "Unknown") == base
    ) > 1
    return f"{base} [{source_path}]" if duplicate and source_path else base


def _masked_serial(serial: str) -> str:
    value = str(serial or "").strip()
    return f"••••{value[-4:]}" if value else ""


def _raw_device_columns(
    records: tuple[RawCounterDailyRecord, ...],
    devices: tuple[DeviceConfig, ...],
) -> tuple[_DeviceColumn, ...]:
    columns: dict[tuple[int, str], _DeviceColumn] = {}
    for record in records:
        key = _raw_device_key(record)
        if key in columns:
            continue  # Keep the first raw witness without recreating its label.
        name = record.device_name_snapshot or f"MFP {record.device_slot + 1}"
        serial_suffix = _masked_serial(record.device_serial_snapshot)
        columns.setdefault(
            key,
            _DeviceColumn(
                slot=key[0],
                identity=key[1],
                label=(
                    f"Slot {key[0] + 1} · {name} · {serial_suffix}"
                    if serial_suffix
                    else f"Slot {key[0] + 1} · {name} · {_export_text('ไม่พบ Serial', 'No serial')}"
                ),
            ),
        )
    for device in devices:
        key = (
            int(device.slot),
            _raw_device_identity(int(device.slot), device.serial, device.name),
        )
        serial_suffix = _masked_serial(device.serial)
        columns.setdefault(
            key,
            _DeviceColumn(
                slot=key[0],
                identity=key[1],
                label=(
                    f"Slot {key[0] + 1} · {device.name} · {serial_suffix}"
                    if serial_suffix
                    else f"Slot {key[0] + 1} · {device.name} · {_export_text('ไม่พบ Serial', 'No serial')}"
                ),
            ),
        )
    return tuple(sorted(columns.values(), key=lambda item: (item.slot, item.identity)))


def _raw_total(records) -> float | str:
    values = tuple(records)
    if not values:
        return "—"
    windows = tuple(w for item in values if (w := getattr(item, "account_window", None)))
    if windows:
        from services.roaming_report import window_label
        return window_label(windows, english=_export_language.get() == "en")
    total = sum(float(item.delta_value) for item in values)
    if any(item.needs_review for item in values):
        return f"{total:g} · {_export_text('ข้อมูลมิเตอร์ไม่ครบ', 'Incomplete meter data')}"
    return total


def _write_legacy_machine_sheet(
    worksheet,
    records: tuple[RawCounterDailyRecord, ...],
    devices: tuple[DeviceConfig, ...],
    period_text: str,
) -> None:
    device_records = tuple(record for record in records if not record.is_subject)
    indexed = defaultdict(list)
    for record in device_records:
        indexed[(_raw_device_key(record), _raw_type(record))].append(record)
    device_columns = _raw_device_columns(records, devices)
    types = tuple(
        sorted({_raw_type(record) for record in device_records}, key=lambda item: (item[1].casefold(), item[0]))
    )
    columns = max(2, 2 + len(device_columns))
    _sheet_title(
        worksheet,
        _export_text("Legacy — รายเครื่อง", "Legacy — printers"),
        _export_text(f"ช่วงวันที่ {period_text} · ชื่อ Counter และค่าตรงจากเครื่อง ไม่มีการ Map",
               f"Period {period_text} · Original device counter names and readings"),
        columns,
    )
    _header_cell(worksheet.cell(4, 1, _export_text("กลุ่มงาน", "Operation")), NAVY)
    _header_cell(worksheet.cell(4, 2, _export_text("ประเภท Counter (ชื่อจากเครื่อง)", "Counter (device label)")), NAVY)
    for column, device in enumerate(device_columns, start=3):
        _header_cell(_set_cell_value(worksheet, 4, column, device.label), BLUE)
    for row_no, raw_type in enumerate(types, start=5):
        row: list[object] = [
            _operation_heading(raw_type[0], raw_type[1]),
            _raw_display_label(raw_type, types),
        ]
        for device in device_columns:
            row.append(
                _raw_total(
                    indexed.get((device.key, raw_type), ())
                )
            )
        _write_row(worksheet, row_no, row, currency_columns=set())
    if not types:
        _empty_row(worksheet, 5, columns, _export_text("ไม่มี Raw Counter ในช่วงวันที่เลือก", "No raw counters in the selected period"))
    _finish_sheet(worksheet, columns, max(5, 4 + len(types)), freeze="C5", first_width=24)
    worksheet.column_dimensions["B"].width = 34


def _raw_dynamic_columns(
    records: tuple[RawCounterDailyRecord, ...],
) -> tuple[tuple[int, str, str, str, str], ...]:
    return tuple(
        sorted(
            {
                (
                    record.device_slot,
                    _raw_device_key(record)[1],
                    record.canonical_field,
                    record.label,
                    record.source_path,
                )
                for record in records
            },
            key=lambda item: (item[0], item[1], item[3].casefold(), item[2], item[4]),
        )
    )


def _write_legacy_user_sheet(
    worksheet,
    records: tuple[RawCounterDailyRecord, ...],
    devices: tuple[DeviceConfig, ...],
    period_text: str,
) -> None:
    subject_records = tuple(record for record in records if record.is_subject)
    name_index = build_subject_name_index((), subject_records, checkpoint=lambda _index: _checkpoint())
    indexed = defaultdict(list)
    subjects = {}
    presentations = {}
    for record in subject_records:
        group, name = name_index.presentation(record, cache=presentations)
        subjects[group] = (name, record.subject_type)
        indexed[(group, _raw_device_key(record), _raw_type(record))].append(record)
    names = {item.key: item.label for item in _raw_device_columns(records, devices)}
    dynamic = _raw_dynamic_columns(subject_records)
    columns = max(1, 1 + len(dynamic))
    _sheet_title(
        worksheet,
        _export_text("Legacy — ผู้ใช้", "Legacy — users"),
        _export_text(f"ช่วงวันที่ {period_text} · ทุกประเภท Counter ต่อผู้ใช้และต่อเครื่องตามข้อมูลต้นทาง",
               f"Period {period_text} · Source counters by user and printer"),
        columns,
    )
    _header_cell(worksheet.cell(4, 1, _export_text("ผู้ใช้ / Account", "User / Account")), NAVY)
    raw_types = tuple((item[2], item[3], item[4]) for item in dynamic)
    for column, (slot, identity, field, label, source_path) in enumerate(dynamic, start=2):
        _header_cell(
            _set_cell_value(
                worksheet,
                4,
                column,
                f"{names.get((slot, identity), f'Slot {slot + 1}')}\n"
                f"{_operation_heading(field, label)} · "
                f"{_raw_display_label((field, label, source_path), raw_types)}",
            ),
            (BLUE, TEAL, PURPLE)[slot % 3],
        )
    for row_no, group in enumerate(sorted(subjects, key=lambda key: subjects[key][0].casefold()), start=5):
        subject_name, subject_type = subjects[group]
        row: list[object] = [f"{subject_name} ({subject_type})"]
        for slot, identity, field, label, source_path in dynamic:
            row.append(
                _raw_total(
                    indexed.get((group, (slot, identity), (field, label, source_path)), ())
                )
            )
        _write_row(worksheet, row_no, row, currency_columns=set())
    if not subjects:
        _empty_row(worksheet, 5, columns, _export_text("ไม่มี Raw Counter แยกผู้ใช้ / Account", "No raw counters by user or account"))
    _finish_sheet(worksheet, columns, max(5, 4 + len(subjects)), freeze="B5", first_width=28)


def _write_legacy_daily_sheet(
    worksheet,
    records: tuple[RawCounterDailyRecord, ...],
    devices: tuple[DeviceConfig, ...],
    period_text: str,
) -> None:
    device_records = tuple(record for record in records if not record.is_subject)
    indexed = defaultdict(list)
    for record in device_records:
        indexed[(record.record_date, _raw_device_key(record), _raw_type(record))].append(record)
    names = {item.key: item.label for item in _raw_device_columns(records, devices)}
    dynamic = _raw_dynamic_columns(device_records)
    days = tuple(sorted({record.record_date for record in device_records}))
    columns = max(1, 1 + len(dynamic))
    _sheet_title(
        worksheet,
        _export_text("Legacy — รายวัน", "Legacy — daily"),
        _export_text(f"ช่วงวันที่ {period_text} · หนึ่งวันต่อหนึ่งแถว · ไม่มีการ Map หรือเดาค่าที่ขาด",
               f"Period {period_text} · One row per day · Missing values are left blank"),
        columns,
    )
    _header_cell(worksheet.cell(4, 1, _export_text("วันที่", "Date")), NAVY)
    raw_types = tuple((item[2], item[3], item[4]) for item in dynamic)
    for column, (slot, identity, field, label, source_path) in enumerate(dynamic, start=2):
        _header_cell(
            _set_cell_value(
                worksheet,
                4,
                column,
                f"{names.get((slot, identity), f'Slot {slot + 1}')}\n"
                f"{_operation_heading(field, label)} · "
                f"{_raw_display_label((field, label, source_path), raw_types)}",
            ),
            (BLUE, TEAL, PURPLE)[slot % 3],
        )
    for row_no, day in enumerate(days, start=5):
        row: list[object] = [day]
        for slot, identity, field, label, source_path in dynamic:
            row.append(
                _raw_total(
                    indexed.get((day, (slot, identity), (field, label, source_path)), ())
                )
            )
        _write_row(worksheet, row_no, row, currency_columns=set())
        worksheet.cell(row_no, 1).number_format = EXCEL_DATE
    if not days:
        _empty_row(worksheet, 5, columns, _export_text("ไม่มี Raw Counter รายวัน", "No daily raw counters"))
    _finish_sheet(worksheet, columns, max(5, 4 + len(days)), freeze="B5", first_width=14)


def _operation_available(records: tuple[MonthlyUsage, ...], operation: str) -> bool:
    return any(
        bool(getattr(record, f"{operation}_available", False))
        or any(
            _combined(record, f"{operation}_{suffix}")
            for suffix in ("a3_color", "a3_bw", "a4_color", "a4_bw", "other")
        )
        for record in records
    )


def _operation_total(records: tuple[MonthlyUsage, ...], operation: str) -> float:
    return sum(
        _combined(record, f"{operation}_{suffix}")
        for record in records
        for suffix in ("a3_color", "a3_bw", "a4_color", "a4_bw", "other")
    )


def _operation_cost(
    records: tuple[MonthlyUsage, ...],
    costs: tuple[DailyCategoryCost, ...],
    operation_field: str,
    category_field: str,
) -> float | None:
    if not category_field or not all(_cost_available(record) for record in records):
        return None
    costs_by_day: defaultdict[date, float] = defaultdict(float)
    unavailable_days = set()
    for cost in costs:
        if not cost.available or abs(cost.unallocated) > 0.001:
            unavailable_days.add(cost.record_date)
        costs_by_day[cost.record_date] += float(getattr(cost, category_field, 0.0) or 0.0)
    amount = 0.0
    for record in records:
        category_usage = _combined(record, category_field)
        operation_usage = _combined(record, operation_field)
        if category_usage > 0 and operation_usage > 0:
            # A known manual total is not proof of its B&W/color split. Keep
            # missing allocation distinct from zero and from a partial sum.
            if record.period_start not in costs_by_day or record.period_start in unavailable_days:
                return None
            amount += costs_by_day[record.period_start] * operation_usage / category_usage
    return round(amount, 2)


def _subject_costs(subject_records, device_key, evidence):
    return _allocate_subject_costs(subject_records, device_key, evidence, checkpoint=_checkpoint)


def _sum_known_amounts(values):
    amounts = tuple(values)
    return round(sum(amounts), 2) if amounts and all(value is not None for value in amounts) else None


def _write_machine_sheet(
    worksheet,
    records: tuple[MonthlyUsage, ...],
    costs: tuple[DailyCategoryCost, ...],
    devices: tuple[_DeviceColumn, ...],
    period_text: str,
    *,
    cost_field: str,
    cost_note: str,
) -> None:
    total_columns = 1 + len(OPERATION_FIELDS) * 2 + 6
    _sheet_title(
        worksheet,
        _export_text("การใช้งานรายเครื่อง", "Printer usage"),
        _export_text(f"ช่วงวันที่ {period_text} · หนึ่งเครื่องต่อหนึ่งแถว · {cost_note}",
               f"Period {period_text} · One row per printer · {cost_note}"),
        total_columns,
    )
    _header_cell(worksheet.cell(3, 1, _export_text("เครื่องพิมพ์", "Printer")), NAVY)
    _header_cell(worksheet.cell(4, 1, _export_text("ชื่อเครื่อง", "Printer name")), NAVY)
    column = 2
    for _field, label, _cost_field, operation in OPERATION_FIELDS:
        color = BLUE if operation == "print" else TEAL
        worksheet.merge_cells(start_row=3, start_column=column, end_row=3, end_column=column + 1)
        _header_cell(worksheet.cell(3, column, _counter_heading(label)), color)
        _header_cell(worksheet.cell(4, column, _export_text("จำนวนหน้า", "Pages")), color)
        _header_cell(worksheet.cell(4, column + 1, _export_text("ค่าใช้จ่าย (บาท)", "Cost (THB)")), color)
        column += 2
    for group_label, detail_label in (
        ("Scan", _export_text("จำนวน", "Count")),
        ("Print", _export_text("รวมหน้า", "Total pages")),
        ("Copy", _export_text("รวมหน้า", "Total pages")),
        (_export_text("รวม", "Total"), _export_text("จำนวนหน้า", "Pages")),
        (_export_text("รวม", "Total"), _export_text("ค่าใช้จ่าย (บาท)", "Cost (THB)")),
        (_export_text("สถานะ", "Status"), _export_text("ผลตรวจ", "Review result")),
    ):
        _header_cell(worksheet.cell(3, column, group_label), NAVY)
        _header_cell(worksheet.cell(4, column, detail_label), NAVY)
        column += 1

    grouped_records = _records_by_device(records)
    grouped_costs = _costs_by_device(costs)
    for row_index, device in enumerate(devices, start=5):
        device_records = grouped_records.get(device.key, ())
        if not device_records:
            # รายชื่ออาจมาจากการตั้งค่าหรือบัญชีผู้ใช้ จึงยังสรุปยอดมิเตอร์ของเครื่องนี้ไม่ได้
            # เว้นตัวเลขไว้เหมือนชีตรายวัน ส่วนแถวที่มีหลักฐานว่าอ่านได้ศูนย์ยังแสดงตามปกติ
            empty = [device.label] + [None] * (total_columns - 2) + [_export_text("ไม่มีข้อมูล", "No data")]
            _write_row(worksheet, row_index, empty, currency_columns=set())
            continue
        device_costs = grouped_costs.get(device.key, ())
        row: list[object] = [device.label]
        print_available = _operation_available(device_records, "print")
        copy_available = _operation_available(device_records, "copy")
        for field, _label, category_field, operation in OPERATION_FIELDS:
            available = print_available if operation == "print" else copy_available
            row.extend(
                (
                    sum(_combined(record, field) for record in device_records)
                    if available
                    else None,
                    _operation_cost(
                        device_records,
                        device_costs,
                        field,
                        category_field,
                    )
                    if available
                    else None,
                )
            )
        row.extend(
            (
                sum(_combined(record, "scan") for record in device_records),
                _operation_total(device_records, "print") if print_available else None,
                _operation_total(device_records, "copy") if copy_available else None,
                sum(_usage_total(record) for record in device_records),
                sum(_combined(record, cost_field) for record in device_records)
                if all(_cost_available(record) for record in device_records) else None,
                _review_status(device_records),
            )
        )
        currency_columns = {
            3 + index * 2 for index in range(len(OPERATION_FIELDS))
        } | {total_columns - 1}
        _write_row(worksheet, row_index, row, currency_columns=currency_columns)
    if not devices:
        _empty_row(worksheet, 5, total_columns, _export_text("ไม่มีข้อมูลเครื่องพิมพ์ในช่วงวันที่เลือก", "No printer data in the selected period"))
    _finish_sheet(worksheet, total_columns, max(5, 4 + len(devices)), freeze="B5", first_width=30)


def _public_user_row(records, subjects, devices, names, fixed_columns):
    """Keep unassigned pages on the original printer. Never allocate costs to a virtual user."""
    by_printer = defaultdict(list)
    for record in records:
        slot, identity = _record_device_key(record)
        if identity == f"slot:{slot}":
            identity = names.slot_identities.get(slot, identity)
        by_printer[slot, identity].append(record)
    by_slot = defaultdict(list)
    for subject in subjects:
        by_slot[subject.device_slot].append(subject)
    row = ["Public User", "public"] + [None] * (fixed_columns - 2)
    total = 0
    review = False
    found = False
    for device in devices:
        _checkpoint()
        group = build_public_user_rows(by_printer[device.key], (), subjects=by_slot[device.slot])
        if not group:
            row.extend([None] * len(OPERATION_DEVICE_SUBHEADERS))
            continue
        found = True
        values = group[0]["by_slot"][device.slot]
        for field, *_ in OPERATION_FIELDS:
            row.extend((values[field] if field in values["available_fields"] else None, None))
        row.extend((values["scan"],
                    group[0]["print"] if values["print_available"] else None,
                    group[0]["copy"] if values["copy_available"] else None,
                    values["total"], None))
        total += values["total"]
        review |= group[0]["review"]
    if not found:
        return None
    status = _export_text("ข้อมูลไม่ครบ", "Incomplete") if review else _export_text("ไม่มีบัญชี", "Unattributed")
    return [*row, total, status]


def _write_user_sheet(
    worksheet,
    subjects: tuple[SubjectPeriodUsage, ...],
    devices: tuple[_DeviceColumn, ...],
    period_text: str,
    raw_records: tuple[RawCounterDailyRecord, ...],
    costs: tuple[DailyCategoryCost, ...],
    *,
    cost_note: str,
    public_records=(),
    print_columns: tuple[PrintColumn, ...] = (),
    print_by_printer: bool = False,
    name_index: SubjectNameIndex | None = None,
) -> None:
    names = name_index or build_subject_name_index(subjects, raw_records, checkpoint=lambda _index: _checkpoint())
    # The Users identity index can recognize an unambiguous slot-only legacy
    # record as the same printer as a serial record. Apply that identity to
    # columns as well as records, so the same Raw evidence appears only once.
    user_devices = {}
    for device in devices:
        identity = (names.slot_identities.get(device.slot, device.identity)
                    if device.identity == f"slot:{device.slot}" else device.identity)
        key = device.slot, identity
        if key not in user_devices or device.identity == identity:
            user_devices[key] = _DeviceColumn(device.slot, identity, device.label)
    devices = tuple(user_devices.values())
    subject_groups: dict[str, dict[str, object]] = {}
    for subject in subjects:
        key = names.group_key(subject)
        group = subject_groups.setdefault(key, {"name": names.name(subject), "records": []})
        group["records"].append(subject)
    for group in subject_groups.values():
        group["ids"] = reported_subject_ids(record.subject_id for record in group["records"])
    ordered_groups = sorted(
        subject_groups.items(),
        key=lambda item: str(item[1]["name"]).casefold(),
    )
    id_columns = max(1, max((len(group["ids"]) for group in subject_groups.values()), default=0))
    print_width = len(print_columns) if print_by_printer else int(bool(print_columns))
    device_column = int(names.split_by_device)
    fixed_columns = 2 + id_columns + device_column + print_width
    total_columns = fixed_columns + len(devices) * len(OPERATION_DEVICE_SUBHEADERS) + 2
    grouping = _export_text("แยกตามเครื่อง", "By printer") if device_column else _export_text(
        "รวมตามชื่อ User", "By exact user name")
    _sheet_title(
        worksheet,
        _export_text("มุมมองผู้ใช้", "Users"),
        _export_text(
            f"ช่วงวันที่ {period_text} · {grouping} · "
            "แยก Print/Copy เฉพาะ Counter ที่ต้นทางระบุชัดเจน และไม่ประมาณค่าที่ขาด · "
            f"{cost_note}",
            f"Period {period_text} · {grouping} · Print/copy shown for explicit source counters only · {cost_note}",
        ),
        total_columns,
    )
    for column, (group_label, detail_label) in enumerate(
        ((_export_text("ผู้ใช้ / Account", "User / Account"), _export_text("ชื่อ", "Name")), (_export_text("ประเภท", "Type"), "User / Account"),
         *(("User ID / Account ID", "ID" if index == 1 else f"ID {index}") for index in range(1, id_columns + 1))),
        start=1,
    ):
        _header_cell(worksheet.cell(3, column, group_label), NAVY)
        _header_cell(worksheet.cell(4, column, detail_label), NAVY)
    if device_column:
        _header_cell(worksheet.cell(3, 3 + id_columns, _export_text("เครื่องพิมพ์", "Printer")), NAVY)
        _header_cell(worksheet.cell(4, 3 + id_columns, _export_text("ต้นทาง", "Source")), NAVY)
    if print_columns:
        labels = ([source.printer for source in print_columns] if print_by_printer
                  else [_export_text("ทุกเครื่อง", "All printers")])
        for offset, label in enumerate(labels):
            column = 3 + id_columns + device_column + offset
            _header_cell(_set_cell_value(worksheet, 3, column, label), NAVY)
            _header_cell(worksheet.cell(4, column, _export_text("Print สะสม", "Cumulative Print")), NAVY)
            sources = (print_columns[offset],) if print_by_printer else print_columns
            worksheet.cell(4, column).comment = Comment("\n".join(
                f"{source.printer} · {format_report_timestamp(source.observed_at)}" for source in sources
            ), "KOMI Report")
    column = fixed_columns + 1
    for index, device in enumerate(devices):
        end_column = column + len(OPERATION_DEVICE_SUBHEADERS) - 1
        color = (BLUE, TEAL, PURPLE)[index % 3]
        worksheet.merge_cells(start_row=3, start_column=column, end_row=3, end_column=end_column)
        _header_cell(_set_cell_value(worksheet, 3, column, device.label), color)
        for offset, label in enumerate(OPERATION_DEVICE_SUBHEADERS):
            _header_cell(worksheet.cell(4, column + offset, _counter_heading(label)), color)
        column = end_column + 1
    _header_cell(worksheet.cell(3, column, _export_text("รวมทุกเครื่อง", "All printers")), NAVY)
    _header_cell(worksheet.cell(4, column, _export_text("จำนวนหน้า", "Pages")), NAVY)
    _header_cell(worksheet.cell(3, column + 1, _export_text("สถานะ", "Status")), NAVY)
    _header_cell(worksheet.cell(4, column + 1, _export_text("ผลตรวจ", "Review result")), NAVY)

    from services.report_models import is_unread_gap_counter
    raw_groups: defaultdict[tuple[str, str, tuple[int, str]], list[RawCounterDailyRecord]] = defaultdict(list)
    for record in raw_records:
        if not record.is_subject or is_unread_gap_counter(record):
            continue
        _slot, identity, _kind, _subject_id = names.key(record)
        raw_groups[
            (record.subject_type, record.subject_id, (record.device_slot, identity))
        ].append(record)
    evidence = names.compatible_device_evidence(_device_daily_evidence(raw_records, costs))
    first_user = 5
    if public_records:
        public_row = _public_user_row(public_records, subjects, devices, names, fixed_columns)
        if public_row:
            _write_row(worksheet, first_user, public_row, currency_columns=set())
            first_user += 1
    amount_offsets = [2 * (index + 1) for index in range(len(OPERATION_FIELDS))]
    amount_offsets.append(len(OPERATION_DEVICE_SUBHEADERS))
    currency_columns = {
        fixed_columns + device_index * len(OPERATION_DEVICE_SUBHEADERS) + offset
        for device_index in range(len(devices))
        for offset in amount_offsets
    }
    for row_index, (group_key, group) in enumerate(ordered_groups, start=first_user):
        subject_records = tuple(group["records"])
        from services.roaming_report import report_usage, window_label
        windows = tuple(w for record in subject_records for w in getattr(record, "account_windows", ()))
        if windows:
            # แถวที่รอตรวจผูกกับบัญชีบนเครื่องเดียว ยอดนี้ใช้แสดงผลโดยไม่จัดสรรราคา
            interval = sum(report_usage(record) for record in subject_records) or window_label(
                windows, english=_export_language.get() == "en", numeric=True)
        subject_keys_by_device = defaultdict(set)
        subject_usage = defaultdict(float)
        for record in subject_records:
            slot, identity, kind, subject_id = names.key(record)
            subject_keys_by_device[(slot, identity)].add((kind, subject_id))
            subject_usage[(slot, identity, kind, subject_id)] += max(
                0.0, record.period_usage - getattr(record, "allocated_gap_usage", 0.0))
        ids = group["ids"]
        row: list[object] = [group["name"], subject_records[0].subject_type, *ids]
        row.extend([None] * (id_columns - len(ids)))
        if device_column:
            slot, identity, *_ = names.key(subject_records[0])
            label = next((d.label for d in devices if d.key == (slot, identity)), None)
            row.append(label or subject_records[0].device_name_snapshot or identity)
        counts = [source.by_key.get(group_key) for source in print_columns]
        if print_by_printer:
            row.extend(counts)
        elif counts:
            matched = [count for count in counts if count is not None]
            row.append(sum(matched) if matched else None)
        group_review = any(record.needs_review for record in subject_records)
        needs_review = group_review
        for device in devices:
            if device.key not in subject_keys_by_device:
                row.extend([None] * len(OPERATION_DEVICE_SUBHEADERS))
                continue
            if windows:
                # ไม่อนุมานประเภทงานหรือราคาจากช่วงที่ยืนยันได้เพียงบางส่วน
                row.extend([None] * (len(OPERATION_DEVICE_SUBHEADERS) - 2))
                row.extend((interval, None))
                continue
            usage = sum(
                subject_usage[(*device.key, kind, subject_id)]
                for kind, subject_id in subject_keys_by_device[device.key]
            )
            details = []
            total_amounts = []
            for subject_type, subject_id in sorted(subject_keys_by_device[device.key]):
                subject_raw = raw_groups.get((subject_type, subject_id, device.key), ())
                # Derive and round each printer-local account before combining
                # presentation rows, matching the screen and avoiding one
                # account's counter format overriding another account's data.
                breakdown = breakdown_from_raw_records(subject_raw)
                local_usage = subject_usage[(*device.key, subject_type, subject_id)]
                complete = (not group_review and not any(record.needs_review for record in subject_raw)
                            and not breakdown.print_other and not breakdown.copy_other
                            and abs(breakdown.print_total + breakdown.copy_total - local_usage) < 0.001)
                needs_review |= not complete
                amounts = (_subject_costs(subject_raw, device.key, evidence) if complete else
                           {field: None for field, _label, _category, _operation in OPERATION_FIELDS})
                details.append((breakdown, amounts))
                if local_usage or breakdown.print_total or breakdown.copy_total:
                    # A local account with usage but no price/counter evidence
                    # must keep the combined cost unavailable, not partial.
                    total_amounts.append(_subject_total_cost(breakdown, amounts))
                elif complete and subject_raw:
                    total_amounts.append(0.0)  # Verified zero, not absent evidence.
            for field, _label, _category_field, _operation in OPERATION_FIELDS:
                available = bool(details) and all(field in breakdown.available_fields
                                                  for breakdown, _amounts in details)
                row.extend(
                    (
                        sum(getattr(breakdown, field) for breakdown, _amounts in details)
                        if available else None,
                        _sum_known_amounts(amounts[field] for breakdown, amounts in details
                                           if getattr(breakdown, field) > 0) if available else None,
                    )
                )
            row.extend(
                (
                    sum(breakdown.scan for breakdown, _amounts in details)
                    if details and all(breakdown.scan_available for breakdown, _amounts in details) else None,
                    sum(breakdown.print_total for breakdown, _amounts in details)
                    if details and all(breakdown.print_available for breakdown, _amounts in details) else None,
                    sum(breakdown.copy_total for breakdown, _amounts in details)
                    if details and all(breakdown.copy_available for breakdown, _amounts in details) else None,
                    usage,
                    _sum_known_amounts(total_amounts),
                )
            )
        row.extend(
            (
                interval if windows else sum(report_usage(record) for record in subject_records),
                _export_text("ข้อมูลไม่ครบ", "Incomplete") if needs_review else _export_text("พร้อมใช้", "Ready"),
            )
        )
        _write_row(worksheet, row_index, row, currency_columns=currency_columns)
        if windows:
            worksheet.cell(row_index, total_columns - 1).comment = Comment(
                "\n".join(w.note for w in windows), "KOMI Report")
        if len(ids) > 1:
            for column, local_id in enumerate(ids, start=3):
                slots = sorted({item.device_slot + 1 for item in subject_records if str(item.subject_id) == local_id})
                worksheet.cell(row_index, column).comment = Comment(
                    "Slot " + ", ".join(map(str, slots)), "KOMI Report")
        completed = row_index - first_user + 1
        _checkpoint(25 + 25 * completed // len(ordered_groups),
                    _export_text(f'กำลังสร้างรายงานผู้ใช้ {completed}/{len(ordered_groups)} คน…',
                                 f'Writing users {completed}/{len(ordered_groups)}…'))
    next_row = first_user + len(ordered_groups)
    if print_by_printer:
        for index, source in enumerate(print_columns):
            for name, account_id, count in source.unmatched:
                row = [name, "account", account_id] + [None] * (total_columns - 3)
                if device_column:
                    row[2 + id_columns] = source.printer
                row[2 + id_columns + device_column + index] = count
                row[-1] = _export_text("ยังจับคู่ไม่ได้", "Unmatched")
                _write_row(worksheet, next_row, row, currency_columns=set())
                next_row += 1
    if next_row == 5:
        _empty_row(worksheet, 5, total_columns, _export_text("ไม่มีข้อมูลผู้ใช้ / Account Track ในช่วงวันที่เลือก", "No user or account data in the selected period"))
    _finish_sheet(
        worksheet,
        total_columns,
        max(5, next_row - 1),
        freeze=f"{get_column_letter(fixed_columns + 1)}5",
        first_width=26,
    )


def _write_daily_sheet(
    worksheet,
    records: tuple[MonthlyUsage, ...],
    costs: tuple[DailyCategoryCost, ...],
    devices: tuple[_DeviceColumn, ...],
    period_text: str,
    *,
    cost_field: str,
    cost_note: str,
) -> None:
    total_columns = 1 + len(devices) * len(OPERATION_DEVICE_SUBHEADERS) + 2
    _sheet_title(
        worksheet,
        _export_text("มุมมองรายวัน", "Daily usage"),
        _export_text(f"ช่วงวันที่ {period_text} · หนึ่งวันต่อหนึ่งแถว ไม่มีวันที่ซ้ำ · {cost_note}",
               f"Period {period_text} · One row per day · {cost_note}"),
        total_columns,
    )
    _header_cell(worksheet.cell(3, 1, _export_text("วันที่", "Date")), NAVY)
    _header_cell(worksheet.cell(4, 1, _export_text("วันที่", "Date")), NAVY)
    column = 2
    for index, device in enumerate(devices):
        end_column = column + len(OPERATION_DEVICE_SUBHEADERS) - 1
        color = (BLUE, TEAL, PURPLE)[index % 3]
        worksheet.merge_cells(start_row=3, start_column=column, end_row=3, end_column=end_column)
        _header_cell(_set_cell_value(worksheet, 3, column, device.label), color)
        for offset, label in enumerate(OPERATION_DEVICE_SUBHEADERS):
            _header_cell(worksheet.cell(4, column + offset, _counter_heading(label)), color)
        column = end_column + 1
    for group_label, detail_label in (
        (_export_text("รวมทุกเครื่อง", "All printers"), _export_text("จำนวนหน้า", "Pages")),
        (_export_text("รวมทุกเครื่อง", "All printers"), _export_text("ค่าใช้จ่าย (บาท)", "Cost (THB)")),
    ):
        _header_cell(worksheet.cell(3, column, group_label), NAVY)
        _header_cell(worksheet.cell(4, column, detail_label), NAVY)
        column += 1

    record_index = {(record.period_start, _record_device_key(record)): record for record in records}
    days = sorted({record.period_start for record in records})
    currency_columns = {
        3
        + device_index * len(OPERATION_DEVICE_SUBHEADERS)
        + field_index * 2
        for device_index in range(len(devices))
        for field_index in range(len(OPERATION_FIELDS))
    } | {
        1 + (device_index + 1) * len(OPERATION_DEVICE_SUBHEADERS)
        for device_index in range(len(devices))
    } | {total_columns}
    for row_index, day in enumerate(days, start=5):
        row: list[object] = [day]
        daily_usage = 0.0
        daily_cost = 0.0
        daily_cost_available = True
        for device in devices:
            record = record_index.get((day, device.key))
            if record is None:
                # Blank means unavailable.  A numeric zero would falsely claim
                # that this printer was observed and had no usage that day.
                row.extend((None,) * len(OPERATION_DEVICE_SUBHEADERS))
                continue
            print_available = _operation_available((record,), "print")
            copy_available = _operation_available((record,), "copy")
            cost = next(
                (
                    item
                    for item in costs
                    if item.record_date == day
                    and (item.device_slot, item.device_identity) == device.key
                ),
                None,
            )
            for field, _label, category_field, operation in OPERATION_FIELDS:
                available = print_available if operation == "print" else copy_available
                row.extend(
                    (
                        _combined(record, field) if available else None,
                        _operation_cost(
                            (record,),
                            (cost,) if cost is not None else (),
                            field,
                            category_field,
                        )
                        if available
                        else None,
                    )
                )
            usage_total = _usage_total(record)
            available_cost = _cost_available(record)
            selected_cost = _combined(record, cost_field) if available_cost else None
            row.extend(
                (
                    _combined(record, "scan"),
                    _operation_total((record,), "print") if print_available else None,
                    _operation_total((record,), "copy") if copy_available else None,
                    usage_total,
                    selected_cost,
                )
            )
            daily_usage += usage_total
            daily_cost += selected_cost or 0
            daily_cost_available &= available_cost
        row.extend((daily_usage, daily_cost if daily_cost_available else None))
        _write_row(worksheet, row_index, row, currency_columns=currency_columns)
        worksheet.cell(row_index, 1).number_format = EXCEL_DATE
    if not days:
        _empty_row(worksheet, 5, total_columns, _export_text("ไม่มีข้อมูลรายวันในช่วงวันที่เลือก", "No daily data in the selected period"))
    _finish_sheet(worksheet, total_columns, max(5, 4 + len(days)), freeze="B5", first_width=14)


def _device_columns(
    report: CloudReportsExportData,
    records: tuple[MonthlyUsage, ...],
) -> tuple[_DeviceColumn, ...]:
    configured = {device.slot: device for device in report.devices}
    columns: dict[tuple[int, str], _DeviceColumn] = {}
    for record in records:
        identity = _record_identity(record)
        configured_name = configured[record.device_slot].name if record.device_slot in configured else f"MFP {record.device_slot + 1}"
        label = record.device_name_snapshot or configured_name
        columns[(record.device_slot, identity)] = _DeviceColumn(record.device_slot, identity, label)
    for subject in report.subjects:
        identity = _subject_identity(subject)
        configured_name = configured[subject.device_slot].name if subject.device_slot in configured else f"MFP {subject.device_slot + 1}"
        label = subject.device_name_snapshot or configured_name
        columns[(subject.device_slot, identity)] = _DeviceColumn(subject.device_slot, identity, label)
    for device in report.devices:
        if not any(column.slot == device.slot for column in columns.values()):
            identity = f"serial:{device.serial}" if device.serial else f"host:{device.host}"
            columns[(device.slot, identity)] = _DeviceColumn(device.slot, identity, device.name)
    labels = distinct_printer_labels({key: column.label for key, column in columns.items()})
    ordered = sorted(columns.values(), key=lambda item: (item.slot, item.label.casefold(), item.identity))
    return tuple(_DeviceColumn(item.slot, item.identity, labels[item.key]) for item in ordered)


def _records_by_device(records: tuple[MonthlyUsage, ...]) -> dict[tuple[int, str], tuple[MonthlyUsage, ...]]:
    grouped: defaultdict[tuple[int, str], list[MonthlyUsage]] = defaultdict(list)
    for record in records:
        grouped[_record_device_key(record)].append(record)
    return {key: tuple(value) for key, value in grouped.items()}


def _costs_by_device(costs: tuple[DailyCategoryCost, ...]) -> dict[tuple[int, str], tuple[DailyCategoryCost, ...]]:
    grouped: defaultdict[tuple[int, str], list[DailyCategoryCost]] = defaultdict(list)
    for cost in costs:
        grouped[(cost.device_slot, cost.device_identity)].append(cost)
    return {key: tuple(value) for key, value in grouped.items()}


def _record_identity(record: MonthlyUsage) -> str:
    return str(record.device_identity or f"slot:{record.device_slot}")


def _record_device_key(record: MonthlyUsage) -> tuple[int, str]:
    return record.device_slot, _record_identity(record)


def _subject_identity(subject: SubjectPeriodUsage) -> str:
    return subject_device_identity(subject)


def _combined(record: MonthlyUsage, field: str) -> float:
    return float(getattr(record, field, 0.0) or 0.0) + float(
        getattr(record, f"provisional_{field}", 0.0) or 0.0
    )


def _usage_total(record: MonthlyUsage) -> float:
    value = _combined(record, "total")
    if value:
        return value
    return sum(_combined(record, field) for field, _label in CATEGORY_FIELDS)


def _cost_available(record):
    return not record.provisional_days or record.provisional_cost_available


def _review_status(records: tuple[MonthlyUsage, ...]) -> str:
    if any(record.held_days or record.incomplete_days or not _cost_available(record) for record in records):
        return _export_text("ข้อมูลไม่ครบ", "Incomplete")
    return _export_text("ยอดชั่วคราว", "Provisional") if any(record.provisional_days for record in records) else _export_text("พร้อมใช้", "Ready")


def _period_text(period: tuple[str, str] | None) -> str:
    if period is None:
        return _export_text("ข้อมูลทั้งหมด", "All data")
    start, end = (date.fromisoformat(value) for value in period)
    return f"{start:%d/%m/%Y} – {end:%d/%m/%Y}"


def _neutralize_untrusted_cell_string(value: str) -> tuple[str, bool]:
    """Return text that Excel cannot reinterpret as a formula.

    Printer, user, and raw-counter labels are external input even when they
    arrive through a trusted local database.  Excel treats ``=``, ``+``, ``-``
    and ``@`` as formula prefixes, and spreadsheet applications can ignore
    leading whitespace/control characters when deciding how to interpret a
    cell.  Prefixing an apostrophe and setting ``quotePrefix`` preserves the
    displayed text while forcing a string cell.

    XML-illegal controls are removed before writing because openpyxl cannot
    serialize them.  Numeric/date values bypass this function entirely.
    """

    cleaned = _ILLEGAL_XML_CONTROL_RE.sub("", value)
    for character in cleaned:
        category = unicodedata.category(character)
        if character.isspace() or category in {"Cc", "Cf"}:
            continue
        if character in _EXCEL_FORMULA_PREFIXES:
            return f"'{cleaned}", True
        break
    return cleaned, False


def _set_cell_value(
    worksheet,
    row: int,
    column: int,
    value: object,
    *,
    trusted_formula: bool = False,
):
    """Write one cell, neutralizing strings unless explicitly trusted.

    ``trusted_formula`` is reserved for formulas authored by this exporter.
    External values must never set it.  The current report intentionally
    writes no formulas, but retaining this explicit escape hatch prevents a
    future program-authored formula from being silently converted to text.
    """

    neutralized = False
    if isinstance(value, str) and not trusted_formula:
        value, neutralized = _neutralize_untrusted_cell_string(value)
    cell = worksheet.cell(row, column, value)
    if neutralized:
        cell.quotePrefix = True
    return cell


def _sheet_title(worksheet, title: str, subtitle: str, columns: int) -> None:
    worksheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=columns)
    title_cell = _set_cell_value(worksheet, 1, 1, title)
    title_cell.font = Font(name=EXCEL_FONT, size=16, bold=True, color=WHITE)
    title_cell.fill = PatternFill("solid", fgColor=NAVY)
    title_cell.alignment = Alignment(horizontal="left", vertical="center")
    worksheet.row_dimensions[1].height = 28
    worksheet.merge_cells(start_row=2, start_column=1, end_row=2, end_column=columns)
    subtitle_cell = _set_cell_value(worksheet, 2, 1, subtitle)
    subtitle_cell.font = Font(name=EXCEL_FONT, size=10, color=MUTED)
    subtitle_cell.fill = PatternFill("solid", fgColor=PALE)
    subtitle_cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    worksheet.row_dimensions[2].height = 30


def _header_cell(cell, color: str) -> None:
    if isinstance(cell.value, str):
        value, neutralized = _neutralize_untrusted_cell_string(cell.value)
        cell.value = value
        if neutralized:
            cell.quotePrefix = True
    cell.fill = PatternFill("solid", fgColor=color)
    cell.font = Font(name=EXCEL_FONT, size=10, bold=True, color=WHITE)
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _write_row(worksheet, row_index: int, row: list[object], *, currency_columns: set[int]) -> None:
    _checkpoint()
    for column, value in enumerate(row, start=1):
        cell = _set_cell_value(worksheet, row_index, column, value)
        cell.font = BODY_FONT
        is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
        cell.alignment = Alignment(horizontal="right" if is_number else "left", vertical="center")
        if column in currency_columns and is_number:
            cell.number_format = EXCEL_AMOUNT
        elif is_number:
            cell.number_format = EXCEL_COUNT
        if row_index % 2 == 0:
            cell.fill = PatternFill("solid", fgColor="F7FAFC")


def _empty_row(worksheet, row: int, columns: int, message: str) -> None:
    worksheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=columns)
    cell = _set_cell_value(worksheet, row, 1, message)
    cell.font = Font(name=EXCEL_FONT, italic=True, color=MUTED)
    cell.alignment = Alignment(horizontal="center", vertical="center")
    cell.fill = PatternFill("solid", fgColor="F7FAFC")
    worksheet.row_dimensions[row].height = 28


def _finish_sheet(
    worksheet,
    columns: int,
    last_row: int,
    *,
    freeze: str,
    first_width: float,
) -> None:
    worksheet.sheet_view.showGridLines = False
    worksheet.freeze_panes = freeze
    worksheet.auto_filter.ref = f"A4:{get_column_letter(columns)}{last_row}"
    worksheet.row_dimensions[3].height = 27
    worksheet.row_dimensions[4].height = 38
    worksheet.column_dimensions["A"].width = first_width
    for column in range(2, columns + 1):
        worksheet.column_dimensions[get_column_letter(column)].width = 14
    side = Side(style="thin", color=LINE)
    border = Border(bottom=side, right=side)
    for row in worksheet.iter_rows(min_row=3, max_row=last_row, min_col=1, max_col=columns):
        for cell in row:
            cell.border = border
