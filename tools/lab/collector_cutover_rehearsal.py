"""Fake Collector lifetimes over the existing durable authority lab only.

No OS service, printer, network, app activation, SQLite write or launcher. The
authority and witness directories model a protected external transaction/backup
boundary; sharing this lab filesystem is not a production consensus proof.
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/acceptance"))
sys.path.insert(0, str(ROOT / "tools/lab"))

import collector_cutover as checks
import roaming_authority as authority
from roaming_fencing import Fenced, Unavailable
from services.copy_import import _new_destination, _write_json
from services.slot_meter_continuity import EpochObservation, project_epoch

SCENARIOS = (
    "handoff",
    "restart_before_commit",
    "restart_after_commit",
    "rollback_after_new_commit",
)


class FakeCollector:
    def __init__(self, member, owner, scope):
        self.member, self.owner, self.scope = member, owner, scope
        self.active = False
        self.token = None

    def start(self):
        try:
            self.token = self.owner.request(
                self.member, {"op": "acquire", "scope": self.scope, "ttl": 60}
            )
        except Fenced:
            return False
        self.active = True
        return True

    def stop_and_drain(self):
        self.active = False


def publish(owner, member, token, scope, key, reading):
    owner.request(None, {"op": "schedule", "scope": scope, "id": key})
    return owner.request(
        member, {"op": "publish", "lease": token, "id": key, "reading": reading}
    )


def rehearse(
    previous,
    target,
    source,
    evidence,
    workspace,
    *,
    at,
    acknowledged=False,
    scenario="handoff",
):
    if scenario not in SCENARIOS:
        raise ValueError("Unknown fixed lab scenario")
    checked = checks.recheck(
        previous, target, source, evidence, at=at, acknowledged=acknowledged
    )
    if not checked["ready_for_synthetic_rehearsal"]:
        return checked
    baseline = checks.registry(target, source, acknowledged=acknowledged)
    root = _new_destination(workspace, (Path(target), source.root))
    root.mkdir(mode=0o700)
    _write_json(
        root / "workspace.json",
        {
            "kind": "komi.cutover.rehearsal.v1",
            "synthetic": True,
            "no_runtime_actions": True,
        },
    )
    scope = checks.scope_of(evidence["scope"])
    document = scope.document()
    epoch, events, final = checks.target_scope(
        target, scope, evidence["old"]["final_event_id"]
    )
    probe = evidence["probe"]
    old_reading = final["payload"]["reading"]
    new_reading = probe["payload"]["reading"]
    ledger, witness = root / "authority", root / "independent-lab-witness"
    authority.initialize(ledger, witness_directory=witness)
    members = [("old", document), ("new", document)]
    targets = {
        document: {
            "host": new_reading["host"],
            "printer_name": "Synthetic cutover printer",
            "origins": {"old": "synthetic-old-origin", "new": "synthetic-new-origin"},
        }
    }
    trace = []
    maximum = 0
    denied = 0
    with authority.open_authority(
        ledger, members, web_targets=targets, witness_directory=witness
    ) as owner:
        old = FakeCollector("old", owner, document)
        assert old.start()
        maximum = max(maximum, int(old.active))
        publish(owner, "old", old.token, document, "old-final", old_reading)
        # A ready file, alternate DB lock or paused old service is no grant.
        for _ in range(2):
            premature = FakeCollector("new", owner, document)
            assert not premature.start()
            denied += 1
        old.stop_and_drain()
        old_token = old.token
        trace.append("fake_old_disabled_stopped_drained")
        prior_snapshot = (ledger / "ledger.json").read_bytes()
    # Reopening the lab authority advances a durable term and fences all old
    # capabilities. No old JSON token authorizes a write in the new term.
    with authority.open_authority(
        ledger, members, web_targets=targets, witness_directory=witness
    ) as owner:
        candidates = [
            FakeCollector("new", owner, document),
            FakeCollector("new", owner, document),
        ]
        with ThreadPoolExecutor(max_workers=2) as pool:
            starts = list(pool.map(lambda c: c.start(), candidates))
        assert sum(starts) == 1
        winner = next(c for c in candidates if c.active)
        maximum = max(maximum, sum(c.active for c in candidates) + int(old.active))
        try:
            owner.request("old", {"op": "renew", "lease": old_token, "ttl": 60})
        except (Fenced, Unavailable):
            denied += 1
        else:
            raise AssertionError("Old capability survived fencing")
        receipt = None
        if scenario != "restart_before_commit":
            receipt = publish(
                owner, "new", winner.token, document, "candidate-probe", new_reading
            )
        new_token = winner.token
        winner.stop_and_drain()
        trace.append(
            "fake_restart_before_commit"
            if receipt is None
            else "fake_normal_shutdown_after_probe"
            if scenario == "handoff"
            else "fake_restart_after_durable_commit_before_ack"
        )
    with authority.open_authority(
        ledger, members, web_targets=targets, witness_directory=witness
    ) as owner:
        try:
            owner.request("new", {"op": "renew", "lease": new_token, "ttl": 60})
        except (Fenced, Unavailable):
            denied += 1
        else:
            raise AssertionError("New old-term capability survived restart")
        resumed = FakeCollector("new", owner, document)
        assert resumed.start()
        recovered = publish(
            owner, "new", resumed.token, document, "candidate-probe", new_reading
        )
        if receipt is not None:
            assert recovered == receipt
        retry = publish(
            owner, "new", resumed.token, document, "candidate-probe", new_reading
        )
        assert retry == recovered
        state = owner.request(None, {"op": "inspect"})
        published = state["web_events"][document]
        assert len(published) == 2 and len(state["work"][document]) == 2
        projection = project_epoch(
            epoch,
            [
                *(EpochObservation(scope.epoch_id, e) for e in events.values()),
                *(EpochObservation(scope.epoch_id, e) for e in published),
                EpochObservation(scope.epoch_id, published[-1]),
            ],
        )
        assert not projection.issues
        total = next(c for c in projection.counters if c.key == checks.TOTAL)
        source_projection = project_epoch(
            epoch, [EpochObservation(scope.epoch_id, e) for e in events.values()]
        )
        source_total = next(
            c for c in source_projection.counters if c.key == checks.TOTAL
        )
        actual_delta = total.slot_total - source_total.slot_total
        assert actual_delta == checked["continuity"]["observed_interval_delta"]
        resumed.stop_and_drain()
    rollback_refused = None
    if scenario == "rollback_after_new_commit":
        # Work only on a NEW lab copy. Never replace the latest ledger or any
        # source/target DB. The original witness rejects a valid stale backup.
        latest = (ledger / "ledger.json").read_bytes()
        latest_witness = (witness / "checkpoint.json").read_bytes()
        stale = root / "rejected-rollback-copy"
        shutil.copytree(ledger, stale)
        (stale / "ledger.json").write_bytes(prior_snapshot)
        try:
            with authority.open_authority(
                stale, members, web_targets=targets, witness_directory=witness
            ):
                raise AssertionError("Stale rollback admitted")
        except Fenced:
            rollback_refused = True
        assert (ledger / "ledger.json").read_bytes() == latest
        assert (witness / "checkpoint.json").read_bytes() == latest_witness
        trace.append("stale_rollback_refused_new_commits_preserved")
    if checks.registry(target, source, acknowledged=acknowledged) != baseline:
        raise ValueError("Input binding changed during synthetic rehearsal")
    result = {
        "format": "komi.cutover.rehearsal.v1",
        "status": "synthetic_rehearsal_complete",
        "scenario": scenario,
        "synthetic": True,
        "physical_cutover_ready": False,
        "cutover_allowed": False,
        "apply_available": False,
        "plan_sha256": checked["plan_sha256"],
        "registry_sha256": baseline["registry_sha256"],
        "maximum_active_fake_collectors": maximum,
        "simultaneous_candidate_grants": sum(starts),
        "fenced_attempts": denied,
        "unique_committed_observations": len(published),
        "observed_interval_delta": int(actual_delta),
        "replay_added_usage": 0,
        "new_commit_preserved": True,
        "stale_rollback_refused": rollback_refused,
        "source_and_staging_unchanged": True,
        "crash_model": "Existing durable lab authority close/reopen; not physical process/service termination",
        "physical_missing_evidence": list(checks.PHYSICAL_GAPS),
        "lab_authority_lineage": state["lineage"],
        "lab_final_term": state["term"],
        "lab_witness_sha256": checks.hashlib.sha256(
            (witness / "checkpoint.json").read_bytes()
        ).hexdigest(),
        "requires_one_shared_authority_per_scope": True,
        "physical_witness_proven": False,
        "trace": trace,
    }
    _write_json(root / "result.json", result)
    return result
