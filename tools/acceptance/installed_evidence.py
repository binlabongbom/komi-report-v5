"""Private local inventory/backup for operator review; never provenance admission.

Original SQLite is never connected. Source reads are binary only; WAL replay,
credential checks and the existing backup helper operate on owned scratch copies.
Only the redacted summary goes to stdout. Private payload/manifest stay local.
"""

from contextlib import closing
from datetime import datetime, timezone
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import struct
import sys
import tempfile
import tomllib
import unicodedata

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "source"))
from services.import_preview import (
    PreviewBlocked,
    ordinary,
    read_file,
    inventory,
    relative_name,
    readonly,
    credential_check,
    unique_object,
    SENSITIVE,
)
from services.copy_import import (
    _new_destination,
    publish_new_directory,
    seal_database,
    _copy_file,
)
from tools.db_recovery import _archive_entries, backup_database, inspect_database

FORMATS = {
    "operator": "komi.installed.inventory.v1",
    "synthetic": "komi.synthetic.installed-lab.v1",
}
VERSIONS = ("5.2.4", "5.2.12", "5.2.16", "5.2.17")


def plain(path, *, directory=False):
    path = Path(path).absolute()
    if ".." in path.parts or str(path).startswith(("\\\\", "//")):
        raise PreviewBlocked("local_plain_path_required")
    info = ordinary(path, directory=directory)
    for p in (path, *path.parents):
        if (
            getattr(p.lstat(), "st_file_attributes", 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise PreviewBlocked("reparse_path_refused")
    if os.name == "nt":
        if ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) != 3:
            raise PreviewBlocked("fixed_local_drive_required")
    return info


def sha(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def source_inventory(root, database, config):
    plain(root, directory=True)
    for folder in (
        (root / database).parent / "imported",
        (root / database).parent / "archives",
    ):
        if folder.exists() or folder.is_symlink():
            plain(folder, directory=True)
            for directory, dirs, files in os.walk(folder, followlinks=False):
                for name in dirs:
                    plain(Path(directory) / name, directory=True)
                for name in files:
                    plain(Path(directory) / name)
    found = inventory(root, database, config)
    for name in found:
        plain(root / name)
    return found


def configured_location(root, config, selected, expected=None):
    path = root / config
    plain(path)
    if path.stat().st_size > 65536:
        raise PreviewBlocked("config_limit_exceeded")
    data = tomllib.loads(path.read_text(encoding="utf8"))

    def sensitive(value):
        if isinstance(value, list):
            return any(sensitive(v) for v in value)
        return isinstance(value, dict) and any(
            SENSITIVE.search(str(k)) or sensitive(v) for k, v in value.items()
        )

    if sensitive(data):
        raise PreviewBlocked("config_sensitive_fields_refused")
    runtime = data.get("runtime")
    if (
        set(data) != {"runtime"}
        or type(runtime) is not dict
        or set(runtime) - {"db_path", "app_home", "log_dir", "api_host", "api_port"}
    ):
        raise PreviewBlocked("config_unreviewed_fields")
    if any(
        (type(v) is not int or not 1 <= v <= 65535)
        if k == "api_port"
        else not isinstance(v, str)
        for k, v in runtime.items()
    ):
        raise PreviewBlocked("config_unreviewed_value_types")
    location = runtime.get("db_path")
    if (
        not isinstance(location, str)
        or not Path(location).is_absolute()
        or ".." in Path(location).parts
    ):
        raise PreviewBlocked("configured_database_location_unverified")
    destination = Path(expected).absolute() if expected else selected
    if os.path.normcase(str(Path(location).absolute())) != os.path.normcase(
        str(destination)
    ):
        raise PreviewBlocked("configured_database_selection_mismatch")
    return {
        "config_retained": False,
        "configured_location_matches_selection": expected is None,
        "copy_location_mapping_operator_asserted": expected is not None,
        "process_environment_override_verified": False,
        "installed_location_verified": False,
    }


def file_version(path):
    """Read fixed PE version resources only; never load/execute the selected file."""
    if os.name != "nt":
        return None
    api = ctypes.WinDLL("version.dll", winmode=0x00000800, use_last_error=True)
    api.GetFileVersionInfoSizeW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    api.GetFileVersionInfoSizeW.restype = ctypes.c_uint32
    api.GetFileVersionInfoW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
    ]
    api.GetFileVersionInfoW.restype = ctypes.c_int
    api.VerQueryValueW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_uint),
    ]
    api.VerQueryValueW.restype = ctypes.c_int
    dummy = ctypes.c_uint32()
    size = api.GetFileVersionInfoSizeW(str(path), ctypes.byref(dummy))
    if not 52 <= size <= 1024 * 1024:
        return None
    block = ctypes.create_string_buffer(size)
    if not api.GetFileVersionInfoW(str(path), 0, size, block):
        return None
    address, length = ctypes.c_void_p(), ctypes.c_uint()
    if (
        not api.VerQueryValueW(block, "\\", ctypes.byref(address), ctypes.byref(length))
        or length.value < 52
    ):
        return None
    values = struct.unpack("<13I", ctypes.string_at(address.value, 52))
    if values[0] != 0xFEEF04BD:
        return None
    high, low = values[2:4]
    return ".".join(map(str, (high >> 16, high & 65535, low >> 16, low & 65535)))


