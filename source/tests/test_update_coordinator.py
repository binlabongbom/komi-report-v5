"""Coordinator contract only: fake broker/runtime, actual SQLite/Qt UpdateManager."""
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QLockFile

from services import update_service as updates
from services.update_coordinator import ApplyCoordinator, _database_digest
from services.maintenance_admission import require_writer_admission
from test_approved_updates import Maintenance, collector_meter, rows
from test_update_receipt_admission import receiver as receiver, panel_for, click
from test_update_test_ring import AT


_BROKERS = []


@pytest.fixture(autouse=True)
def export_synthetic_evidence(request):
    _BROKERS.clear()
    yield
    destination = os.environ.get("KOMI_CI_OUTCOMES")
    if not destination:
        return
    grouped = {}
    for broker in _BROKERS:
        grouped.setdefault(broker.root, []).append(broker)
    traces = []
    for clients in grouped.values():
        broker = clients[-1]
        runtime = broker.runtime
        traces.append({"clients": len(clients),
            "journal": json.loads(broker.path.read_bytes()) if broker.path.exists() else None,
            "fake_services": runtime.running, "fake_admission_held": runtime.hold,
            "stop_calls": runtime.stop_calls, "restart_calls": runtime.restart_calls,
            "inert_install_calls": runtime.session.install_calls})
    Path(destination).with_suffix(".coordinator.json").write_text(json.dumps({
        "test": request.node.nodeid, "collected_at": datetime.now(timezone.utc).isoformat(),
        "synthetic_broker_and_runtime": True, "native_operations_performed": False,
        "event_clock": "synthetic fixed UTC", "traces": traces}, sort_keys=True, indent=2))


class FakeRuntime:
    """Separate live admission owner; never reconstructed from a JSON claim.

    A new FakeBroker client can reconnect to this SAME live stand-in. Losing
    this runtime loses continuity, even if every journal byte is preserved.
    No real process, service, scheduled task or privilege is manipulated.
    """
    def __init__(self, manager):
        self.manager = manager
        self.session = Maintenance(SimpleNamespace(db=manager.database))
        self.running = {"collector": True, "web": False}
        self.hold = False
        self.stop_calls = 0
        self.restart_calls = 0
        self.failure = None
        self.on_drain = None
        self.commit_interrupt = False


