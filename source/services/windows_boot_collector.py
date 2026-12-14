"""Opt-in Windows boot task; no task registration or password handling here.

Run this file with the installed runtime to export a Task Scheduler definition.
Import it in Windows Task Scheduler under the SAME account as desktop setup.
The Windows credential dialog owns password entry and storage.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from xml.etree import ElementTree as ET

SOURCE_ROOT = Path(__file__).resolve().parents[1]
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

# Diagnostic mode imports definitions only; never construct/start a collector.
if __name__ == "__main__" and "--sqlite-runtime-diagnostic" in sys.argv:
    sys.dont_write_bytecode = True
    from services.sqlite_runtime_diagnostics import entry_main
    raise SystemExit(entry_main("boot"))

TASK_NAMESPACE = "http://schemas.microsoft.com/windows/2004/02/mit/task"


class BootPreflightError(RuntimeError):
    """Only a static diagnostic code may escape into task logs."""


def current_user_sid() -> str:
    if sys.platform != "win32":
        raise BootPreflightError("windows_required")
    try:
        result = subprocess.run(
            [str(Path(os.environ["SystemRoot"]) / "System32" / "whoami.exe"),
             "/user", "/fo", "csv", "/nh"],
            check=True, capture_output=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        # SID is ASCII even when the account display name uses a local OEM
        # code page. Never decode or log the account name.
        sid = re.findall(rb"S-1-5-21-(?:\d+-){3}\d+", result.stdout)[0].decode("ascii")
    except (OSError, subprocess.SubprocessError, KeyError, IndexError):
        raise BootPreflightError("account_unavailable") from None
    if not re.fullmatch(r"S-1-5-21-(?:\d+-){3}\d+", sid):
        # Reject service/builtin accounts, including SYSTEM.
        raise BootPreflightError("user_account_required")
    return sid


def local_database(path: Path) -> Path:
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")):
        raise BootPreflightError("local_absolute_database_required")
    try:
        path = path.resolve(strict=True)
    except FileNotFoundError:
        raise BootPreflightError("existing_database_required") from None
    if not path.is_file():
        raise BootPreflightError("existing_database_required")
    if sys.platform == "win32" and ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3:
        raise BootPreflightError("fixed_local_drive_required")
    return path


def preflight(path: Path, owner_sid: str) -> Path:
    """Read-only, offline validation before any agent or database writes.

    No schema initialization, vault migration, printer connections, task
    changes, or fallback to another profile/database are allowed here.
    """
    if current_user_sid() != owner_sid:
        raise BootPreflightError("account_mismatch")
    from services.side_by_side import NamespaceBlocked, require_owned_database
    try:
        require_owned_database(path)
    except NamespaceBlocked:
        raise BootPreflightError("foreign_or_unclaimed_collector_database") from None
    path = local_database(path)
    from runtime_config import load_runtime_settings
    configured = load_runtime_settings().db_path
    if not configured.is_absolute() or configured.resolve() != path:
        raise BootPreflightError("desktop_database_mismatch")
    from komi_snmp_profiler.credential_store import platform_credential_store
    from migrations import CURRENT_SCHEMA_VERSION, validate_current_schema
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
        if connection.execute("PRAGMA user_version").fetchone()[0] != CURRENT_SCHEMA_VERSION:
            raise BootPreflightError("desktop_schema_upgrade_required")
        validate_current_schema(connection)
        rows = connection.execute(
            "SELECT credential_ref,password,tls_mode FROM devices WHERE enabled=1"
        ).fetchall()
    if not rows:
        raise BootPreflightError("configured_device_required")
    vault = platform_credential_store()
    for reference, legacy_password, tls_mode in rows:
        if legacy_password:
            raise BootPreflightError("desktop_vault_migration_required")
        if tls_mode == "insecure":
            raise BootPreflightError("trusted_tls_required")
        if not reference or vault.load(reference) is None:
            raise BootPreflightError("printer_credential_unavailable")
    return path


def task_xml(path: Path, owner_sid: str, *, executable: Path | None = None) -> str:
    """Pure task definition. Caller must validate profile, database and vault."""
    if not re.fullmatch(r"S-1-5-21-(?:\d+-){3}\d+", owner_sid):
        raise BootPreflightError("user_account_required")
    if getattr(sys, "frozen", False):
        raise BootPreflightError("installed_python_runtime_required")
    executable = executable or Path(sys.executable)
    digest = hashlib.sha256(os.path.normcase(str(path)).encode()).hexdigest()[:16]
    ET.register_namespace("", TASK_NAMESPACE)
    def element(parent, name, text=None, **attributes):
        item = ET.SubElement(parent, name, attributes)
        item.text = text
        return item
    root = ET.Element("Task", {"xmlns": TASK_NAMESPACE, "version": "1.4"})
    info = element(root, "RegistrationInfo")
    element(info, "Description", "KOMI opt-in boot collector; same desktop account and local database")
    element(info, "URI", f"\\KOMI Report V5.3\\Boot Collector {digest}")
    triggers = element(root, "Triggers")
    boot = element(triggers, "BootTrigger")
    from services.collector_activation import collection_permitted
    enabled = "true" if collection_permitted() else "false"
    element(boot, "Enabled", enabled)
    element(boot, "Delay", "PT30S")
    principals = element(root, "Principals")
    principal = element(principals, "Principal", id="CollectorOwner")
    element(principal, "UserId", owner_sid)
    element(principal, "LogonType", "Password")
    element(principal, "RunLevel", "LeastPrivilege")
    settings = element(root, "Settings")
    for name, value in (
        ("MultipleInstancesPolicy", "IgnoreNew"),
        ("DisallowStartIfOnBatteries", "false"), ("StopIfGoingOnBatteries", "false"),
        ("StartWhenAvailable", "true"), ("RunOnlyIfNetworkAvailable", "false"),
        ("Enabled", enabled), ("ExecutionTimeLimit", "PT0S"),
    ):
        element(settings, name, value)
    restart = element(settings, "RestartOnFailure")
    element(restart, "Interval", "PT1M")
    element(restart, "Count", "999")
    actions = element(root, "Actions", Context="CollectorOwner")
    action = element(actions, "Exec")
    element(action, "Command", str(executable))
    element(action, "Arguments", subprocess.list2cmdline([
        str(Path(__file__).resolve()), "--run", "--database", str(path), "--owner-sid", owner_sid,
    ]))
    element(action, "WorkingDirectory", str(SOURCE_ROOT))
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-16"?>\n' + ET.tostring(root, encoding="unicode")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--export-task", type=Path, metavar="LOCAL_XML")
    mode.add_argument("--run", action="store_true")
    mode.add_argument("--check", action="store_true")
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--owner-sid")
    args = parser.parse_args(argv)
    try:
        if args.run:
            from services.collector_activation import HOLD_REASON, collection_permitted
            if not collection_permitted():
                raise BootPreflightError(HOLD_REASON)
        owner_sid = args.owner_sid or current_user_sid()
        if args.run and args.owner_sid is None:
            raise BootPreflightError("owner_sid_required")
        path = preflight(args.database, owner_sid)
        if args.export_task is not None:
            # Never overwrite a prior definition or register/start anything.
            definition = task_xml(path, owner_sid)
            with args.export_task.open("x", encoding="utf-16") as output:
                output.write(definition)
        elif args.run:
            from database import set_db_path
            from services.background_agent import main as run_agent
            set_db_path(path)
            return run_agent(
                initialize_database=False,
                startup_check=lambda: preflight(path, owner_sid),
            )
        print(json.dumps({"status": "ready", "registered": False}))
        return 0
    except Exception as error:
        # Database/vault exception text may contain private configuration.
        code = str(error) if isinstance(error, BootPreflightError) else "preflight_unavailable"
        print(json.dumps({"status": "blocked", "code": code}), file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
