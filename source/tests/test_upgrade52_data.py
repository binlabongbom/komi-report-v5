import hashlib
import json
import os
import sqlite3
from contextlib import closing

import pytest

import database
from migrations import CURRENT_SCHEMA_VERSION, SchemaDriftError, validate_current_schema
from services.upgrade52_data import stage_data


@pytest.fixture
def paths(tmp_path):
    source = tmp_path / "custom" / "my original.db"
    staged = tmp_path / "stage" / "KOMI_Report_V5_3.db"
    final = tmp_path / "live" / staged.name
    staged.parent.mkdir()
    previous = database.get_db_path()
    try:
        database.set_db_path(source)
        database.init_db()
    finally:
        database.set_db_path(previous)
    with closing(sqlite3.connect(source)) as db, db:
        db.executescript("""
            DROP TABLE activity_timeline;
            DROP TABLE account_print_snapshots;
            DROP TABLE synced_printer_status;
            INSERT INTO devices(slot, name, host, serial, credential_ref, updated_at)
            VALUES(0, 'Machine', '192.0.2.1', 'S0', 'vault-id', '2026-01-01');
            INSERT INTO v52_runtime_state(singleton_id,installation_id,mode,updated_at)
            VALUES(1,'existing-id','online','2026-01-01');
            INSERT INTO readings(slot,data_json) VALUES(0,'{"pages":111}');
            INSERT INTO daily_meter_records(device_slot,record_date,opening_json,closing_json,delta_json,created_at)
            VALUES(0,'2026-01-01','{}','{}','{}','2026-01-02');
        """)
        db.execute("INSERT INTO settings(key,value) VALUES('db_path',?)", (str(source),))
    return source, staged, final


def _cache(source, slot, day, serial):
    path = source.parent / "runtime-cache" / f"device-{slot+1}" / f"{day}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(device_slot=slot, record_date=day, opening={}, latest={}, delta={},
                                    source={}, device_identity={"serial": serial}, sample_count=1)), encoding="utf8")
    return path.relative_to(source.parent)


def _archives(source):
    with closing(sqlite3.connect(source)) as db, db:
        for folder in ("web-observations", "report-details"):
            base = source.parent / "archives" / folder
            base.mkdir(parents=True)
            data = folder.encode()
            (base / "linked.gz").write_bytes(data)
            (base / "unrelated.gz").write_bytes(b"ignored")
            digest = hashlib.sha256(data).hexdigest()
            if folder == "web-observations":
                db.execute("INSERT INTO web_observation_archives VALUES('a','linked.gz',?,1,2026,'now')", (digest,))
            else:
                db.execute("INSERT INTO report_detail_archives VALUES('b','raw','linked.gz',?,1,2026,'1','1','now')",
                           (digest,))


@pytest.mark.parametrize("version", [34, 35])
def test_stage_preserves_data_and_only_referenced_evidence(paths, version):
    source, staged, final = paths
    if version == 34:
        with closing(sqlite3.connect(source)) as db:
            db.executescript("""
                ALTER TABLE devices DROP COLUMN web_protocol;
                DELETE FROM schema_migrations WHERE version=35;
                PRAGMA user_version=34;
            """)
    _archives(source)
    pending = _cache(source, 0, "2026-01-02", "S0")
    _cache(source, 0, "2026-01-01", "S0")  # already finalized
    _cache(source, 0, "2026-01-03", "different-serial")
    _cache(source, 1, "2026-01-03", "unconfigured")
    before = {p: p.read_bytes() for p in source.parent.rglob("*") if p.is_file()}
    current = database.get_db_path()
    stage_data(*paths)
    assert current == database.get_db_path()
    assert before == {p: p.read_bytes() for p in source.parent.rglob("*") if p.is_file()}
    assert not final.parent.exists()
    assert (staged.parent / pending).read_bytes() == (source.parent / pending).read_bytes()
    assert list(staged.parent.rglob("*.json")) == [staged.parent / pending]
    assert len(list(staged.parent.rglob("linked.gz"))) == 2
    assert not list(staged.parent.rglob("unrelated.gz"))
    assert not list(staged.parent.glob("*-wal"))
    with closing(sqlite3.connect(staged)) as db:
        validate_current_schema(db)
        assert db.execute("PRAGMA user_version").fetchone() == (CURRENT_SCHEMA_VERSION,)
        assert db.execute("SELECT value FROM settings WHERE key='db_path'").fetchone() == (str(final),)
        assert db.execute("SELECT installation_id FROM v52_runtime_state").fetchone() == ("existing-id",)
        assert db.execute("SELECT credential_ref,web_protocol FROM devices").fetchone() == ("vault-id", "auto")
        assert db.execute("SELECT data_json FROM readings").fetchall() == [('{"pages":111}',)]
        assert db.execute("SELECT record_date FROM daily_meter_records").fetchall() == [("2026-01-01",)]
        assert db.execute("SELECT COUNT(*) FROM account_print_snapshots").fetchone() == (0,)
    with pytest.raises(ValueError, match="destination_not_empty"):
        stage_data(*paths)


def test_committed_wal_frames_are_preserved(paths):
    source, staged, _ = paths
    with closing(sqlite3.connect(source)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("INSERT INTO readings(slot,data_json) VALUES(0,'wal')")
        db.commit()
        assert source.with_name(source.name + "-wal").stat().st_size > 0
        db.execute("INSERT INTO readings(slot,data_json) VALUES(0,'uncommitted')")
        stage_data(*paths)
        with closing(sqlite3.connect(staged)) as copied:
            assert copied.execute("SELECT data_json FROM readings ORDER BY id").fetchall() == [('{"pages":111}',), ("wal",)]


@pytest.mark.parametrize(("change", "error"), [
    ("PRAGMA user_version=36", "unsupported_schema"),
    ("PRAGMA user_version=33", "unsupported_schema"),
    ("DROP TABLE price_history", "unexpected_tables"),
    ("CREATE TABLE activity_timeline(id INTEGER)", "unexpected_tables"),
    ("UPDATE devices SET password='legacy'", "plaintext_credentials"),
    ("UPDATE v52_runtime_state SET mode='offline',offline_license_id='active'", "offline_mode"),
    ("DELETE FROM schema_migrations WHERE version=27", "migration_history"),
    ("UPDATE daily_meter_records SET device_slot=2", "foreign_key_failed"),
    ("ALTER TABLE devices DROP COLUMN web_protocol", "web_protocol"),
    ("UPDATE web_observation_archives SET relative_path='../report-details/linked.gz'", "unsafe_archive_path"),
    ("UPDATE web_observation_archives SET sha256='bad'", "checksum mismatch"),
])
def test_unsupported_source_is_not_published(paths, change, error):
    source, staged, final = paths
    _archives(source)
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute(change)
    with pytest.raises((ValueError, SchemaDriftError), match=error):
        stage_data(*paths)
    assert not staged.exists() and not final.exists()


def test_linked_cache_is_rejected(paths, tmp_path):
    source, staged, _ = paths
    relative = _cache(source, 0, "2026-01-02", "S0")
    os.link(source.parent / relative, tmp_path / "linked.json")
    with pytest.raises(ValueError, match="unsafe_file"):
        stage_data(*paths)
    assert not staged.exists()


def test_existing_destination_is_not_modified(paths):
    _, staged, final = paths
    final.parent.mkdir()
    final.write_bytes(b"untouched")
    with pytest.raises(ValueError, match="destination_not_empty"):
        stage_data(*paths)
    assert final.read_bytes() == b"untouched" and not staged.exists()
