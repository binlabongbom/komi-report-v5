"""Build an inactive, separately owned staging package from a verified copy.

No schema definition, current DB/config, Collector or installed provenance is
changed. Only the fixed source-interpreter migration worker can write a copy.
"""

from __future__ import annotations

from collections import Counter
from contextlib import closing
from dataclasses import dataclass
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from services.history_preview import inventory_digest
from services.history_preview_model import CopySelection, checked_header
from services.import_preview import (
    PreviewBlocked,
    TABLES,
    credential_check,
    inventory,
    ordinary,
    preview_import,
    read_file,
    readonly,
    relative_name,
)
from tools.db_recovery import backup_database, inspect_database

PREFIX = ".komi-copy-stage-"
SOURCE = Path(__file__).resolve().parents[1]


def operation_lock(root, role="operation"):
    """Normal user-level lease outside the directory being published."""
    from PyQt6.QtCore import QLockFile

    path = root.with_name(root.name + "." + role + ".lock")
    if path.exists() or path.is_symlink():
        ordinary(path)
    lock = QLockFile(str(path))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        raise PreviewBlocked("staging_operation_busy")
    return lock


@dataclass(frozen=True)
class ImportPlan:
    source: CopySelection
    inventory_sha256: str
    snapshot_sha256: str
    source_state_sha256: str
    provenance: tuple[str, str, str]
    target_schema: int
    schema_definitions: tuple[str, str]
    review_items: tuple[str, ...]


def schema_contract():
    from migrations import CURRENT_SCHEMA_VERSION

    return CURRENT_SCHEMA_VERSION, tuple(
        hashlib.sha256((SOURCE / name).read_bytes()).hexdigest() for name in ("database.py", "migrations.py")
    )


def source_state(source):
    return inventory_digest(
        inventory(Path(source.root).absolute(), relative_name(source.database), relative_name(source.provenance))
    )


def review_copy(source: CopySelection, *, acknowledged=False):
    """Return the same admission plan plus native-UI inspection metadata.

    A blocked preview can expose its checked inventory/issues, never a plan.
    No manifest is reinterpreted by the UI, and no migration is run here.
    """
    if acknowledged is not True:
        raise PreviewBlocked("sanitized_disposable_copy_required")
    before = source_state(source)
    with TemporaryDirectory(prefix="komi-stage-review-") as temp:
        report = preview_import(
            source.root, source.database, source.provenance, Path(temp) / "preview", sanitized_copy=acknowledged
        )
    if before != source_state(source):
        raise PreviewBlocked("source_changed")
    try:
        provenance = checked_header(report)
    except PreviewBlocked:
        return None, report
    version, definitions = schema_contract()
    plan = ImportPlan(
        source,
        inventory_digest(report["inventory"]),
        report["snapshot"]["sha256"],
        before,
        provenance,
        version,
        definitions,
        tuple(report["review_items"]),
    )
    return plan, report


def preview_copy(source: CopySelection, *, acknowledged=False):
    plan, report = review_copy(source, acknowledged=acknowledged)
    if plan is None:
        checked_header(report)  # Preserve the existing fail-closed CLI contract.
        raise PreviewBlocked("invalid_preview_model")
    return plan


def validate_staging_destination(plan: ImportPlan, destination):
    """Read-only preflight for a user-selected new folder; stage rechecks it."""
    return _new_destination(destination, (plan.source.root,))


def plan_record(plan):
    return {
        "status": "copy_reviewed",
        "source_version": plan.provenance[0],
        "source_ref": plan.provenance[1],
        "source_tree": plan.provenance[2],
        "inventory_sha256": plan.inventory_sha256,
        "snapshot_sha256": plan.snapshot_sha256,
        "source_state_sha256": plan.source_state_sha256,
        "target_schema": plan.target_schema,
        "schema_definitions": plan.schema_definitions,
        "schema_contract_sha256": inventory_digest([plan.target_schema, plan.schema_definitions]),
        "review_items": plan.review_items,
        "installed_origin_verified": False,
        "activation_allowed": False,
        "history_apply_allowed": False,
        "scope": "catalogued_source_fixture_to_new_inactive_staging_only",
    }


