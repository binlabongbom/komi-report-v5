"""Committed WAL -> Users/Legacy Qt -> selected Excel, using synthetic evidence.

Session access is not historical attribution: PUBLIC_FALLBACK carries printer
counters only. A real zero-use account named Public User on a replaced printer
must not acquire that replacement's positive charge or another slot's name.
"""
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import sqlite3
from threading import Event

from openpyxl import load_workbook
from PyQt6.QtWidgets import QApplication
import pytest

import database
from i18n import set_language
from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.pricing import PriceList, PricingRepository
from services.raw_counter_history import RawCounterHistoryStore
from services.reconciliation import reconcile_web_counters
from services.report_export_job import export_report_selection
from services.report_snapshot import load_report_snapshot
from services.subject_history import SubjectDailyCacheStore
from ui.cloud_reports import CloudReportsWidget

DAY = date(2026, 8, 6)


def _reading(day, hour, delta, *, kind=None, name=""):
    stamp = datetime(day.year, day.month, day.day, hour, tzinfo=UTC)
    fields = {"total.total": 100 + delta, "print.total": 100 + delta,
              "print.full_color_total": 100 + delta, "print.full_color_large": 0,
              "print.bw_total": 0, "print.bw_large": 0, "copy.total": 0,
              "copy.full_color_total": 0, "copy.full_color_large": 0,
              "copy.bw_total": 0, "copy.bw_large": 0,
              "paper.full_color.a4": 100 + delta, "paper.full_color.a3": 0,
              "paper.bw.a3": 0, "paper.bw.a4": 0,
              "scan_fax.document_read_total": 0}
    counters = [WebCounterValue("counter." + key, key, value, "Device", "fixture/" + key)
                for key, value in fields.items()]
    if kind:
        counters.extend(WebCounterValue("counter." + kind + "." + key, key, value,
            kind, "fixture/" + kind + "/007/" + key,
            subject_type=kind, subject_id="007", subject_name=name)
            for key, value in fields.items())
    return stamp, MeterReading("printer.invalid", stamp.isoformat(), tuple(counters),
        "synthetic-history", WebAuthState.ADMIN if kind else WebAuthState.PUBLIC_FALLBACK)


def _evidence_files(path):
    # No writes are allowed during preview/export, including to working caches.
    return {p.relative_to(path).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in path.rglob("*") if p.is_file() and not p.name.endswith("-shm")}


