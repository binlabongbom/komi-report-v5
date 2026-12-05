"""Exercise the public offline CLI and the native read-only Windows probe."""
from contextlib import closing
from datetime import datetime, timezone
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "tools/acceptance/windows_acceptance.py"
PROBE = ROOT / "tools/acceptance/collect_windows_readiness.ps1"
spec = importlib.util.spec_from_file_location("acceptance_kit", CLI)
kit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kit)


class OfflineEntryPoints(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="komi-acceptance-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.work = self.root / "evidence"
        self.run_cli("init", "--workspace", self.work, "--mode", "dry_run")

    def run_cli(self, *args, expected=0):
        result = subprocess.run([sys.executable, str(CLI), *map(str, args)],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.assertNotIn("PRIVATE_CUSTOMER_SENTINEL", result.stdout + result.stderr)
        return result

    def fixture(self):
        self.run_cli("make-fixture", "--workspace", self.work)
        return self.work / "data/synthetic-v7.sqlite3"

    def inspect(self, database, expected=0):
        output = self.root / "counts.json"
        result = self.run_cli("inspect-fixture", "--workspace", self.work,
                             "--database", database, "--source-release", "synthetic-v7",
                             "--sanitized-copy", "--output", output, expected=expected)
        return result, json.loads(output.read_text()) if output.exists() else None

    def test_default_template_is_blocked_and_never_claims_acceptance(self):
        output = self.root / "checked.json"
        self.run_cli("check", "--record", self.work / "record.json", "--output", output, expected=2)
        result = json.loads(output.read_text())
        self.assertEqual((result["status"], result["complete_cases"], result["required_cases"]), ("blocked", 0, 15))
        self.assertFalse(result["accepted"])

    def test_complete_cli_dry_run_is_explicitly_synthetic_not_uat(self):
        self.fixture()
        output = self.root / "checked.json"
        self.run_cli("check", "--record", self.work / "simulated-record.json", "--output", output)
        self.assertEqual(json.loads(output.read_text())["status"], "dry_run_complete")
        self.assertFalse(json.loads(output.read_text())["accepted"])

    def test_count_snapshot_is_read_only_and_exports_no_rows_or_path(self):
        database = self.fixture()
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.execute("INSERT INTO daily_subject_records VALUES('2026-12-05','PRIVATE_CUSTOMER_SENTINEL')")
        before = database.read_bytes()
        _, result = self.inspect(database)
        self.assertEqual(result["counts"]["daily_meter_records"], 1)
        self.assertEqual(result["counts"]["daily_subject_records"], 2)
        self.assertEqual(result["counts"]["billing_ledger"], 1)
        self.assertIsNone(result["counts"]["devices"])
        self.assertEqual(result["schema_user_version"], 7)
        self.assertEqual(result["database_sha256"], hashlib.sha256(before).hexdigest())
        self.assertFalse(result["source_release_proven"])
        self.assertFalse(result["accepted"])
        self.assertEqual(database.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in database.parent.iterdir()), [database.name])
        self.assertNotIn("PRIVATE_CUSTOMER_SENTINEL", json.dumps(result))
        self.assertNotIn(str(database), json.dumps(result))

    def test_missing_table_is_unavailable_not_zero_or_success(self):
        database = self.fixture()
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.execute("DROP TABLE billing_ledger")
        _, result = self.inspect(database, expected=2)
        self.assertEqual(result["capture_status"], "incomplete")
        self.assertIsNone(result["counts"]["billing_ledger"])
        self.assertEqual(result["missing_required_tables"], ["billing_ledger"])

    def test_declaring_legacy_versions_on_a_synthetic_database_does_not_prove_origin(self):
        database = self.fixture()
        for version in ("5.2.4", "5.2.16"):
            with self.subTest(version=version):
                output = self.root / ("counts-" + version + ".json")
                self.run_cli("inspect-fixture", "--workspace", self.work, "--database", database,
                             "--source-release", version, "--sanitized-copy", "--output", output)
                result = json.loads(output.read_text())
                self.assertEqual(result["source_release_declared"], version)
                self.assertEqual(result["schema_user_version"], 7)
                self.assertFalse(result["source_release_proven"])
                self.assertFalse(result["accepted"])

    def test_wal_is_refused_without_reading_a_stale_main_database(self):
        database = self.fixture()
        with closing(sqlite3.connect(database)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA wal_autocheckpoint=0")
            conn.execute("INSERT INTO daily_meter_records VALUES('2026-12-06',0)")
            conn.commit()
            before = {p.name: p.read_bytes() for p in database.parent.iterdir()}
            result, output = self.inspect(database, expected=2)
            self.assertIsNone(output)
            self.assertIn("closed_sqlite_backup_required", result.stderr)
            self.assertEqual({p.name: p.read_bytes() for p in database.parent.iterdir()}, before)

    def test_paths_outside_workspace_including_dotdot_are_refused(self):
        database = self.fixture()
        outside = self.root / "PRIVATE_CUSTOMER_SENTINEL.sqlite3"
        shutil.copyfile(database, outside)
        crafted = self.work / "data/../../PRIVATE_CUSTOMER_SENTINEL.sqlite3"
        for target in (outside, crafted):
            with self.subTest(target="outside"):
                result, output = self.inspect(target, expected=2)
                self.assertIsNone(output)
                self.assertIn("fixture_copy_required", result.stderr)

    def test_hard_link_is_refused(self):
        database = self.fixture()
        linked = database.with_name("linked.sqlite3")
        try:
            os.link(database, linked)
        except OSError:
            self.skipTest("Hard links unavailable on this disposable filesystem")
        result, _ = self.inspect(linked, expected=2)
        self.assertIn("fixture_copy_required", result.stderr)

    def test_symlink_is_refused(self):
        database = self.fixture()
        linked = database.with_name("linked.sqlite3")
        try:
            linked.symlink_to(database)
        except OSError:
            self.skipTest("Creating symlinks requires a capability not granted to this runner")
        result, _ = self.inspect(linked, expected=2)
        self.assertIn("fixture_copy_required", result.stderr)

    def test_view_cannot_execute_as_a_count_table(self):
        database = self.fixture()
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.executescript("DROP TABLE billing_ledger;CREATE VIEW billing_ledger AS SELECT 1;")
        result, _ = self.inspect(database, expected=2)
        self.assertIn("ordinary_fixture_tables_required", result.stderr)

    def test_existing_evidence_and_fixture_are_never_overwritten(self):
        database = self.fixture()
        before = database.read_bytes()
        self.run_cli("make-fixture", "--workspace", self.work, expected=2)
        self.assertEqual(database.read_bytes(), before)
        self.run_cli("init", "--workspace", self.work, "--mode", "real", expected=2)
        self.assertEqual(json.loads((self.work / "record.json").read_text())["mode"], "dry_run")
        self.inspect(database)
        before = (self.root / "counts.json").read_bytes()
        self.inspect(database, expected=2)
        self.assertEqual((self.root / "counts.json").read_bytes(), before)

    def test_corrupt_and_duplicate_json_fail_with_static_errors(self):
        source = self.root / "PRIVATE_CUSTOMER_SENTINEL.json"
        for text in ('PRIVATE_CUSTOMER_SENTINEL', '{"format":1,"format":2}'):
            source.write_text(text)
            result = self.run_cli("check", "--record", source, "--output", self.root / "out.json", expected=2)
            self.assertEqual(json.loads(result.stderr)["status"], "blocked")


class EvidenceConsistency(unittest.TestCase):
    def setUp(self):
        self.data = kit.simulated_record()

    def assert_blocked(self, data=None):
        result = kit.evaluate(self.data if data is None else data)
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(result["accepted"])
        return result

    def test_every_required_case_and_field_fails_closed_when_omitted(self):
        for name, case in self.data["cases"].items():
            for field in case:
                value = copy.deepcopy(self.data)
                del value["cases"][name][field]
                with self.subTest(case=name, field=field):
                    self.assert_blocked(value)
            for field in case["checks"]:
                for missing in (None, False, 0, 1, "true"):
                    value = copy.deepcopy(self.data)
                    value["cases"][name]["checks"][field] = missing
                    with self.subTest(case=name, check=field, missing=missing):
                        self.assert_blocked(value)
            value = copy.deepcopy(self.data)
            del value["cases"][name]
            self.assert_blocked(value)
            for field in case["measurements"]:
                value = copy.deepcopy(self.data)
                del value["cases"][name]["measurements"][field]
                with self.subTest(case=name, measurement=field):
                    self.assert_blocked(value)

    def test_dry_run_cannot_be_promoted_by_changing_only_mode(self):
        self.data["mode"] = "real"
        self.assert_blocked()

    def test_complete_real_assertions_still_require_human_review(self):
        self.data["mode"] = "real"
        for case in self.data["cases"].values():
            case["origin"] = "operator"
        with patch.object(kit, "utc_now", return_value=datetime(2026, 12, 7, tzinfo=timezone.utc)):
            result = kit.evaluate(self.data)
        self.assertEqual(result["status"], "review_required")
        self.assertFalse(result["accepted"])

    def test_wrong_source_or_ci_cannot_reuse_baseline(self):
        for field, value in (("application_source_sha", "a" * 40), ("baseline_ci_run", 1)):
            changed = copy.deepcopy(self.data)
            changed[field] = value
            self.assert_blocked(changed)

    def test_rejection_and_rollback_cannot_lose_latest_ten_pages(self):
        for name in ("reject_unapproved", "reject_corrupt", "failed_upgrade_rollback", "unproven_backup"):
            changed = copy.deepcopy(self.data)
            changed["cases"][name]["measurements"]["pages_after"] = 3
            self.assert_blocked(changed)
        self.data["cases"]["reject_corrupt"]["measurements"]["database_after"] = "2" * 64
        self.assert_blocked()

    def test_legacy_recovery_versions_do_not_waive_latest_data_preservation(self):
        values = self.data["cases"]["failed_upgrade_rollback"]["measurements"]
        for version in ("5.2.4", "5.2.16"):
            with self.subTest(version=version):
                values.update(version_before=version, version_after=version, pages_after=10)
                self.assertEqual(kit.evaluate(self.data)["status"], "dry_run_complete")
                values["pages_after"] = 3
                self.assert_blocked()

    def test_rejected_package_must_not_enter_installer_or_take_backup(self):
        for field in ("installer_entered", "backup_attempted"):
            changed = copy.deepcopy(self.data)
            changed["cases"]["reject_unapproved"]["measurements"][field] = True
            self.assert_blocked(changed)

    def test_task_success_without_pre_signin_commit_cannot_pass_boot(self):
        values = self.data["cases"]["boot_before_signin"]["measurements"]
        values["collector_saved_at"] = values["first_signin_at"]
        self.assert_blocked()

    def test_naive_or_invalid_timestamps_are_not_assumed_to_be_bangkok(self):
        for stamp in (None, "2026-12-05T08:01:00", "2026-13-05T08:01:00Z"):
            changed = copy.deepcopy(self.data)
            changed["cases"]["boot_before_signin"]["measurements"]["collector_saved_at"] = stamp
            self.assert_blocked(changed)

    def test_native_windows_seven_digit_timestamps_are_usable(self):
        values = self.data["cases"]["boot_before_signin"]["measurements"]
        values["collector_saved_at"] = "2026-12-05T08:01:00.1234567+07:00"
        self.assertEqual(kit.evaluate(self.data)["status"], "dry_run_complete")

    def test_midnight_uses_bangkok_day_and_replay_keeps_two_pages(self):
        values = self.data["cases"]["midnight_restart"]["measurements"]
        values["before_at"] = "2026-12-05T16:59:00Z"
        values["after_at"] = "2026-12-05T17:01:00Z"
        values["restart_at"] = "2026-12-05T17:03:00Z"
        self.assertEqual(kit.evaluate(self.data)["status"], "dry_run_complete")
        values["replay_pages"] = 4
        self.assert_blocked()

    def test_each_handoff_requires_one_authoritative_commit_not_two(self):
        for name in ("handoff_103_105", "handoff_105_103"):
            changed = copy.deepcopy(self.data)
            changed["cases"][name]["measurements"]["unique_commits"] = 2
            self.assert_blocked(changed)

    def test_legacy_split_and_operation_costs_have_independent_expected_values(self):
        for field, value in (("legacy_007_pages", [12, 12]), ("printer_cost_thb", 85), ("scan_pages", 0)):
            changed = copy.deepcopy(self.data)
            changed["cases"]["ui_excel"]["measurements"][field] = value
            self.assert_blocked(changed)

    def test_print_spooler_evidence_is_not_a_physical_page(self):
        values = self.data["cases"]["account_track_print"]["measurements"]["jobs"][0]
        values["after"] = values["before"]
        self.assert_blocked()

    def test_oversized_or_repeated_job_and_extra_accounts_are_blocked(self):
        for change in ("repeat", "copies", "pages", "account"):
            changed = copy.deepcopy(self.data)
            jobs = changed["cases"]["account_track_print"]["measurements"]["jobs"]
            if change == "repeat":
                jobs.append(copy.deepcopy(jobs[0]))
            elif change == "account":
                jobs[0]["account_alias"] = "C"
            else:
                jobs[0][change] = 2
            self.assert_blocked(changed)

    def test_quota_is_shared_between_track_and_authentication_in_bangkok(self):
        values = self.data["cases"]["user_authentication"]["measurements"]
        # Later in the same Bangkok day, even though represented with UTC.
        values["authenticated_at"] = "2026-12-05T16:59:35Z"
        values["jobs"][0]["at"] = "2026-12-05T16:59:40Z"
        self.assertIn("one_page_per_account_day_exceeded", self.assert_blocked()["issues"])

    def test_authentication_must_follow_completed_track(self):
        self.data["cases"]["user_authentication"]["measurements"]["authenticated_at"] = "2026-12-05T20:00:00+07:00"
        self.assertIn("authentication_must_follow_track", self.assert_blocked()["issues"])

    def test_three_page_two_day_plan_reuses_track_observations_within_quota(self):
        track = self.data["cases"]["account_track_print"]
        later = copy.deepcopy(track["measurements"]["jobs"][0])
        later.update(at="2026-12-06T00:01:00+07:00", before=101, after=102)
        track["measurements"]["jobs"].append(later)
        track["observed_at"] = "2026-12-06T00:01:30+07:00"
        auth = self.data["cases"]["user_authentication"]["measurements"]
        auth["authenticated_at"] = "2026-12-06T00:02:00+07:00"
        auth["jobs"][0].update(account_alias="B", at="2026-12-06T00:03:00+07:00", before=102, after=103)
        self.assertEqual(kit.evaluate(self.data)["status"], "dry_run_complete")
        auth["jobs"][0]["before"] = 100
        auth["jobs"][0]["after"] = 101
        self.assertIn("physical_counter_continuity_unproven", self.assert_blocked()["issues"])

    def test_private_unknown_fields_are_rejected_without_echoing_values(self):
        self.data["cases"]["clean"]["PRIVATE_CUSTOMER_SENTINEL"] = "PRIVATE_CUSTOMER_SENTINEL"
        self.assertNotIn("PRIVATE_CUSTOMER_SENTINEL", json.dumps(self.assert_blocked()))


@unittest.skipUnless(sys.platform == "win32", "Native PowerShell metadata probe requires hosted Windows")
class NativeWindowsProbe(unittest.TestCase):
    def test_public_probe_with_local_metadata_fixtures_and_missing_task(self):
        powershell = shutil.which("powershell.exe")
        self.assertIsNotNone(powershell, "Windows PowerShell is required; do not silently skip")
        with tempfile.TemporaryDirectory(prefix="komi-native-evidence-") as temp:
            root = Path(temp)
            exe = root / "fixture-python.exe"
            shutil.copyfile(sys.executable, exe)
            log = root / "fixture.log"
            log.write_text("PRIVATE_CUSTOMER_SENTINEL\n")
            before = {p.name: p.read_bytes() for p in (exe, log)}
            output = root / "native.json"
            wrapper = root / "fixture-probe.ps1"
            wrapper.write_text("""param($Probe,$Exe,$Log,$Output)
function Get-CimInstance { [CmdletBinding()]param($ClassName) [pscustomobject]@{LastBootUpTime=[datetime]'2026-12-05T08:00:00Z'} }
function Get-ScheduledTask { [CmdletBinding()]param($TaskName,$TaskPath)
 [pscustomobject]@{Settings=[pscustomobject]@{Enabled=$true};Principal=[pscustomobject]@{LogonType='Password';RunLevel='Limited';UserId='PRIVATE_CUSTOMER_SENTINEL'};
 Triggers=@([pscustomobject]@{CimClass=[pscustomobject]@{CimClassName='MSFT_TaskBootTrigger'};Enabled=$true});
 Actions=@([pscustomobject]@{Arguments='windows_boot_collector.py --run --database PRIVATE_CUSTOMER_SENTINEL --owner-sid PRIVATE_CUSTOMER_SENTINEL'});State='Running'} }
function Get-ScheduledTaskInfo { [CmdletBinding()]param($InputObject) [pscustomobject]@{LastRunTime=[datetime]'2026-12-05T08:01:00Z';LastTaskResult=0} }
& $Probe -TaskName 'FixtureTask' -ExecutablePath $Exe -LogPath $Log -OutputPath $Output
exit $LASTEXITCODE
""")
            result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-File", str(wrapper),
                "-Probe", str(PROBE), "-Exe", str(exe), "-Log", str(log), "-Output", str(output)],
                capture_output=True, text=True, timeout=40)
            evidence = json.loads(output.read_text(encoding="utf-8-sig"))
            self.assertEqual(result.returncode, 0, json.dumps({"issues": evidence.get("issues")}))
            self.assertEqual(evidence["capture_status"], "complete")
            self.assertIsNotNone(kit.stamp(evidence["captured_at"]).tzinfo)
            self.assertFalse(evidence["accepted"])
            self.assertTrue(evidence["task"]["expected_entrypoint_flags"])
            self.assertEqual(evidence["executable"]["sha256"], hashlib.sha256(before[exe.name]).hexdigest())
            self.assertEqual(evidence["log"]["sha256"], hashlib.sha256(before[log.name]).hexdigest())
            self.assertFalse(evidence["log"]["content_exported"])
            self.assertNotIn("PRIVATE_CUSTOMER_SENTINEL", output.read_text() + result.stdout + result.stderr)
            self.assertNotIn(str(exe), output.read_text())
            self.assertEqual({p.name: p.read_bytes() for p in (exe, log)}, before)
            # A zero task result with no boot trigger is still incomplete.
            wrapper.write_text(wrapper.read_text().replace("MSFT_TaskBootTrigger", "MSFT_TaskLogonTrigger"))
            disabled = root / "not-boot.json"
            result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-File", str(wrapper),
                "-Probe", str(PROBE), "-Exe", str(exe), "-Log", str(log), "-Output", str(disabled)],
                capture_output=True, text=True, timeout=40)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            evidence = json.loads(disabled.read_text(encoding="utf-8-sig"))
            self.assertEqual(evidence["capture_status"], "incomplete")
            self.assertIn("task_boot_trigger_enabled_unverified", evidence["issues"])
            self.assertEqual(evidence["task"]["last_result_code"], 0)
            # Now run the actual local cmdlet against an intentionally absent
            # synthetic task; no task registration/start/stop occurs.
            missing = root / "missing.json"
            result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-File", str(PROBE),
                "-TaskName", "KOMI-Acceptance-Absent-" + os.urandom(8).hex(), "-ExecutablePath", str(exe),
                "-LogPath", str(log), "-OutputPath", str(missing)], capture_output=True, text=True, timeout=40)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            evidence = json.loads(missing.read_text(encoding="utf-8-sig"))
            self.assertEqual(evidence["capture_status"], "incomplete")
            self.assertIn("task_unavailable", evidence["issues"])
            self.assertIsNone(evidence["task"])
            self.assertFalse(evidence["accepted"])


if __name__ == "__main__":
    unittest.main()
