"""Private, manually annotated evidence consistency only; no runtime or log access.

Hashes identify artifacts for a human reviewer, not their authenticity. A match
never authorizes a physical job, writer, activation or a five-day acceptance.
"""
from __future__ import annotations

from datetime import timedelta, timezone
import re

from windows_acceptance import THAI, digest, stamp, whole


class Incomplete(ValueError):
    pass


def require(condition, code):
    if not condition:
        raise Incomplete(code)


def alias(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value) is not None


def scope(value):
    require(isinstance(value, dict) and set(value) ==
            {"device_alias", "epoch_alias", "account_type", "account_alias"}, "scope_missing")
    require(all(alias(value[k]) for k in ("device_alias", "epoch_alias", "account_alias"))
            and value["account_type"] == "account_track", "scope_unproven")
    return value


def witness(value, expected, token):
    require(isinstance(value, dict) and digest(value.get("artifact_sha256")), "artifact_missing")
    require(scope(value.get("scope")) == expected, "different_scope")
    require(alias(token) and value.get("token") == token, "job_or_record_token_missing_or_mismatched")
    try:
        at = stamp(value.get("at"))
    except (ValueError, TypeError, OverflowError):
        raise Incomplete("timestamp_unknown") from None
    uncertainty = value.get("uncertainty_ms")
    require(whole(uncertainty) and uncertainty <= 86_400_000, "clock_bounds_unknown")
    radius = timedelta(milliseconds=uncertainty)
    try:
        return at - radius, at + radius
    except OverflowError:
        raise Incomplete("timestamp_unknown") from None


def ordered(first, second, *, strict=False):
    require(first[1] < second[0] if strict else first[1] <= second[0], "time_order_unproven")


def counter_delta(before, after, key):
    require(whole(before.get(key)) and whole(after.get(key)), "counter_unknown")
    delta = after[key] - before[key]
    require(delta >= 0, "reset_or_replacement_unproven")
    return delta


def reconcile_job(job):
    expected = scope(job.get("scope"))
    token = job.get("token")
    queue = job.get("queue")
    queued = witness(queue, expected, token)
    require(queue.get("result") == "accepted", "queue_acceptance_missing")
    printer = job.get("printer")
    printed = witness(printer, expected, token)
    ordered(queued, printed)
    if printer.get("result") == "rejected":
        require(printer.get("explicit_reject") is True, "explicit_rejection_missing")
        require(job.get("sheet") is None, "rejection_conflicts_with_output")
        # A job-specific rejection is useful even if the counter was unreadable;
        # it never establishes zero usage or permits a physical retry.
        before, after = job.get("before"), job.get("after")
        if isinstance(before, dict) and isinstance(after, dict):
            for key in ("account_print", "device_print"):
                if whole(before.get(key)) and whole(after.get(key)):
                    require(before[key] == after[key], "rejection_conflicts_with_counter")
        return "explicit_rejection_for_review", "preserve_rejection_do_not_reprint"
    require(printer.get("result") == "completed", "printer_outcome_missing")
    sheet = job.get("sheet")
    sheet_at = witness(sheet, expected, token)
    require(sheet.get("physical_output_seen") is True, "physical_sheet_unconfirmed")
    before, after = job.get("before"), job.get("after")
    opening, closing = witness(before, expected, token), witness(after, expected, token)
    ordered(opening, queued, strict=True)
    ordered(printed, closing)
    ordered(queued, sheet_at)
    ordered(sheet_at, closing)
    require(job.get("exclusive_window") is True, "other_jobs_not_excluded")
    require(counter_delta(before, after, "account_print") == 1
            and counter_delta(before, after, "device_print") == 1
            and counter_delta(before, after, "public_print") == 0
            and counter_delta(before, after, "other_accounts_print") == 0, "per_job_delta_mismatch")
    for key in ("report", "excel"):
        reading = job.get(key)
        inspected = witness(reading, expected, token)
        ordered(closing, inspected)
        require(type(reading.get("pages")) is int and reading["pages"] == 1,
                "report_excel_mismatch")
    return "correlated_job_for_review", "inspect_private_originals_and_campaign_quota"


def durable(value, expected, token, database):
    bounds = witness(value, expected, token)
    require(alias(database) and value.get("database_alias") == database, "database_mismatch")
    require(value.get("post_commit_witness") is True and value.get("consistent_snapshot") is True,
            "durable_commit_unproven")
    records = value.get("records")
    require(isinstance(records, list) and bool(records), "durable_records_missing")
    result = {}
    for record in records:
        require(isinstance(record, dict) and alias(record.get("record_alias"))
                and type(record.get("occurrences")) is int and record["occurrences"] == 1
                and whole(record.get("value")), "record_missing_or_duplicate")
        require(record["record_alias"] not in result, "record_missing_or_duplicate")
        result[record["record_alias"]] = record["value"]
    return bounds, result


def reconcile_reboot(item):
    expected, token = scope(item.get("scope")), item.get("token")
    database = item.get("database_alias")
    prior_at, prior = durable(item.get("pre"), expected, token, database)
    boot = witness(item.get("boot"), expected, token)
    saved, post = durable(item.get("post"), expected, token, database)
    signin = witness(item.get("first_signin"), expected, token)
    reopened_at, reopened = durable(item.get("reopen"), expected, token, database)
    ordered(prior_at, boot, strict=True)
    ordered(boot, saved, strict=True)
    ordered(saved, signin, strict=True)
    ordered(signin, reopened_at)
    require(item["first_signin"].get("all_interactive_paths_covered") is True,
            "first_interactive_signin_unknown")
    require(all(post.get(k) == v for k, v in prior.items()) and post == reopened,
            "prior_records_lost_changed_or_replayed")
    new = item.get("first_new_record_alias")
    require(alias(new) and new not in prior and new in post, "first_new_durable_record_missing")
    return "correlated_reboot_for_review", "review_independent_commit_and_session_originals"


