"""Read report data without touching Qt widgets; safe for background preparation."""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from concurrent.futures import CancelledError
from dataclasses import dataclass
from datetime import date, datetime
from threading import Event, Lock
from types import MappingProxyType
from typing import Any

from database import _open, get_db_path, report_read_database
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfigRepository
from services.legacy_history_import import load_imported_legacy_history
from services.legacy_readings import load_latest_readings
from services.monthly_history import load_usage_history
from services.raw_counter_history import load_raw_counter_history, load_usage_meter_baselines
from services.reader_status import newest_time
from services.report_account_print import print_columns
from services.report_chart_models import build_report_chart_models
from services.report_models import build_legacy_raw_tables, build_printer_rows, build_user_rows, cooperate
from services.report_period_policy import current_preview_period, validate_preview_period
from services.report_public_users import build_public_user_rows
from services.report_scope import report_slots
from services.report_subject_names import build_subject_name_index
from services.report_user_counters import load_user_counter_history
from services.subject_history import SubjectDailyCacheStore, load_subject_history


@dataclass(frozen=True)
class ReportSnapshot:
    periods: tuple[tuple[str, str], ...]
    data: Mapping[str, Any]


class SnapshotDataCache:
    """One bounded component cache per UI data revision, shared across tabs."""
    def __init__(self, max_entries=16):
        self.entries = OrderedDict()
        self.lock = Lock()
        self.max_entries = max_entries

    def read(self, key, loader, cancelled):
        # Only workers wait on the lock. A cancelled speculative read must not
        # delay the user's next selection behind another large database read.
        while not self.lock.acquire(timeout=.025):
            if cancelled.is_set():
                raise CancelledError()
        try:
            if cancelled.is_set():
                raise CancelledError()
            if key in self.entries:
                self.entries.move_to_end(key)
                return self.entries[key]
            result = loader()
            if cancelled.is_set():
                raise CancelledError()
            self.entries[key] = result
            while len(self.entries) > self.max_entries:
                self.entries.popitem(last=False)
            return result
        finally:
            self.lock.release()


def report_last_sync(devices) -> str | None:
    """เวลาอ่าน Web ล่าสุดของชุดเครื่องในรายงาน รวมข้อมูลที่รับจากสมาชิก"""
    return newest_time(report_sync_times(devices)) or None


def report_sync_times(devices):
    """เทียบเวลาอ่าน Web แยกตามช่องและเลขเครื่อง โดยอ่านประวัติกลุ่มครั้งเดียว"""
    devices = tuple(devices)
    shared = dict(_shared_read_times(devices))
    for device in devices:
        key = (getattr(device, "slot", None), getattr(device, "serial", None))
        yield _display_sync_time(getattr(device, "last_success_at", None), shared.get(key))


def _display_sync_time(local, shared):
    latest = newest_time((local, shared))
    if not latest:
        return None
    # ตัวแสดงผลอ่านเวลาในข้อความโดยตรง จึงแปลง UTC เป็นเวลาของเครื่องก่อน
    stamp = datetime.fromisoformat(latest)
    return stamp.astimezone().isoformat() if stamp.tzinfo else latest


def _shared_read_times(devices):
    # รายงานย้อนหลังอาจไม่มีเครื่องปัจจุบัน จึงไม่เปิดฐานกลุ่มหากไม่มีเลขเครื่องให้เทียบ
    identified = [device for device in devices if getattr(device, "serial", None)]
    if not identified:
        return
    # เวลาอ่านของเครื่องนี้อาจเก่ากว่าของกลุ่ม ใช้เฉพาะเหตุการณ์ที่เข้ารายงานแล้ว
    # และตรงกับรอบมิเตอร์ปัจจุบัน ไม่ใช้เวลารับข้อมูลหรือเวลาเช็ก SNMP
    with _open(commit=False) as conn:
        for device in identified:
            # เริ่มจากหัวรอบก่อน เพื่อไม่ต้องค้นประวัติทั้งฐานบนเครื่องที่ไม่ได้เข้ากลุ่ม
            row = conn.execute("""
                SELECT (
                    SELECT w.observed_at
                    FROM web_observations w INDEXED BY idx_web_observation_instant
                    WHERE w.device_slot=h.device_slot AND w.device_serial=?
                      AND EXISTS (
                          SELECT 1 FROM shared_report_events r
                          JOIN slot_meter_assignments a USING (epoch_id, event_id)
                          WHERE r.epoch_id=h.epoch_id AND r.event_id=w.event_id
                      )
                    ORDER BY julianday(w.observed_at) DESC, w.event_id DESC LIMIT 1
                )
                FROM slot_meter_heads h WHERE h.device_slot=?
            """, (device.serial, device.slot)).fetchone()
            if row:
                yield (device.slot, device.serial), row[0]


