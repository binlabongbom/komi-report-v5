"""Offline annotated witnesses, not native print/boot/authority proof."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "tools/acceptance/windows_acceptance.py"
EXAMPLE = ROOT / "docs/v5.3/templates/reconciliation-synthetic.json"
with patch.object(sys, "path", [str(CLI.parent), *sys.path]):
    spec = importlib.util.spec_from_file_location("offline_reconciliation", CLI.with_name("offline_reconciliation.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)


class Reconciliation(unittest.TestCase):
    def setUp(self):
        self.record = json.loads(EXAMPLE.read_text(encoding="utf-8"))

    def check(self, record=None):
        result = module.reconcile_record(self.record if record is None else record)
        self.assertIs(result["accepted"], False)
        self.assertIs(result["five_day_count_eligible"], False)
        self.assertEqual(result["five_day_count"], 0)
        return result

    def blocked(self, kind, reason):
        result = self.check()
        self.assertEqual(result["status"], "blocked")
        row = next(x for x in result["results"] if x["kind"] == kind)
        self.assertEqual(row["status"], "incomplete_or_ambiguous")
        self.assertEqual(row["reason"], reason)

    def test_one_confirmed_job_boot_and_takeover_remain_review_only(self):
        result = self.check()
        self.assertEqual(result["status"], "review_required")
        self.assertEqual([x["status"] for x in result["results"]], [
            "correlated_job_for_review", "correlated_reboot_for_review", "correlated_handoff_for_review"])
        self.assertEqual(result["results"][0]["at_utc"], "2026-12-05T17:00:01+00:00")
        self.assertEqual(result["results"][0]["at_bangkok"], "2026-12-06T00:00:01+07:00")

    def test_queue_accepted_without_sheet_cannot_confirm_print(self):
        job = self.record["jobs"][0]
        job["sheet"] = None
        self.blocked("jobs", "artifact_missing")
        job["printer"] = None
        self.blocked("jobs", "artifact_missing")

    def test_identified_explicit_reject_is_separate_from_missing_evidence(self):
        job = self.record["jobs"][0]
        job["printer"].update(result="rejected", explicit_reject=True)
        job.update(sheet=None, before=None, after=None, report=None, excel=None)
        result = self.check()
        self.assertEqual(result["results"][0]["status"], "explicit_rejection_for_review")
        job["printer"]["scope"] = None
        self.blocked("jobs", "scope_missing")

    def test_generic_printer_error_without_document_token_is_ambiguous(self):
        job = self.record["jobs"][0]
        job["printer"].update(result="rejected", explicit_reject=True, token=None)
        job["sheet"] = None
        self.blocked("jobs", "job_or_record_token_missing_or_mismatched")

    def test_rejection_cannot_discard_contradictory_positive_meter_evidence(self):
        job = self.record["jobs"][0]
        job["printer"].update(result="rejected", explicit_reject=True)
        job["sheet"] = None
        self.blocked("jobs", "rejection_conflicts_with_counter")

    def test_blank_account_counter_is_unknown_while_explicit_zero_is_usable(self):
        job = self.record["jobs"][0]
        job["before"]["account_print"] = 0
        job["after"]["account_print"] = 1
        self.assertEqual(self.check()["status"], "review_required")
        for blank in (None, "", "0", False):
            with self.subTest(blank=blank):
                job["before"]["account_print"] = blank
                self.blocked("jobs", "counter_unknown")

    def test_other_device_epoch_account_or_job_cannot_supply_missing_proof(self):
        for field, value in (("device_alias", "PRINTER-B"), ("epoch_alias", "REPLACED"),
                             ("account_alias", "B"), ("account_type", "public")):
            with self.subTest(field=field):
                self.setUp()
                self.record["jobs"][0]["after"]["scope"][field] = value
                self.blocked("jobs", "scope_unproven" if field == "account_type" else "different_scope")
        self.setUp()
        self.record["jobs"][0]["sheet"]["token"] = "ANOTHER-JOB"
        self.blocked("jobs", "job_or_record_token_missing_or_mismatched")

    def test_public_other_account_reset_or_nonexclusive_delta_never_passes(self):
        for field, value in (("public_print", 1), ("other_accounts_print", 1), ("account_print", 99)):
            with self.subTest(field=field):
                self.setUp()
                self.record["jobs"][0]["after"][field] = value
                self.blocked("jobs", "reset_or_replacement_unproven" if field == "account_print" else "per_job_delta_mismatch")
        self.setUp()
        self.record["jobs"][0]["exclusive_window"] = None
        self.blocked("jobs", "other_jobs_not_excluded")

    def test_excel_mismatch_is_not_a_completed_per_job_gate(self):
        self.record["jobs"][0]["excel"]["pages"] = 2
        self.blocked("jobs", "report_excel_mismatch")

    def test_offsets_are_required_and_uncertain_signin_order_stays_unknown(self):
        reboot = self.record["reboots"][0]
        reboot["first_signin"]["at"] = "2026-12-06T08:05:00"
        self.blocked("reboots", "timestamp_unknown")
        reboot["first_signin"].update(at="2026-12-06T08:05:00+07:00", uncertainty_ms=300_000)
        self.blocked("reboots", "time_order_unproven")

    def test_boot_task_or_reopened_cache_is_not_pre_signin_commit_evidence(self):
        reboot = self.record["reboots"][0]
        reboot["post"]["post_commit_witness"] = False
        self.blocked("reboots", "durable_commit_unproven")
        reboot["post"].update(post_commit_witness=True, at="2026-12-06T08:06:00+07:00")
        self.blocked("reboots", "time_order_unproven")

    def test_first_signin_cannot_be_inferred_from_one_visible_console(self):
        self.record["reboots"][0]["first_signin"]["all_interactive_paths_covered"] = None
        self.blocked("reboots", "first_interactive_signin_unknown")

    def test_prior_sample_lost_changed_duplicated_or_other_database_blocks_reboot(self):
        for change in ("lost", "changed", "duplicate", "database"):
            with self.subTest(change=change):
                self.setUp()
                post = self.record["reboots"][0]["post"]
                if change == "lost":
                    post["records"].pop(0)
                elif change == "changed":
                    post["records"][0]["value"] = 3
                elif change == "duplicate":
                    post["records"][0]["occurrences"] = 2
                else:
                    post["database_alias"] = "OTHER-DB"
                self.blocked("reboots", {"lost": "prior_records_lost_changed_or_replayed",
                    "changed": "prior_records_lost_changed_or_replayed", "duplicate": "record_missing_or_duplicate",
                    "database": "database_mismatch"}[change])

    def test_replay_must_keep_same_authority_commit_and_stale_writer_rejected(self):
        item = self.record["handoffs"][0]
        item["replay"]["commit_alias"] = "SECOND-COMMIT"
        self.blocked("handoffs", "replay_created_second_commit")
        item["replay"]["commit_alias"] = item["commit"]["commit_alias"]
        item["stale_writer"]["explicit_reject"] = None
        self.blocked("handoffs", "stale_writer_refusal_unproven")

    def test_matching_receipt_alias_from_another_authority_cannot_join_handoff(self):
        self.record["handoffs"][0]["replay"]["authority_alias"] = "OTHER-AUTHORITY"
        self.blocked("handoffs", "authority_mismatch")

    def test_duplicate_tokens_invalidate_both_entries_instead_of_counting_first(self):
        self.record["jobs"].append(copy.deepcopy(self.record["jobs"][0]))
        result = self.check()
        jobs = [x for x in result["results"] if x["kind"] == "jobs"]
        self.assertEqual([x["status"] for x in jobs], ["incomplete_or_ambiguous"] * 2)

    def test_synthetic_cannot_be_promoted_by_mode_change(self):
        self.record["mode"] = "real"
        self.blocked("jobs", "evidence_origin_mismatch")

    def test_missing_or_malformed_entries_do_not_echo_private_values(self):
        for malformed in (None, [], "PRIVATE-SENTINEL", {}):
            with self.subTest(malformed=malformed):
                self.record["jobs"] = [malformed]
                result = self.check()
                self.assertEqual(result["status"], "blocked")
                self.assertNotIn("PRIVATE-SENTINEL", json.dumps(result))

    def test_public_cli_is_read_only_deterministic_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            record, output = root / "record.json", root / "result.json"
            record.write_bytes(EXAMPLE.read_bytes())
            before = hashlib.sha256(record.read_bytes()).hexdigest()
            command = [sys.executable, str(CLI), "reconcile", "--record", str(record), "--output", str(output)]
            run = subprocess.run(command, capture_output=True, text=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stderr)
            original = output.read_bytes()
            summary = json.loads(original)
            self.assertFalse(summary["accepted"])
            self.assertFalse(summary["five_day_count_eligible"])
            run = subprocess.run(command, capture_output=True, text=True, timeout=20)
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertEqual(output.read_bytes(), original)
            command[-1] = str(root / "repeat.json")
            self.assertEqual(subprocess.run(command, capture_output=True, timeout=20).returncode, 0)
            self.assertEqual((root / "repeat.json").read_bytes(), original)
            self.assertEqual(hashlib.sha256(record.read_bytes()).hexdigest(), before)
            self.assertEqual(sorted(x.name for x in root.iterdir()), ["record.json", "repeat.json", "result.json"])


if __name__ == "__main__":
    unittest.main()
