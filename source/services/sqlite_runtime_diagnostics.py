"""Explicit, read-only SQLite observation; never native or release admission.

Only :memory: is opened. Actual component imports select the existing driver;
no GUI/agent is constructed. JSON and expected hashes are not trusted approval.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import platform
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

FLAG = "--sqlite-runtime-diagnostic"
FORMAT = "komi-sqlite-runtime-v1"
FIXED_SOURCE_IDS = {
    "3.51.3": "2026-03-13 10:38:09 737ae4a34738ffa0c3ff7f9bb18df914dd1cad163f28fd6b6e114a344fe6d618",
    "3.53.1": "2026-05-05 10:34:17 c88b22011a54b4f6fbd149e9f8e4de77658ce58143a1af0e3785e4e6475127e9",
}
SOURCES = {
    "wal_fix": "https://sqlite.org/wal.html#walreset",
    "3.51.3": "https://sqlite.org/releaselog/3_51_3.html",
    "3.53.1": "https://sqlite.org/releaselog/3_53_1.html",
    "cpython_windows": "https://raw.githubusercontent.com/python/cpython/v3.14.10/PCbuild/get_externals.bat",
}


class DiagnosticBlocked(RuntimeError):
    pass


def fix_floor(version):
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        return False
    number = tuple(map(int, version.split(".")))
    return (
        number >= (3, 51, 3)
        or number[:2] == (3, 50)
        and number >= (3, 50, 7)
        or number[:2] == (3, 44)
        and number >= (3, 44, 6)
    )


def fix_evidence(version, source_id):
    if not fix_floor(version):
        return "fix_missing_or_version_unknown"
    if FIXED_SOURCE_IDS.get(version) != source_id:
        return "source_id_not_reviewed"
    return "upstream_fixed_source_matched"


def _sha(path):
    if not path:
        return None
    try:
        file = Path(path).resolve(strict=True)
        if not file.is_file():
            return None
        digest = hashlib.sha256()
        with file.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


def _guard(events):
    def audit(event, args):
        if event == "sqlite3.connect":
            if not args or args[0] != ":memory:":
                events.append("disk_sqlite_refused")
                raise DiagnosticBlocked("disk_sqlite_refused")
            events.append("memory_sqlite")
        if event in {
            "subprocess.Popen",
            "socket.connect",
            "socket.bind",
            "socket.sendto",
            "socket.getaddrinfo",
            "os.mkdir",
            "os.remove",
            "os.rmdir",
            "os.rename",
            "os.link",
            "os.symlink",
            "os.truncate",
        }:
            raise DiagnosticBlocked("diagnostic_side_effect_refused")
        if event == "open":
            mode = args[1] or ""
            flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
            if any(letter in mode for letter in "wax+") or flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
                raise DiagnosticBlocked("diagnostic_write_refused")

    return audit


def observe(entry, events):
    """Use the module object imported by the actual fixed application component."""
    component_name = "ui.reports.page" if entry == "reports" else "services.background_agent"
    component = importlib.import_module(component_name)
    database = importlib.import_module("database")
    # Both Reports.get_db_path and Agent.get_db_path originate at this module.
    if component.get_db_path is not database.get_db_path or database.sqlite3 is not sqlite3:
        raise DiagnosticBlocked("component_driver_mismatch")
    if entry != "reports":
        polling = importlib.import_module("services.background_polling")
        if polling.sqlite3 is not database.sqlite3:
            raise DiagnosticBlocked("component_driver_mismatch")
    core = sys.modules.get("PyQt6.QtCore")
    if core is None or core.QCoreApplication.instance() is not None:
        raise DiagnosticBlocked("application_already_started")
    with closing(database.sqlite3.connect(":memory:")) as connection:
        version, source_id = connection.execute("SELECT sqlite_version(), sqlite_source_id()").fetchone()
        memory_only = all(row[2] == "" for row in connection.execute("PRAGMA database_list"))
    extension = importlib.import_module("_sqlite3")
    return {
        "format": FORMAT,
        "entry": entry,
        "component": component_name,
        "evidence_class": "runtime_observation_unattested",
        "application_constructed": False,
        "platform": sys.platform,
        "python_version": platform.python_version(),
        "launch_form": "frozen" if getattr(sys, "frozen", False) else "python-source-or-bundled-unattested",
        "sqlite_version": version,
        "sqlite_source_id": source_id,
        "sqlite_module_version": database.sqlite3.sqlite_version,
        "sqlite_fix_evidence": fix_evidence(version, source_id),
        "memory_only": memory_only,
        "sqlite_opens": list(events),
        "executable_sha256": _sha(sys.executable),
        "sqlite_extension_sha256": _sha(getattr(extension, "__file__", None)),
        "sqlite_extension_origin": (
            "built-in"
            if getattr(getattr(extension, "__spec__", None), "origin", None) == "built-in"
            else "extension-file"
            if getattr(extension, "__file__", None)
            else "unknown"
        ),
        "entry_sha256": _sha(getattr(sys.modules["__main__"], "__file__", None)),
        "component_sha256": _sha(getattr(component, "__file__", None)),
        "native_sqlite_library_binding": "not_witnessed",
        "accepted": False,
        "windows_gate": "HOLD",
        "reason": "packaged_provenance_and_native_binding_require_independent_review",
    }


def entry_main(entry):
    # Exact opt-in only; do not combine diagnostics with collection/import/apply.
    allowed = {FLAG, "--background"} if entry == "app" else {FLAG}
    arguments = sys.argv[1:]
    if FLAG not in arguments or set(arguments) - allowed or len(arguments) != len(set(arguments)):
        result = {"format": FORMAT, "accepted": False, "windows_gate": "HOLD", "reason": "diagnostic_arguments_invalid"}
    else:
        role = "reports" if entry == "app" and "--background" not in arguments else "collector"
        sys.dont_write_bytecode = True
        events = []
        sys.addaudithook(_guard(events))
        try:
            result = observe(role, events)
            result["launch_entry"] = entry
        except Exception:
            # No paths, profile/config contents, credentials or exception text.
            result = {
                "format": FORMAT,
                "entry": role,
                "accepted": False,
                "windows_gate": "HOLD",
                "reason": "diagnostic_component_unavailable",
                "sqlite_opens": list(events),
            }
    if sys.stdout is not None:
        print(json.dumps(result, sort_keys=True))
    return 3  # Inventory, never a Windows acceptance green or collection enable.


def review_pair(reports, collector, expected=None):
    """Offline comparison only. Caller expectations/JSON cannot authorize a build."""
    problems = []
    observations = (reports, collector)
    for role, value in zip(("reports", "collector"), observations, strict=True):
        if not isinstance(value, dict) or value.get("format") != FORMAT or value.get("entry") != role:
            problems.append(role + ":invalid_observation")
            continue
        component = "ui.reports.page" if role == "reports" else "services.background_agent"
        launches = {"app"} if role == "reports" else {"app", "agent", "boot"}
        if value.get("component") != component or value.get("launch_entry") not in launches:
            problems.append(role + ":component_context_unverified")
        if value.get("application_constructed") is not False:
            problems.append(role + ":application_state_unverified")
        if value.get("memory_only") is not True or value.get("sqlite_opens") != ["memory_sqlite"]:
            problems.append(role + ":memory_proof_incomplete")
        evidence = fix_evidence(value.get("sqlite_version"), value.get("sqlite_source_id"))
        if evidence != "upstream_fixed_source_matched":
            problems.append(role + ":" + evidence)
        if value.get("sqlite_module_version") != value.get("sqlite_version"):
            problems.append(role + ":module_sql_version_mismatch")
        if value.get("platform") != "win32":
            problems.append(role + ":not_windows")
        for field in ("executable_sha256", "sqlite_extension_sha256", "component_sha256"):
            if not isinstance(value.get(field), str) or not re.fullmatch("[0-9a-f]{64}", value[field]):
                problems.append(role + ":runtime_hash_missing")
    if all(isinstance(v, dict) for v in observations):
        for field in ("sqlite_version", "sqlite_source_id", "sqlite_extension_sha256", "python_version"):
            if reports.get(field) != collector.get(field):
                problems.append("pair:" + field + "_mismatch")
    matches = False
    if expected is None:
        problems.append("packaged_runtime_expectations_missing")
    elif (
        not isinstance(expected, dict)
        or set(expected) != {"format", "python_version", "roles"}
        or expected.get("format") != 1
    ):
        problems.append("packaged_runtime_expectations_invalid")
    else:
        roles = expected.get("roles")
        matches = isinstance(roles, dict) and set(roles) == {"reports", "collector"}
        for role, value in zip(("reports", "collector"), observations, strict=True):
            row = roles.get(role) if isinstance(roles, dict) else None
            fields = {"executable_sha256", "sqlite_extension_sha256", "entry_sha256", "component_sha256"}
            if (
                not isinstance(row, dict)
                or set(row) != fields
                or not isinstance(value, dict)
                or any(
                    not isinstance(row.get(k), str)
                    or not re.fullmatch("[0-9a-f]{64}", row[k])
                    or row[k] != value.get(k)
                    for k in fields
                )
                or value.get("python_version") != expected["python_version"]
            ):
                matches = False
        if not matches:
            problems.append("packaged_runtime_bytes_or_python_mismatch")
    # Exact source/byte comparisons are useful but cannot attest JSON origin or
    # the DLL actually bound by _sqlite3. No local expected file is trust policy.
    return {
        "format": "komi-sqlite-review-v1",
        "accepted": False,
        "windows_gate": "HOLD",
        "operator_expected_bytes_match": matches,
        "observation_checks_match": not problems,
        "problems": sorted(set(problems)),
        "remaining": ["independent_approved_artifact_and_capture_provenance", "native_sqlite_library_binding"],
    }
