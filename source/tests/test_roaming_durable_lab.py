"""The durable synthetic coordinator is isolated from production and customer DBs."""
import errno
import json
from pathlib import Path
import subprocess
import sys

import pytest


LAB = Path(__file__).resolve().parents[2] / "tools" / "lab"


@pytest.fixture
def authority(monkeypatch):
    monkeypatch.syspath_prepend(str(LAB))
    import roaming_authority
    return roaming_authority


def test_real_collectors_and_external_authority_entry_point(tmp_path):
    completed = subprocess.run([sys.executable, "-B", str(LAB / "roaming_cluster_lab.py")],
                               cwd=tmp_path, capture_output=True, text=True, timeout=90)
    assert completed.returncode == 0, completed.stderr
    output = json.loads(completed.stdout)
    assert output["passed"] and output["synthetic"]
    assert [(case["initial_writer"], case["takeover_writer"]) for case in output["cases"]] == [
        ("primary", "standby"), ("standby", "primary")]
    assert all(case["committed_observations"] == 3 and
               (case["first_total"], case["last_total"]) == (100, 130) for case in output["cases"])


def test_one_physical_authority_owns_ledger_and_reprovision_is_rejected(authority, tmp_path):
    directory = tmp_path / "existing"
    authority.initialize(directory)
    with authority.open_authority(directory, [("one", "lab")]) as owner:
        assert owner.request(None, {"op": "schedule", "scope": "lab", "id": "window"}) == "window"
        code = ("import pathlib,sys; sys.path.insert(0, sys.argv[1]); "
                "from roaming_authority import open_authority; "
                "guard=open_authority(pathlib.Path(sys.argv[2]), []); guard.__enter__()")
        second = subprocess.run([sys.executable, "-B", "-c", code, str(LAB), str(directory)],
                                capture_output=True, text=True, timeout=10)
        assert second.returncode and "Unavailable" in second.stderr
        with pytest.raises(FileExistsError):
            authority.initialize(directory)
    with authority.open_authority(directory, [("one", "lab")]) as reopened:
        assert reopened.state["work"] == {"lab": {"window": None}}
        assert reopened.state["term"] > owner.state["term"]


@pytest.mark.parametrize("damage", ["altered", "truncated"])
def test_corrupted_ledger_fails_closed_and_preserves_evidence(authority, tmp_path, damage):
    directory = tmp_path / "corrupt"
    authority.initialize(directory)
    ledger = directory / "ledger.json"
    data = json.loads(ledger.read_bytes())
    data["state"]["term"] += 1
    corrupt = json.dumps(data).encode() if damage == "altered" else ledger.read_bytes()[:-7]
    ledger.write_bytes(corrupt)
    with pytest.raises((authority.Unavailable, ValueError)), authority.open_authority(directory, [("one", "lab")]):
        pytest.fail("corrupt ledger opened")
    assert ledger.read_bytes() == corrupt


@pytest.mark.parametrize("already_replaced", [False, True])
def test_no_ack_on_disk_full_and_uncertain_replace_recovers(authority, tmp_path, monkeypatch, already_replaced):
    directory = tmp_path / "interrupted"
    authority.initialize(directory)
    with authority.open_authority(directory, [("one", "lab")]) as store:
        store.request(None, {"op": "schedule", "scope": "lab", "id": "window"})
        token = store.request("one", {"op": "acquire", "scope": "lab", "ttl": 30})
        event = {"op": "commit", "lease": token, "id": "window", "total": 10,
                 "observed_at": "2030-01-01T12:00:00+00:00"}
        with monkeypatch.context() as patch:
            original = authority.replace_snapshot
            def disk_error(*args):
                if already_replaced:
                    original(*args)
                raise OSError(errno.ENOSPC, "synthetic no space")
            patch.setattr(authority, "replace_snapshot", disk_error)
            with pytest.raises(OSError):
                store.request("one", event)
        with pytest.raises(authority.Unavailable):
            store.request(None, {"op": "inspect"})
    with authority.open_authority(directory, [("one", "lab")]) as resumed:
        with pytest.raises(authority.Fenced):
            resumed.request("one", event)
        event["lease"] = resumed.request("one", {"op": "acquire", "scope": "lab", "ttl": 30})
        pending = resumed.request("one", {"op": "next", "lease": event["lease"]})
        assert pending == (None if already_replaced else "window")
        resumed.request("one", event)
        assert resumed.request("one", {"op": "next", "lease": event["lease"]}) is None
        with pytest.raises(authority.Fenced):
            resumed.request("one", {**event, "observed_at": "2030-01-01T11:00:00+00:00"})


def test_lab_scope_matches_reader_scope_document(authority):
    from services.reader_jobs import ReadScope
    from roaming_cluster_lab import SCOPE

    assert SCOPE == ReadScope(company_id="lab", serial="synthetic", slot=0,
                              settings_revision="fixture", epoch_id="fixture-epoch").document()
