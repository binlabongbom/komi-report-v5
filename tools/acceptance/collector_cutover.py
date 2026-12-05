"""Offline cutover plan/readiness checks; never operate a runtime or service.

Only admitted disposable staging copies and explicitly synthetic evidence are
supported. Consistent evidence can authorize a lab rehearsal, never a physical
cutover. User-selected paths are data arguments, never commands from metadata.
"""

from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "source"))

from services.copy_import import file_inventory, inspect_staging, source_state
from services.history_preview_model import CopySelection
from services.import_preview import (
    PreviewBlocked,
    ordinary,
    read_file,
    readonly,
    unique_object,
)
from services.reader_jobs import ReadScope
from services.slot_epoch_store import SlotEpochStore
from services.slot_meter_continuity import (
    EpochObservation,
    counter_values,
    project_epoch,
    _json,
)
from services.web_observations import validate_event
from services.reconciliation import reconcile_web_counters, KONICA_DEVICE_METER_V2
from services.counter_evidence import require_consistent_counters
from komi_snmp_profiler.models import MeterReading, WebCounterValue

FORMAT = "komi.cutover.plan.v1"
THAI = timezone(timedelta(hours=7), "Asia/Bangkok")
TOTAL = _json(["counter.total.total", None, None])
COMPONENTS = {
    "polls",
    "peer_requests",
    "settings",
    "history",
    "archives",
    "registration",
    "web",
}
POLICY = {
    "kind": "synthetic-only-no-activation-v1",
    "gap_budget_seconds": 90,
    "freshness_seconds": 300,
    "counter_profile": KONICA_DEVICE_METER_V2.profile_id,
}
RUNTIME_CONTRACT_FILES = (
    "database.py",
    "migrations.py",
    "services/background_agent.py",
    "services/background_polling.py",
    "services/windows_boot_collector.py",
    "services/maintenance_admission.py",
    "services/reader_election.py",
    "services/reader_jobs.py",
    "services/peer_membership.py",
    "services/slot_meter_continuity.py",
    "services/v5_2_runtime_state.py",
)
PHYSICAL_GAPS = (
    "installed_origin_and_supported_activation_contract",
    "trusted_old_writer_drain_and_final_snapshot_receipt",
    "protected_task_service_identity_acl_and_restart_disable_control",
    "cross_database_scope_fence_validated_with_commit_and_independent_rollback_witness",
    "target_account_vault_registration_and_maintenance_admission",
    "authenticated_peer_membership_and_current_shared_settings",
    "fresh_machine_meter_identity_epoch_and_clock_evidence",
    "authorized_rollback_reconciliation_preserving_new_commits",
)
STEPS = (
    "Recheck source, sealed target registry and evidence fingerprints.",
    "Keep candidate scheduling, boot triggers and manual reads disabled.",
    "Disable old triggers; stop and drain every writer, then retain ownership until all are finished.",
    "Capture the final committed observation and consistent snapshot after drain; rebuild stale staging.",
    "Require a protected cross-database scope fence and approved target readiness before one candidate starts.",
    "Compare the first real cumulative read with the retained same-identity/epoch closing; never add its absolute value.",
    "Verify replay/idempotency and observed downtime; leave midnight allocation and incomplete history unconfirmed.",
    "On failure fence/drain the candidate, preserve its new commits, and reconcile into a new destination; never restore an old snapshot over them.",
)


def digest(value):
    return hashlib.sha256(_json(value).encode("utf8")).hexdigest()


def contracts():
    return digest(
        {
            name: hashlib.sha256((ROOT / "source" / name).read_bytes()).hexdigest()
            for name in RUNTIME_CONTRACT_FILES
        }
    )


def read_json(path):
    path = Path(path).absolute()
    ordinary(path)
    if path.stat().st_size > 8 * 1024 * 1024:
        raise PreviewBlocked("cutover_evidence_limit")
    return json.loads(path.read_text(encoding="utf8"), object_pairs_hook=unique_object)


def stamp(value):
    if not isinstance(value, str) or len(value) > 64:
        raise PreviewBlocked("cutover_time_unverified")
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise PreviewBlocked("cutover_time_unverified")
    return result.astimezone(timezone.utc)


def keys(value, expected):
    if type(value) is not dict or set(value) != set(expected.split()):
        raise PreviewBlocked("cutover_record_fields_invalid")


