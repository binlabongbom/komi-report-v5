"""Read-only cutover planning against actual sealed synthetic staging packages."""

from contextlib import closing
from dataclasses import asdict, replace
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

import database
from services.copy_import import preview_copy, stage_copy
from services.history_preview_model import CopySelection
from services.peer_settings_history import SettingsHistory
from services.reader_jobs import ReadScope
from services.slot_epoch_store import SlotEpochStore
from services.web_observations import WebObservationStore, _json
from test_historical_upgrade_baselines import baseline
from test_history_preview import refresh_variant
from test_import_preview import fingerprint

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/acceptance"))
import collector_cutover as cutover

AT = "2026-09-02T00:00:11+07:00"


def probe_event(scope, total=1010, subject=60, at="2026-09-02T00:00:10+07:00"):
    reading = replace(
        baseline.meter_reading(0, total, subject, datetime.fromisoformat(at)), host="192.0.2.10"
    ).to_dict()
    reading["counters"] = list(reading["counters"])
    reading["warnings"] = list(reading["warnings"])
    payload = {
        "format": "komi.web.observation.v2",
        "origin": "synthetic-probe-origin",
        "read_id": "synthetic-probe-1",
        "slot": scope.slot,
        "serial": scope.serial,
        "meter_epoch_id": scope.epoch_id,
        "printer_name": "Synthetic printer",
        "observed_at": at,
        "reading": reading,
    }
    return {"id": hashlib.sha256(_json(payload).encode()).hexdigest(), "payload": payload}


def rehash(event):
    event["id"] = hashlib.sha256(_json(event["payload"]).encode()).hexdigest()


def package(tmp_path, version="5.2.17", *, reviewed=True):
    root = tmp_path / "source"
    baseline.generate(root, version)
    path = root / "data/baseline.sqlite3"
    scope = final = None
    if reviewed:
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("UPDATE devices SET host=CASE slot WHEN 0 THEN '192.0.2.10' ELSE '192.0.2.11' END")
        # Explicit synthetic derivative. Existing schema/API only: no table or
        # schema definition is added. Public group metadata is not membership
        # authentication; the plan always keeps that physical gate on HOLD.
        store = WebObservationStore(path)
        epochs = SlotEpochStore(path)
        stamp = datetime.fromisoformat("2026-09-01T23:59:55+07:00")
        anchor = store.record(
            0,
            replace(baseline.meter_reading(0, 1008, 58, stamp), host="192.0.2.10"),
            serial="FIXTURE-0",
            printer_name="Synthetic printer",
            at=stamp,
        )
        epoch = epochs.confirm(
            epochs.preview(
                0, anchor["id"], operation="initial", actor="Synthetic reviewer", reason="Disposable cutover fixture"
            )
        )
        stamp = datetime.fromisoformat("2026-09-01T23:59:58+07:00")
        final = store.record(
            0,
            replace(baseline.meter_reading(0, 1008, 58, stamp), host="192.0.2.10"),
            serial="FIXTURE-0",
            printer_name="Synthetic printer",
            at=stamp,
            epoch_id=epoch,
        )
        epochs.assign(final["id"], epoch)
        revision = SettingsHistory(path).observe_current()
        group = hashlib.sha256(b"synthetic-cutover-group").hexdigest()
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute(
                "INSERT INTO lan_peer_group VALUES(1,?)", (json.dumps({"group_id": group, "synthetic_only": True}),)
            )
        scope = ReadScope(group, 0, "FIXTURE-0", revision, epoch)
        refresh_variant(root)
    source = CopySelection(root, "data/baseline.sqlite3", "baseline.json")
    target = tmp_path.with_name(tmp_path.name + "-sealed")
    receipt = stage_copy(preview_copy(source, acknowledged=True), target, confirmed=True)
    binding = cutover.registry(target, source, acknowledged=True)
    evidence = None
    if reviewed:
        scope_hash = cutover.digest(asdict(scope))
        evidence = {
            "format": "komi.cutover.synthetic-evidence.v1",
            "origin": "synthetic_fixture",
            "target_registry_sha256": binding["registry_sha256"],
            "scope": asdict(scope),
            "old": {
                "boot_id": "a" * 32,
                "schedules_disabled": True,
                "remaining_writers": {key: 0 for key in cutover.COMPONENTS},
                "final_event_id": final["id"],
                "final_commit_at": "2026-09-01T23:59:59+07:00",
                "drained_at": "2026-09-02T00:00:00+07:00",
                "lock_released_at": "2026-09-02T00:00:01+07:00",
                "snapshot_closed_at": "2026-09-02T00:00:02+07:00",
                "snapshot_sha256": receipt["snapshot_sha256"],
            },
            "new": {
                "boot_id": "b" * 32,
                "state": "inactive",
                "trigger_enabled": False,
                "active_writers": 0,
                "registration_scope_sha256": scope_hash,
                "registration_eligible": True,
            },
            "fence": {
                "kind": "existing_durable_lab_authority",
                "scope_sha256": scope_hash,
                "validation_boundary": "same_transaction_as_commit",
                "witness": "separate_lab_backup_boundary",
            },
            "probe": probe_event(scope),
        }
    return source, target, binding, evidence