def reconcile_handoff(item):
    expected, token = scope(item.get("scope")), item.get("token")
    sender, owner = item.get("old_owner_alias"), item.get("new_owner_alias")
    require(alias(sender) and alias(owner) and sender != owner, "two_hosts_unproven")
    commit, replay = item.get("commit"), item.get("replay")
    committed, repeated = witness(commit, expected, token), witness(replay, expected, token)
    ordered(committed, repeated)
    for receipt in (commit, replay):
        require(receipt.get("authority_verified") is True and alias(receipt.get("commit_alias"))
                and alias(receipt.get("authority_alias")) and receipt.get("writer_alias") == owner,
                "authoritative_commit_unproven")
    require(commit["authority_alias"] == replay["authority_alias"], "authority_mismatch")
    require(commit["commit_alias"] == replay["commit_alias"], "replay_created_second_commit")
    stale = item.get("stale_writer")
    stale_at = witness(stale, expected, token)
    ordered(committed, stale_at)
    require(stale.get("writer_alias") == sender and stale.get("explicit_reject") is True
            and stale.get("reason") == "stale_writer"
            and stale.get("authority_alias") == commit["authority_alias"], "stale_writer_refusal_unproven")
    require(type(item.get("unique_commits")) is int and item["unique_commits"] == 1
            and type(item.get("old_owner_commits")) is int and item["old_owner_commits"] == 0,
            "duplicate_or_stale_commit")
    for key in ("report", "excel"):
        reading = item.get(key)
        at = witness(reading, expected, token)
        ordered(repeated, at)
        ordered(stale_at, at)
        require(type(reading.get("pages")) is int and reading["pages"] == 1,
                "report_excel_mismatch")
    return "correlated_handoff_for_review", "review_authority_receipts_and_host_identity_originals"


def reconcile_record(data):
    result = {"format": 1, "status": "blocked", "accepted": False,
              "five_day_count_eligible": False, "five_day_count": 0, "results": [],
              "proof": "Annotated consistency only; hashes and assertions are not source authentication or UAT approval."}
    try:
        require(isinstance(data, dict) and set(data) ==
                {"format", "mode", "application_source_sha", "jobs", "reboots", "handoffs"}, "record_fields_invalid")
        require(type(data["format"]) is int and data["format"] == 1 and data["mode"] in ("dry_run", "real"),
                "record_format_invalid")
        require(isinstance(data["application_source_sha"], str)
                and re.fullmatch(r"[0-9a-f]{40}", data["application_source_sha"]) is not None,
                "candidate_mapping_missing")
        result.update(mode=data["mode"], application_source_sha=data["application_source_sha"])
        seen = set()
        for kind, check in (("jobs", reconcile_job), ("reboots", reconcile_reboot), ("handoffs", reconcile_handoff)):
            entries = data[kind]
            require(isinstance(entries, list) and len(entries) <= 100, "bounded_evidence_list_required")
            for index, item in enumerate(entries):
                entry = {"kind": kind, "index": index, "status": "incomplete_or_ambiguous"}
                try:
                    require(isinstance(item, dict), "entry_invalid")
                    def check_origin(value):
                        if isinstance(value, dict):
                            if "artifact_sha256" in value:
                                require(value.get("origin") == ("synthetic" if data["mode"] == "dry_run" else "operator"),
                                        "evidence_origin_mismatch")
                            for child in value.values():
                                check_origin(child)
                        elif isinstance(value, list):
                            for child in value:
                                check_origin(child)
                    check_origin(item)
                    token = item.get("token")
                    require(alias(token) and (kind, token) not in seen, "token_missing_or_repeated")
                    seen.add((kind, token))
                    entry["status"], entry["next_action"] = check(item)
                    at = item.get("queue") if kind == "jobs" else item.get("boot") if kind == "reboots" else item.get("commit")
                    instant = stamp(at["at"])
                    entry.update(at_utc=instant.astimezone(timezone.utc).isoformat(),
                                 at_bangkok=instant.astimezone(THAI).isoformat())
                except Incomplete as error:
                    entry.update(reason=str(error), next_action="preserve_evidence_do_not_retry_or_infer_zero")
                result["results"].append(entry)
        require(bool(result["results"]), "evidence_missing")
        # Duplicated tokens invalidate both entries, not just the later copy.
        for kind in ("jobs", "reboots", "handoffs"):
            tokens = [x.get("token") for x in data[kind] if isinstance(x, dict)]
            for entry in result["results"]:
                if entry["kind"] == kind and isinstance(data[kind][entry["index"]], dict) and tokens.count(data[kind][entry["index"]].get("token")) > 1:
                    entry.update(status="incomplete_or_ambiguous", reason="token_missing_or_repeated",
                                 next_action="preserve_evidence_do_not_retry_or_infer_zero")
        result["status"] = "blocked" if any(x["status"] == "incomplete_or_ambiguous" for x in result["results"]) else "review_required"
    except (Incomplete, ValueError, TypeError, KeyError, OverflowError, RecursionError) as error:
        result.update(status="blocked", reason=str(error) if isinstance(error, Incomplete) else "record_fields_invalid")
    return result