def _same_source(plan, report):
    if (
        checked_header(report) != plan.provenance
        or inventory_digest(report["inventory"]) != plan.inventory_sha256
        or report["snapshot"]["sha256"] != plan.snapshot_sha256
        or source_state(plan.source) != plan.source_state_sha256
    ):
        raise PreviewBlocked("source_changed_since_review")


def _write_json(path, value):
    with path.open("x", encoding="utf8") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())


def _json(path, limit=32 * 1024 * 1024):
    ordinary(path)
    if path.stat().st_size > limit:
        raise PreviewBlocked("stage_metadata_limit")
    from services.import_preview import unique_object

    return json.loads(path.read_text(encoding="utf8"), object_pairs_hook=unique_object)


def _scalar(value):
    return (
        {"blob_sha256": hashlib.sha256(value).hexdigest(), "bytes": len(value)} if isinstance(value, bytes) else value
    )


def projection(path, reference=None):
    result = {}
    with closing(readonly(path)) as conn:
        tables = (
            list(reference)
            if reference is not None
            else [
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                )
            ]
        )
        for table in tables:
            if not re.fullmatch("[A-Za-z_][A-Za-z0-9_]*", table):
                raise PreviewBlocked("unsupported_database_object")
            columns = (
                reference[table]["columns"]
                if reference is not None
                else [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]
            )
            if not columns or any(not re.fullmatch("[A-Za-z_][A-Za-z0-9_]*", c) for c in columns):
                raise PreviewBlocked("retention_unverified")
            names = ",".join('"' + c + '"' for c in columns)
            rows = conn.execute(f'SELECT {names} FROM "{table}" ORDER BY rowid LIMIT 100001').fetchall()
            if len(rows) > 100000:
                raise PreviewBlocked("stage_row_limit")
            encoded = [
                json.dumps(
                    [_scalar(v) for v in row], ensure_ascii=False, separators=(",", ":"), allow_nan=False
                ).encode()
                for row in rows
            ]
            result[table] = {
                "columns": columns,
                "count": len(rows),
                "rows_sha256": hashlib.sha256(b"\n".join(encoded)).hexdigest(),
                "row_hashes": dict(Counter(hashlib.sha256(r).hexdigest() for r in encoded)),
            }
    return result


def verify_retention(before, after):
    for table, old in before.items():
        new = after.get(table)
        if not new or any(new["row_hashes"].get(key, 0) < count for key, count in old["row_hashes"].items()):
            raise PreviewBlocked("source_rows_not_preserved")
        if table in TABLES and (new["count"], new["rows_sha256"]) != (old["count"], old["rows_sha256"]):
            raise PreviewBlocked("source_rows_not_preserved")