@pytest.fixture
def prepared(tmp_path):
    return package(tmp_path)


def run_plan(prepared, *, at=AT):
    source, target, _, evidence = prepared
    return cutover.plan(target, source, evidence, at=at, acknowledged=True)


def cli(source, target, *args):
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(ROOT / "tools/acceptance/collector_cutover.py"),
            *map(str, args),
            "--target",
            str(target),
            "--source-root",
            str(source.root),
            "--database",
            source.database,
            "--provenance",
            source.provenance,
            "--sanitized-copy",
        ],
        cwd=source.root,
        env=dict(os.environ, KOMI_V53_DB_PATH=str(database.get_db_path())),
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=60,
    )
    assert not result.stderr, result.stderr
    return result.returncode, json.loads(result.stdout)


def test_registry_plan_recheck_operator_entry_is_readonly_and_never_physical_ready(prepared, tmp_path):
    source, target, binding, evidence = prepared
    before, staged = fingerprint(source.root), fingerprint(target)
    active = Path(database.get_db_path())
    active_before = active.read_bytes()
    evidence_file = tmp_path / "evidence.json"
    evidence_file.write_text(json.dumps(evidence))
    code, reg = cli(source, target, "registry")
    assert code == 0 and reg == binding
    code, result = cli(source, target, "plan", "--evidence", evidence_file, "--at", AT)
    assert code == 0 and result["ready_for_synthetic_rehearsal"], result
    assert result["continuity"]["old_total"] == 1008 and result["continuity"]["probe_total"] == 1010
    assert result["continuity"]["observed_interval_delta"] == 2
    assert result["continuity"]["bangkok_dates"] == ["2026-09-01", "2026-09-02"]
    assert not result["continuity"]["full_calendar_day_proven"]
    assert result["continuity"]["observed_gap_seconds"] == 12
    assert result["physical_missing_evidence"] and not any(
        result[k] for k in ("cutover_allowed", "physical_cutover_ready", "apply_available")
    )
    previous = tmp_path / "plan.json"
    previous.write_text(json.dumps(result))
    code, rechecked = cli(
        source,
        target,
        "recheck",
        "--evidence",
        evidence_file,
        "--previous-plan",
        previous,
        "--at",
        "2026-09-02T00:00:20+07:00",
    )
    assert code == 0 and rechecked["plan_sha256"] == result["plan_sha256"]
    assert fingerprint(source.root) == before and fingerprint(target) == staged
    assert database.get_db_path() == active and active.read_bytes() == active_before


@pytest.mark.parametrize("component", sorted(cutover.COMPONENTS))
def test_each_old_writer_must_finish_even_after_stop_ack(prepared, component):
    prepared[3]["old"]["remaining_writers"][component] = 1
    result = run_plan(prepared)
    assert result["status"] == "blocked" and result["issues"] == ["cutover_old_writer_not_drained"]
    assert result["continuity"] is None


