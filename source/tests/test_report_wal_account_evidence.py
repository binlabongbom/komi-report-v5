"""Exercise the report worker while the collector's committed rows are still in WAL."""
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime
import json
import sqlite3
from threading import Event

from openpyxl import load_workbook

import database
from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.raw_counter_history import RawCounterHistoryStore, load_raw_counter_history
from services.report_export_job import export_report_selection
from services.subject_history import SubjectDailyCacheStore


def reading(day, hour, value, name):
    at = datetime(2026, 8, day, hour, tzinfo=UTC)
    return at, MeterReading("printer.invalid", at.isoformat(), tuple(
        WebCounterValue(field, field, value, "account", field, subject_type="account",
                        subject_id="0030", subject_name=name)
        for field in ("counter.account.total.total", "counter.print.full_color.a4")
    ), "fixture", WebAuthState.ADMIN)


def test_committed_wal_name_survives_later_id_and_reaches_both_export_sheets(tmp_path):
    path = database.get_db_path()
    device = DeviceConfig(0, "Fixture Printer", "printer.invalid", serial="FIXTURE-A")
    DeviceConfigRepository().replace_all([device])
    raw, subjects = RawCounterHistoryStore(), SubjectDailyCacheStore()
    with closing(sqlite3.connect(path)) as wal_keeper:
        assert wal_keeper.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        wal_keeper.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        for d, h, value, name in [(1, 8, 10, "Fixture Name"), (1, 9, 13, "30"),
                                  (2, 8, 15, "0030"), (3, 8, 19, "Renamed Fixture")]:
            stamp, entry = reading(d, h, value, name)
            raw.update_reading(0, entry, at=stamp)
            subjects.update_reading(0, entry, at=stamp)
            if (d, h) != (1, 8):
                subjects.finalize(0, stamp.date())
        assert path.with_name(path.name + "-wal").stat().st_size > 32
        assert {(r.record_date.day, r.subject_name) for r in load_raw_counter_history([0])} == {
            (1, "Fixture Name"), (2, "Fixture Name"), (3, "Renamed Fixture")}
        # Simulate older history where one raw record was already stored with an ID.
        wal_keeper.execute("""UPDATE daily_raw_counter_records SET subject_name=subject_id
                              WHERE record_date=?""", ("2026-08-02",))
        wal_keeper.commit()
        result = export_report_selection(
            tmp_path / "from-wal.xlsx", date(2026, 8, 1), date(2026, 8, 3),
            database_path=path, devices=(device,), sections=("users", "legacy_users"),
            cancelled=Event(), progress=lambda *args: None,
        )
    book = load_workbook(result, data_only=True)
    try:
        users = list(book["มุมมองผู้ใช้"].iter_rows(min_row=5, values_only=True))
        assert len(users) == 1
        assert users[0][:3] == ("Renamed Fixture", "account", "0030")
        assert users[0][-2] == 9
        legacy = list(book["Legacy-ผู้ใช้"].iter_rows(min_row=5, values_only=True))
        assert len(legacy) == 1
        assert legacy[0][0] == "Renamed Fixture (account)"
        assert legacy[0][1:] == (9, 9)
    finally:
        book.close()

def test_inconsistent_public_subject_counter_cannot_allocate_a_printer_charge(tmp_path):
    from services.report_excel_export import DailyCategoryCost
    from services.report_models import build_user_rows
    from test_report_subject_names import excel_rows, raw, subject

    # The printer meter moved but the subject's own total remained at zero.
    users = (subject(name="Public User", usage=0),)
    attributed = raw(name="Public User", usage=3)
    printer = replace(attributed, subject_type="", subject_id="", subject_name="")
    costs = (DailyCategoryCost(0, "serial:A", date(2026, 8, 1), a4_color=6),)
    model, = build_user_rows(users, (attributed, printer), category_costs=costs)
    assert model["usage"] == 0 and not model["by_slot"][0]["cost_available"]
    row, = excel_rows(tmp_path, users, (attributed, printer), costs=costs)
    assert row[0] == "Public User" and row[-2] == 0
    assert row[4] is None and row[27] is None
    assert row[-1] == "ตรวจสอบ"

def test_v46_import_reads_committed_wal_without_promoting_device_usage_to_a_public_account(tmp_path):
    from services.legacy_history_import import import_legacy_history, load_imported_legacy_history, preview_legacy_history

    from test_legacy_history_import import _create_v46_database

    source = tmp_path / "legacy.sqlite3"
    _create_v46_database(source)
    with closing(sqlite3.connect(source)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("DELETE FROM readings")
        writer.commit()
        writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        base_bytes = source.read_bytes()
        payload = {"date": "2026-08-01", "machine_name": "Fixture Printer", "serial": "FIXTURE-A",
                   "summary": {"total": 10}}
        writer.execute("INSERT INTO readings(slot, data_json) VALUES(?, ?)", (0, json.dumps(payload)))
        writer.commit()
        assert source.read_bytes() == base_bytes
        preview = preview_legacy_history(source)
        assert preview.source_schema_version == 46
        assert preview.total_rows == preview.valid_rows == 1
        outcome = import_legacy_history(preview)
        assert outcome.imported_rows == 1
        assert source.read_bytes() == base_bytes
    snapshot, = load_imported_legacy_history()
    assert (snapshot.machine_name, snapshot.serial, snapshot.total) == ("Fixture Printer", "FIXTURE-A", 10)
    with database._open(commit=False) as destination:
        assert destination.execute("SELECT count(*) FROM daily_subject_records").fetchone()[0] == 0
        assert destination.execute("SELECT count(*) FROM billing_ledger").fetchone()[0] == 0
