"""Read-only quantities from settled canonical report rows, never a roster or ledger."""
import os
import tempfile
from collections import Counter
from concurrent.futures import CancelledError
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path

from services.report_subject_names import reported_subject_id, reported_subject_ids

ZERO = Decimal(0)
FIELDS = ('print_bw', 'print_color', 'copy_bw', 'copy_color')
LABELS = (
    ('บัญชีที่พบ', 'Known account'), ('User ID / Account ID', 'User ID / Account ID'),
    ('พิมพ์ ขาวดำ', 'Print B&W'), ('พิมพ์ สี', 'Print color'),
    ('ถ่าย ขาวดำ', 'Copy B&W'), ('ถ่าย สี', 'Copy color'),
    ('รวม (หน้า)', 'Total (pages)'), ('สถานะ', 'Evidence'),
)
STATUS = {
    'known': ('มีหลักฐาน', 'Observed'),
    'unknown': ('ข้อมูลไม่ครบ', 'Incomplete evidence'),
    'unattributed': ('ยังระบุบัญชีไม่ได้', 'Unattributed printer usage'),
}


def number(value):
    if value is None:
        return '—'
    text = format(value, ',f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


@dataclass(frozen=True)
class AccountRow:
    key: str
    name: str
    ids: tuple[str, ...]
    kind: str
    sources: tuple
    buckets: tuple[Decimal | None, ...]
    total: Decimal | None
    status: str
    scope_label: str = ''

    @property
    def label(self):
        # Account kind and IDs disambiguate duplicate names; never assert employee identity.
        kind = {'user': 'User', 'track': 'Track', 'account': 'Account', 'public': 'Public User'}.get(self.kind, self.kind)
        label = f'{self.name} · {kind}'
        if len(self.ids) > 1:
            label += f' · {len(self.ids)} IDs'
        if self.scope_label:
            label += ' · ' + self.scope_label
        return label

    @property
    def search_text(self):
        return ' '.join((self.name, self.kind, *self.ids, *(str(v) for s in self.sources for v in s))).casefold()

    @property
    def segments(self):
        known = tuple(value or ZERO for value in self.buckets)
        return (*known, max(ZERO, (self.total or ZERO) - sum(known, ZERO)))


@dataclass(frozen=True)
class AccountSnapshot:
    period: tuple[str, str]
    rows: tuple[AccountRow, ...]


def account_snapshot(rows, period):
    result = []
    for row in rows:
        virtual = bool(row.get('virtual'))
        review = bool(row.get('review')) or (not virtual and not row.get('quantity_verified', False))
        total = None if review else Decimal(str(row['usage']))
        sources = tuple(sorted(row.get('source_accounts', ())))
        buckets = []
        for field in FIELDS:
            operation, color = field.split('_')
            required = {f'{operation}_{size}_{color}' for size in ('a3', 'a4')}
            members = tuple(row['by_slot'].values())
            available = (not review and not virtual and bool(members) and all(
                required <= set(member.get('available_fields') or ())
                and not member.get(f'{operation}_other', 0) for member in members))
            buckets.append(sum((Decimal(str(member.get(f, 0))) for member in members for f in required), ZERO)
                           if available else None)
        # Aggregated field-presence may hide missing days/streams. Show the four-way
        # split only when complete and equal to the independently observed total.
        if (total is None or any(v is None for v in buckets)
                or sum((v for v in buckets if v is not None), ZERO) != total):
            buckets = [None] * 4
        result.append(AccountRow(str(row['key']), str(row['name']),
            reported_subject_ids(s[3] for s in sources), str(row['type']), sources,
            tuple(buckets), total, 'unattributed' if virtual else 'unknown' if review else 'known'))
    duplicates = Counter((r.name.casefold(), r.kind, r.ids) for r in result)
    result = [replace(r, scope_label=' / '.join(
        f'Slot {slot+1} · {identity.removeprefix("serial:")}'
        for slot, identity in sorted({(s[0],s[1]) for s in r.sources})))
        if duplicates[(r.name.casefold(),r.kind,r.ids)] > 1 else r for r in result]
    return AccountSnapshot(tuple(period), tuple(result))


def totals(rows):
    known = tuple(row for row in rows if row.status == 'known' and row.total is not None)
    total = sum((row.total for row in known), ZERO) if known else None
    def operation(first):
        return sum((sum(row.buckets[first:first+2], ZERO) for row in known), ZERO) if known and all(
            all(v is not None for v in row.buckets[first:first+2]) for row in known) else None
    return total, operation(0), operation(2), len(rows) - len(known)


def export_accounts(path, snapshot, rows, *, language, cancelled):
    """Write exactly the visible frozen rows; exclusive publication, no DB reads."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    from services.report_excel_export import _set_cell_value
    target = Path(path)
    if target.suffix.lower() != '.xlsx':
        raise ValueError('xlsx_required')
    def check():
        if cancelled.is_set():
            raise CancelledError()
    check()
    if target.exists():
        raise FileExistsError('new_export_filename_required')
    temporary = None
    book = Workbook()
    try:
        sheet = book.active
        sheet.title = 'บัญชีที่พบ' if language == 'th' else 'Known accounts'
        lang = language == 'en'

        def text(th, en):
            return en if lang else th

        sheet.cell(1, 1, text('บัญชีที่มีข้อมูล · ไม่ใช่ทะเบียนพนักงานหรือใบแจ้งหนี้',
                            'Observed accounts · Not an employee roster or invoice'))
        for col, value in ((1, text('จากวันที่', 'From')), (3, text('ถึงวันที่', 'Through'))):
            sheet.cell(2, col, value)
            sheet.cell(2, col+1, date.fromisoformat(snapshot.period[0 if col == 1 else 1])).number_format = 'dd/mm/yyyy'
        sheet.cell(3, 1, text('เฉพาะรายการที่แสดงและลำดับที่เลือก · ช่องว่างคือยังยืนยันไม่ได้ ไม่ใช่ 0',
                            'Visible rows in the selected order · Blank means unverified, not zero'))
        sheet.cell(4, 1, text('รวมบัญชีที่ยืนยันได้ (หน้า)', 'Confirmed account total (pages)'))
        sheet.cell(4, 2, totals(rows)[0])
        for column, label in enumerate(LABELS, 1):
            cell = sheet.cell(6, column, label[lang])
            cell.font = Font(name='Prompt', bold=True, color='FFFFFF')
            cell.fill = PatternFill('solid', fgColor='073355')
        for index, row in enumerate(rows, 7):
            check()
            values = (row.label, ' / '.join(row.ids) or '—', *row.buckets, row.total, STATUS[row.status][lang])
            for column, value in enumerate(values, 1):
                cell = _set_cell_value(sheet, index, column, value)
                cell.font = Font(name='Prompt', size=11)
                cell.number_format = '@' if column in (1,2,8) else '#,##0.##'
        sheet.freeze_panes = 'C7'
        sheet.auto_filter.ref = f'A6:H{max(6, 6+len(rows))}'
        for key, width in {'A':30,'B':18,'C':18,'D':18,'E':18,'F':18,'G':18,'H':30}.items():
            sheet.column_dimensions[key].width = width
        # Exact source stream identities remain separate from editable-looking display names.
        sources = book.create_sheet(text('ขอบเขตข้อมูล', 'Source scope'))
        sources.append(['Report group', 'Slot', 'Device identity', 'Account kind', 'User ID / Account ID'])
        for row in rows:
            for source in row.sources:
                sources.append([None]*5)
                slot, identity, kind, subject_id = source
                for col, value in enumerate((row.key, slot, identity, kind, reported_subject_id(subject_id)), 1):
                    _set_cell_value(sources, sources.max_row, col, value)
                    if col == 5:
                        sources.cell(sources.max_row, col).number_format = '@'
        fd, name = tempfile.mkstemp(prefix='.komi-accounts-',suffix='.xlsx',dir=target.parent)
        os.close(fd)
        temporary = Path(name)
        book.save(temporary)
        check()
        os.link(temporary,target)  # Existing files are preserved even if created during the worker.
        return target
    finally:
        book.close()
        if temporary is not None:
            temporary.unlink(missing_ok=True)