@pytest.mark.parametrize(
    "damage",
    (
        "schedule_enabled",
        "candidate_running",
        "candidate_trigger",
        "registration",
        "scope",
        "fence",
        "witness",
        "snapshot",
        "clock",
        "drain",
        "same_boot",
        "missing_field",
        "real_evidence",
    ),
)
def test_unproven_lifecycle_scope_snapshot_and_fence_never_enable_rehearsal(prepared, damage):
    e = prepared[3]
    if damage == "schedule_enabled":
        e["old"]["schedules_disabled"] = False
    elif damage == "candidate_running":
        e["new"]["active_writers"] = 1
    elif damage == "candidate_trigger":
        e["new"]["trigger_enabled"] = True
    elif damage == "registration":
        e["new"]["registration_eligible"] = False
    elif damage == "scope":
        e["new"]["registration_scope_sha256"] = "0" * 64
    elif damage == "fence":
        e["fence"]["kind"] = "per_database_path_lock"
    elif damage == "witness":
        e["fence"]["witness"] = "copied_with_old_database"
    elif damage == "snapshot":
        e["old"]["snapshot_sha256"] = "0" * 64
    elif damage == "clock":
        e["old"]["final_commit_at"] = "2026-09-01T23:59:59"
    elif damage == "drain":
        e["old"]["snapshot_closed_at"] = "2026-09-01T23:59:59+07:00"
    elif damage == "same_boot":
        e["new"]["boot_id"] = e["old"]["boot_id"]
    elif damage == "missing_field":
        del e["old"]["lock_released_at"]
    else:
        e["origin"] = "operator_installed"
    result = run_plan(prepared)
    assert (
        result["status"] == "blocked" and not result["ready_for_synthetic_rehearsal"] and result["continuity"] is None
    )
    assert not result["cutover_allowed"]


@pytest.mark.parametrize(
    "damage",
    (
        "reset",
        "missing_counter",
        "missing_total",
        "null_count",
        "inferred",
        "public_fallback",
        "different_serial",
        "different_epoch",
        "subject_zero_lost",
        "different_company",
        "different_settings",
        "different_schema",
    ),
)
def test_meter_identity_epoch_and_verified_counter_coverage_are_required(prepared, damage):
    e = prepared[3]
    p = e["probe"]["payload"]
    counters = p["reading"]["counters"]
    if damage == "reset":
        counters[0]["count"] = 3
    elif damage == "missing_counter":
        counters.pop()
    elif damage == "missing_total":
        p["reading"]["counters"] = [c for c in counters if c["canonical_field"] != "counter.total.total"]
    elif damage == "null_count":
        counters[0]["count"] = None
    elif damage == "inferred":
        counters[0]["confidence"] = "inferred"
    elif damage == "public_fallback":
        p["reading"]["auth_state"] = "public_fallback"
    elif damage == "different_serial":
        p["serial"] = "OTHER"
    elif damage == "different_epoch":
        p["meter_epoch_id"] = "0" * 64
    elif damage == "subject_zero_lost":
        for c in counters:
            if c["subject_id"] == "007":
                c["subject_id"] = "7"
    elif damage in ("different_company", "different_settings"):
        key = "company_id" if damage == "different_company" else "settings_revision"
        e["scope"][key] = "0" * 64
        new_hash = cutover.digest(e["scope"])
        e["fence"]["scope_sha256"] = e["new"]["registration_scope_sha256"] = new_hash
    else:
        p["reading"]["schema_version"] = "changed-mapping"
    rehash(e["probe"])
    result = run_plan(prepared)
    assert result["status"] == "blocked" and result["continuity"] is None and not result["cutover_allowed"]


def test_verified_zero_interval_is_zero_without_adding_initial_cumulative(prepared):
    scope = cutover.scope_of(prepared[3]["scope"])
    prepared[3]["probe"] = probe_event(scope, 1008, 58)
    result = run_plan(prepared)
    assert result["ready_for_synthetic_rehearsal"], result
    assert result["continuity"]["old_total"] == 1008 and result["continuity"]["observed_interval_delta"] == 0


@pytest.mark.parametrize("at", ("2026-09-02T00:06:00+07:00", "2026-09-02T00:00:09+07:00"))
def test_stale_or_future_meter_is_never_current_readiness(prepared, at):
    result = run_plan(prepared, at=at)
    assert result["status"] == "blocked" and result["continuity"] is None