class FakeBroker:
    """Synthetic trusted boundary. These journals are NOT privileged authority."""
    def __init__(self, root, runtime):
        self.root, self.runtime = root, runtime
        root.mkdir(exist_ok=True)
        self.path = root / "broker-owned-test-journal.json"
        self.authorized = True
        self.data = None
        _BROKERS.append(self)

    @property
    def phase(self):
        return self.data["phase"]

    @property
    def result_status(self):
        return self.data.get("result_status")

    @property
    def pending_service_outcome(self):
        return self.data["service_outcome"]

    def save(self):
        updates._write_json(self.path, self.data)

    @contextmanager
    def claim(self, review, *, create):
        if not self.authorized:
            raise updates.UpdateBlocked("broker_policy_denied")
        lock = QLockFile(str(self.root / "broker-owned-test.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            raise updates.UpdateBlocked("broker_transaction_busy")
        try:
            if self.path.exists():
                self.data = json.loads(self.path.read_bytes())
                if self.data["review"] != asdict(review):
                    raise updates.UpdateBlocked("broker_review_mismatch")
            else:
                if not create:
                    raise updates.UpdateBlocked("broker_transaction_missing")
                self.data = {"review": asdict(review), "phase": "reserved", "events": [],
                             "initial_services": None, "installer_entered": False}
                self.save()
            yield self
        finally:
            lock.unlock()

    def event(self, phase, detail=None):
        self.data["events"].append({"phase": phase, "at": AT.isoformat(), "detail": detail or {}})
        self.save()

    def record(self, phase, detail=None):
        self.data["phase"] = phase
        if phase == "restart_pending":
            self.data["service_outcome"] = detail["outcome"]
        self.event(phase, detail)

    def finish(self, status):
        self.data["result_status"] = status
        self.record(status)

    def verify_rollback_source(self, version):
        if self.runtime.session.program.read_text() != version or self.runtime.failure == "rollback_source":
            raise updates.UpdateBlocked("rollback_source_untrusted")
        self.event("rollback_source_verified")

    @contextmanager
    def maintenance(self):
        runtime = self.runtime
        if self.data["initial_services"] is None:
            self.data["initial_services"] = dict(runtime.running)
            runtime.hold = True
            self.event("service_state_captured")
            runtime.stop_calls += 1
            runtime.running["collector"] = False
            if runtime.failure == "stop":
                raise RuntimeError("synthetic partial stop")
            runtime.running["web"] = False
            self.event("services_stopped")
        session = runtime.session
        # Every hook is scoped to this test transaction; no runtime factory is
        # installed into Settings or UpdateManager's default apply channel.
        original_install = session.install
        original_allow = session.allow_restart
        original_assert = session.assert_continuous_admission
        original_block = session.block_restart_until_recovery
        original_verify = session.verify_installed
        def install(path, version):
            # Fake verification of the bound inert bytes. A real broker MUST
            # use its own authenticated immutable cache, not execute this path.
            assert updates._digest(path) == self.data["review"]["artifact_sha256"]
            self.data["installer_entered"] = True
            self.event("installer_entered")
            if runtime.failure == "install":
                session.failure = "failed"
            elif runtime.failure == "crash":
                session.failure = "crash"
            original_install(path, version)
        def assert_admission(identity):
            if not runtime.hold:
                raise updates.UpdateBlocked("continuous_admission_unverified")
            original_assert(identity)
        def block(identity):
            if runtime.on_drain:
                runtime.on_drain()
            original_block(identity)
            if runtime.failure == "arming_crash":
                raise KeyboardInterrupt()
        def verify(version):
            original_verify(version)
            if runtime.failure == "health" and version == self.data["review"]["target_version"]:
                raise updates.UpdateBlocked("synthetic_isolated_health_failed")
        def allow(identity):
            # Persist completion independently, BEFORE the manager may archive
            # its own journal. The outer runtime still holds service admission.
            original_allow(identity)
            current = session.program.read_text()
            outcome = ("applied" if current == self.data["review"]["target_version"] else
                       "rolled_back" if self.data["installer_entered"] else "aborted")
            self.data["database_outcome"] = outcome
            self.event("database_committed")
            if runtime.commit_interrupt:
                runtime.commit_interrupt = False
                raise KeyboardInterrupt()
        session.install, session.allow_restart = install, allow
        session.assert_continuous_admission, session.block_restart_until_recovery = assert_admission, block
        session.verify_installed = verify
        try:
            with session.session() as active:
                yield active
        finally:
            session.install, session.allow_restart = original_install, original_allow
            session.assert_continuous_admission, session.block_restart_until_recovery = original_assert, original_block
            session.verify_installed = original_verify

    def verified_database_outcome(self):
        outcome = self.data.get("database_outcome")
        if outcome is not None:
            target = self.data["review"]["target_version" if outcome == "applied" else "current_version"]
            assert self.runtime.session.program.read_text() == target
        return outcome

    def verify_no_install(self):
        return (not self.data["installer_entered"]
                and self.runtime.session.program.read_text() == self.data["review"]["current_version"])

    def restore_services(self, expected):
        runtime = self.runtime
        assert runtime.session.program.read_text() == expected
        require_writer_admission(runtime.manager.database)
        # Version/database commit was verified; now writes can be admitted.
        # A later restart failure can only retry service restoration.
        initial = self.data["initial_services"]
        if initial is None:
            self.event("services_unchanged")
            return
        runtime.restart_calls += 1
        runtime.hold = False
        runtime.running["collector"] = initial["collector"]
        if runtime.failure == "restart":
            raise RuntimeError("synthetic service readiness failure")
        runtime.running["web"] = initial["web"]
        assert runtime.running == initial
        self.event("services_restored")


@pytest.fixture
def scenario(receiver, tmp_path):
    manager = receiver.manager
    manager.prepare()
    runtime = FakeRuntime(manager)
    broker = FakeBroker(tmp_path / "fake-protected-broker", runtime)
    coordinator = ApplyCoordinator(manager, broker=broker)
    return SimpleNamespace(receiver=receiver, manager=manager, runtime=runtime, broker=broker,
                           coordinator=coordinator, review=coordinator.review())


def pages(manager, value):
    with closing(sqlite3.connect(manager.database)) as conn, conn:
        conn.execute("INSERT OR REPLACE INTO settings VALUES('uat.update.pages',?)", (str(value),))


def test_default_apply_stays_closed_even_with_confirmed_valid_package(scenario):
    before = _database_digest(scenario.manager.database)
    with pytest.raises(updates.UpdateBlocked, match="native_coordinator_unavailable"):
        ApplyCoordinator(scenario.manager).apply(scenario.review, confirmed=True)
    with pytest.raises(updates.UpdateBlocked, match="native_apply_unavailable"):
        scenario.manager.apply()
    assert _database_digest(scenario.manager.database) == before
    assert scenario.runtime.stop_calls == 0 and not scenario.broker.path.exists()


@pytest.mark.parametrize("consent", [False, None, 1, "yes"])
def test_confirmation_is_explicit_and_does_not_substitute_for_broker_policy(scenario, consent):
    with pytest.raises(updates.UpdateBlocked, match="apply_confirmation_required"):
        scenario.coordinator.apply(scenario.review, confirmed=consent)
    assert not scenario.broker.path.exists() and scenario.runtime.stop_calls == 0


def test_broker_policy_denial_does_not_read_or_stop_services(scenario):
    scenario.broker.authorized = False
    before = _database_digest(scenario.manager.database)
    with pytest.raises(updates.UpdateBlocked, match="broker_policy_denied"):
        scenario.coordinator.apply(scenario.review, confirmed=True)
    assert _database_digest(scenario.manager.database) == before
    assert not scenario.broker.path.exists() and scenario.runtime.stop_calls == 0


@pytest.mark.parametrize("change", ["receipt", "artifact", "review", "expired"])
def test_exact_review_and_frozen_bytes_are_required_before_preflight_or_stop(scenario, change):
    manager = scenario.manager
    review = scenario.review
    if change == "receipt":
        path = manager.ready / "admission/admission.json"
        path.write_bytes(path.read_bytes() + b" ")  # Same valid envelope, different receipt identity.
    elif change == "artifact":
        next(manager.ready.glob("*.exe")).write_bytes(b"synthetic substitution")
    elif change == "review":
        review = replace(review, artifact_sha256="0" * 64)
    else:
        manager.clock = lambda: AT + timedelta(hours=1)
    assert scenario.coordinator.apply(review, confirmed=True).status == "rejected"
    assert not (manager.ready / "preflight").exists()
    assert scenario.runtime.stop_calls == 0 and not scenario.runtime.hold


@pytest.mark.parametrize("fault", ["backup", "restore", "same_count_wrong_value", "rollback_source"])
def test_rehearsal_failure_or_unverified_rollback_source_leaves_services_and_live_db_untouched(scenario, monkeypatch, fault):
    manager = scenario.manager
    pages(manager, 10)
    before = _database_digest(manager.database)
    if fault == "backup":
        monkeypatch.setattr(updates, "backup_database", lambda *_: (_ for _ in ()).throw(OSError("synthetic full")))
    elif fault == "rollback_source":
        scenario.runtime.failure = fault
    else:
        original = updates.restore_database
        def restore(source, destination):
            assert destination != manager.database
            if fault == "restore":
                raise OSError("synthetic restore failure")
            result = original(source, destination)
            with closing(sqlite3.connect(destination)) as conn, conn:
                conn.execute("UPDATE settings SET value='999' WHERE key='uat.update.pages'")
            return result
        monkeypatch.setattr(updates, "restore_database", restore)
    assert scenario.coordinator.apply(scenario.review, confirmed=True).status == "rejected"
    assert _database_digest(manager.database) == before
    assert scenario.runtime.running == {"collector": True, "web": False}
    assert scenario.runtime.stop_calls == scenario.runtime.session.install_calls == 0
    assert not scenario.runtime.hold


def test_settings_prepare_then_explicit_coordinator_uses_latest_db_and_restores_only_previous_services(receiver, monkeypatch, tmp_path):
    panel, _, _ = panel_for(receiver, monkeypatch, tmp_path)
    try:
        assert click(panel) == ["5.3.1", True]
    finally:
        panel.close()
    manager = receiver.manager
    pages(manager, 10)
    runtime = FakeRuntime(manager)
    broker = FakeBroker(tmp_path / "fake-protected", runtime)
    coordinator = ApplyCoordinator(manager, broker=broker)
    review = coordinator.review()
    assert coordinator.apply(review, confirmed=True).status == "applied"
    assert manager.maintenance is None and not manager.ready.exists()
    assert runtime.session.program.read_text() == "5.3.1" and runtime.session.install_calls == 1
    assert rows(manager.database) == ["10", "install-change"]
    events = [e["phase"] for e in broker.data["events"]]
    assert events.index("preflight_verified") < events.index("stopping") < events.index("services_stopped") < events.index("installer_entered")
    assert events.index("database_committed") < events.index("services_restored")
    assert runtime.running == {"collector": True, "web": False} and not runtime.hold
    assert coordinator.apply(review, confirmed=True).cached is True
    assert runtime.session.install_calls == 1


@pytest.mark.parametrize("fault", ["stop", "install", "health"])
def test_failed_stop_install_or_isolated_health_restores_prior_service_pattern_and_latest_db(scenario, fault):
    pages(scenario.manager, 10)
    before = _database_digest(scenario.manager.database)
    scenario.runtime.failure = fault
    result = scenario.coordinator.apply(scenario.review, confirmed=True)
    assert result.status == ("aborted" if fault == "stop" else "rolled_back")
    assert _database_digest(scenario.manager.database) == before
    assert scenario.runtime.session.program.read_text() == "5.3.0"
    assert scenario.runtime.running == {"collector": True, "web": False} and not scenario.runtime.hold
    assert scenario.coordinator.apply(scenario.review, confirmed=True).cached
    assert scenario.runtime.session.install_calls == (0 if fault == "stop" else 1)


@pytest.mark.parametrize("fault", ["arming_crash", "crash"])
def test_client_restart_recovers_with_same_live_admission_after_receipt_expiry(scenario, fault):
    pages(scenario.manager, 10)
    before = _database_digest(scenario.manager.database)
    scenario.runtime.failure = fault
    with pytest.raises(KeyboardInterrupt):
        scenario.coordinator.apply(scenario.review, confirmed=True)
    assert scenario.runtime.hold and not any(scenario.runtime.running.values())
    manager = scenario.manager
    manager.clock = lambda: AT + timedelta(hours=3)
    broker = FakeBroker(scenario.broker.root, scenario.runtime)  # Independent runtime still alive.
    coordinator = ApplyCoordinator(manager, broker=broker)
    assert coordinator.recover(scenario.review).status == ("aborted" if fault == "arming_crash" else "rolled_back")
    assert _database_digest(manager.database) == before
    assert scenario.runtime.running == {"collector": True, "web": False} and not scenario.runtime.hold
    assert coordinator.recover(scenario.review).cached
    assert scenario.runtime.session.install_calls == (0 if fault == "arming_crash" else 1)


@pytest.mark.parametrize("loss", ["generation", "outer_runtime"])
def test_admission_loss_keeps_new_data_and_never_resumes_services_from_journal_alone(scenario, loss):
    pages(scenario.manager, 10)
    scenario.runtime.failure = "crash"
    with pytest.raises(KeyboardInterrupt):
        scenario.coordinator.apply(scenario.review, confirmed=True)
    if loss == "generation":
        scenario.runtime.session.admission = "new-unrelated-generation"
    else:
        scenario.runtime.hold = False
    pages(scenario.manager, 12)  # A newer commit after original admission was lost.
    before = _database_digest(scenario.manager.database)
    assert scenario.coordinator.recover(scenario.review).status == "recovery_required"
    assert _database_digest(scenario.manager.database) == before and "12" in rows(scenario.manager.database)
    assert scenario.runtime.restart_calls == 0 and not any(scenario.runtime.running.values())
    assert scenario.runtime.session.program.read_text() == "5.3.1"


@pytest.mark.parametrize("tamper", ["backup", "proof"])
def test_unproven_or_corrupt_final_backup_does_not_restore_program_database_or_services(scenario, tamper):
    scenario.runtime.failure = "crash"
    with pytest.raises(KeyboardInterrupt):
        scenario.coordinator.apply(scenario.review, confirmed=True)
    manager = scenario.manager
    state = manager._state()
    if tamper == "backup":
        path = manager.ready / "recovery" / state["backup_id"] / "database.sqlite3"
        with path.open("ab") as out:
            out.write(b"synthetic corruption")
    else:
        state.pop("backup_admission_id")
        updates._write_json(manager.ready / "state.json", state)
    before = _database_digest(manager.database)
    assert scenario.coordinator.recover(scenario.review).status == "recovery_required"
    assert _database_digest(manager.database) == before
    assert scenario.runtime.session.program.read_text() == "5.3.1" and scenario.runtime.hold
    assert scenario.runtime.restart_calls == 0


def test_service_only_retry_never_reinstalls_or_restores_over_new_data(scenario):
    scenario.runtime.failure = "restart"
    assert scenario.coordinator.apply(scenario.review, confirmed=True).status == "restart_pending"
    assert not scenario.manager.ready.exists() and not scenario.runtime.hold
    pages(scenario.manager, 12)
    before = _database_digest(scenario.manager.database)
    scenario.runtime.failure = None
    assert scenario.coordinator.resume_services(scenario.review).status == "applied"
    assert _database_digest(scenario.manager.database) == before
    assert scenario.runtime.session.install_calls == 1 and "12" in rows(scenario.manager.database)
    assert scenario.coordinator.resume_services(scenario.review).cached
    assert scenario.runtime.session.install_calls == 1


def test_overlapping_clients_cannot_start_a_second_transaction(scenario):
    with scenario.broker.claim(scenario.review, create=True):
        with pytest.raises(updates.UpdateBlocked, match="broker_transaction_busy"):
            scenario.coordinator.apply(scenario.review, confirmed=True)
    assert scenario.runtime.stop_calls == scenario.runtime.session.install_calls == 0


def test_final_collector_commit_after_rehearsal_is_retained_on_real_recovery(scenario):
    candidate = SimpleNamespace(db=scenario.manager.database)
    commit, total = collector_meter(candidate)
    scenario.runtime.on_drain = lambda: commit(10, 2)
    scenario.runtime.failure = "crash"
    with pytest.raises(KeyboardInterrupt):
        scenario.coordinator.apply(scenario.review, confirmed=True)
    assert scenario.coordinator.recover(scenario.review).status == "rolled_back"
    assert total() == 10
    preflight, = scenario.manager.root.glob("rolled-back-*/preflight/*/snapshot/database.sqlite3")
    # The rehearsal really was stale at 3; it never became the rollback source.
    assert _database_digest(preflight) != _database_digest(scenario.manager.database)
    assert scenario.runtime.running == {"collector": True, "web": False}


@pytest.mark.parametrize("fault", [None, "install"])
def test_crash_after_database_commit_never_reinstalls_or_restores_newer_data(scenario, fault):
    pages(scenario.manager, 10)
    scenario.runtime.failure = fault
    scenario.runtime.commit_interrupt = True
    with pytest.raises(KeyboardInterrupt):
        scenario.coordinator.apply(scenario.review, confirmed=True)
    assert scenario.manager._state()["status"] in {"applied", "rolled_back"}
    pages(scenario.manager, 12)  # Even an unexpected newer row must not be rewound by terminal recovery.
    before = _database_digest(scenario.manager.database)
    result = scenario.coordinator.recover(scenario.review)
    assert result.status == ("applied" if fault is None else "rolled_back")
    assert _database_digest(scenario.manager.database) == before
    assert scenario.runtime.session.install_calls == 1 and not scenario.runtime.hold


def test_interruption_before_any_service_stop_aborts_without_database_restore_or_restart(scenario, monkeypatch):
    original = scenario.broker.record
    def interrupt(phase, detail=None):
        original(phase, detail)
        if phase == "stopping":
            raise KeyboardInterrupt()
    monkeypatch.setattr(scenario.broker, "record", interrupt)
    before = _database_digest(scenario.manager.database)
    with pytest.raises(KeyboardInterrupt):
        scenario.coordinator.apply(scenario.review, confirmed=True)
    assert scenario.runtime.stop_calls == 0
    broker = FakeBroker(scenario.broker.root, scenario.runtime)
    assert ApplyCoordinator(scenario.manager, broker=broker).recover(scenario.review).status == "aborted"
    assert _database_digest(scenario.manager.database) == before
    assert scenario.runtime.stop_calls == scenario.runtime.restart_calls == 0
    assert scenario.runtime.running == {"collector": True, "web": False}


def test_expiry_while_rehearsing_prevents_service_stop(scenario, monkeypatch):
    original = scenario.coordinator._rehearse_restore
    def rehearse():
        result = original()
        scenario.manager.clock = lambda: AT + timedelta(hours=1)
        return result
    monkeypatch.setattr(scenario.coordinator, "_rehearse_restore", rehearse)
    assert scenario.coordinator.apply(scenario.review, confirmed=True).status == "rejected"
    assert scenario.runtime.stop_calls == scenario.runtime.session.install_calls == 0


def test_claim_cannot_be_reused_for_a_different_receipt_or_command_shaped_version(scenario):
    assert scenario.coordinator.apply(scenario.review, confirmed=True).status == "applied"
    for changed in (replace(scenario.review, receipt_sha256="f" * 64),
                    replace(scenario.review, target_version="powershell.exe -Command PRIVATE_SENTINEL")):
        with pytest.raises(updates.UpdateBlocked, match="broker_review_mismatch"):
            scenario.coordinator.apply(changed, confirmed=True)
    assert scenario.runtime.session.install_calls == 1


def test_review_requires_receipt_policy_and_cannot_enable_legacy_apply(scenario):
    scenario.manager.policy = replace(scenario.manager.policy, receipt=None)
    with pytest.raises(updates.UpdateBlocked, match="receipt_policy_required_for_apply"):
        scenario.coordinator.review()
    scenario.manager.policy = None
    with pytest.raises(updates.UpdateBlocked, match="receipt_policy_required_for_apply"):
        scenario.coordinator.review()
    assert scenario.runtime.stop_calls == 0 and not scenario.broker.path.exists()


@pytest.mark.parametrize("missing", ["database_outcome", "service_outcome"])
def test_incomplete_broker_completion_evidence_never_reports_success_or_releases_services(scenario, monkeypatch, missing):
    monkeypatch.setattr(scenario.broker, "restore_services", lambda *_: (_ for _ in ()).throw(RuntimeError("synthetic unavailable")))
    assert scenario.coordinator.apply(scenario.review, confirmed=True).status == "restart_pending"
    assert scenario.runtime.hold
    data = json.loads(scenario.broker.path.read_bytes())
    data.pop(missing)
    updates._write_json(scenario.broker.path, data)
    before = _database_digest(scenario.manager.database)
    assert scenario.coordinator.resume_services(scenario.review).status == "recovery_required"
    assert _database_digest(scenario.manager.database) == before
    assert scenario.runtime.hold and scenario.runtime.restart_calls == 0
    assert scenario.runtime.session.install_calls == 1


@pytest.mark.parametrize("change", ["artifact", "receipt_expired", "receipt_missing"])
def test_final_backup_cannot_outlive_package_or_receipt_verification(scenario, monkeypatch, change):
    """Fault injection on inert files, after actual backup; never execute a package."""
    manager, runtime = scenario.manager, scenario.runtime
    pages(manager, 10)
    before = _database_digest(manager.database)
    now = [AT]
    manager.clock = lambda: now[0]
    original_backup = updates.backup_database
    original_restore = runtime.session.restore_previous_program
    final_backups, program_restores = [], []

    def backup(source, destination):
        result = original_backup(source, destination)
        if runtime.session.blocked:
            final_backups.append(result["sha256"])
            if change == "artifact":
                path = manager.ready / updates._filename(manager._prepared_release())
                raw = path.read_bytes()
                path.write_bytes(bytes([raw[0] ^ 1]) + raw[1:])
            elif change == "receipt_expired":
                now[0] = AT + timedelta(hours=1)
            else:
                (manager.ready / "admission/admission.json").unlink()
        return result

    def restore(version):
        program_restores.append(version)
        return original_restore(version)

    monkeypatch.setattr(updates, "backup_database", backup)
    monkeypatch.setattr(runtime.session, "restore_previous_program", restore)
    result = scenario.coordinator.apply(scenario.review, confirmed=True)
    assert len(final_backups) == 1
    assert result.status == "aborted"
    assert runtime.session.install_calls == 0 and not program_restores
    assert not scenario.broker.data["installer_entered"]
    assert _database_digest(manager.database) == before
    assert runtime.session.program.read_text() == "5.3.0"
    assert runtime.running == {"collector": True, "web": False} and not runtime.hold
    archive, = manager.root.glob("aborted-*")
    assert json.loads((archive / "state.json").read_bytes())["status"] == "aborted"
    assert scenario.coordinator.apply(scenario.review, confirmed=True).cached
    assert runtime.session.install_calls == 0 and not program_restores