def scope_of(value):
    keys(value, "company_id slot serial settings_revision epoch_id")
    scope = ReadScope(**value)
    scope.document()
    if not re.fullmatch("[a-f0-9]{64}", scope.epoch_id):
        raise PreviewBlocked("cutover_epoch_unverified")
    return scope


def registry(target, source, *, acknowledged=False):
    if acknowledged is not True:
        raise PreviewBlocked("sanitized_disposable_copy_required")
    target = Path(target).absolute()
    root_info = ordinary(target, directory=True)
    database_info = ordinary(target / "data/database.sqlite3")
    if any(
        type(info.st_ino) is not int or info.st_ino <= 0
        for info in (root_info, database_info)
    ):
        raise PreviewBlocked("cutover_destination_identity_unverified")
    location = digest(
        [
            os.path.normcase(str(target.resolve())),
            [root_info.st_dev, root_info.st_ino],
            [database_info.st_dev, database_info.st_ino],
        ]
    )
    # Sealed DELETE-journal staging only. No app/agent construction, migrations,
    # owner-lock acquisition, vault access or source SQLite connection.
    before = file_inventory(target)
    receipt_entry = read_file(target / "receipt.json")
    owner_entry = read_file(target / "owner.json")
    receipt = inspect_staging(target)
    if receipt["kind"] != "komi_inactive_copy_staging":
        raise PreviewBlocked("cutover_upgraded_staging_required")
    if source_state(source) != receipt["source_state_sha256"]:
        raise PreviewBlocked("cutover_source_changed")
    if (
        file_inventory(target) != before
        or read_file(target / "receipt.json") != receipt_entry
        or read_file(target / "owner.json") != owner_entry
    ):
        raise PreviewBlocked("cutover_target_changed")
    body = {
        "kind": "komi.cutover.target-registry.v1",
        # Location/file identity anchors this destination; it is NOT the global
        # writer fence. That fence uses the same ReadScope across both DB paths.
        "destination_identity_sha256": location,
        "nonce": receipt["nonce"],
        "receipt_sha256": receipt_entry["sha256"],
        "owner_sha256": owner_entry["sha256"],
        "files_sha256": digest(before),
        "database_sha256": before["data/database.sqlite3"]["sha256"],
        "source_snapshot_sha256": receipt["snapshot_sha256"],
        "source_state_sha256": receipt["source_state_sha256"],
        "source_version": receipt["source_version"],
        "target_schema": receipt["target_schema"],
        "schema_contract_sha256": receipt["schema_contract_sha256"],
        "activation_allowed": False,
    }
    return {**body, "registry_sha256": digest(body)}


def target_scope(target, scope, final_id):
    path = Path(target) / "data/database.sqlite3"
    with closing(readonly(path)) as conn:
        from services.peer_settings_history import _validate_revision
        from services.shared_settings_document import from_connection

        group = conn.execute(
            "SELECT document FROM lan_peer_group WHERE singleton=1"
        ).fetchone()
        revision = conn.execute(
            "SELECT value FROM peer_settings_state WHERE key='head'"
        ).fetchone()
        if (
            not group
            or json.loads(group[0]).get("group_id") != scope.company_id
            or revision != (scope.settings_revision,)
        ):
            raise PreviewBlocked("cutover_membership_or_settings_scope_unverified")
        settings = conn.execute(
            "SELECT document_json FROM peer_settings_revisions WHERE revision=?",
            (scope.settings_revision,),
        ).fetchone()
        if not settings:
            raise PreviewBlocked("cutover_settings_revision_missing")
        document = json.loads(settings[0])
        _validate_revision(scope.settings_revision, document)
        if from_connection(conn) != document["payload"]:
            raise PreviewBlocked("cutover_settings_head_not_current")
        device = conn.execute(
            "SELECT serial,enabled FROM devices WHERE slot=?", (scope.slot,)
        ).fetchone()
        if device != (scope.serial, 1):
            raise PreviewBlocked("cutover_device_identity_unverified")
        if SlotEpochStore._head(conn, scope.slot) != scope.epoch_id:
            raise PreviewBlocked("cutover_active_epoch_unverified")
        epoch = SlotEpochStore._epoch(conn, scope.epoch_id)
        state = conn.execute(
            "SELECT issues_json FROM slot_meter_epoch_state WHERE epoch_id=?",
            (scope.epoch_id,),
        ).fetchone()
        if not state or json.loads(state[0]):
            raise PreviewBlocked("cutover_epoch_review_pending")
        latest = conn.execute(
            "SELECT event_id FROM web_observations WHERE device_slot=? AND device_serial=? ORDER BY sequence DESC LIMIT 1",
            (scope.slot, scope.serial),
        ).fetchone()
        if latest != (final_id,):
            raise PreviewBlocked("cutover_final_commit_not_latest")
        ids = {
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT event_id FROM slot_meter_maxima WHERE epoch_id=?",
                (scope.epoch_id,),
            )
        } | {final_id}
        if len(ids) > 1000:
            raise PreviewBlocked("cutover_evidence_limit")
        events = {}
        for event_id in sorted(ids):
            row = conn.execute(
                "SELECT document_json,archive_id FROM web_observations WHERE event_id=?",
                (event_id,),
            ).fetchone()
            if not row or row[1] is not None:
                raise PreviewBlocked("cutover_embedded_final_evidence_required")
            event = json.loads(row[0])
            validate_event(event)
            events[event_id] = event
        if not conn.execute(
            "SELECT 1 FROM slot_meter_assignments WHERE event_id=? AND epoch_id=?",
            (final_id, scope.epoch_id),
        ).fetchone():
            raise PreviewBlocked("cutover_final_epoch_assignment_missing")
    projection = project_epoch(
        epoch, [EpochObservation(scope.epoch_id, e) for e in events.values()]
    )
    if projection.issues:
        raise PreviewBlocked("cutover_existing_counter_review")
    return epoch, events, events[final_id]