@pytest.mark.parametrize("damage", ("source", "target", "receipt", "evidence", "forged_apply"))
def test_change_after_preview_invalidates_the_plan_without_repair(prepared, tmp_path, damage):
    source, target, _, evidence = prepared
    previous = run_plan(prepared)
    assert previous["ready_for_synthetic_rehearsal"], previous
    if damage == "source":
        path = source.root / source.provenance
        path.write_text(path.read_text() + " ")
    elif damage == "target":
        (target / "unexpected.txt").write_text("synthetic mutation")
    elif damage == "receipt":
        p = target / "receipt.json"
        r = json.loads(p.read_text())
        r["extra"] = "changed"
        p.write_text(json.dumps(r))
    elif damage == "evidence":
        evidence["old"]["boot_id"] = "c" * 32
    else:
        previous["cutover_allowed"] = True
    before, staged = fingerprint(source.root), fingerprint(target)
    result = cutover.recheck(previous, target, source, evidence, at=AT, acknowledged=True)
    assert result["status"] == "blocked" and not result["ready_for_synthetic_rehearsal"]
    assert fingerprint(source.root) == before and fingerprint(target) == staged


@pytest.mark.parametrize("version", ("5.2.4", "5.2.12", "5.2.17"))
def test_legacy_copy_never_gets_an_inferred_epoch_or_membership(tmp_path, version):
    source, target, binding, _ = package(tmp_path, version, reviewed=False)
    scope = ReadScope("synthetic", 0, "FIXTURE-0", "settings", "a" * 64)
    with pytest.raises(cutover.PreviewBlocked, match="cutover_membership_or_settings_scope_unverified"):
        cutover.target_scope(target, scope, "b" * 64)
    assert binding["source_version"] == version
    before = fingerprint(target)
    with closing(sqlite3.connect((target / "data/database.sqlite3").as_uri() + "?mode=ro", uri=True)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM slot_meter_heads").fetchone() == (0,)
    assert fingerprint(target) == before


def test_checker_never_calls_service_vault_writer_or_source_sqlite(prepared, monkeypatch):
    source, target, _, _ = prepared
    from services.reader_jobs import ReaderJobs
    from services.reader_election import ReaderElection
    from komi_snmp_profiler import credential_store

    def forbidden(*a, **k):
        pytest.fail("Read-only checker invoked runtime/credential/write behavior")

    actual = sqlite3.connect

    def connect(path, *a, **k):
        assert str(source.root) not in str(path) and "mode=ro" in str(path)
        return actual(path, *a, **k)

    monkeypatch.setattr(database, "init_db", forbidden)
    monkeypatch.setattr(database, "set_db_path", forbidden)
    monkeypatch.setattr(ReaderJobs, "__init__", forbidden)
    monkeypatch.setattr(ReaderElection, "__init__", forbidden)
    monkeypatch.setattr(credential_store, "platform_credential_store", forbidden)
    monkeypatch.setattr(sqlite3, "connect", connect)
    result = run_plan(prepared)
    assert result["ready_for_synthetic_rehearsal"], result
    # Release only these traps before the database fixture restores its path.
    monkeypatch.undo()


@pytest.mark.parametrize("time,ready", (("2026-09-02T00:01:28+07:00", True), ("2026-09-02T00:01:29+07:00", False)))
def test_explicit_synthetic_gap_budget_is_enforced(prepared, time, ready):
    from datetime import timedelta

    scope = cutover.scope_of(prepared[3]["scope"])
    prepared[3]["probe"] = probe_event(scope, at=time)
    at = (datetime.fromisoformat(time) + timedelta(seconds=1)).isoformat()
    result = run_plan(prepared, at=at)
    assert result["ready_for_synthetic_rehearsal"] is ready
    assert not result["cutover_allowed"]


def test_runtime_contract_change_invalidates_existing_plan(prepared, monkeypatch):
    source, target, _, evidence = prepared
    previous = run_plan(prepared)
    monkeypatch.setattr(cutover, "contracts", lambda: "0" * 64)
    result = cutover.recheck(previous, target, source, evidence, at=AT, acknowledged=True)
    assert not result["ready_for_synthetic_rehearsal"] and result["status"] == "blocked"


def test_copy_acknowledgement_is_required_before_any_inspection(prepared):
    source, target, _, evidence = prepared
    result = cutover.plan(target, source, evidence, at=AT)
    assert result["issues"] == ["sanitized_disposable_copy_required"] and not result["cutover_allowed"]
