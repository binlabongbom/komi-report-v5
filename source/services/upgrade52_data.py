"""Stage data for a same-user 5.2 upgrade, before collector or UI startup.

The installer holds the cutover lock, owns the empty staging directory and
publishes it only on success. Never open the legacy database as a writer.
"""
from __future__ import annotations

import json
import os
import sqlite3
import stat
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import database
from migrations import CURRENT_SCHEMA_VERSION, MIGRATIONS, apply_migrations, validate_current_schema
from services.daily_cache import DailyCacheStore, _identity_matches
from services.side_by_side import plain_path
from tools.db_recovery import CRITICAL_TABLES, _archive_entries, _sha256, copy_referenced_archives

_V53_TABLES = {"account_print_snapshots", "activity_timeline", "synced_printer_status"}


def _plain_legacy_file(path: Path) -> None:
    # plain_path intentionally disallows even the normal V5.2 data directory.
    for item in (path, *path.parents):
        info = item.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("v52_linked_data")
        if item == path and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
            raise ValueError("v52_unsafe_file")


def _check_database(conn: sqlite3.Connection) -> dict[str, int]:
    if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("v52_integrity_failed")
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("v52_foreign_key_failed")
    return {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in CRITICAL_TABLES}


def _snapshot(source: Path, scratch: Path) -> dict[str, int]:
    _plain_legacy_file(source)
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = Path(str(source) + suffix)
        if os.path.lexists(sidecar):
            _plain_legacy_file(sidecar)
            if suffix == "-journal" and sidecar.stat().st_size:
                raise ValueError("v52_unfinished_transaction")
    # For a closed WAL database, ordinary mode=ro can still create -wal/-shm.
    # Never use immutable for an active WAL: it would skip committed frames.
    query = "?mode=ro" if Path(str(source) + "-wal").exists() else "?mode=ro&immutable=1"
    with closing(sqlite3.connect(source.as_uri() + query, uri=True)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("BEGIN")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version not in (34, 35):
            raise ValueError("v52_unsupported_schema")
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if _V53_TABLES & tables or not set(CRITICAL_TABLES).issubset(tables):
            raise ValueError("v52_unexpected_tables")
        expected = [(v, name) for v, name, _ in MIGRATIONS if v <= version]
        if conn.execute("SELECT version,name FROM schema_migrations ORDER BY version").fetchall() != expected:
            raise ValueError("v52_migration_history_invalid")
        if conn.execute("SELECT 1 FROM devices WHERE password<>''").fetchone():
            raise ValueError("v52_plaintext_credentials")
        if conn.execute("SELECT 1 FROM v52_runtime_state WHERE mode='offline'").fetchone():
            raise ValueError("v52_offline_mode_requires_review")
        counts = _check_database(conn)
        with closing(sqlite3.connect(scratch)) as dest:
            conn.backup(dest)
    return counts


def _upgrade(scratch: Path, final: Path, counts: dict[str, int]) -> None:
    with closing(sqlite3.connect(scratch)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        apply_migrations(conn)
        # Reject schema drift before init_db could recreate a missing table.
        validate_current_schema(conn)
        conn.execute(
            "INSERT INTO settings(key,value) VALUES('db_path',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(final),),
        )
    previous = database.get_db_path()
    try:
        database.set_db_path(scratch)
        database.init_db(_inactive_copy_sha256=_sha256(scratch))
    finally:
        database.set_db_path(previous)
    with closing(sqlite3.connect(scratch)) as conn:
        if conn.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
            raise ValueError("v52_checkpoint_failed")
        validate_current_schema(conn)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if (not _V53_TABLES.issubset(tables) or conn.execute("PRAGMA user_version").fetchone()[0] != CURRENT_SCHEMA_VERSION
                or _check_database(conn) != counts):
            raise ValueError("v52_copy_verification_failed")


def _stage_evidence(scratch: Path, source: Path, staged: Path) -> None:
    for folder, relative, _ in _archive_entries(scratch):
        if not isinstance(relative, str) or ":" in relative or Path(relative).anchor or ".." in Path(relative).parts:
            raise ValueError("v52_unsafe_archive_path")
        _plain_legacy_file(source / "archives" / folder / relative)
    copy_referenced_archives(scratch, source, staged)

    # A custom DB can share its parent directory with other profiles. Only
    # carry unfinalized days for the same physical printer and device slot.
    cache = DailyCacheStore(source / "runtime-cache")
    with closing(sqlite3.connect(scratch)) as conn:
        for slot, serial, host in conn.execute("SELECT slot,serial,host FROM devices"):
            folder = cache.path(slot, date.today()).parent
            for path in folder.glob("????-??-??.json"):
                day = date.fromisoformat(path.stem)
                if conn.execute("SELECT 1 FROM daily_meter_records WHERE device_slot=? AND record_date=?",
                                (slot, day.isoformat())).fetchone():
                    continue
                _plain_legacy_file(path)
                raw = path.read_bytes()
                state = json.loads(raw)
                cache._validate_state(state, slot=slot, day=day)
                identity = state.get("device_identity")
                if not isinstance(identity, dict) or not _identity_matches(identity, {"serial": serial, "host": host}):
                    continue
                target = staged / path.relative_to(source)
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as output:
                    output.write(raw)
                    output.flush()
                    os.fsync(output.fileno())


def stage_data(source: Path, staged: Path, final: Path) -> None:
    """Build an inactive copy. The caller discards the entire staging tree on error."""
    if not all(path.is_absolute() and ".." not in path.parts for path in (source, staged, final)):
        raise ValueError("v52_absolute_paths_required")
    staged, final = plain_path(staged), plain_path(final)
    if final.exists() or staged == final or any(staged.parent.iterdir()):
        raise ValueError("v52_destination_not_empty")
    with TemporaryDirectory(dir=staged.parent) as tmp:
        scratch = Path(tmp) / f".komi-copy-stage-{uuid4().hex}" / "data" / "database.sqlite3"
        scratch.parent.mkdir(parents=True)
        counts = _snapshot(source, scratch)
        _upgrade(scratch, final, counts)
        _stage_evidence(scratch, source.parent, staged.parent)
        os.link(scratch, staged)