def check_evidence(target, binding, evidence, *, at):
    keys(evidence, "format origin target_registry_sha256 scope old new fence probe")
    if (
        evidence["format"] != "komi.cutover.synthetic-evidence.v1"
        or evidence["origin"] != "synthetic_fixture"
    ):
        raise PreviewBlocked("cutover_synthetic_evidence_only")
    if evidence["target_registry_sha256"] != binding["registry_sha256"]:
        raise PreviewBlocked("cutover_registry_mismatch")
    scope = scope_of(evidence["scope"])
    old, new, fence = (evidence[k] for k in ("old", "new", "fence"))
    keys(
        old,
        "boot_id schedules_disabled remaining_writers final_event_id final_commit_at drained_at lock_released_at snapshot_closed_at snapshot_sha256",
    )
    keys(
        new,
        "boot_id state trigger_enabled active_writers registration_scope_sha256 registration_eligible",
    )
    keys(fence, "kind scope_sha256 validation_boundary witness")
    for who in (old, new):
        if not isinstance(who["boot_id"], str) or not re.fullmatch(
            "[a-f0-9]{32}", who["boot_id"]
        ):
            raise PreviewBlocked("cutover_boot_identity_unverified")
    if old["boot_id"] == new["boot_id"]:
        raise PreviewBlocked("cutover_boot_identity_reused")
    if (
        old["schedules_disabled"] is not True
        or type(old["remaining_writers"]) is not dict
        or set(old["remaining_writers"]) != COMPONENTS
        or any(type(n) is not int or n != 0 for n in old["remaining_writers"].values())
    ):
        raise PreviewBlocked("cutover_old_writer_not_drained")
    if (
        new["state"] != "inactive"
        or new["trigger_enabled"] is not False
        or type(new["active_writers"]) is not int
        or new["active_writers"] != 0
    ):
        raise PreviewBlocked("cutover_candidate_already_started")
    scope_hash = digest(asdict(scope))
    if (
        new["registration_eligible"] is not True
        or new["registration_scope_sha256"] != scope_hash
    ):
        raise PreviewBlocked("cutover_registration_scope_unverified")
    if fence != {
        "kind": "existing_durable_lab_authority",
        "scope_sha256": scope_hash,
        "validation_boundary": "same_transaction_as_commit",
        "witness": "separate_lab_backup_boundary",
    }:
        raise PreviewBlocked("cutover_cross_database_fence_missing")
    if old["snapshot_sha256"] != binding["source_snapshot_sha256"]:
        raise PreviewBlocked("cutover_final_snapshot_unbound")
    commit, drained, released, closed = (
        stamp(old[k])
        for k in (
            "final_commit_at",
            "drained_at",
            "lock_released_at",
            "snapshot_closed_at",
        )
    )
    if not commit <= drained <= released <= closed:
        raise PreviewBlocked("cutover_snapshot_precedes_drain")
    epoch, events, final = target_scope(target, scope, old["final_event_id"])
    probe = evidence["probe"]
    validate_event(probe)
    p = probe["payload"]
    left = final["payload"]
    if (p["slot"], p["serial"], p.get("meter_epoch_id")) != (
        scope.slot,
        scope.serial,
        scope.epoch_id,
    ):
        raise PreviewBlocked("cutover_probe_scope_unverified")
    observed, first = stamp(left["observed_at"]), stamp(p["observed_at"])
    now = stamp(at)
    if not observed <= commit <= closed <= first <= now or now - first > timedelta(
        seconds=POLICY["freshness_seconds"]
    ):
        raise PreviewBlocked("cutover_meter_time_or_freshness_unverified")
    if (
        stamp(p["reading"]["collected_at"]) != first
        or stamp(left["reading"]["collected_at"]) != observed
    ):
        raise PreviewBlocked("cutover_meter_time_unverified")
    if first - observed > timedelta(seconds=POLICY["gap_budget_seconds"]):
        raise PreviewBlocked("cutover_gap_exceeds_rehearsal_budget")
    if (
        p["reading"]["host"] != left["reading"]["host"]
        or p["reading"]["warnings"]
        or left["reading"]["warnings"]
        or p["reading"]["auth_state"] != left["reading"]["auth_state"]
        or p["reading"]["auth_state"] == "public_fallback"
        or any(
            c["confidence"] != "verified"
            for e in (p, left)
            for c in e["reading"]["counters"]
        )
    ):
        raise PreviewBlocked("cutover_meter_readiness_unverified")
    for event in (p, left):
        reading = event["reading"]
        require_consistent_counters(
            MeterReading(
                **{
                    **reading,
                    "counters": tuple(
                        WebCounterValue(**c) for c in reading["counters"]
                    ),
                }
            )
        )
        device = {
            c["canonical_field"]: c["count"]
            for c in reading["counters"]
            if not c["subject_type"]
        }
        if not reconcile_web_counters(device).billing_safe:
            raise PreviewBlocked("cutover_counter_relationships_unverified")
    before, after = counter_values(final), counter_values(probe)
    if before.keys() != after.keys() or TOTAL not in before:
        raise PreviewBlocked("cutover_meter_counters_missing")
    if any(after[k] < before[k] for k in before):
        raise PreviewBlocked("cutover_reset_or_lower_counter")
    projection = project_epoch(
        epoch,
        [
            *(EpochObservation(scope.epoch_id, e) for e in events.values()),
            EpochObservation(scope.epoch_id, probe),
        ],
    )
    if projection.issues:
        raise PreviewBlocked("cutover_counter_continuity_unverified")
    delta = after[TOTAL] - before[TOTAL]
    if delta.denominator != 1:
        raise PreviewBlocked("cutover_total_not_integer")
    return scope, {
        "old_total": int(before[TOTAL]),
        "probe_total": int(after[TOTAL]),
        "observed_interval_delta": int(delta),
        "observed_gap_seconds": (first - observed).total_seconds(),
        "timeline_utc": {
            "final_observed_at": observed.isoformat(),
            "final_commit_at": commit.isoformat(),
            "drained_at": drained.isoformat(),
            "lock_released_at": released.isoformat(),
            "snapshot_closed_at": closed.isoformat(),
            "probe_at": first.isoformat(),
        },
        "bangkok_dates": [
            observed.astimezone(THAI).date().isoformat(),
            first.astimezone(THAI).date().isoformat(),
        ],
        "full_calendar_day_proven": False,
        "billing_write_allowed": False,
    }


