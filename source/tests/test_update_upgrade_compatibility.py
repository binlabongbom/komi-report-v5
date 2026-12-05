"""Old-format SQLite safety through local update entry points; no binary runs.

The minimal v7 fixture is synthetic, not an installed 5.2.12/5.2.17 image.
Its migrations use the existing migration functions without changing schema code.
"""
from contextlib import closing
import json
from types import SimpleNamespace
import sqlite3

import pytest
from PyQt6.QtTest import QSignalSpy

import database
from migrations import CURRENT_SCHEMA_VERSION, apply_migrations
from services import update_service as updates
from test_approved_updates import Fixture, Maintenance


def contents(path):
    """Compare all old rows and schema, including IDs/prices, not just counts."""
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        definitions = conn.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name").fetchall()
        tables = [row[1] for row in definitions if row[0] == "table"]
        rows = {table: conn.execute('SELECT * FROM "' + table + '" ORDER BY rowid').fetchall() for table in tables}
        return conn.execute("PRAGMA user_version").fetchone()[0], definitions, rows


@pytest.fixture
def old_database(tmp_path):
    previous = database.get_db_path()
    path = tmp_path / "synthetic-v7.sqlite3"
    from services.side_by_side import require_owned_database
    require_owned_database(path, create=True)  # Owned 5.3 namespace containing disposable old-format data.
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executescript("""
            CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT);
            CREATE TABLE readings(id INTEGER PRIMARY KEY,slot INTEGER,data_json TEXT);
            CREATE TABLE daily_meter_records(record_date TEXT,device_slot INTEGER);
            CREATE TABLE daily_subject_records(device_slot INTEGER,subject_type TEXT,subject_id TEXT,record_date TEXT);
            CREATE TABLE billing_ledger(id INTEGER PRIMARY KEY,amount_cents INTEGER,source_hash TEXT);
            CREATE TABLE price_snapshot(id INTEGER PRIMARY KEY,reading_id INTEGER,price_json TEXT);
            PRAGMA user_version=7;
        """)
        conn.execute("INSERT INTO settings VALUES('company_name','Synthetic old data')")
        conn.execute("INSERT INTO readings VALUES(17,0,?)", (json.dumps({"subject_id": "007", "pages": 10}),))
        conn.execute("INSERT INTO daily_subject_records VALUES(0,'account','007','2026-08-01')")
        conn.execute("INSERT INTO daily_meter_records VALUES('2026-08-01',0)")
        conn.execute("INSERT INTO billing_ledger VALUES(9,1250,'retained-source')")
        conn.execute("INSERT INTO price_snapshot VALUES(3,17,?)", ('{"a4_bw":"1.25"}',))
    database.set_db_path(path)
    try:
        yield path
    finally:
        database.set_db_path(previous)


def candidate_for_old_database(tmp_path, path):
    fixture = Fixture(tmp_path)
    assert fixture.db == path
    assert contents(path)[0] == 7
    return fixture


@pytest.mark.parametrize("rejection", ["unapproved", "damaged_payload"])
def test_update_button_rejection_preserves_old_schema_version_rows_and_committed_wal(old_database, tmp_path, monkeypatch, rejection):
    from ui import update_panel

    candidate = candidate_for_old_database(tmp_path, old_database)
    session = Maintenance(candidate)  # Inert text file represents installed program version.
    candidate.manager.maintenance = lambda: pytest.fail("Rejected package reached maintenance")
    if rejection == "unapproved":
        candidate.release["decision"] = "pending"
        candidate.write_manifest()
        expected = "release_not_approved_for_this_product"
    else:
        candidate.artifact.write_bytes(b"Damaged inert payload")
        expected = "artifact_size_mismatch"
    monkeypatch.setattr(updates, "backup_database", lambda *args: pytest.fail("Rejected package reached backup"))
    monkeypatch.setattr(update_panel, "configured_policy", lambda: candidate.policy)
    monkeypatch.setattr(update_panel, "UpdateManager", lambda *args: candidate.manager)
    registration = SimpleNamespace(snapshot=lambda: {"mode": "online"})
    panel = update_panel.UpdatePanel(registration=registration)
    try:
        with closing(sqlite3.connect(old_database)) as keeper:
            assert keeper.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
            keeper.execute("PRAGMA wal_autocheckpoint=0")
            keeper.execute("INSERT INTO readings VALUES(18,0,?)", ('{"subject_id":"007","pages":12}',))
            keeper.commit()
            wal = old_database.with_name(old_database.name + "-wal")
            before = contents(old_database)
            db_bytes, wal_bytes = old_database.read_bytes(), wal.read_bytes()
            version = session.program.read_bytes()
            completed = QSignalSpy(panel.checks.completed)
            assert panel.check.isEnabled()
            panel.check.click()  # Settings -> Check and prepare approved release.
            if not completed:
                assert completed.wait(10000)
            assert list(completed) == [[expected, False]]
            assert panel.check.isEnabled() and panel.checks.work is None
            assert session.program.read_bytes() == version
            assert contents(old_database) == before
            assert old_database.read_bytes() == db_bytes and wal.read_bytes() == wal_bytes
            assert not candidate.manager.ready.exists()
            assert session.install_calls == 0
    finally:
        panel.close()


@pytest.mark.parametrize("failure", ["failed", "crash"])
def test_failed_migration_upgrade_restores_exact_prior_schema_and_all_legacy_rows(old_database, tmp_path, monkeypatch, failure):
    candidate = candidate_for_old_database(tmp_path, old_database)
    manager = candidate.manager
    manager.prepare()
    # A commit after preparation must survive; the preview alone is stale.
    with closing(sqlite3.connect(old_database)) as conn, conn:
        conn.execute("INSERT INTO readings VALUES(18,0,?)", ('{"subject_id":"007","pages":12}',))
    before = contents(old_database)
    session = Maintenance(candidate)
    manager.maintenance = session.session

    def migrate_then_fail(artifact, version):
        assert artifact.is_file() and session.blocked
        session.install_calls += 1
        session.program.write_text(version)
        with closing(sqlite3.connect(old_database)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            assert apply_migrations(conn) == list(range(8, CURRENT_SCHEMA_VERSION + 1))
            conn.execute("UPDATE readings SET data_json='changed by inert upgrade' WHERE id=17")
        assert contents(old_database)[0] == CURRENT_SCHEMA_VERSION
        raise RuntimeError("synthetic upgrade failed") if failure == "failed" else KeyboardInterrupt()

    monkeypatch.setattr(session, "install", migrate_then_fail)
    with pytest.raises(RuntimeError if failure == "failed" else KeyboardInterrupt):
        manager.apply()
    if failure == "crash":
        assert contents(old_database) != before
        assert session.blocked
        restarted = updates.UpdateManager(old_database, candidate.policy, current=session.previous,
            publisher_check=candidate.check_publisher, clock=candidate.now, maintenance=session.session)
        restarted.recover()  # Real recovery path performs the SQLite restore.
    assert contents(old_database) == before
    assert session.program.read_text() == session.previous
    assert session.install_calls == 1
    assert not session.blocked and not manager.ready.exists()
    assert updates.inspect_database(old_database)["integrity"] == "ok"