@pytest.mark.parametrize("language", ["th", "en"])
@pytest.mark.parametrize("other_kind", ["user", "account"])
@pytest.mark.parametrize("verified_baseline", [False, True])
def test_positive_unattributed_replacement_cannot_bill_real_public_or_unnamed_007(
        tmp_path, language, other_kind, verified_baseline):
    set_language(language)
    database.set_waste_paper_pct(0)
    repo = DeviceConfigRepository()
    old = DeviceConfig(0, "Historical old printer", "printer.invalid", serial="FIXTURE-OLD")
    current = (DeviceConfig(0, "Replacement now", "printer.invalid", serial="FIXTURE-NEW"),
               DeviceConfig(1, "Second now", "second.invalid", serial="FIXTURE-B"),
               DeviceConfig(2, "Third now", "third.invalid", serial="FIXTURE-C"))
    daily, subjects, raw = DailyCacheStore(), SubjectDailyCacheStore(), RawCounterHistoryStore()
    repo.replace_all([old, *current[1:]])
    for slot in range(3):
        PricingRepository().set_prices(slot, DAY,
            PriceList(a3_color=2, a3_bw=2, a4_color=2, a4_bw=2))
    path = database.get_db_path()
    with closing(sqlite3.connect(path)) as keeper:
        assert keeper.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        keeper.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        main_before = path.read_bytes()

        def capture(device, day, delta, *, kind=None, name="", printer_meter=True):
            hours = (8, 9) if printer_meter else (6, 7)
            for hour, amount in zip(hours, (0, delta), strict=True):
                stamp, entry = _reading(day, hour, amount, kind=kind, name=name)
                checked = reconcile_web_counters({c.canonical_field: c.count
                    for c in entry.counters if c.subject_type is None})
                assert checked.billing_safe
                if printer_meter:
                    daily.update_reading(device.slot, entry, at=stamp, reconciliation=checked)
                else:
                    entry = replace(entry, counters=tuple(c for c in entry.counters if c.subject_type))
                subjects.update_reading(device.slot, entry, at=stamp)
                raw.update_reading(device.slot, entry, at=stamp)
            if printer_meter:
                daily.finalize(device.slot, day)
            subjects.finalize(device.slot, day)

        repo.replace_all([old, *current[1:]])
        # Legacy evidence has only this account's own paired counters, not an
        # old printer ledger. We establish a fresh new-device opening/closing;
        # this does not exercise or bypass an actual ledger replacement hold.
        # First-ever subject observations are review-only, even at zero. Keep
        # real prior-day closes so these named deltas have matching baselines.
        for device, kind, name in (((old, "user", "Public User"),
                                   (current[1], "user", ""),
                                   (current[2], other_kind, "7")) if verified_baseline else ()):
            stamp, entry = _reading(DAY - timedelta(days=1), 23, 0, kind=kind, name=name)
            subjects.update_reading(device.slot, entry, at=stamp)
            subjects.finalize(device.slot, stamp.date())
        capture(old, DAY, 0, kind="user", name="Public User", printer_meter=False)
        repo.replace_all(current)
        capture(current[0], DAY, 11)
        capture(current[1], DAY, 5, kind="user")
        capture(current[2], DAY, 7, kind=other_kind, name="7")
        # A device-only reading must not create a named subject from access state.
        assert keeper.execute("SELECT count(*) FROM daily_subject_records WHERE record_date=?",
                              (DAY.isoformat(),)).fetchone()[0] == 3
        assert path.read_bytes() == main_before
        assert path.with_name(path.name + "-wal").stat().st_size > 32
        before = _evidence_files(path.parent)
        period = (DAY.isoformat(), DAY.isoformat())

        def snapshot(index):
            return load_report_snapshot(index, period, cache=daily, subject_cache=subjects,
                repository=repo, database_path=path, cancelled=Event())

        first = snapshot(1)
        models = first.data["prepared_models"]
        assert sorted((row["name"], row["usage"]) for row in models["users"]) == [
            ("007", 5), ("007", 7), ("Public User", 0)]
        assert len(models["public_users"]) == 1, (
            [(r.device_identity, r.period_start, r.total, r.day_count, r.held_days)
             for r in first.data["daily_records"]])
        public, = models["public_users"]
        assert public["virtual"] and public["printers"] == {"serial:fixture-new": 11}
        assert public["usage"] == public["by_slot"][0]["total"] == 11
        assert not public["by_slot"][0]["cost_available"]
        # 5*2 and 7*2 are independently billable; 11*2 is only a printer charge.
        assert sorted((row["usage"], next(iter(row["by_slot"].values()))["cost"])
                      for row in models["users"]) == [(0, 0), (5, 10), (7, 14)]
        assert all(next(iter(row["by_slot"].values()))["cost_available"] == verified_baseline
                   for row in models["users"])
        assert snapshot(1).data["prepared_models"] == models

        app = QApplication.instance()
        widget = CloudReportsWidget()
        try:
            widget.tabs.setCurrentIndex(1)
            widget.set_data(**dict(first.data), tab_index=1)
            table = widget.users_table
            assert table.rowCount() == 3
            assert [(table.item(r, 0).text(), table.item(r, 12).text(), table.item(r, 13).text())
                    for r in range(3)] == [("007", "7", "14.00" if verified_baseline else "—"),
                                          ("007", "5", "10.00" if verified_baseline else "—"),
                                          ("Public User", "0", "0.00" if verified_baseline else "—")]
            widget.public_user_checkbox.click()
            assert table.rowCount() == 4
            assert table.item(3, 0).text() == "Public User"
            assert table.item(3, 12).text() == "11" and table.item(3, 13).text() == "—"
            assert sum(int(table.item(r, 12).text()) for r in range(4)) == 23
            widget.user_printers_button.click()
            start, count = table.printer_columns["slot:0"]
            assert table.item(2, start + count - 2).text() == "0"
            assert table.item(2, start + count - 1).text() == ("0.00" if verified_baseline else "—")
            assert table.item(3, start + count - 2).text() == "11"
            assert table.item(3, start + count - 1).text() == "—"
            legacy = snapshot(4)
            widget.tabs.setCurrentIndex(4)
            widget.set_data(**dict(legacy.data), tab_index=4)
            widget.legacy_raw_tabs.setCurrentIndex(1)
            app.processEvents()
            legacy_screen = [tuple(widget.legacy_user_table.item(r, c).text()
                for c in range(widget.legacy_user_table.columnCount()))
                for r in range(widget.legacy_user_table.rowCount())]
            target = export_report_selection(tmp_path / ("intersection-" + language + ".xlsx"),
                DAY, DAY, database_path=path, devices=current, language=language,
                sections=("printers", "users", "daily", "legacy_users"),
                cancelled=Event(), progress=lambda *_: None)
            book = load_workbook(target, data_only=True)
            try:
                sheet = book["Users" if language == "en" else "มุมมองผู้ใช้"]
                exported = list(sheet.iter_rows(min_row=5, values_only=True))
                assert sorted((row[0], row[-2]) for row in exported) == [
                    ("007", 5), ("007", 7), ("Public User", 0)]
                for name, pages, charge in (("Historical old printer", 0, 0),
                                             ("Second now", 5, 10), ("Third now", 7, 14)):
                    column, = [c for c in range(4, sheet.max_column - 1, 25)
                               if name in str(sheet.cell(3, c).value)]
                    row, = [row for row in exported if row[-2] == pages]
                    assert row[column - 1 + 23] == pages
                    # Compare the exact physical column, never treat an empty
                    # unrelated device column as a zero or missing-price proof.
                    assert row[column - 1 + 24] == (charge if verified_baseline else None)
                    assert row[-1] == (("Ready" if language == "en" else "พร้อมใช้")
                        if verified_baseline else ("Review" if language == "en" else "ตรวจสอบ"))
                assert all(sheet.cell(row, 3).data_type == "s" and sheet.cell(row, 3).value == "007"
                           for row in range(5, sheet.max_row + 1))
                printer = book["Printer usage" if language == "en" else "การใช้งานรายเครื่อง"]
                assert sum(row[-3] for row in printer.iter_rows(min_row=5, values_only=True)) == 23
                assert sum(Decimal(str(row[-2])) for row in printer.iter_rows(min_row=5, values_only=True)) == Decimal("46")
                legacy_sheet = book["Legacy users" if language == "en" else "Legacy-ผู้ใช้"]
                excel_legacy = [tuple("—" if value is None else str(value) for value in row)
                    for row in legacy_sheet.iter_rows(min_row=5, values_only=True)]
                assert sorted(legacy_screen) == sorted(excel_legacy)
            finally:
                book.close()
        finally:
            widget.close()
            widget.deleteLater()
            app.processEvents()
        # Only the explicit output workbook is new; source + WAL + caches unchanged.
        after = _evidence_files(path.parent)
        after.pop(target.name)
        assert after == before
        assert path.read_bytes() == main_before
