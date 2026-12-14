"""Preview disposable old data without opening source SQLite or activating it.

Only reviewed data paths are read. SQLite backup/inspection runs on a private
scratch copy, including WAL; no connection to the selected source is opened.
Only JSON/HTML inventories survive. No migration, report, vault or agent runs.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import sqlite3
import stat
import tempfile
import unicodedata
from contextlib import closing
from pathlib import Path, PurePosixPath, PureWindowsPath
from time import monotonic

CATALOG = Path(__file__).with_name("upgrade_baseline_catalog.json")
TABLES = ("devices", "readings", "price_snapshot", "price_history", "daily_meter_records",
          "daily_subject_records", "daily_raw_counter_records", "billing_ledger")
MAX_FILES, MAX_BYTES, MAX_FILE_BYTES = 10000, 1024**3, 256 * 1024**2
SENSITIVE = re.compile(r"password|credential|secret|token|private_key", re.I)
# Report invalidation sequence/nonce fields, never authentication credentials.
REVISION_FIELDS = {("report_projection_generation", "token"), ("report_day_revisions", "token")}


class PreviewBlocked(ValueError):
    """Static codes only; never echo source rows or private input errors."""


def relative_name(value):
    if (not isinstance(value, str) or not value or len(value) > 512 or "\\" in value
            or PureWindowsPath(value).drive or PurePosixPath(value).is_absolute()):
        raise PreviewBlocked("path_outside_scope")
    parts = value.split("/")
    if any(p in ("", ".", "..") or p.endswith((".", " ")) or re.search(r'[<>:"|?*\x00-\x1f]', p)
           or p.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))} for p in parts):
        raise PreviewBlocked("path_outside_scope")
    return "/".join(parts)


def ordinary(path, *, directory=False):
    for part in (path, *path.parents):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            raise PreviewBlocked("linked_path_refused")
    info = path.lstat()
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise PreviewBlocked("ordinary_directory_required")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise PreviewBlocked("ordinary_file_required")
    return info


def read_file(path, destination=None):
    info = ordinary(path)
    if info.st_size > MAX_FILE_BYTES:
        raise PreviewBlocked("input_limit_exceeded")
    digest = hashlib.sha256()
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
            raise PreviewBlocked("source_changed")
        output = destination.open("xb") if destination is not None else None
        try:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
                if output is not None:
                    output.write(block)
        finally:
            if output is not None:
                output.close()
    after = ordinary(path)

    def signature(s):
        return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)

    if signature(info) != signature(after):
        raise PreviewBlocked("source_changed")
    return {"bytes": info.st_size, "sha256": digest.hexdigest(), "signature": signature(info)}


def inventory(root, database, provenance):
    data = (root / database).parent
    selected = {database, provenance}
    for suffix in ("-wal", "-shm", "-journal"):
        p = root / (database + suffix)
        if p.exists() or p.is_symlink():
            selected.add(database + suffix)
    for folder in (data / "imported", data / "archives"):
        if not folder.exists() and not folder.is_symlink():
            continue
        ordinary(folder, directory=True)
        for directory, dirs, files in os.walk(folder, followlinks=False):
            for name in dirs:
                ordinary(Path(directory) / name, directory=True)
            for name in files:
                selected.add((Path(directory) / name).relative_to(root).as_posix())
                if len(selected) > MAX_FILES:
                    raise PreviewBlocked("input_limit_exceeded")
    found, folded, size = {}, set(), 0
    for name in sorted(selected):
        relative_name(name)
        if SENSITIVE.search(Path(name).name) or Path(name).suffix.casefold() in {".pem", ".key", ".p12", ".env", ".komilicense", ".komirequest"}:
            raise PreviewBlocked("credential_file_refused")
        key = unicodedata.normalize("NFC", name).casefold()
        if key in folded:
            raise PreviewBlocked("portable_name_collision")
        folded.add(key)
        item = read_file(root / name)
        size += item["bytes"]
        if size > MAX_BYTES:
            raise PreviewBlocked("input_limit_exceeded")
        found[name] = item
    return found


def readonly(path):
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    conn.execute("PRAGMA query_only=ON")
    conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 4 * 1024 * 1024)
    deadline = monotonic() + 15
    conn.set_progress_handler(lambda: int(monotonic() > deadline), 10000)
    return conn


def credential_check(conn):
    for table, sql in conn.execute("SELECT name,sql FROM sqlite_master WHERE type='table'"):
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table) or "VIRTUAL TABLE" in (sql or "").upper():
            raise PreviewBlocked("unsupported_database_object")
        for row in conn.execute(f'PRAGMA table_info("{table}")'):
            column = row[1]
            if SENSITIVE.search(column) and (table, column) not in REVISION_FIELDS:
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", column):
                    raise PreviewBlocked("unsupported_database_object")
                if conn.execute(f'SELECT 1 FROM "{table}" WHERE "{column}" IS NOT NULL AND length("{column}")>0 LIMIT 1').fetchone():
                    raise PreviewBlocked("credential_bearing_copy_refused")
    for key, value in conn.execute("SELECT key,value FROM settings"):
        if SENSITIVE.search(str(key)) and value not in (None, "", "0"):
            raise PreviewBlocked("credential_bearing_copy_refused")
    custom = conn.execute("SELECT value FROM settings WHERE key='imported_path'").fetchone()
    if custom and custom[0]:
        raise PreviewBlocked("custom_imported_path_requires_separate_review")


def provenance_check(conn, record):
    catalog = json.loads(CATALOG.read_text(encoding="utf8"))["versions"]
    version = record.get("version")
    expected = catalog.get(version)
    if (not expected or record.get("kind") != "synthetic_exact_source_fixture"
            or record.get("source_ref") != expected["source_ref"]
            or record.get("source_tree") != expected["source_commit_tree"]
            or record.get("schema") != expected["expected_schema"]
            or conn.execute("PRAGMA user_version").fetchone()[0] != expected["expected_schema"]):
        raise PreviewBlocked("source_version_provenance_unverified")
    loaded = record.get("loaded_module_blobs", {})
    if not isinstance(loaded, dict):
        raise PreviewBlocked("source_module_provenance_mismatch")
    if any(loaded.get(m) != sha for m, sha in expected["fixture_module_blobs"].items()):
        raise PreviewBlocked("source_module_provenance_mismatch")
    snapshots = record.get("snapshot")
    if not isinstance(snapshots, dict):
        raise PreviewBlocked("fixture_record_incomplete")
    for table in TABLES:
        snapshot = snapshots.get(table)
        if not isinstance(snapshot, dict):
            raise PreviewBlocked("fixture_record_incomplete")
        columns = snapshot.get("columns")
        if not columns or any(not isinstance(c, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", c) for c in columns):
            raise PreviewBlocked("fixture_record_incomplete")
        names = ",".join('"' + c + '"' for c in columns)
        count = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
        if count != snapshot.get("count") or count > 100000:
            raise PreviewBlocked("fixture_snapshot_mismatch")
        rows = conn.execute(f'SELECT {names} FROM "{table}" ORDER BY rowid').fetchall()
        raw = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()
        if len(rows) != snapshot.get("count") or hashlib.sha256(raw).hexdigest() != snapshot.get("rows_sha256"):
            raise PreviewBlocked("fixture_snapshot_mismatch")
    return {"declared_version": version, "catalogued_source_ref": expected["source_ref"],
            "source_tree": expected["source_commit_tree"], "fixture_record_matches": True,
            "installed_origin_verified": False, "authority": "catalogued-source-fixture-only"}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PreviewBlocked("duplicate_provenance_fields")
        result[key] = value
    return result


def write_report(output, report):
    (output / "preview.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")

    def escape(value):
        return html.escape(str(value))

    rows = "".join(f"<tr><td>{escape(x['path'])}</td><td>{x['bytes']}</td><td>{escape(x['sha256'])}</td></tr>" for x in report["inventory"])
    body = ("<!doctype html><html lang='en'><meta charset='utf-8'><title>KOMI data import preview</title>"
            "<h1>Data import preview / ตรวจสำเนาข้อมูล</h1><p>Preview only — no database activated. ยังไม่เปิดใช้ฐานข้อมูล</p>"
            f"<p>Status: {escape(report['status'])}</p><p>Source: {escape(report.get('provenance', {}).get('declared_version', 'unverified'))}</p>"
            f"<p>Issues: {escape(', '.join(report['issues']))}</p><p>Review: {escape(', '.join(report['review_items']))}</p>"
            f"<p>Missing or changed files: {escape(', '.join(report['missing_or_changed_files']))}</p>"
            "<p>Installed origin and Collector drain are unproven. No usage totals are calculated.</p>"
            f"<table><tr><th>Data file</th><th>Bytes</th><th>SHA-256</th></tr>{rows}</table></html>")
    (output / "preview.html").write_text(body, encoding="utf8")


def preview_import(source_root, database, provenance, output, *, sanitized_copy=False, _inspect_snapshot=None, _consume_snapshot=None):
    """Retain metadata only. The input must be a disposable sanitized copy.

    A fixture record is an internally checked claim, never installed provenance,
    permission to import, proof of a final Collector commit or update approval.
    """
    from tools.db_recovery import _archive_entries, backup_database
    root, output = Path(source_root).absolute(), Path(output).absolute()
    if ".." in root.parts or ".." in output.parts:
        raise PreviewBlocked("path_outside_scope")
    ordinary(root, directory=True)
    database, provenance = relative_name(database), relative_name(provenance)
    if not sanitized_copy:
        raise PreviewBlocked("sanitized_disposable_copy_required")
    if output.is_relative_to(root) or root.is_relative_to(output) or output.exists():
        raise PreviewBlocked("new_separate_output_required")
    ordinary(output.parent, directory=True)
    output.mkdir(mode=0o700)
    report = {"format": 1, "status": "blocked", "issues": [], "review_items": [], "inventory": [],
              "missing_or_changed_files": [], "archive_references": [],
              "import_allowed": False, "database_activated": False, "collector_drain_proven": False,
              "latest_collector_commit_proven": False, "usage_totals": None,
              "snapshot_retained": False, "credentials_retained": False, "scope": "selected-db-sidecars-imported-archives-provenance"}
    report["excluded_scope"] = ["runtime-cache", "Collector tasks/services/configuration", "vault/credential files", "other source folders"]
    before = None
    try:
        before = inventory(root, database, provenance)
        report["inventory"] = [{"path": name, **{k: v for k, v in item.items() if k != "signature"}} for name, item in before.items()]
        report["file_count"] = len(before)
        report["total_bytes"] = sum(x["bytes"] for x in before.values())
        if database + "-journal" in before:
            raise PreviewBlocked("rollback_journal_requires_closed_copy")
        if before[provenance]["bytes"] > 1024 * 1024:
            raise PreviewBlocked("provenance_too_large")
        with (root / provenance).open("rb") as stream:
            encoded = stream.read(1024 * 1024 + 1)
        if len(encoded) > 1024 * 1024:
            raise PreviewBlocked("provenance_too_large")
        record = json.loads(encoded.decode("utf-8-sig"), object_pairs_hook=unique_object)
        if not isinstance(record, dict):
            raise PreviewBlocked("fixture_record_incomplete")
        with tempfile.TemporaryDirectory(prefix="komi-import-preview-") as temporary:
            raw = Path(temporary) / "raw"
            raw.mkdir(mode=0o700)
            data_prefix = Path(database).parent
            def copy_data(name, target):
                target.parent.mkdir(parents=True, exist_ok=True)
                if read_file(root / name, target) != before[name]:
                    raise PreviewBlocked("source_changed")
            copy_data(database, raw / "database.sqlite3")
            if database + "-wal" in before:
                copy_data(database + "-wal", raw / "database.sqlite3-wal")
            source = raw / "database.sqlite3"
            with closing(readonly(source)) as conn:
                credential_check(conn)
                report["provenance"] = provenance_check(conn, record)
                imported = record.get("imported_files")
                if not isinstance(imported, dict) or not imported:
                    raise PreviewBlocked("imported_inventory_provenance_missing")
                for name, expected in imported.items():
                    safe = relative_name(name)
                    if not safe.startswith("imported/") or not isinstance(expected, dict):
                        raise PreviewBlocked("path_outside_scope")
                    actual = before.get((data_prefix / safe).as_posix())
                    if actual is None or any(actual.get(k) != expected.get(k) for k in ("bytes", "sha256")):
                        report["missing_or_changed_files"].append((data_prefix / safe).as_posix())
                        continue
                    copy_data((data_prefix / safe).as_posix(), raw / safe)
                if report["missing_or_changed_files"]:
                    raise PreviewBlocked("imported_missing_or_changed")
                files = [name for name in before if Path(name).is_relative_to(data_prefix / "imported")]
                if len(files) != len(imported):
                    raise PreviewBlocked("unrecorded_imported_files")
                unresolved = 0
                for (name,) in conn.execute("SELECT file_name FROM readings"):
                    candidates = [p for p in files if Path(p).name == name]
                    if len(candidates) != 1:
                        unresolved += 1
                report["unresolved_imported_links"] = unresolved
                if unresolved:
                    report["review_items"].append("imported_row_links_ambiguous_or_missing")
            seen = set()
            for folder, name, digest in _archive_entries(source):
                name = relative_name(name)
                relative = (data_prefix / "archives" / folder / name).as_posix()
                key = unicodedata.normalize("NFC", relative).casefold()
                if key in seen:
                    raise PreviewBlocked("duplicate_archive_reference")
                seen.add(key)
                report["archive_references"].append({"path": relative, "sha256": digest})
                if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest) or before.get(relative, {}).get("sha256") != digest:
                    report["missing_or_changed_files"].append(relative)
                    raise PreviewBlocked("referenced_archive_missing_or_changed")
                copy_data(relative, raw / "archives" / folder / name)
            snapshot = Path(temporary) / "verified" / "snapshot.sqlite3"
            result = backup_database(source, snapshot)
            report["snapshot"] = {k: result[k] for k in ("sha256", "integrity", "user_version", "critical_counts", "archive_files")}
            report["wal_present"] = database + "-wal" in before
            report["wal_bytes"] = before.get(database + "-wal", {}).get("bytes", 0)
            report["snapshot_method"] = "SQLite backup from scratch DB and available WAL"
            if _inspect_snapshot is not None:
                with closing(readonly(snapshot)) as inspected:
                    report["inspection"] = _inspect_snapshot(inspected, snapshot)
            if _consume_snapshot is not None:
                # Built-in staging adapter only. No CLI-supplied code or path
                # callback; caller may retain copies, never modify this snapshot.
                _consume_snapshot(snapshot, raw, report)
            if _inspect_snapshot is not None or _consume_snapshot is not None:
                if read_file(snapshot)["sha256"] != result["sha256"]:
                    raise PreviewBlocked("inspection_changed_snapshot")
        report["status"] = "preview_complete"
        report["review_items"].extend(("installed_origin_unverified", "collector_drain_unproven", "no_usage_or_identity_inference"))
    except PreviewBlocked as error:
        report["issues"].append(str(error))
    except (OSError, ValueError, TypeError, KeyError, RecursionError, sqlite3.Error):
        report["issues"].append("copy_or_record_unavailable")
    finally:
        try:
            unchanged = before is not None and inventory(root, database, provenance) == before
        except (OSError, ValueError):
            unchanged = False
        report["source_unchanged"] = unchanged
        if not unchanged:
            report["status"] = "blocked"
            report["issues"].append("source_stability_unproven")
        if report["status"] != "preview_complete":
            report.pop("inspection", None)
        write_report(output, report)
    return report
