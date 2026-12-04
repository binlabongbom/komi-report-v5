"""Candidate completeness and unchanged release/activation safety boundaries."""
import importlib.util
import json
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
SUPPORT = ROOT / "tools/ci"
sys.path.insert(0, str(SUPPORT))
spec = importlib.util.spec_from_file_location("candidate_runner", SUPPORT / "run_integration_candidate.py")
candidate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(candidate)


def test_plan_covers_every_desktop_file_once():
    shards = candidate.load_plan()
    assert len(shards) == 8
    assert "test_historical_upgrade_baselines.py" in {f for s in shards for f in s["files"]}


@pytest.mark.parametrize("damage", ["missing", "duplicate", "release"])
def test_incomplete_or_release_plan_never_runs(tmp_path, damage):
    plan = json.loads(candidate.PLAN.read_text())
    if damage == "missing":
        plan["shards"][0]["files"].pop()
    elif damage == "duplicate":
        plan["shards"][0]["files"].append(plan["shards"][1]["files"][0])
    else:
        plan["shards"][0]["files"].append("test_release_builder.py")
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan))
    with pytest.raises(ValueError):
        candidate.load_plan(path)


def test_release_guard_still_blocks_the_current_update_runtime(tmp_path):
    from tools.release_evidence import ReleaseContractError, assert_no_update_runtime_paths
    target = tmp_path / "runtime-subset/source/services"
    target.mkdir(parents=True)
    shutil.copyfile(ROOT / "source/services/update_service.py", target / "update_service.py")
    # This is a before-build blocker, NOT approval to weaken the release gate.
    with pytest.raises(ReleaseContractError, match="Phase 3 Update runtime path found"):
        assert_no_update_runtime_paths(tmp_path / "runtime-subset")


def test_native_update_and_authority_are_still_unprovisioned():
    from services import update_service
    from services.update_coordinator import ApplyCoordinator
    assert update_service.TRUSTED_POLICY_SHA256 is None
    assert update_service.configured_policy() is None
    coordinator = ApplyCoordinator(None)
    with pytest.raises(update_service.UpdateBlocked, match="native_coordinator_unavailable"):
        coordinator.apply(None, confirmed=True)