def _copy_file(source, target, expected=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    actual = read_file(source, target)
    if expected and any(actual[k] != expected[k] for k in ("sha256", "bytes")):
        raise PreviewBlocked("copied_file_changed")
    with target.open("ab") as stream:
        stream.flush()
        os.fsync(stream.fileno())
    return actual


def _new_destination(destination, protected=()):
    destination = Path(destination).absolute()
    if ".." in destination.parts or destination.name.startswith(PREFIX):
        raise PreviewBlocked("invalid_staging_destination")
    relative_name(destination.name)
    ordinary(destination.parent, directory=True)
    if destination.exists() or destination.is_symlink():
        raise PreviewBlocked("staging_destination_exists")
    from database import get_db_path

    active = Path(get_db_path()).resolve()
    for root in (active.parent, *protected):
        root = Path(root).resolve()
        if destination.is_relative_to(root) or root.is_relative_to(destination):
            raise PreviewBlocked("staging_destination_overlaps_protected_data")
    return destination


def publish_new_directory(source, destination):
    """Atomic no-replace publication; no unsafe rename fallback on POSIX."""
    if os.name == "nt":
        os.rename(source, destination)  # Windows refuses even an existing empty destination.
    elif sys.platform.startswith("linux"):
        library = ctypes.CDLL(None, use_errno=True)
        function = getattr(library, "renameat2", None)
        if function is None:
            raise PreviewBlocked("exclusive_publication_unavailable")
        function.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        function.restype = ctypes.c_int
        if function(-100, os.fsencode(source), -100, os.fsencode(destination), 1):
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
    else:
        raise PreviewBlocked("exclusive_publication_unavailable")


def _worker_environment(work):
    # Keep platform/interpreter paths only, never inherited application secrets.
    allowed = {
        "PATH",
        "SYSTEMROOT",
        "WINDIR",
        "PATHEXT",
        "TEMP",
        "TMP",
        "HOME",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "LANG",
        "LC_ALL",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env.update(
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
        QT_QPA_PLATFORM="offscreen",
        KOMI_V53_APP_HOME=str(work / "runtime"),
        KOMI_V53_DB_PATH=str(work / "data/database.sqlite3"),
        KOMI_V53_RUNTIME_CONFIG=str(work / "runtime/absent.toml"),
        KOMI_V53_LOG_DIR=str(work / "runtime/logs"),
        KOMI_DISCOVERY_DISABLED="1",
        KOMI_V46_DATABASE=str(work / "runtime/absent-legacy.sqlite3"),
    )
    return env


def _upgrade(work):
    if getattr(sys, "frozen", False):
        raise PreviewBlocked("source_migration_runner_unavailable")
    result = subprocess.run(
        [sys.executable, "-I", str(SOURCE / "tools/copy_import_worker.py"), str(work)],
        cwd=work,
        env=_worker_environment(work),
        capture_output=True,
        text=True,
        encoding="utf8",
        errors="replace",
        timeout=180,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise PreviewBlocked("staging_upgrade_failed")


def seal_database(path):
    """Checkpoint only an owned, inactive copy before inventory/sealing.

    A WAL-mode header allows even read-only SQLite access to change SHM. Use
    SQLite itself to close that mode after the migration child has exited.
    Never call this on the selected source or an application's effective DB.
    """
    ordinary(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as conn:
        if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] != 0:
            raise PreviewBlocked("staging_checkpoint_busy")
        if conn.execute("PRAGMA journal_mode=DELETE").fetchone()[0].lower() != "delete":
            raise PreviewBlocked("staging_journal_unsealed")
    if any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm")):
        raise PreviewBlocked("staging_journal_unsealed")


def file_inventory(root):
    result = {}
    for directory, dirs, files in os.walk(root, followlinks=False):
        ordinary(Path(directory), directory=True)
        for name in dirs:
            ordinary(Path(directory) / name, directory=True)
        for name in files:
            path = Path(directory) / name
            relative = relative_name(path.relative_to(root).as_posix())
            if relative in {"receipt.json", "owner.json"}:
                continue
            data = read_file(path)
            result[relative] = {k: data[k] for k in ("bytes", "sha256")}
            if len(result) > 20000:
                raise PreviewBlocked("stage_file_limit")
    return result


def stage_copy(plan: ImportPlan, destination, *, confirmed=False):
    if confirmed is not True:
        raise PreviewBlocked("new_staging_confirmation_required")
    destination = _new_destination(destination, (plan.source.root,))
    if schema_contract() != (plan.target_schema, plan.schema_definitions):
        raise PreviewBlocked("schema_contract_changed")
    if source_state(plan.source) != plan.source_state_sha256:
        raise PreviewBlocked("source_changed_since_review")
    nonce = uuid4().hex
    work = destination.parent / (PREFIX + nonce)
    work.mkdir(mode=0o700)
    identity = work.stat().st_dev, work.stat().st_ino
    lease = None
    try:
        lease = operation_lock(work)
        _write_json(
            work / "owner.json",
            {
                "kind": "komi_inactive_copy_staging",
                "nonce": nonce,
                "state": "preparing",
                "source_root": str(Path(plan.source.root).absolute()),
            },
        )

        def retain(snapshot, raw, report):
            backup_database(snapshot, work / "recovery/source.sqlite3")
            backup_database(snapshot, work / "data/database.sqlite3")
            _write_json(work / "source-projection.json", projection(snapshot))
            for path in sorted((raw / "imported").rglob("*")):
                if path.is_file():
                    _copy_file(path, work / "data/imported" / path.relative_to(raw / "imported"))

        with TemporaryDirectory(prefix="komi-copy-stage-check-") as temp:
            report = preview_import(
                plan.source.root,
                plan.source.database,
                plan.source.provenance,
                Path(temp) / "preview",
                sanitized_copy=True,
                _consume_snapshot=retain,
            )
        _same_source(plan, report)
        _write_json(
            work / "upgrade-request.json",
            {
                "kind": "fixed_copy_upgrade",
                "database_sha256": hashlib.sha256((work / "data/database.sqlite3").read_bytes()).hexdigest(),
                "nonce": nonce,
                "target_schema": plan.target_schema,
                "schema_definitions": plan.schema_definitions,
            },
        )
        _upgrade(work)
        seal_database(work / "data/database.sqlite3")
        seal_database(work / "recovery/source.sqlite3")
        before = _json(work / "source-projection.json")
        after = projection(work / "data/database.sqlite3", before)
        verify_retention(before, after)
        optional_review = (
            ["raw_counter_history_missing_no_reconstruction"]
            if not before["daily_raw_counter_records"]["count"]
            else []
        )
        archive_prefix = (Path(plan.source.database).parent / "archives").as_posix() + "/"
        referenced = {item["path"] for item in report["archive_references"]}
        inventory_only = [
            item["path"]
            for item in report["inventory"]
            if item["path"].startswith(archive_prefix) and item["path"] not in referenced
        ]
        if inventory_only:
            optional_review.append("unreferenced_archives_inventory_only")
        with closing(readonly(work / "data/database.sqlite3")) as conn:
            credential_check(conn)
        inspection = inspect_database(work / "data/database.sqlite3")
        if inspection["user_version"] != plan.target_schema:
            raise PreviewBlocked("staging_schema_unverified")
        _write_json(
            work / "source-inventory.json",
            {
                "files": report["inventory"],
                "referenced_archives": report["archive_references"],
                "inventory_only_unreferenced_archives": inventory_only,
                "unresolved_imported_links": report.get("unresolved_imported_links"),
                "review_items": report["review_items"] + optional_review,
            },
        )
        retained = file_inventory(work)
        receipt = {
            "format": 1,
            "kind": "komi_inactive_copy_staging",
            "nonce": nonce,
            "status": "staged_ready",
            **{k: v for k, v in plan_record(plan).items() if k != "status"},
            "files": retained,
            "source_schema": report["snapshot"]["user_version"],
            "target_schema": inspection["user_version"],
            "source_unchanged": True,
            "database_activated": False,
            "collector_started": False,
            "credentials_retained": False,
            "business_completeness_proven": False,
            "unresolved_imported_links": report.get("unresolved_imported_links"),
            "excluded_scope": report["excluded_scope"],
            "all_original_rows_retained": True,
        }
        receipt["review_items"] = list(receipt["review_items"]) + optional_review
        _write_json(work / "receipt.json", receipt)
        inspect_staging(work, allow_pending=True)
        with TemporaryDirectory(prefix="komi-copy-stage-final-check-") as temp:
            final = preview_import(
                plan.source.root,
                plan.source.database,
                plan.source.provenance,
                Path(temp) / "preview",
                sanitized_copy=True,
            )
        _same_source(plan, final)
        if schema_contract() != (plan.target_schema, plan.schema_definitions):
            raise PreviewBlocked("schema_contract_changed")
        if file_inventory(work) != retained:
            raise PreviewBlocked("staging_changed_before_publish")
        _new_destination(destination, (plan.source.root,))
        if source_state(plan.source) != plan.source_state_sha256:
            raise PreviewBlocked("source_changed_since_review")
        publish_new_directory(work, destination)
        return receipt
    finally:
        try:
            if work.exists() and not work.is_symlink() and (work.stat().st_dev, work.stat().st_ino) == identity:
                shutil.rmtree(work)
        finally:
            if lease is not None:
                lease.unlock()


def inspect_staging(root, *, allow_pending=False):
    root = Path(root).absolute()
    ordinary(root, directory=True)
    if root.name.startswith(PREFIX) and not allow_pending:
        raise PreviewBlocked("staging_not_published")
    receipt = _json(root / "receipt.json")
    owner = _json(root / "owner.json", 65536)
    if type(receipt) is not dict or type(owner) is not dict:
        raise PreviewBlocked("staging_integrity_unverified")
    if (
        owner.get("kind") != "komi_inactive_copy_staging"
        or receipt.get("format") != 1
        or type(receipt.get("target_schema")) is not int
        or type(receipt.get("source_schema")) is not int
        or type(receipt.get("files")) is not dict
        or receipt.get("all_original_rows_retained") is not True
        or receipt.get("source_unchanged") is not True
        or receipt.get("installed_origin_verified") is not False
        or receipt.get("credentials_retained") is not False
        or receipt.get("business_completeness_proven") is not False
        or receipt.get("kind") not in {"komi_inactive_copy_staging", "komi_inactive_source_recovery"}
        or receipt.get("status") != "staged_ready"
        or not re.fullmatch("[0-9a-f]{32}", str(receipt.get("nonce", "")))
        or receipt.get("nonce") != owner.get("nonce")
        or receipt.get("database_activated") is not False
        or receipt.get("activation_allowed") is not False
        or receipt.get("collector_started") is not False
        or receipt.get("history_apply_allowed") is not False
        or receipt.get("files") != file_inventory(root)
    ):
        raise PreviewBlocked("staging_integrity_unverified")
    _owner_source_root(owner)
    data = inspect_database(root / "data/database.sqlite3")
    old = inspect_database(root / "recovery/source.sqlite3")
    if data["user_version"] != receipt["target_schema"] or old["user_version"] != receipt["source_schema"]:
        raise PreviewBlocked("staging_schema_unverified")
    for path in (root / "data/database.sqlite3", root / "recovery/source.sqlite3"):
        with closing(readonly(path)) as conn:
            credential_check(conn)
    return receipt


def _owner_source_root(owner, field="source_root"):
    # This local path is a deny-only protection boundary. Never read, execute,
    # restore or discover content by following a path from metadata.
    value = owner.get(field)
    if not isinstance(value, str) or not Path(value).is_absolute() or ".." in Path(value).parts:
        raise PreviewBlocked("pending_ownership_unverified")
    return Path(value).resolve()


def inspect_pending(root):
    """Inspect an owned interrupted workspace. Never auto-resume its writes."""
    root = Path(root).absolute()
    ordinary(root, directory=True)
    owner = _json(root / "owner.json", 65536)
    if (
        type(owner) is not dict
        or owner.get("kind") != "komi_inactive_copy_staging"
        or not re.fullmatch("[0-9a-f]{32}", str(owner.get("nonce", "")))
        or root.name != PREFIX + owner["nonce"]
    ):
        raise PreviewBlocked("pending_ownership_unverified")
    from database import get_db_path

    protected = [Path(get_db_path()).resolve().parent, _owner_source_root(owner)]
    if "original_source_root" in owner:
        protected.append(_owner_source_root(owner, "original_source_root"))
    if any(root.is_relative_to(p) or p.is_relative_to(root) for p in protected):
        raise PreviewBlocked("staging_destination_overlaps_protected_data")
    names = {"owner.json", "receipt.json", "source-projection.json", "source-inventory.json", "upgrade-request.json"}
    files = []
    for directory, dirs, leaves in os.walk(root, followlinks=False):
        ordinary(Path(directory), directory=True)
        for name in dirs:
            ordinary(Path(directory) / name, directory=True)
        for name in leaves:
            path = Path(directory) / name
            ordinary(path)
            relative = relative_name(path.relative_to(root).as_posix())
            if "/" not in relative and relative not in names:
                raise PreviewBlocked("unexpected_pending_file")
            if "/" in relative and relative.split("/")[0] not in {"data", "recovery", "runtime"}:
                raise PreviewBlocked("unexpected_pending_file")
            files.append(relative)
            if len(files) > 20000:
                raise PreviewBlocked("stage_file_limit")
    return {
        "status": "interrupted_staging",
        "nonce": owner["nonce"],
        "files": files,
        "resume_allowed": False,
        "discard_owned_allowed": True,
        "discard_requires_inactive_operation_and_worker": True,
        "database_activated": False,
    }


def discard_pending(root, *, confirmed=False):
    if confirmed is not True:
        raise PreviewBlocked("pending_discard_confirmation_required")
    state = inspect_pending(root)
    root = Path(root).absolute()
    identity = root.stat().st_dev, root.stat().st_ino
    if inspect_pending(root)["nonce"] != state["nonce"] or (root.stat().st_dev, root.stat().st_ino) != identity:
        raise PreviewBlocked("pending_ownership_unverified")
    lease = operation_lock(root)
    worker = None
    try:
        worker = operation_lock(root, "worker")
        inspect_pending(root)
        if (root.stat().st_dev, root.stat().st_ino) != identity:
            raise PreviewBlocked("pending_ownership_unverified")
        shutil.rmtree(root)
    finally:
        if worker is not None:
            worker.unlock()
        lease.unlock()
    return {"status": "owned_pending_discarded", "database_activated": False, "source_restored_or_changed": False}


def recover_source_copy(staged, destination, *, confirmed=False):
    """Restore the retained old snapshot only into another new inactive folder."""
    if confirmed is not True:
        raise PreviewBlocked("new_staging_confirmation_required")
    staged = Path(staged).absolute()
    receipt = inspect_staging(staged)
    stage_state = file_inventory(staged)
    receipt_digest = read_file(staged / "receipt.json")["sha256"]
    owner = _json(staged / "owner.json", 65536)
    source_root = _owner_source_root(owner)
    # A recovered copy's source_root is its immediate input package. Preserve
    # the original selected source as a separate deny-only boundary, too.
    # Older recovered packages did not retain it; do not guess from filesystem
    # paths or follow another package's metadata to reconstruct that evidence.
    if receipt["kind"] == "komi_inactive_source_recovery":
        if "original_source_root" not in owner:
            raise PreviewBlocked("recovery_original_source_boundary_unverified")
        original_source = _owner_source_root(owner, "original_source_root")
    else:
        original_source = source_root
    destination = _new_destination(destination, (staged, source_root, original_source))
    nonce = uuid4().hex
    work = destination.parent / (PREFIX + nonce)
    work.mkdir(mode=0o700)
    identity = work.stat().st_dev, work.stat().st_ino
    lease = None
    try:
        lease = operation_lock(work)
        _write_json(
            work / "owner.json",
            {"kind": "komi_inactive_copy_staging", "nonce": nonce, "state": "preparing",
             "source_root": str(staged), "original_source_root": str(original_source)},
        )
        backup_database(staged / "recovery/source.sqlite3", work / "data/database.sqlite3")
        backup_database(staged / "recovery/source.sqlite3", work / "recovery/source.sqlite3")
        seal_database(work / "data/database.sqlite3")
        seal_database(work / "recovery/source.sqlite3")
        for relative, expected in receipt["files"].items():
            if relative.startswith("data/imported/"):
                _copy_file(staged / relative, work / relative, expected)
        for name in ("source-projection.json", "source-inventory.json"):
            _copy_file(staged / name, work / name, receipt["files"][name])
        before = _json(work / "source-projection.json")
        restored = projection(work / "data/database.sqlite3", before)
        if restored != before:
            raise PreviewBlocked("recovered_source_rows_unverified")
        retained = file_inventory(work)
        recovered = {
            **receipt,
            "kind": "komi_inactive_source_recovery",
            "nonce": nonce,
            "files": retained,
            "target_schema": receipt["source_schema"],
            "recovered_from_receipt_sha256": receipt_digest,
            "schema_upgrade_performed": False,
        }
        _write_json(work / "receipt.json", recovered)
        inspect_staging(work, allow_pending=True)
        if file_inventory(staged) != stage_state or read_file(staged / "receipt.json")["sha256"] != receipt_digest:
            raise PreviewBlocked("staged_source_changed_during_recovery")
        _new_destination(destination, (staged, source_root, original_source))
        publish_new_directory(work, destination)
        return recovered
    finally:
        try:
            if work.exists() and not work.is_symlink() and (work.stat().st_dev, work.stat().st_ino) == identity:
                shutil.rmtree(work)
        finally:
            if lease is not None:
                lease.unlock()
