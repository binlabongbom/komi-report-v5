"""Authority-only rollback must not revive a stale lease or forget a committed meter."""
import json
from pathlib import Path
import shutil

import pytest


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "tools" / "lab"))
    import roaming_authority as authority

    ledger = tmp_path / "authority-storage" / "journal"
    witness = tmp_path / "independent-storage" / "witness"
    ledger.parent.mkdir()
    witness.parent.mkdir()
    authority.initialize(ledger, witness_directory=witness)
    return authority, ledger, witness


MEMBERS = [("first", "meter"), ("second", "meter")]
ACQUIRE = {"op": "acquire", "scope": "meter", "ttl": 30}


def schedule(owner, slot):
    return owner.request(None, {"op": "schedule", "scope": "meter", "id": slot})


def commit(owner, member, lease, slot, total):
    return owner.request(member, {"op": "commit", "lease": lease, "id": slot, "total": total,
                                 "observed_at": "2030-01-01T12:00:00Z"})


def test_restore_rejects_older_valid_backup_and_accepts_latest_witnessed_history(lab, tmp_path):
    authority, ledger, witness = lab
    with authority.open_authority(ledger, MEMBERS, witness_directory=witness) as owner:
        old = owner.request("first", ACQUIRE)
        schedule(owner, "a")
        commit(owner, "first", old, "a", 100)
        stale_backup = (ledger / "ledger.json").read_bytes()
        schedule(owner, "b")
        original_receipt = commit(owner, "first", old, "b", 110)
        latest_backup = (ledger / "ledger.json").read_bytes()
    restored = tmp_path / "restored"
    shutil.copytree(ledger, restored)
    # The stale envelope is internally valid; this is a historical rollback, not bit rot.
    (restored / "ledger.json").write_bytes(stale_backup)
    assert authority.read_record(restored / "ledger.json")["term"] == old["term"]
    witness_checkpoint = (witness / "checkpoint.json").read_bytes()
    with pytest.raises(authority.Fenced), authority.open_authority(restored, MEMBERS, witness_directory=witness):
        pytest.fail("restored stale state admitted a worker")
    assert (restored / "ledger.json").read_bytes() == stale_backup
    assert (witness / "checkpoint.json").read_bytes() == witness_checkpoint

    (restored / "ledger.json").write_bytes(latest_backup)
    with authority.open_authority(restored, MEMBERS, witness_directory=witness) as owner:
        with pytest.raises(authority.Fenced):
            owner.request("first", {"op": "renew", "lease": old, "ttl": 30})
        fresh = owner.request("second", ACQUIRE)
        assert fresh["term"] > old["term"]
        assert commit(owner, "second", fresh, "b", 110) == original_receipt
        assert owner.request("second", {"op": "next", "lease": fresh}) is None
        schedule(owner, "c")
        receipt = commit(owner, "second", fresh, "c", 120)
        assert receipt[:3] == (fresh["term"], fresh["sequence"], "second")
        assert list(owner.request(None, {"op": "inspect"})["work"]["meter"]) == ["a", "b", "c"]


def test_missing_witness_blocks_old_owner_and_restart_until_witness_returns(lab):
    authority, ledger, witness = lab
    checkpoint = witness / "checkpoint.json"
    offline = witness / "offline.json"
    with authority.open_authority(ledger, MEMBERS, witness_directory=witness) as owner:
        token = owner.request("first", ACQUIRE)
        schedule(owner, "pending")
        original = (ledger / "ledger.json").read_bytes()
        checkpoint.rename(offline)
        with pytest.raises(authority.Unavailable):
            commit(owner, "first", token, "pending", 110)
        with pytest.raises(authority.Unavailable):
            owner.request("second", ACQUIRE)
        with pytest.raises(authority.Unavailable):
            schedule(owner, "extra")
        assert (ledger / "ledger.json").read_bytes() == original
    with pytest.raises(authority.Unavailable), authority.open_authority(ledger, MEMBERS, witness_directory=witness):
        pytest.fail("missing witness was provisioned implicitly")
    assert not checkpoint.exists()
    offline.rename(checkpoint)
    with authority.open_authority(ledger, MEMBERS, witness_directory=witness) as recovered:
        with pytest.raises(authority.Fenced):
            commit(recovered, "first", token, "pending", 110)
        fresh = recovered.request("second", ACQUIRE)
        assert recovered.request("second", {"op": "next", "lease": fresh}) == "pending"
        assert commit(recovered, "second", fresh, "pending", 110)[2] == "second"


def test_even_a_current_clone_cannot_run_alongside_its_authority(lab, tmp_path):
    authority, ledger, witness = lab
    with authority.open_authority(ledger, MEMBERS, witness_directory=witness) as owner:
        schedule(owner, "pending")
        clone = tmp_path / "other-authority"
        clone.mkdir()
        shutil.copy2(ledger / "ledger.json", clone / "ledger.json")
        (clone / "authority.lock").write_bytes(b"x")
        with pytest.raises(authority.Unavailable), authority.open_authority(clone, MEMBERS, witness_directory=witness):
            pytest.fail("a coherent clone served concurrently with the original")


@pytest.mark.parametrize("replaced", (False, True))
def test_lost_witness_confirmation_never_acks_and_retries_once(lab, monkeypatch, replaced):
    authority, ledger, witness = lab
    with authority.open_authority(ledger, MEMBERS, witness_directory=witness) as owner:
        old = owner.request("first", ACQUIRE)
        schedule(owner, "sample")
        record = owner.witness.record

        def uncertain(confirmed, pending=None):
            if pending is not None:
                return record(confirmed, pending)
            if replaced:
                record(confirmed)
            raise OSError("simulated witness sync failure")

        monkeypatch.setattr(owner.witness, "record", uncertain)
        with pytest.raises(OSError):
            commit(owner, "first", old, "sample", 100)
        with pytest.raises(authority.Unavailable):
            owner.request(None, {"op": "inspect"})
    with authority.open_authority(ledger, MEMBERS, witness_directory=witness) as owner:
        fresh = owner.request("second", ACQUIRE)
        receipt = commit(owner, "second", fresh, "sample", 100)
        assert receipt[:3] == (old["term"], old["sequence"], "first")
        assert len(owner.state["work"]["meter"]) == 1


def test_unrelated_witness_cannot_authorize_a_fresh_ledger_with_identical_work(lab, tmp_path):
    authority, ledger, witness = lab
    foreign = tmp_path / "foreign"
    foreign_witness = tmp_path / "foreign-witness"
    authority.initialize(foreign, witness_directory=foreign_witness)
    assert json.loads((foreign / "ledger.json").read_text())["state"]["work"] == {}
    with pytest.raises(authority.Fenced), authority.open_authority(ledger, MEMBERS, witness_directory=foreign_witness):
        pytest.fail("foreign witness approved genesis of another authority")


def test_reject_witness_in_ledger_backup_tree(lab):
    authority, ledger, _ = lab
    with pytest.raises(ValueError, match="separate storage"), authority.open_authority(
        ledger, MEMBERS, witness_directory=ledger / "nested"
    ):
        pytest.fail("authority accepted its backup directory as witness")
