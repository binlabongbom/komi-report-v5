"""Existing durable authority/witness with fake Collector transitions only."""

import json
import sys
import shutil

import pytest

from test_collector_cutover_plan import prepared as prepared
from test_collector_cutover_plan import cli, run_plan, rehash, AT, ROOT
from test_import_preview import fingerprint

sys.path.insert(0, str(ROOT / "tools/lab"))
import collector_cutover_rehearsal as lab


@pytest.mark.parametrize("scenario", lab.SCENARIOS)
def test_operator_rehearsal_one_writer_replay_and_rollback_preserve_source(prepared, tmp_path, scenario):
    source, target, _, evidence = prepared
    previous = run_plan(prepared)
    assert previous["ready_for_synthetic_rehearsal"], previous
    old, staged = fingerprint(source.root), fingerprint(target)
    ep, pp = tmp_path / "evidence.json", tmp_path / "plan.json"
    ep.write_text(json.dumps(evidence))
    pp.write_text(json.dumps(previous))
    workspace = tmp_path.with_name(tmp_path.name + "-rehearsal")
    code, result = cli(
        source,
        target,
        "rehearse",
        "--evidence",
        ep,
        "--previous-plan",
        pp,
        "--workspace",
        workspace,
        "--scenario",
        scenario,
        "--at",
        AT,
    )
    assert code == 0 and result["status"] == "synthetic_rehearsal_complete", result
    assert result["maximum_active_fake_collectors"] == 1 and result["simultaneous_candidate_grants"] == 1
    assert result["unique_committed_observations"] == 2 and result["observed_interval_delta"] == 2
    assert result["replay_added_usage"] == 0 and result["fenced_attempts"] >= 4
    assert result["source_and_staging_unchanged"] and result["new_commit_preserved"]
    assert not any(result[k] for k in ("physical_cutover_ready", "cutover_allowed", "apply_available"))
    if scenario == "rollback_after_new_commit":
        assert result["stale_rollback_refused"] is True
    assert json.loads((workspace / "result.json").read_text()) == result
    assert fingerprint(source.root) == old and fingerprint(target) == staged


@pytest.mark.parametrize("damage", ("source_changed", "old_still_writes"))
def test_no_lab_workspace_or_start_after_rejected_recheck(prepared, tmp_path, damage):
    source, target, _, evidence = prepared
    previous = run_plan(prepared)
    if damage == "source_changed":
        path = source.root / source.provenance
        path.write_text(path.read_text() + " ")
    else:
        evidence["old"]["remaining_writers"]["polls"] = 1
    workspace = tmp_path.with_name(tmp_path.name + "-rehearsal")
    result = lab.rehearse(previous, target, source, evidence, workspace, at=AT, acknowledged=True)
    assert result["status"] == "blocked" and not workspace.exists()
    assert not result["cutover_allowed"]


@pytest.mark.parametrize("where", ("exists", "source", "target", "active"))
def test_lab_workspace_never_overwrites_or_overlaps_input_and_effective_data(prepared, tmp_path, where):
    source, target, _, evidence = prepared
    previous = run_plan(prepared)
    if where == "exists":
        workspace = tmp_path.with_name(tmp_path.name + "-existing")
        workspace.mkdir()
        (workspace / "keep.txt").write_text("keep")
    else:
        workspace = {"source": source.root, "target": target, "active": tmp_path}[where] / "lab"
    ep, pp = tmp_path / "evidence.json", tmp_path / "plan.json"
    ep.write_text(json.dumps(evidence))
    pp.write_text(json.dumps(previous))
    code, result = cli(
        source, target, "rehearse", "--evidence", ep, "--previous-plan", pp, "--workspace", workspace, "--at", AT
    )
    assert code == 2 and result["status"] == "blocked"
    if where == "exists":
        assert (workspace / "keep.txt").read_text() == "keep"
    else:
        assert not workspace.exists()


def test_missing_lab_witness_cannot_start_any_fake_collector(prepared, tmp_path, monkeypatch):
    source, target, _, evidence = prepared
    previous = run_plan(prepared)
    original = lab.authority.initialize

    def missing(directory, *, witness_directory):
        original(directory, witness_directory=witness_directory)
        (witness_directory / "checkpoint.json").unlink()

    monkeypatch.setattr(lab.authority, "initialize", missing)
    workspace = tmp_path.with_name(tmp_path.name + "-rehearsal")
    before, staged = fingerprint(source.root), fingerprint(target)
    with pytest.raises(lab.Unavailable):
        lab.rehearse(previous, target, source, evidence, workspace, at=AT, acknowledged=True)
    assert not (workspace / "result.json").exists()
    assert fingerprint(source.root) == before and fingerprint(target) == staged


def test_inconsistent_total_and_breakdown_cannot_authorize_even_synthetic_readiness(prepared):
    # Independent counterexample: total1010 vs print1011, copy0. Every counter
    # is monotonic, but the existing reconciliation rules require review.
    for counter in prepared[3]["probe"]["payload"]["reading"]["counters"]:
        if counter["canonical_field"] == "counter.print.total":
            counter["count"] = 1011
    rehash(prepared[3]["probe"])
    result = run_plan(prepared)
    assert result["status"] == "blocked" and result["continuity"] is None


def test_plan_cannot_silently_target_a_byte_identical_copy_at_another_destination(prepared, tmp_path):
    from test_collector_cutover_plan import cutover

    source, target, _, evidence = prepared
    previous = run_plan(prepared)
    clone = tmp_path.with_name(tmp_path.name + "-clone")
    shutil.copytree(target, clone)
    result = cutover.recheck(previous, clone, source, evidence, at=AT, acknowledged=True)
    assert result["status"] == "blocked" and not result["ready_for_synthetic_rehearsal"]