def plan(target, source, evidence, *, at, acknowledged=False):
    result = {
        "format": FORMAT,
        "status": "blocked",
        "ready_for_synthetic_rehearsal": False,
        "physical_cutover_ready": False,
        "cutover_allowed": False,
        "apply_available": False,
        "physical_missing_evidence": list(PHYSICAL_GAPS),
        "issues": [],
        "steps": list(STEPS),
        "continuity": None,
    }
    result["evaluation_clock"] = {"synthetic": True, "at": at}
    try:
        binding = registry(target, source, acknowledged=acknowledged)
        scope, continuity = check_evidence(target, binding, evidence, at=at)
        # A second complete binding rejects source/target mutations during
        # inspection. No stop, ownership claim, migration or DB write occurs.
        if registry(target, source, acknowledged=acknowledged) != binding:
            raise PreviewBlocked("cutover_binding_changed_during_review")
        document = {
            "format": FORMAT,
            "registry_sha256": binding["registry_sha256"],
            "source_state_sha256": binding["source_state_sha256"],
            "evidence_sha256": digest(evidence),
            "scope": asdict(scope),
            "policy": POLICY,
            "runtime_contract_sha256": contracts(),
            "planner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        }
        result.update(
            status="synthetic_plan_ready",
            ready_for_synthetic_rehearsal=True,
            registry=binding,
            plan_document=document,
            plan_sha256=digest(document),
            continuity=continuity,
        )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RecursionError,
        sqlite3.Error,
        RuntimeError,
    ) as error:
        code = (
            str(error)
            if isinstance(error, PreviewBlocked)
            else "cutover_evidence_unavailable"
        )
        result["issues"] = [code]
    return result


