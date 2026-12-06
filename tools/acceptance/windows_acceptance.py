"""Offline acceptance evidence helpers. Never operate a Collector or installer.

Only a new evidence workspace is written. Database inspection accepts a closed,
disposable sanitized copy and emits counts, never rows. A complete real record
still requires human review; this tool cannot accept a product from assertions.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys

BASE_SOURCE = "8bf8d776713e514112c1fca09371433435677d8a"
BASE_CI = 47409278038
THAI = timezone(timedelta(hours=7), "Asia/Bangkok")
MARKER = {"format": 1, "disposable_evidence_workspace": True}
TABLES = ("daily_meter_records", "daily_subject_records", "billing_ledger",
          "daily_raw_counter_records", "readings", "price_snapshot", "devices")
REQUIRED_TABLES = TABLES[:3]
CHECKS = {
    "clean": ("approved_candidate_identity", "normal_ui_opened", "empty_fixture_confirmed"),
    "upgrade_5_2_4": ("authentic_starting_release_fixture", "sanitized_copy_only", "starting_mode_verified", "imported_inventory_preserved", "meter_baseline_preserved", "history_and_prices_preserved", "ui_excel_equal", "restart_idempotent"),
    "upgrade_5_2_12": ("authentic_starting_release_fixture", "sanitized_copy_only", "both_modes_checked", "history_and_prices_preserved", "ui_excel_equal", "restart_idempotent"),
    "upgrade_5_2_17": ("authentic_starting_release_fixture", "sanitized_copy_only", "both_modes_checked", "history_and_prices_preserved", "ui_excel_equal", "restart_idempotent"),
    "reject_unapproved": ("normal_update_button", "current_version_preserved", "no_install_or_restore"),
    "reject_corrupt": ("normal_update_button", "current_version_preserved", "no_install_or_restore"),
    "failed_upgrade_rollback": ("disposable_copy_only", "final_collector_commit_preserved", "prior_program_restored", "continuous_admission_proven"),
    "unproven_backup": ("disposable_copy_only", "recovery_refused", "latest_data_preserved"),
    "boot_before_signin": ("independent_timestamp_witness", "same_account_and_database", "boot_task_definition_checked", "no_interactive_credential_prompt", "actual_collector_commit"),
    "midnight_restart": ("actual_bangkok_observation_times", "same_physical_scope", "no_invented_midnight_split", "restart_and_replay_checked"),
    "handoff_103_105": ("separate_hosts_witnessed", "normal_installed_entry_points", "old_owner_fenced", "same_physical_epoch"),
    "handoff_105_103": ("separate_hosts_witnessed", "normal_installed_entry_points", "old_owner_fenced", "same_physical_epoch"),
    "ui_excel": ("normal_reports_and_export", "workbook_reopened", "id_007_is_text", "thai_english_states", "zero_distinct_from_missing", "first_day_charge_stays_review"),
    "account_track_print": ("physical_account_track", "physical_output_seen", "physical_counter_before_after", "one_page_one_copy"),
    "user_authentication": ("after_account_track", "normal_authentication_flow", "physical_output_seen", "physical_counter_before_after", "one_page_one_copy"),
}
MEASUREMENT_KEYS = {
    "reject_unapproved": "program_before program_after database_before database_after pages_before pages_after installer_entered backup_attempted",
    "reject_corrupt": "program_before program_after database_before database_after pages_before pages_after installer_entered backup_attempted",
    "failed_upgrade_rollback": "pages_before pages_after version_before version_after backup_closed_after_collector",
    "unproven_backup": "backup_pages pages_before pages_after restore_attempted",
    "boot_before_signin": "boot_at collector_saved_at first_signin_at native_probe_sha256",
    "midnight_restart": "before_at after_at restart_at day1_pages day2_pages report_pages replay_pages ledger_postings",
    "handoff_103_105": "authorized_events unique_commits delivery_attempts report_delta excel_delta old_owner_commits",
    "handoff_105_103": "authorized_events unique_commits delivery_attempts report_delta excel_delta old_owner_commits",
    "ui_excel": "legacy_007_pages legacy_total printer_pages scan_pages printer_cost_thb",
    "account_track_print": "jobs",
    "user_authentication": "jobs authenticated_at",
}
JOB_KEYS = set("account_alias at before after pages copies route artifact_sha256".split())


def unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise EvidenceError("duplicate_fields")
        value[key] = item
    return value


class EvidenceError(Exception):
    """Static codes only: paths, SQL errors and operator input are private."""


def load_json(path):
    try:
        if not path.is_file() or path.stat().st_size > 1_000_000:
            raise EvidenceError("input_too_large")
        return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object)
    except (OSError, ValueError, RecursionError):
        raise EvidenceError("input_unavailable") from None


def write_new(path, value):
    try:
        with path.open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    except OSError:
        raise EvidenceError("new_output_required") from None


def stamp(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,7})?(?:Z|[+-]\d\d:\d\d)", value):
        raise ValueError("timestamp_required")
    # Native Windows round-trip timestamps have seven fractional digits.
    # Python truncates the seventh; a sub-microsecond ordering tie stays blocked.
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.utcoffset() is None:
        raise ValueError("timestamp_required")
    return result


def digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def whole(value):
    return type(value) is int and value >= 0


def utc_now():
    return datetime.now(timezone.utc)


def template(mode):
    return {"format": 1, "mode": mode, "application_source_sha": BASE_SOURCE,
            "baseline_ci_run": BASE_CI,
            "cases": {name: {"state": "pending", "origin": "missing", "observed_at": None,
                              "artifact_sha256": None, "checks": dict.fromkeys(checks),
                              "measurements": {key: [] if key == "jobs" else None
                                               for key in MEASUREMENT_KEYS.get(name, "").split()}}
                      for name, checks in CHECKS.items()}}


def simulated_record():
    """Demonstrate evidence syntax; these values never establish real UAT."""
    data = template("dry_run")
    h = "1" * 64
    for case in data["cases"].values():
        case.update(state="recorded", origin="synthetic", observed_at="2026-12-06T01:00:00+07:00", artifact_sha256=h)
        case["checks"] = dict.fromkeys(case["checks"], True)
    for name in ("reject_unapproved", "reject_corrupt"):
        data["cases"][name]["measurements"] = {"program_before": h, "program_after": h,
            "database_before": h, "database_after": h, "pages_before": 10, "pages_after": 10,
            "installer_entered": False, "backup_attempted": False}
    data["cases"]["failed_upgrade_rollback"]["measurements"] = {"pages_before": 10, "pages_after": 10,
        "version_before": "5.2.17", "version_after": "5.2.17", "backup_closed_after_collector": True}
    data["cases"]["unproven_backup"]["measurements"] = {"backup_pages": 3, "pages_before": 10,
        "pages_after": 10, "restore_attempted": False}
    data["cases"]["boot_before_signin"]["measurements"] = {"boot_at": "2026-12-05T08:00:00+07:00",
        "collector_saved_at": "2026-12-05T08:01:00+07:00", "first_signin_at": "2026-12-05T08:05:00+07:00",
        "native_probe_sha256": h}
    data["cases"]["midnight_restart"]["measurements"] = {"before_at": "2026-12-05T23:59:00+07:00",
        "after_at": "2026-12-06T00:01:00+07:00", "restart_at": "2026-12-06T00:03:00+07:00",
        "day1_pages": 1, "day2_pages": 1, "report_pages": 2, "replay_pages": 2, "ledger_postings": 2}
    for name in ("handoff_103_105", "handoff_105_103"):
        data["cases"][name]["measurements"] = {"authorized_events": 1, "unique_commits": 1,
            "delivery_attempts": 2, "report_delta": 1, "excel_delta": 1, "old_owner_commits": 0}
    data["cases"]["ui_excel"]["measurements"] = {"legacy_007_pages": [5, 7], "legacy_total": 12,
        "printer_pages": 30, "scan_pages": 9, "printer_cost_thb": 86}
    for name, at in (("account_track_print", "2026-12-05T23:59:00+07:00"),
                     ("user_authentication", "2026-12-06T00:01:00+07:00")):
        data["cases"][name]["measurements"] = {"jobs": [{"account_alias": "A", "at": at, "before": 100,
            "after": 101, "pages": 1, "copies": 1, "route": "browser_ctrl_p", "artifact_sha256": h}]}
    data["cases"]["account_track_print"]["observed_at"] = "2026-12-05T23:59:30+07:00"
    data["cases"]["user_authentication"]["measurements"]["jobs"][0].update(before=101, after=102)
    data["cases"]["user_authentication"]["measurements"]["authenticated_at"] = "2026-12-06T00:00:30+07:00"
    return data


def measurements_valid(name, values):
    """Exact fields and arithmetic: missing zero/False values never default."""
    keys = set(MEASUREMENT_KEYS.get(name, "").split())
    if not isinstance(values, dict) or set(values) != keys:
        return False
    if not keys:
        return True
    if name.startswith("reject_"):
        return (all(digest(values[k]) for k in ("program_before", "program_after", "database_before", "database_after"))
                and values["program_before"] == values["program_after"]
                and values["database_before"] == values["database_after"]
                and type(values["pages_before"]) is int and values["pages_before"] == values["pages_after"] == 10
                and type(values["pages_after"]) is int
                and values["installer_entered"] is False and values["backup_attempted"] is False)
    if name == "failed_upgrade_rollback":
        return (type(values["pages_before"]) is int and type(values["pages_after"]) is int
                and values["pages_before"] == values["pages_after"] == 10
                and values["version_before"] in ("5.2.4", "5.2.12", "5.2.16", "5.2.17")
                and values["version_after"] == values["version_before"]
                and values["backup_closed_after_collector"] is True)
    if name == "unproven_backup":
        return (all(type(values[k]) is int for k in ("backup_pages", "pages_before", "pages_after"))
                and values["backup_pages"] == 3 and values["pages_before"] == values["pages_after"] == 10
                and values["restore_attempted"] is False)
    if name == "boot_before_signin":
        return (digest(values["native_probe_sha256"])
                and stamp(values["boot_at"]) < stamp(values["collector_saved_at"]) < stamp(values["first_signin_at"]))
    if name == "midnight_restart":
        before, after, restart = (stamp(values[k]) for k in ("before_at", "after_at", "restart_at"))
        quantities = {"day1_pages": 1, "day2_pages": 1, "report_pages": 2, "replay_pages": 2, "ledger_postings": 2}
        return (before < after <= restart
                and after.astimezone(THAI).date() == before.astimezone(THAI).date() + timedelta(days=1)
                and all(type(values[k]) is int and values[k] == value for k, value in quantities.items()))
    if name.startswith("handoff_"):
        quantities = {"authorized_events": 1, "unique_commits": 1, "report_delta": 1, "excel_delta": 1, "old_owner_commits": 0}
        return (all(whole(v) for v in values.values()) and values["delivery_attempts"] >= 2
                and all(values[k] == value for k, value in quantities.items()))
    if name == "ui_excel":
        quantities = {"legacy_total": 12, "printer_pages": 30, "scan_pages": 9, "printer_cost_thb": 86}
        return (values["legacy_007_pages"] == [5, 7]
                and all(type(v) is int for v in values["legacy_007_pages"])
                and all(type(values[k]) is int and values[k] == value for k, value in quantities.items()))
    if name in ("account_track_print", "user_authentication"):
        jobs = values["jobs"]
        if not isinstance(jobs, list) or not 1 <= len(jobs) <= 2:
            return False
        for job in jobs:
            if not isinstance(job, dict) or set(job) != JOB_KEYS:
                return False
            if not (job["account_alias"] in ("A", "B") and job["route"] in ("browser_ctrl_p", "app_print")
                    and digest(job["artifact_sha256"]) and whole(job["before"]) and whole(job["after"])
                    and type(job["pages"]) is int and job["pages"] == 1
                    and type(job["copies"]) is int and job["copies"] == 1
                    and job["after"] - job["before"] == 1):
                return False
            stamp(job["at"])
        if name == "user_authentication":
            authenticated = stamp(values["authenticated_at"])
            if any(authenticated > stamp(job["at"]) for job in jobs):
                return False
        return True
    return False


def evaluate(data):
    issues = []
    if not isinstance(data, dict) or set(data) != set(template("dry_run")):
        return {"status": "blocked", "accepted": False, "issues": ["record_fields_invalid"]}
    if type(data["format"]) is not int or data["format"] != 1 or data["mode"] not in ("dry_run", "real"):
        issues.append("record_format_invalid")
    if data["application_source_sha"] != BASE_SOURCE or type(data["baseline_ci_run"]) is not int or data["baseline_ci_run"] != BASE_CI:
        issues.append("baseline_identity_mismatch")
    cases = data["cases"]
    if not isinstance(cases, dict) or set(cases) != set(CHECKS):
        return {"status": "blocked", "accepted": False, "issues": issues + ["case_set_incomplete"]}
    valid = {}
    for name, checks in CHECKS.items():
        case = cases[name]
        try:
            if not isinstance(case, dict) or set(case) != {"state", "origin", "observed_at", "artifact_sha256", "checks", "measurements"}:
                raise ValueError()
            observed = stamp(case["observed_at"])
            if not (case["state"] == "recorded" and digest(case["artifact_sha256"])
                    and isinstance(case["checks"], dict) and set(case["checks"]) == set(checks)
                    and all(value is True for value in case["checks"].values())):
                raise ValueError()
            if case["origin"] not in ("synthetic", "operator") or (data["mode"] == "real" and case["origin"] != "operator"):
                raise ValueError()
            if data["mode"] == "real" and not (stamp("2026-12-04T19:50:51Z") <= observed <= utc_now() + timedelta(minutes=5)):
                raise ValueError()
            if not measurements_valid(name, case["measurements"]):
                raise ValueError()
            events = [stamp(value) for key, value in case["measurements"].items() if key.endswith("_at")]
            events += [stamp(job["at"]) for job in case["measurements"].get("jobs", [])]
            if any(event > observed for event in events):
                raise ValueError()
            if data["mode"] == "real" and any(event < stamp("2026-12-04T19:50:51Z") for event in events):
                raise ValueError()
            valid[name] = case
        except (ValueError, TypeError, KeyError, OverflowError):
            issues.append(name + ":incomplete_or_inconsistent")
    if all(name in valid for name in ("account_track_print", "user_authentication")):
        track, auth = (valid[name] for name in ("account_track_print", "user_authentication"))
        if stamp(auth["measurements"]["authenticated_at"]) <= stamp(track["observed_at"]):
            issues.append("authentication_must_follow_track")
        account_days = set()
        physical_jobs = []
        for case in (track, auth):
            for job in case["measurements"]["jobs"]:
                physical_jobs.append(job)
                at = stamp(job["at"])
                if at > stamp(case["observed_at"]):
                    issues.append("print_after_evidence_capture")
                key = at.astimezone(THAI).date(), job["account_alias"]
                if key in account_days:
                    issues.append("one_page_per_account_day_exceeded")
                account_days.add(key)
        physical_jobs.sort(key=lambda job: (stamp(job["at"]), job["before"]))
        if any(later["before"] != earlier["after"] for earlier, later in zip(physical_jobs, physical_jobs[1:])):
            issues.append("physical_counter_continuity_unproven")
    return {"format": 1, "application_source_sha": BASE_SOURCE, "baseline_ci_run": BASE_CI,
            "mode": data["mode"] if data["mode"] in ("dry_run", "real") else "invalid",
            "status": "blocked" if issues else "dry_run_complete" if data["mode"] == "dry_run" else "review_required",
            "accepted": False, "complete_cases": len(valid), "required_cases": len(CHECKS),
            "issues": sorted(set(issues)), "proof": "Completeness and arithmetic only; inspect private original artifacts and authorize real acceptance separately."}


def inspect_fixture(root, database, source_release):
    try:
        if any(p.is_symlink() for p in (root, database, root / "workspace.json", *root.parents, *database.parents)):
            raise EvidenceError("fixture_copy_required")
        root = root.resolve(strict=True)
        database = database.resolve(strict=True)
        if load_json(root / "workspace.json") != MARKER:
            raise EvidenceError("disposable_workspace_required")
        if not database.is_relative_to(root / "data") or database == root / "data":
            raise EvidenceError("fixture_copy_required")
        if database.stat().st_nlink != 1:
            raise EvidenceError("fixture_copy_required")
        if not database.is_file() or database.stat().st_size > 64 * 1024 * 1024:
            raise EvidenceError("bounded_fixture_required")
        def has_sidecars():
            return any(p.exists() or p.is_symlink() for p in
                       (database.with_name(database.name + suffix) for suffix in ("-wal", "-shm", "-journal")))
        if has_sidecars():
            raise EvidenceError("closed_sqlite_backup_required")
        before = database.read_bytes()
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            integrity = conn.execute("PRAGMA quick_check").fetchall() == [("ok",)]
            schema = conn.execute("PRAGMA user_version").fetchone()[0]
            counts = {}
            for table in TABLES:
                definition = conn.execute("SELECT type,sql FROM sqlite_master WHERE name=?", (table,)).fetchone()
                if not definition:
                    counts[table] = None
                elif definition[0] != "table" or not definition[1].lstrip().upper().startswith("CREATE TABLE"):
                    raise EvidenceError("ordinary_fixture_tables_required")
                else:
                    counts[table] = conn.execute('SELECT COUNT(*) FROM "' + table + '"').fetchone()[0]
        if database.read_bytes() != before or has_sidecars():
            raise EvidenceError("fixture_changed_during_capture")
        complete = integrity and all(counts[k] is not None for k in REQUIRED_TABLES)
        return {"format": 1, "capture_status": "complete" if complete else "incomplete", "accepted": False,
                "scope": "disposable_sanitized_copy_counts_only", "source_release_declared": source_release,
                "source_release_proven": False, "captured_at": utc_now().isoformat(),
                "database_sha256": hashlib.sha256(before).hexdigest(), "database_bytes": len(before),
                "schema_user_version": schema, "integrity_ok": integrity, "counts": counts,
                "missing_required_tables": [name for name in REQUIRED_TABLES if counts[name] is None]}
    except EvidenceError:
        raise
    except (OSError, sqlite3.Error, ValueError, TypeError):
        raise EvidenceError("fixture_capture_unavailable") from None


def init_workspace(root, mode):
    try:
        root.mkdir(parents=False, exist_ok=False)
        (root / "data").mkdir()
    except OSError:
        raise EvidenceError("new_workspace_required") from None
    write_new(root / "workspace.json", MARKER)
    write_new(root / "record.json", template(mode))


def make_fixture(root):
    """Minimal synthetic v7 shape; never label it a 5.2.12/5.2.17 image."""
    if load_json(root / "workspace.json") != MARKER:
        raise EvidenceError("disposable_workspace_required")
    target = root / "data" / "synthetic-v7.sqlite3"
    try:
        with target.open("xb"):
            pass
        with closing(sqlite3.connect(target)) as conn, conn:
            conn.executescript("CREATE TABLE daily_meter_records(record_date TEXT,device_slot INTEGER);"
                               "CREATE TABLE daily_subject_records(record_date TEXT,subject_id TEXT);"
                               "CREATE TABLE billing_ledger(id INTEGER PRIMARY KEY,amount_cents INTEGER);"
                               "INSERT INTO daily_meter_records VALUES('2026-12-05',0);"
                               "INSERT INTO daily_subject_records VALUES('2026-12-05','007');"
                               "INSERT INTO billing_ledger VALUES(1,1250);PRAGMA user_version=7;")
    except (OSError, sqlite3.Error):
        raise EvidenceError("new_fixture_required") from None
    write_new(root / "simulated-record.json", simulated_record())


class QuietParser(argparse.ArgumentParser):
    def error(self, message):
        raise EvidenceError("invalid_arguments")


def main(argv=None):
    try:
        parser = QuietParser(description=__doc__)
        commands = parser.add_subparsers(dest="command", required=True, parser_class=QuietParser)
        init = commands.add_parser("init")
        init.add_argument("--workspace", type=Path, required=True)
        init.add_argument("--mode", choices=("dry_run", "real"), required=True)
        simulate = commands.add_parser("make-fixture")
        simulate.add_argument("--workspace", type=Path, required=True)
        inspect = commands.add_parser("inspect-fixture")
        inspect.add_argument("--workspace", type=Path, required=True)
        inspect.add_argument("--database", type=Path, required=True)
        inspect.add_argument("--source-release", choices=("synthetic-v7", "5.2.4", "5.2.12", "5.2.16", "5.2.17", "clean", "candidate"), required=True)
        inspect.add_argument("--sanitized-copy", action="store_true", required=True)
        inspect.add_argument("--output", type=Path, required=True)
        check = commands.add_parser("check")
        check.add_argument("--record", type=Path, required=True)
        check.add_argument("--output", type=Path, required=True)
        reconcile = commands.add_parser("reconcile", help="Reconcile private annotated witnesses; never accept UAT")
        reconcile.add_argument("--record", type=Path, required=True)
        reconcile.add_argument("--output", type=Path, required=True)
        args = parser.parse_args(argv)
        if args.command == "init":
            init_workspace(args.workspace, args.mode)
            result = {"status": "pending", "accepted": False}
        elif args.command == "make-fixture":
            make_fixture(args.workspace)
            result = {"status": "synthetic_fixture_created", "accepted": False}
        elif args.command == "inspect-fixture":
            result = inspect_fixture(args.workspace, args.database, args.source_release)
            write_new(args.output, result)
        elif args.command == "reconcile":
            from offline_reconciliation import reconcile_record
            annotation = load_json(args.record)
            result = reconcile_record(annotation)
            result["annotation_sha256"] = hashlib.sha256(json.dumps(
                annotation, sort_keys=True, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")).hexdigest()
            write_new(args.output, result)
        else:
            result = evaluate(load_json(args.record))
            write_new(args.output, result)
        print(json.dumps({key: result[key] for key in ("status", "capture_status", "accepted") if key in result}))
        return 2 if result.get("status") == "blocked" or result.get("capture_status") == "incomplete" else 0
    except EvidenceError as error:
        print(json.dumps({"status": "blocked", "accepted": False, "code": str(error)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
