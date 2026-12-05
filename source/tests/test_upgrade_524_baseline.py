"""Pinned 5.2.4 source -> copied data, import archives, UI/export and recovery.

No installer, executable fixture, customer data or network device is used.
"""
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest

import database
from migrations import CURRENT_SCHEMA_VERSION
from services.daily_cache import DailyCacheStore
from services.monthly_history import load_usage_history
from test_historical_upgrade_baselines import (
    baseline, preserved,
    test_exact_old_source_upgrades_and_opens_reports_and_excel as exercise_reports,
    test_manual_collector_continues_exact_old_closing_after_upgrade as exercise_collector,
)

ROOT = Path(__file__).resolve().parents[2]
SOURCE_REF = "6c8c3c35a14c0f95ba34572cc11925640ccfd91f"


@pytest.fixture
def historical_524(tmp_path):
    root = tmp_path / "historical-524"
    meta = baseline.generate(root, "5.2.4")
    assert meta["source_ref"] == SOURCE_REF and meta["schema"] == 19
    # Check storage before any current-version report or calculation is invoked.
    assert len(meta["imported_files"]) == 4
    assert baseline.imported_snapshot(root / "data") == meta["imported_files"]
    original = database.get_db_path()
    copied = tmp_path / "current-copy"
    # Test-only restoration of an old-format snapshot into a newly owned 5.3 DB.
    from services.side_by_side import require_owned_database
    require_owned_database(copied / "baseline.sqlite3", create=True)
    shutil.copytree(root / "data", copied, dirs_exist_ok=True)
    original_bytes = (root / "data/baseline.sqlite3").read_bytes()
    database.set_db_path(copied / "baseline.sqlite3")
    fixture = SimpleNamespace(root=root, meta=meta, version="5.2.4", copied=copied,
                              db=Path(database.get_db_path()), original_bytes=original_bytes)
    try:
        yield fixture
    finally:
        assert baseline.imported_snapshot(root / "data") == meta["imported_files"]
        assert (root / "data/baseline.sqlite3").read_bytes() == original_bytes
        database.set_db_path(original)


@pytest.mark.parametrize("language", ["th", "en"])
def test_524_imported_files_and_meter_rows_survive_actual_reports_excel(historical_524, tmp_path, language):
    fixture = historical_524
    exercise_reports(fixture, tmp_path, language)
    # Repeat the real startup sub-entry point: no second migration or duplicate rows.
    database.init_db()
    preserved(fixture)
    assert baseline.imported_snapshot(fixture.copied) == fixture.meta["imported_files"]


def test_524_manual_collector_replay_preserves_historical_rows_and_imports(historical_524):
    fixture = historical_524
    exercise_collector(fixture)  # Actual poll_now twice;1008 ->1010 means2, not4.
    assert baseline.imported_snapshot(fixture.copied) == fixture.meta["imported_files"]


def recovery_cli(*args):
    result = subprocess.run([sys.executable, str(ROOT / "source/tools/db_recovery.py"), *map(str, args)],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_524_real_backup_restore_cli_keeps_latest_snapshot_and_separate_imported_files(historical_524, tmp_path):
    fixture = historical_524
    with closing(sqlite3.connect(fixture.db)) as conn, conn:
        conn.execute("INSERT INTO settings(key,value) VALUES('fixture.latest','10')")
    backup = tmp_path / "backup" / "old19.sqlite3"
    result = recovery_cli("backup", "--database", fixture.db, "--output", backup)
    assert result["user_version"] == 19 and result["integrity"] == "ok"
    # DB-only recovery does not include the legacy imported directory. This
    # test retains the copied data tree; portable recovery must copy it too.
    assert result["archive_files"] == 0
    assert baseline.imported_snapshot(fixture.copied) == fixture.meta["imported_files"]
    database.init_db()
    with database._open() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == CURRENT_SCHEMA_VERSION
        conn.execute("UPDATE settings SET value='synthetic failed upgrade' WHERE key='fixture.latest'")
    restored = recovery_cli("restore", "--backup", backup, "--database", fixture.db, "--confirm-offline-restore")
    assert restored["critical_counts_match_backup"]
    with closing(sqlite3.connect(fixture.db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 19
        assert conn.execute("SELECT value FROM settings WHERE key='fixture.latest'").fetchone()[0] == "10"
    preserved(fixture)
    assert baseline.imported_snapshot(fixture.copied) == fixture.meta["imported_files"]
    for _ in range(2):
        database.init_db()
        rows = load_usage_history([0, 1], granularity="daily", period_start=date(2026, 8, 31),
                                  period_end=date(2026, 9, 1), cache=DailyCacheStore())
        assert sum(row.total for row in rows) == 19
        assert sum(row.net_cost for row in rows) == 19
        preserved(fixture)