def recheck(previous, target, source, evidence, *, at, acknowledged=False):
    current = plan(target, source, evidence, at=at, acknowledged=acknowledged)
    if (
        type(previous) is not dict
        or previous.get("format") != FORMAT
        or previous.get("cutover_allowed") is not False
        or previous.get("physical_cutover_ready") is not False
        or previous.get("apply_available") is not False
        or previous.get("ready_for_synthetic_rehearsal") is not True
        or previous.get("plan_sha256") != digest(previous.get("plan_document"))
        or current.get("plan_sha256") != previous.get("plan_sha256")
    ):
        current.update(
            status="blocked", ready_for_synthetic_rehearsal=False, continuity=None
        )
        current["issues"] = sorted(
            set(current["issues"] + ["cutover_plan_changed_recheck_required"])
        )
    return current


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("registry", "plan", "recheck", "rehearse"))
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--provenance", required=True)
    parser.add_argument("--sanitized-copy", action="store_true")
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--previous-plan", type=Path)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument(
        "--scenario",
        choices=(
            "handoff",
            "restart_before_commit",
            "restart_after_commit",
            "rollback_after_new_commit",
        ),
        default="handoff",
    )
    parser.add_argument(
        "--at", help="Explicit simulated timestamp; no physical readiness claim"
    )
    args = parser.parse_args(argv)
    source = CopySelection(args.source_root, args.database, args.provenance)
    try:
        if args.command == "registry":
            result = registry(args.target, source, acknowledged=args.sanitized_copy)
        else:
            if args.evidence is None or args.at is None:
                raise PreviewBlocked("cutover_evidence_and_clock_required")
            evidence = read_json(args.evidence)
            if args.command == "plan":
                result = plan(
                    args.target,
                    source,
                    evidence,
                    at=args.at,
                    acknowledged=args.sanitized_copy,
                )
            else:
                if args.previous_plan is None:
                    raise PreviewBlocked("cutover_previous_plan_required")
                previous = read_json(args.previous_plan)
                if args.command == "recheck":
                    result = recheck(
                        previous,
                        args.target,
                        source,
                        evidence,
                        at=args.at,
                        acknowledged=args.sanitized_copy,
                    )
                else:
                    if args.workspace is None:
                        raise PreviewBlocked("cutover_new_lab_workspace_required")
                    sys.path.insert(0, str(ROOT / "tools/lab"))
                    from collector_cutover_rehearsal import rehearse

                    result = rehearse(
                        previous,
                        args.target,
                        source,
                        evidence,
                        args.workspace,
                        at=args.at,
                        acknowledged=args.sanitized_copy,
                        scenario=args.scenario,
                    )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RecursionError,
        sqlite3.Error,
        RuntimeError,
    ) as error:
        result = {
            "status": "blocked",
            "issues": [
                str(error)
                if isinstance(error, PreviewBlocked)
                else "cutover_evidence_unavailable"
            ],
            "cutover_allowed": False,
            "physical_cutover_ready": False,
            "apply_available": False,
        }
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 2 if result.get("status") == "blocked" else 0


if __name__ == "__main__":
    raise SystemExit(main())
