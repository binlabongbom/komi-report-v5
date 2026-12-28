"""Read and export a selected period entirely outside the Qt event thread."""
from concurrent.futures import CancelledError
from datetime import datetime

from database import report_read_components, report_read_database
from services.daily_cache import DailyCacheStore
from services.monthly_history import load_usage_history
from services.raw_counter_history import load_raw_counter_history
from services.report_account_print import print_columns
from services.report_export_options import ALL_REPORT_SECTIONS, validate_sections
from services.report_models import build_user_rows, cooperate
from services.report_period_policy import EXPORT_YEARS, validate_report_period
from services.report_scope import report_slots
from services.report_subject_names import build_subject_name_index
from services.subject_history import SubjectDailyCacheStore, load_subject_history


class EmptyReportError(ValueError):
    diagnostic_code = 'report_empty'


def export_report_selection(target, start, end, *, database_path, devices=(), monthly_records=(),
                            last_sync_at=None, include_waste_adjustment=True,
                            include_public_users=False, print_by_printer=False, user_grouping="name",
                            sections=ALL_REPORT_SECTIONS, language="th", cancelled, progress):
    last_step = 0

    def step(percent, message):
        nonlocal last_step
        if cancelled.is_set():
            raise CancelledError()
        last_step = max(last_step, percent)
        progress(last_step, message)

    if user_grouping not in {"name", "device"}:
        raise ValueError("Unknown user report grouping")
    validate_report_period(start, end, years=EXPORT_YEARS)
    sections = validate_sections(sections)
    # Lazy import keeps openpyxl initialization off the GUI thread, too.
    from services.report_excel_export import CloudReportsExportData, export_cloud_reports_xlsx
    from services.report_source_consistency import (
        read_group_report, read_with_projection_retry, require_comparable_report_sources,
    )

    def prepare(_revision):
        step(5, 'Reading printer usage…' if language == 'en' else 'กำลังอ่านยอดรายเครื่อง…')
        slots = report_slots()
        require_comparable_report_sources(slots, start, end)
        needs_daily = any(key in sections for key in ('printers', 'users', 'daily'))
        daily = tuple(row for row in load_usage_history(slots, granularity='daily', cache=DailyCacheStore())
                      if row.period_start <= end and row.period_end >= start) if needs_daily else ()
        step(20, 'Reading users…' if language == 'en' else 'กำลังอ่านข้อมูลผู้ใช้…')
        subjects = tuple(load_subject_history(slots, cache=SubjectDailyCacheStore(), period_start=start, period_end=end)) if 'users' in sections else ()
        # The materialized report rows now own the required values. Keeping the
        # large intermediate counter projections alive alongside Raw and Excel
        # cells makes Python's cyclic-GC pauses block Qt, even in a worker.
        report_read_components().clear()
        step(35, 'Reading counter details…' if language == 'en' else 'กำลังอ่านรายละเอียดมิเตอร์…')
        needs_raw = 'users' in sections or any(key.startswith('legacy_') for key in sections)
        raw = tuple(load_raw_counter_history(slots, period_start=start, period_end=end)) if needs_raw else ()
        report_read_components().clear()
        selected_period = start.isoformat(), end.isoformat()
        columns = ()
        names = None
        if 'users' in sections and (user_grouping == 'device' or any(device.serial for device in devices)):
            # The export range can differ from the preview. Match IDs and counters
            # against this exact selection, without repeating the cost allocation.
            names = build_subject_name_index(subjects, raw, checkpoint=lambda index: cooperate(cancelled, index))
            if user_grouping == "device":
                names = names.by_printer()
            rows = build_user_rows(subjects, (), name_index=names, cancelled=cancelled)
            columns = tuple(print_columns(devices, rows, selected_period))
        if not (daily or subjects or raw or (print_by_printer and any(col.unmatched for col in columns))):
            period = f'{start:%d/%m/%Y}–{end:%d/%m/%Y}'
            raise EmptyReportError(f'No data for the selected report in {period}' if language == 'en'
                                   else f'ไม่มีข้อมูลสำหรับรายงานที่เลือกในช่วง {period}')
        step(40, 'Preparing Excel workbook…' if language == 'en' else 'กำลังเตรียมไฟล์ Excel…')
        return CloudReportsExportData(daily, daily, daily, monthly_records, subjects, devices,
            selected_period, last_sync_at, datetime.now().astimezone(),
            include_public_users=include_public_users, print_by_printer=print_by_printer,
            account_print_columns=columns, subject_name_index=names,
            include_waste_adjustment=include_waste_adjustment, raw_counter_records=raw, sections=sections)
    with report_read_database(database_path, cancelled=cancelled):
        # Never start writing the target until all sheets share one revision.
        report = read_with_projection_retry(lambda: read_group_report(prepare))
        return export_cloud_reports_xlsx(target, report, language=language, cancelled=cancelled,
            progress=lambda percent, message: step(40 + percent * 60 // 100, message))