def load_report_snapshot(
    index: int,
    selected: tuple[str, str] | None,
    *,
    cache: DailyCacheStore,
    subject_cache: SubjectDailyCacheStore,
    repository: DeviceConfigRepository,
    cancelled: Event,
    shared: SnapshotDataCache | None = None,
    database_path=None,
) -> ReportSnapshot:
    if cancelled.is_set():
        raise CancelledError()
    # Reject oversized requests before opening the DB or populating caches.
    selected = selected or current_preview_period()
    validate_preview_period(selected)
    path = database_path or get_db_path()
    from services.report_source_consistency import read_group_report, read_with_projection_retry

    def preview(components=None):
        return read_group_report(lambda revision: _load_report_snapshot(
            index, selected, cache=cache, subject_cache=subject_cache,
            repository=repository, cancelled=cancelled, shared=components, revision=revision,
        ))

    with report_read_database(path, cancelled=cancelled):
        return read_with_projection_retry(lambda: preview(shared), retry=preview)


def _load_report_snapshot(index, selected, *, cache, subject_cache, repository, cancelled, shared, revision):
    def checkpoint() -> None:
        if cancelled.is_set():
            raise CancelledError()

    def key(record) -> tuple[str, str]:
        return record.period_start.isoformat(), record.period_end.isoformat()

    def read(name, loader, period=None):
        checkpoint()
        if shared is None:
            return loader()
        return shared.read((str(get_db_path()), revision, name, period), loader, cancelled)

    checkpoint()
    slots = read("slots", lambda: tuple(report_slots()))
    from services.report_source_consistency import ReportSourceAmbiguity, require_comparable_report_sources
    if index != 4:
        require_comparable_report_sources(slots, *map(date.fromisoformat, selected))
    monthly = read("monthly", lambda: tuple(load_usage_history(slots, granularity="monthly", cache=cache)))
    checkpoint()
    periods = sorted({key(record) for record in monthly}, reverse=True)
    current_period = current_preview_period()
    canonical = selected in periods
    if not periods:
        periods = [current_period]
    # Printers uses posted monthly totals for its table, but its timeline
    # always needs daily points even when the billing period is canonical.
    needs_daily = index in {0, 1, 2, 3}
    start, end = map(date.fromisoformat, selected)
    daily_range = dict(period_start=start, period_end=end) if index == 1 else {}
    usage_daily = read("daily", lambda: tuple(load_usage_history(slots, granularity="daily", cache=cache,
        **daily_range)), selected if index == 1 else None) if needs_daily else ()
    checkpoint()
    daily = tuple(record for record in usage_daily if record.period_start <= end and record.period_end >= start)
    chart_daily = read('daily_graph', lambda: tuple(load_usage_history(
        slots, granularity='daily', cache=cache, graph=True))) if index in {0, 2, 3} else usage_daily
    selected_monthly = tuple(record for record in monthly if key(record) == selected)
    subject_range = {"period_start": start, "period_end": end} if not canonical else {"only_period": (start, end)}
    subjects = read("subjects", lambda: tuple(
        record for record in load_subject_history(slots, cache=subject_cache, incremental=index == 1, **subject_range)
        if record.period_start == start and record.period_end == end
    ), selected) if index in {0, 1} else ()
    checkpoint()
    raw = ()
    legacy_unverified = False
    if index == 4:
        try:
            raw = read("raw", lambda: load_raw_counter_history(slots, period_start=start, period_end=end), selected)
        except ReportSourceAmbiguity:
            legacy_unverified = True
    checkpoint()
    legacy = read("legacy", lambda: tuple(load_imported_legacy_history())) if index == 3 else ()
    baselines = read("baselines", lambda: tuple(load_usage_meter_baselines(slots))) if index == 3 else ()
    devices = read("devices", lambda: tuple(repository.list(enabled_only=False)))
    category_costs = ()
    category_costs_gross = ()
    if index == 1 and subjects:
        from services.report_excel_export import build_daily_category_costs
        category_costs = read("user_costs", lambda: build_daily_category_costs(daily), selected)
        category_costs_gross = read("user_costs_gross", lambda: build_daily_category_costs(
            daily, include_waste_adjustment=False), selected)
    models = {}
    if index in {0, 2}:
        models["printers"] = read("printer_model", lambda: build_printer_rows(selected_monthly or daily, devices), selected)
        models["charts"] = read(("chart_models", index), lambda: build_report_chart_models(
            index, selected_monthly or daily, chart_daily, devices, models["printers"],
            period=selected, cancelled=cancelled), selected)
    if index in {0, 1}:
        def prepare_users():
            # The GUI needs only the completed model. Do not keep hundreds of
            # thousands of temporary Counter rows in either snapshot cache.
            counters = (load_user_counter_history(slots, period_start=start, period_end=end, incremental=True)
                        if index == 1 and subjects else ())
            names = build_subject_name_index(subjects, counters,
                checkpoint=lambda index: cooperate(cancelled, index))
            users = build_user_rows(subjects, counters, category_costs=category_costs,
                                    cancelled=cancelled, name_index=names)
            # build_user_rows returns deeply immutable rows. Equal allocations
            # have identical inputs; reuse them without repeating aggregation.
            users_gross = users if category_costs_gross == category_costs else build_user_rows(
                subjects, counters, category_costs=category_costs_gross, cancelled=cancelled, name_index=names)
            result = {
                "users": users,
                "users_gross": users_gross,
            }
            if index == 1 and len(users) < len(subjects):
                # แยกด้วยข้อมูลที่อ่านแล้วใน worker ไม่อ่าน MFP หรือโหลดฐานรอบใหม่เมื่อกดสลับ
                separate = names.by_printer()
                result["users_device"] = build_user_rows(
                    subjects, counters, category_costs=category_costs, cancelled=cancelled, name_index=separate)
                result["users_device_gross"] = (result["users_device"] if users_gross is users else
                    build_user_rows(subjects, counters, category_costs=category_costs_gross,
                                    cancelled=cancelled, name_index=separate))
            return result
        models.update(read(("user_model", index), prepare_users, selected))
    if index == 1:
        models["account_print_columns"] = read("account_print_columns",
            lambda: tuple(print_columns(devices, models["users"], selected)), selected)
        if "users_device" in models:
            models["account_print_columns_device"] = read("account_print_columns_device",
                lambda: tuple(print_columns(devices, models["users_device"], selected)), selected)
        def prepare_public_users():
            return build_public_user_rows(daily, devices, subjects=subjects, cancelled=cancelled)
        models["public_users"] = read("public_user_model", prepare_public_users, selected)
    if index == 4:
        models["legacy_latest"] = read("latest_readings", lambda: load_latest_readings(devices, cache, cancelled=cancelled))
        models["legacy_unverified"] = legacy_unverified
        models["legacy_raw"] = read("raw_model", lambda: build_legacy_raw_tables(raw, devices, cancelled=cancelled), selected)
    checkpoint()
    last_sync = report_last_sync(devices)
    return ReportSnapshot(tuple(periods), MappingProxyType(dict(
        records=selected_monthly or daily, daily_records=daily, usage_daily_records=usage_daily,
        chart_daily_records=chart_daily,
        monthly_records=monthly, subjects=subjects, devices=devices, legacy_history=legacy,
        category_costs=category_costs, category_costs_gross=category_costs_gross,
        raw_counter_records=raw, usage_meter_baselines=baselines, period=selected, last_sync_at=last_sync,
        prepared_models=MappingProxyType(models),
    )))
