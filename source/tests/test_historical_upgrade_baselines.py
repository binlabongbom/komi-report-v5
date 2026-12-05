"""Exact 5.2.12/5.2.16/5.2.17 source data -> current DB init, Reports and recovery.

The historical code is blob-checked and runs in a separate guarded Python child.
These are source fixtures, never evidence for bundled/installed SQLite builds.
"""
from contextlib import closing
from datetime import date, datetime
import importlib.util
from pathlib import Path
import shutil
import sqlite3
from threading import Event
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook
from PyQt6.QtWidgets import QApplication

import database
from i18n import get_language, set_language
from migrations import CURRENT_SCHEMA_VERSION, apply_migrations
from services.background_polling import BackgroundPollingCoordinator
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfigRepository
from services.monthly_history import load_usage_history
from services.report_export_job import export_report_selection
from services.report_snapshot import load_report_snapshot
from services.snmp_probe import SnmpProbeResult
from services.subject_history import SubjectDailyCacheStore, load_subject_history
from test_approved_updates import Fixture, Maintenance, schema
from test_meter_subsecond_observations import ImmediateExecutor
from test_manual_polling_coordination import wait_until
from ui.cloud_reports import CloudReportsWidget

SCRIPT = Path(__file__).resolve().parents[2] / "tools/acceptance/upgrade_baselines.py"
spec = importlib.util.spec_from_file_location("historical_baseline_tool", SCRIPT)
baseline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)
VERSIONS = ("5.2.12", "5.2.16", "5.2.17")


@pytest.fixture(params=VERSIONS)
def historical(request, tmp_path):
    root = tmp_path / "historical"
    meta = baseline.generate(root, request.param)
    original = database.get_db_path()
    copied = tmp_path / "current-copy"
    # Test-only restoration of an old-format snapshot into a newly owned 5.3 DB.
    from services.side_by_side import require_owned_database
    require_owned_database(copied / "baseline.sqlite3", create=True)
    shutil.copytree(root / "data", copied, dirs_exist_ok=True)
    database.set_db_path(copied / "baseline.sqlite3")
    original_bytes = (root / "data/baseline.sqlite3").read_bytes()
    try:
        yield SimpleNamespace(root=root, meta=meta, version=request.param, copied=copied,
                              db=Path(database.get_db_path()), original_bytes=original_bytes)
    finally:
        assert (root / "data/baseline.sqlite3").read_bytes() == original_bytes
        database.set_db_path(original)


def preserved(fixture):
    assert baseline.table_snapshot(fixture.db, fixture.meta["snapshot"]) == fixture.meta["snapshot"]
    assert (fixture.root / "data/baseline.sqlite3").read_bytes() == fixture.original_bytes


@pytest.mark.parametrize("language", ["th", "en"])
def test_exact_old_source_upgrades_and_opens_reports_and_excel(historical, tmp_path, language):
    fixture = historical
    assert fixture.meta["version"] == fixture.version
    assert fixture.meta["schema"] == baseline.selection(fixture.version)["expected_schema"]
    assert fixture.meta["runtime"]["matches_shipped_sqlite_build"] is None
    assert fixture.meta["runtime"]["sqlite_source_id"]
    database.init_db()  # Same DB-initialization entry point used by app startup.
    assert database.get_cfg("ui_language") == "th"
    assert database.get_cfg("company_name") == "บริษัทตัวอย่างทดสอบ / Fixture Company"
    with database._open(commit=False) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == CURRENT_SCHEMA_VERSION
        dates = conn.execute("SELECT slot,read_date_iso FROM readings ORDER BY slot,id").fetchall()
        assert dates == [(0, "2026-08-31"), (0, "2026-09-01"), (1, "2026-08-31"), (1, "2026-09-01")]
    preserved(fixture)
    for slot in (0, 1):
        readings = database.get_all_readings(slot)
        assert len(readings) == 2 and all(row[0]["users"][0]["id"] == "007" for row in readings)
    start, end = date(2026, 8, 31), date(2026, 9, 1)
    cache, subjects = DailyCacheStore(), SubjectDailyCacheStore()
    daily = load_usage_history([0, 1], granularity="daily", period_start=start, period_end=end, cache=cache)
    assert sorted((r.device_slot, r.period_start, r.total, r.net_cost) for r in daily) == [
        (0, start, 5, 5), (0, end, 3, 3), (1, start, 7, 7), (1, end, 4, 4)]
    assert all(r.scan == 0 and r.copy_bw == 0 and r.print_color == 0 for r in daily)
    people = load_subject_history([0, 1], cache=subjects, period_start=start, period_end=end)
    assert {r.subject_id for r in people} == {"007"}
    assert sum(r.period_usage for r in people) == 19
    repo = DeviceConfigRepository()
    before_language = get_language()
    set_language(language)
    widget = None
    try:
        snap = load_report_snapshot(1, (start.isoformat(), end.isoformat()), cache=cache,
            subject_cache=subjects, repository=repo, database_path=fixture.db, cancelled=Event())
        assert sorted(row["usage"] for row in snap.data["prepared_models"]["users"]) == [8, 11]
        widget = CloudReportsWidget(staged=False)
        widget.tabs.setCurrentIndex(1)
        widget.show()
        widget.set_data(**snap.data, tab_index=1)
        QApplication.processEvents()
        wait_until(lambda: widget.users_table.rowCount() == 2)
        assert widget.users_table.rowCount() == 2
        labels = [widget.users_table.item(r, 0).text() for r in range(2)]
        assert sorted(labels) == sorted(baseline.NAMES)
        output = export_report_selection(tmp_path / "baseline.xlsx", start, end,
            database_path=fixture.db, devices=repo.list(), language=language,
            sections=("printers", "users", "daily"), cancelled=Event(), progress=lambda *_: None)
        book = load_workbook(output, data_only=True)
        try:
            printer_name = "Printer usage" if language == "en" else "การใช้งานรายเครื่อง"
            user_name = "Users" if language == "en" else "มุมมองผู้ใช้"
            printer_rows = list(book[printer_name].iter_rows(min_row=5, values_only=True))
            assert sorted(row[-6:-1] for row in printer_rows) == [(0, 8, 0, 8, 8), (0, 11, 0, 11, 11)]
            user_rows = list(book[user_name].iter_rows(min_row=5, values_only=True))
            assert sorted(row[-2] for row in user_rows) == [8, 11]
            assert all(row[2] == "007" for row in user_rows)
            assert all(book[user_name].cell(r, 3).data_type == "s" for r in (5, 6))
        finally:
            book.close()
        preserved(fixture)  # Including frozen daily JSON and every ledger row.
    finally:
        if widget is not None:
            widget.close()
        set_language(before_language)