def artifact(path, role):
    path = Path(path).absolute()
    plain(path)
    before = read_file(path)
    version = file_version(path)
    if read_file(path) != before:
        raise PreviewBlocked("artifact_changed")
    catalog = json.loads(
        (ROOT / "source/services/upgrade_baseline_catalog.json").read_text()
    )
    matches = []
    for v, record in catalog["versions"].items():
        for item in record.get("installer_assets", []):
            if (
                item.get("digest") == "sha256:" + before["sha256"]
                and item.get("bytes") == before["bytes"]
            ):
                matches.append(
                    {
                        "version": v,
                        "evidence": "catalogued_release_asset_metadata",
                        "asset_id": item["id"],
                    }
                )
        old = record.get("documented_unsigned_artifact", {})
        if (
            old.get("sha256") == before["sha256"]
            and old.get("bytes") == before["bytes"]
        ):
            matches.append({"version": v, "evidence": "historical_build_record_only"})
    return {
        "role": role,
        "bytes": before["bytes"],
        "sha256": before["sha256"],
        "file_version_claim": version,
        "catalogue_matches": matches,
        "authenticity_verified": False,
        "executed": False,
    }


def validate_wal(path):
    """Refuse incomplete/corrupt closed WAL copies instead of silently losing frames."""
    if not path.exists() or path.stat().st_size == 0:
        return {"present": path.exists(), "validated_frames": 0, "commit_frames": 0}

    def checksum(raw, state):
        a, b = state
        words = struct.unpack(endian + str(len(raw) // 4) + "I", raw)
        for i in range(0, len(words), 2):
            a = (a + words[i] + b) & 0xFFFFFFFF
            b = (b + words[i + 1] + a) & 0xFFFFFFFF
        return a, b

    with path.open("rb") as f:
        header = f.read(32)
        if len(header) != 32:
            raise PreviewBlocked("wal_incomplete_or_invalid")
        magic, version, page_size = struct.unpack(">3I", header[:12])
        if (
            magic not in (0x377F0682, 0x377F0683)
            or version != 3007000
            or page_size not in {2**n for n in range(9, 17)}
        ):
            raise PreviewBlocked("wal_incomplete_or_invalid")
        endian = "<" if magic == 0x377F0682 else ">"
        state = checksum(header[:24], (0, 0))
        if state != struct.unpack(">2I", header[24:]):
            raise PreviewBlocked("wal_checksum_invalid")
        count = commits = 0
        while frame := f.read(24 + page_size):
            if (
                len(frame) != 24 + page_size
                or frame[8:16] != header[16:24]
                or struct.unpack(">I", frame[:4])[0] == 0
            ):
                raise PreviewBlocked("wal_incomplete_or_invalid")
            state = checksum(frame[:8] + frame[24:], state)
            if state != struct.unpack(">2I", frame[16:24]):
                raise PreviewBlocked("wal_checksum_invalid")
            count += 1
            commits += int(struct.unpack(">I", frame[4:8])[0] != 0)
    return {"present": True, "validated_frames": count, "commit_frames": commits}


def summary(mode):
    return {
        "format": FORMATS[mode],
        "mode": mode,
        "status": "blocked",
        "issues": [],
        "installed_origin_verified": False,
        "version_verified": False,
        "import_allowed": False,
        "activation_allowed": False,
        "collector_drain_proven": False,
        "latest_commit_proven": False,
        "backup_created": False,
        "review_required": [
            "installed_executable_package_chain",
            "trusted_release_or_build_approval",
            "configured_location_and_environment",
            "writer_drain_and_latest_snapshot",
            "private_storage_acl_and_sanitization",
        ],
    }


def collect(
    root,
    database,
    config,
    *,
    mode,
    declared_version,
    executable=None,
    package=None,
    configured_database=None,
    output=None,
    prepared_copy=False,
    private_output=False,
):
    result = summary(mode)
    work = None
    try:
        root = Path(root).absolute()
        database, config = relative_name(database), relative_name(config)
        if declared_version not in VERSIONS:
            raise PreviewBlocked("unsupported_declared_version")
        if not prepared_copy:
            raise PreviewBlocked("authorized_prepared_copy_required")
        before = source_inventory(root, database, config)
        location = configured_location(
            root, config, root / database, configured_database
        )
        artifacts = [
            artifact(p, role)
            for p, role in (
                (executable, "installed_executable"),
                (package, "operator_package"),
            )
            if p
        ]
        result.update(
            declared_version=declared_version,
            location=location,
            artifacts=artifacts,
            source_file_count=len(before),
            source_bytes=sum(x["bytes"] for x in before.values()),
            source_inventory_sha256=sha(before),
        )
        if output is not None:
            if not private_output:
                raise PreviewBlocked(
                    "private_local_destination_acknowledgement_required"
                )
            output = _new_destination(
                output,
                (
                    root,
                    ROOT,
                    *[Path(p).absolute().parent for p in (executable, package) if p],
                ),
            )
            plain(output.parent, directory=True)
            work = Path(
                tempfile.mkdtemp(prefix=".installed-evidence-", dir=output.parent)
            )
        with tempfile.TemporaryDirectory(prefix="komi-installed-scratch-") as temporary:
            scratch = Path(temporary)
            raw = scratch / "raw"
            raw.mkdir()

            def copy(name, dest):
                dest.parent.mkdir(parents=True, exist_ok=True)
                if read_file(root / name, dest) != before[name]:
                    raise PreviewBlocked("source_changed")

            copy(database, raw / "database.sqlite3")
            if database + "-journal" in before:
                raise PreviewBlocked("rollback_journal_requires_closed_copy")
            if database + "-wal" in before:
                copy(database + "-wal", raw / "database.sqlite3-wal")
            wal = validate_wal(raw / "database.sqlite3-wal")
            with closing(readonly(raw / "database.sqlite3")) as conn:
                credential_check(conn)
                trigger_count = conn.execute(
                    "SELECT COUNT(*) FROM sqlite_master WHERE type='trigger'"
                ).fetchone()[0]
                if conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0] > 100000:
                    raise PreviewBlocked("reading_inventory_limit_exceeded")
                schema = conn.execute("PRAGMA user_version").fetchone()[0]
                names = [r[0] for r in conn.execute("SELECT file_name FROM readings")]
            prefix = Path(database).parent
            imported = [
                n for n in before if Path(n).is_relative_to(prefix / "imported")
            ]
            unresolved = sum(
                sum(Path(p).name == name for p in imported) != 1 for name in names
            )
            refs, seen = [], set()
            for folder, name, expected in _archive_entries(raw / "database.sqlite3"):
                name = relative_name(name)
                relative = (prefix / "archives" / folder / name).as_posix()
                key = unicodedata.normalize("NFC", relative).casefold()
                if key in seen:
                    raise PreviewBlocked("duplicate_archive_reference")
                seen.add(key)
                if (
                    not isinstance(expected, str)
                    or not re.fullmatch("[a-f0-9]{64}", expected)
                    or before.get(relative, {}).get("sha256") != expected
                ):
                    raise PreviewBlocked("referenced_archive_missing_or_changed")
                refs.append(relative)
                copy(relative, raw / "archives" / folder / name)
            for name in imported:
                copy(
                    name, raw / "imported" / Path(name).relative_to(prefix / "imported")
                )
            verified = scratch / "verified" / "database.sqlite3"
            backup_database(raw / "database.sqlite3", verified)
            seal_database(
                verified
            )  # Existing helper; only the owned snapshot changes journal mode.
            checked = inspect_database(verified)
            result.update(
                schema_version=schema,
                database_trigger_count=trigger_count,
                schema_is_product_version=False,
                wal=wal,
                snapshot={
                    k: checked[k]
                    for k in ("sha256", "integrity", "critical_counts", "archive_files")
                },
                imported_files=len(imported),
                referenced_archives=len(refs),
                unresolved_imported_links=unresolved,
                unreferenced_archives=sum(
                    Path(n).is_relative_to(prefix / "archives") and n not in refs
                    for n in before
                ),
            )
            if unresolved:
                result["review_required"].append("imported_names_ambiguous_or_missing")
            if not artifacts:
                result["review_required"].append(
                    "executable_and_package_evidence_missing"
                )
            if source_inventory(root, database, config) != before:
                raise PreviewBlocked("source_changed")
            if artifacts != [
                artifact(p, role)
                for p, role in (
                    (executable, "installed_executable"),
                    (package, "operator_package"),
                )
                if p
            ]:
                raise PreviewBlocked("artifact_changed")
            result.update(status="inventory_hold", source_unchanged=True)
            if work:
                payload = work / "payload"
                payload.mkdir()
                _copy_file(verified, payload / "database.sqlite3", read_file(verified))
                if (verified.parent / "archives").exists():
                    shutil.copytree(verified.parent / "archives", payload / "archives")
                if (raw / "imported").exists():
                    shutil.copytree(raw / "imported", payload / "imported")
                files = payload_inventory(work)
                private = {
                    "format": FORMATS[mode],
                    "mode": mode,
                    "summary": {**result, "backup_created": True},
                    "source_inventory": before,
                    "retained_files": files,
                    "source_database_relative": database,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
                (work / "private-manifest.json").write_text(
                    json.dumps(private, ensure_ascii=True, indent=2), encoding="utf8"
                )
                # Final source/artifact recheck just before no-replace publication.
                if source_inventory(root, database, config) != before:
                    raise PreviewBlocked("source_changed")
                verify(work, mode=mode)
                if artifacts != [
                    artifact(p, role)
                    for p, role in (
                        (executable, "installed_executable"),
                        (package, "operator_package"),
                    )
                    if p
                ]:
                    raise PreviewBlocked("artifact_changed")
                publish_new_directory(work, output)
                work = None
                result["backup_created"] = True
        return result
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RecursionError,
        sqlite3.Error,
        RuntimeError,
    ):
        # Never print private exception text, paths, names, config values or rows.
        error = sys.exc_info()[1]
        result.update(
            status="blocked",
            backup_created=False,
            issues=[
                str(error)
                if isinstance(error, PreviewBlocked)
                else "evidence_unavailable"
            ],
        )
        return result
    finally:
        if work is not None:
            shutil.rmtree(work)


def payload_inventory(root):
    result = {}
    plain(root / "payload", directory=True)
    for directory, dirs, files in os.walk(root / "payload", followlinks=False):
        for name in dirs:
            plain(Path(directory) / name, directory=True)
        for name in files:
            p = Path(directory) / name
            plain(p)
            relative = p.relative_to(root).as_posix()
            relative_name(relative)
            if relative != "payload/database.sqlite3" and not relative.startswith(
                (
                    "payload/imported/",
                    "payload/archives/web-observations/",
                    "payload/archives/report-details/",
                )
            ):
                raise PreviewBlocked("unreviewed_backup_payload")
            if SENSITIVE.search(name) or p.suffix.casefold() in {
                ".pem",
                ".key",
                ".p12",
                ".env",
                ".komilicense",
                ".komirequest",
            }:
                raise PreviewBlocked("credential_file_refused")
            result[relative] = {
                k: v for k, v in read_file(p).items() if k != "signature"
            }
    return result


def verify(root, *, mode):
    root = Path(root).absolute()
    plain(root, directory=True)
    path = root / "private-manifest.json"
    plain(path)
    if path.stat().st_size > 8 * 1024 * 1024:
        raise PreviewBlocked("manifest_limit_exceeded")
    manifest_binding = read_file(path)
    record = json.loads(
        path.read_text(encoding="utf8"), object_pairs_hook=unique_object
    )
    if record.get("format") != FORMATS[mode] or record.get("mode") != mode:
        raise PreviewBlocked("synthetic_operator_evidence_mismatch")
    evidence = record["summary"]
    if any(
        evidence.get(k) is not False
        for k in (
            "installed_origin_verified",
            "version_verified",
            "import_allowed",
            "activation_allowed",
            "collector_drain_proven",
            "latest_commit_proven",
        )
    ):
        raise PreviewBlocked("evidence_must_remain_unadmitted")
    if (
        evidence.get("status") != "inventory_hold"
        or evidence.get("backup_created") is not True
    ):
        raise PreviewBlocked("backup_not_complete")
    expected = record["retained_files"]
    if (
        type(expected) is not dict
        or not expected
        or payload_inventory(root) != expected
    ):
        raise PreviewBlocked("backup_inventory_changed")
    selected = root / "payload/database.sqlite3"
    with selected.open("rb") as stream:
        header = stream.read(20)
    if (
        len(header) != 20
        or header[:16] != b"SQLite format 3\x00"
        or header[18:20] != b"\x01\x01"
    ):
        raise PreviewBlocked("backup_database_unsealed")
    # Never let a rewritten manifest cause SQLite to create sidecars at the
    # inspected backup. All database connections stay on new owned scratch.
    with tempfile.TemporaryDirectory(prefix="komi-backup-verify-") as temporary:
        copied = Path(temporary)
        for name, item in expected.items():
            _copy_file(root / name, copied / name, item)
        with closing(readonly(copied / "payload/database.sqlite3")) as conn:
            credential_check(conn)
        checked = inspect_database(copied / "payload/database.sqlite3")
    if payload_inventory(root) != expected or read_file(path) != manifest_binding:
        raise PreviewBlocked("backup_changed_during_verification")
    if (
        checked["sha256"] != evidence["snapshot"]["sha256"]
        or checked["critical_counts"] != evidence["snapshot"]["critical_counts"]
    ):
        raise PreviewBlocked("backup_snapshot_changed")
    # Never echo arbitrary fields from a private/untrusted manifest.
    return {
        **summary(mode),
        "status": "inventory_hold",
        "backup_created": True,
        "backup_integrity_verified": True,
        "manifest_authenticity_verified": False,
        "schema_version": checked["user_version"],
        "schema_is_product_version": False,
        "snapshot": {
            k: checked[k]
            for k in ("sha256", "integrity", "critical_counts", "archive_files")
        },
    }


class SafeParser(argparse.ArgumentParser):
    def error(self, message):
        raise PreviewBlocked("arguments_invalid")


def main(argv=None):
    mode = "operator"
    try:
        parser = SafeParser(description=__doc__)
        parser.add_argument("command", choices=("inventory", "capture", "verify"))
        parser.add_argument("--mode", choices=FORMATS, default="operator")
        parser.add_argument("--source-root", type=Path)
        parser.add_argument("--database")
        parser.add_argument("--config")
        parser.add_argument("--configured-database", type=Path)
        parser.add_argument("--declared-version", choices=VERSIONS)
        parser.add_argument("--executable", type=Path)
        parser.add_argument("--package", type=Path)
        parser.add_argument("--output", type=Path)
        parser.add_argument("--prepared-copy", action="store_true")
        parser.add_argument("--private-output", action="store_true")
        args = parser.parse_args(argv)
        mode = args.mode
        if args.command == "verify":
            if args.output is None:
                raise PreviewBlocked("backup_directory_required")
            result = verify(args.output, mode=mode)
        else:
            if (
                any(
                    x is None
                    for x in (
                        args.source_root,
                        args.database,
                        args.config,
                        args.declared_version,
                    )
                )
                or (args.command == "capture" and args.output is None)
                or (args.command == "inventory" and args.output is not None)
            ):
                raise PreviewBlocked("selection_arguments_required")
            result = collect(
                args.source_root,
                args.database,
                args.config,
                mode=mode,
                declared_version=args.declared_version,
                executable=args.executable,
                package=args.package,
                configured_database=args.configured_database,
                output=args.output,
                prepared_copy=args.prepared_copy,
                private_output=args.private_output,
            )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RecursionError,
        sqlite3.Error,
        RuntimeError,
    ):
        error = sys.exc_info()[1]
        result = {
            **summary(mode),
            "issues": [
                str(error)
                if isinstance(error, PreviewBlocked)
                else "evidence_unavailable"
            ],
        }
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 2 if result["status"] == "blocked" else 0


if __name__ == "__main__":
    raise SystemExit(main())
