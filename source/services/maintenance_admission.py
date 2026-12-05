"""Admission to the configured meter DB after interrupted maintenance.

Desktop/agent callers hold their existing per-database owner lock while checking
and keep it for their writer lifetime. Only the updater archives a transaction.
This check does not authorize recovery or establish external writer continuity.
"""
import json
from pathlib import Path
import re
from stat import S_ISDIR, S_ISREG


class MaintenancePending(RuntimeError):
    """The current journal cannot admit a new writer."""


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("ambiguous state")
    return fields


def require_writer_admission(database):
    path = Path(database)
    legacy_root = path.with_name(path.name + ".updates")
    try:
        legacy_root.lstat()
    except FileNotFoundError:
        pass
    else:
        raise MaintenancePending("foreign_update_journal_requires_review")
    root = path.with_name(path.name + ".updates-v53")
    prepared = root / "prepared"
    try:
        for directory in (root, prepared):
            try:
                entry = directory.lstat()
            except FileNotFoundError:
                return
            if not S_ISDIR(entry.st_mode):
                raise ValueError("invalid transaction directory")
        journal = prepared / "state.json"
        if not S_ISREG(journal.lstat().st_mode):
            raise ValueError("invalid transaction journal")
        with journal.open("rb") as stream:
            raw = stream.read(16385)
        if len(raw) > 16384:
            raise ValueError("state too large")
        state = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
        keys = ("approval_sha256", "preview_backup_sha256")
        if (isinstance(state, dict) and set(state) == {"status", *keys}
                and state["status"] == "prepared"
                and all(isinstance(state[k], str) and re.fullmatch(r"[a-f0-9]{64}", state[k]) for k in keys)):
            return
    except (OSError, ValueError, RecursionError):
        pass
    raise MaintenancePending("database_maintenance_pending")