def test_manual_collector_continues_exact_old_closing_after_upgrade(historical):
    fixture = historical
    database.init_db()
    preserved(fixture)
    at = datetime(2026, 9, 2, 0, 15, tzinfo=baseline.THAI)
    entry = baseline.meter_reading(0, 1010, 60, at)  # Old close1008/58; +2.
    class Reader:
        def read(self, host):
            return entry
    class Probe:
        def read(self, host):
            return SnmpProbeResult(1010, "Fixture model", "FIXTURE-0")
    cache = DailyCacheStore()
    collector = BackgroundPollingCoordinator(DeviceConfigRepository(), probe=Probe(), reader=Reader(),
        cache=cache, clock=lambda: at)
    collector.executor.shutdown(wait=True)
    collector.executor = ImmediateExecutor()
    try:
        collector.poll_now(0)
        assert not collector.active
        collector.poll_now(0)  # Same immutable observation: no extra usage.
        assert not collector.active
        state = cache.load(0, at.date())
        assert "counter.total.total" in state["opening"], state
        assert state["opening"]["counter.total.total"] == 1008
        assert state["latest"]["counter.total.total"] == 1010
        assert state["delta"]["counter.total.total"] == 2
        for table in ("daily_meter_records", "daily_subject_records", "billing_ledger"):
            current = baseline.table_snapshot(fixture.db, fixture.meta["snapshot"])
            assert current[table] == fixture.meta["snapshot"][table]
    finally:
        collector.stop(wait=True)


@pytest.mark.parametrize("failure", ["failed", "crash"])
def test_recovery_restores_actual_old_schema_and_latest_old_rows(historical, tmp_path, monkeypatch, failure):
    fixture = historical
    old_schema = schema(fixture.db)
    candidate = Fixture(tmp_path)
    candidate.manager.current = "5.3.0"  # Runtime target, independent of old data provenance.
    session = Maintenance(candidate)
    session.previous = "5.3.0"
    session.program.write_text(session.previous)
    candidate.manager.maintenance = session.session
    with database._open() as conn:
        conn.execute("INSERT INTO settings VALUES('baseline.latest','3')")
    candidate.manager.prepare()
    with database._open() as conn:
        conn.execute("UPDATE settings SET value='10' WHERE key='baseline.latest'")
    def migrate_and_fail(artifact, target):
        assert session.blocked and artifact.is_file()
        session.install_calls += 1
        session.program.write_text(target)
        from services.maintenance_admission import MaintenancePending
        # Normal app writers must stay blocked during apply. The inert,
        # admission-owning adapter uses the existing migration primitive.
        with pytest.raises(MaintenancePending):
            database.init_db()
        with closing(sqlite3.connect(fixture.db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            apply_migrations(conn)
            conn.execute("UPDATE settings SET value='damaged inert upgrade' WHERE key='baseline.latest'")
        assert schema(fixture.db)[0] == (CURRENT_SCHEMA_VERSION,)
        raise RuntimeError("fixture failed") if failure == "failed" else KeyboardInterrupt()
    monkeypatch.setattr(session, "install", migrate_and_fail)
    expected = pytest.raises(RuntimeError, match="fixture failed") if failure == "failed" else pytest.raises(KeyboardInterrupt)
    with expected:
        candidate.manager.apply()
    if failure == "crash":
        candidate.manager.recover()
    assert schema(fixture.db) == old_schema
    preserved(fixture)
    assert session.program.read_text() == "5.3.0"
    with database._open(commit=False) as conn:
        assert conn.execute("SELECT value FROM settings WHERE key='baseline.latest'").fetchone()[0] == "10"


def test_source_bytes_are_checked_again_before_historical_execution(tmp_path):
    root = tmp_path / "historical"
    baseline.generate(root, "5.2.12")
    target = root / "_source/source/database.py"
    target.write_text("raise RuntimeError('must never execute modified source')\n")
    original = (root / "data/baseline.sqlite3").read_bytes()
    with pytest.raises(baseline.BaselineBlocked, match="pinned_source_bytes_mismatch"):
        baseline.seed(root, "5.2.12")
    assert (root / "data/baseline.sqlite3").read_bytes() == original


def test_missing_git_object_does_not_fabricate_an_old_database(tmp_path, monkeypatch):
    original = baseline.git
    def unavailable(*args):
        if args[0] == "rev-parse":
            raise baseline.BaselineBlocked("historical_source_unavailable")
        return original(*args)
    monkeypatch.setattr(baseline, "git", unavailable)
    output = tmp_path / "not-created"
    with pytest.raises(baseline.BaselineBlocked, match="historical_source_unavailable"):
        baseline.generate(output, "5.2.17")
    assert not output.exists()
