"""Data ownership for the 5.3 namespace, never Collector/registration approval.

The sidecar binds a previously nonexistent local DB to this application family.
It is ordinary user data, not a trusted cutover receipt or privileged capability.
Unclaimed existing databases must go through the separate inactive-copy path.
"""
import hashlib
import json
import os
import stat
from pathlib import Path

from product_namespace import SLUG


class NamespaceBlocked(ValueError):
    pass


def plain_path(path):
    if ".." in Path(path).parts:
        raise NamespaceBlocked("ambiguous_namespace_path_forbidden")
    path = Path(os.path.abspath(os.fspath(path)))
    _check_plain_path(path)
    # Windows short (8.3) and long names must share one namespace record.
    # Check raw components first: resolving first would conceal a reparse point.
    canonical = path.resolve(strict=False)
    _check_plain_path(canonical)
    return canonical


def _check_plain_path(path):
    _check_local_path(path)
    if any(p.name.casefold() == "komi report v5" for p in (path, *path.parents)) or path.name.casefold() == "komi_report_v5.db":
        raise NamespaceBlocked("legacy_v5_location_forbidden")


def _check_local_path(path):
    if str(path).startswith(("\\\\", "//")):
        raise NamespaceBlocked("network_namespace_path_forbidden")
    if os.name == "nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3:
            raise NamespaceBlocked("fixed_local_namespace_required")
    for item in (path, *path.parents):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode) or getattr(item, "is_junction", lambda: False)()
                or getattr(info, "st_file_attributes", 0) & 0x400):
            raise NamespaceBlocked("aliased_namespace_path_forbidden")
        if item == path and stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            raise NamespaceBlocked("linked_namespace_file_forbidden")


def owner_path(database):
    path = Path(database)
    return path.with_name(path.name + ".v53-owner.json")


def _document(database):
    return {"format": 1, "namespace": SLUG,
            "path_sha256": hashlib.sha256(os.path.normcase(str(Path(database).absolute())).encode()).hexdigest()}


def _write_owner(database):
    with owner_path(database).open("x", encoding="utf8") as output:
        json.dump(_document(database), output, sort_keys=True)
        output.flush()
        os.fsync(output.fileno())


def publish_upgrade_profile(staged_database: Path, destination: Path) -> None:
    """Publish an isolated migrated profile on Windows in one no-replace directory rename."""
    staged = plain_path(staged_database)
    final = plain_path(destination)
    if (os.name != "nt" or not staged.is_file() or staged.name != final.name
            or staged.parent.parent != final.parent.parent
            or not staged.parent.name.startswith(".komi-52-upgrade-")
            or final.parent.exists()):
        raise NamespaceBlocked("invalid_upgrade_destination")
    with owner_path(staged).open("x", encoding="utf8") as output:
        json.dump(_document(final), output, sort_keys=True)
        output.flush()
        os.fsync(output.fileno())
    staged.parent.rename(final.parent)


def publish_new_database(snapshot, destination):
    """Publish a verified snapshot of an owned 5.3 DB, never adopt an existing DB.

    The caller performs SQLite backup/integrity checks before this exclusive
    publication. A crash between publication and the marker leaves an unclaimed
    file (HOLD), rather than granting ownership to an unknown existing file.
    """
    target = plain_path(destination)
    source = plain_path(snapshot)
    if target.exists() or owner_path(target).exists():
        raise FileExistsError("new_database_destination_required")
    os.link(source, target)
    source.unlink()
    _write_owner(target)
    return target


def require_owned_database(database, *, create=False):
    path = plain_path(database)
    owner = plain_path(owner_path(path))
    if owner.exists():
        if not path.is_file() or not owner.is_file() or owner.stat().st_size > 1024:
            raise NamespaceBlocked("namespace_owner_invalid")
        def unique(pairs):
            result = dict(pairs)
            if len(result) != len(pairs):
                raise ValueError("duplicate")
            return result
        try:
            record = json.loads(owner.read_text(encoding="utf8"), object_pairs_hook=unique)
        except (OSError, ValueError):
            raise NamespaceBlocked("namespace_owner_invalid") from None
        if record != _document(path):
            raise NamespaceBlocked("namespace_owner_mismatch")
        return path
    if path.exists():
        raise NamespaceBlocked("existing_database_requires_verified_inactive_copy")
    if not create:
        raise NamespaceBlocked("namespace_owner_required")
    path.parent.mkdir(parents=True, exist_ok=True)
    plain_path(path)
    # Exclusive creation prevents an existing legacy DB from being claimed.
    with path.open("xb"):
        pass
    try:
        _write_owner(path)
    except BaseException:
        # Never remove a DB after another writer has populated it.
        if path.is_file() and path.stat().st_size == 0:
            path.unlink()
        raise
    return path


def require_inactive_copy(database, *, digest):
    """Only the fixed, already-validated copy worker may migrate this scratch DB."""
    import re
    path = plain_path(database)
    root = path.parent.parent
    if path.name != "database.sqlite3" or path.parent.name != "data" or not re.fullmatch(r"\.komi-copy-stage-[0-9a-f]{32}", root.name):
        raise NamespaceBlocked("inactive_copy_target_invalid")
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise NamespaceBlocked("inactive_copy_bytes_changed")
    return path
