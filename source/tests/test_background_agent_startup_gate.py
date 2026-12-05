"""Drive the headless startup gate without any printer, Host, or listener I/O."""
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QObject, pyqtSignal

from services import background_agent


class Registration(QObject):
    status_changed = pyqtSignal(str)

    def __init__(self, *_args, parent=None, **_kwargs):
        super().__init__(parent)
        self.eligible, self.reason = True, "registered"
        self.start_status = None
        self.pending = False
        self.failure = None

    def start(self):
        self.pending = True
        if self.start_status is not None:
            self.complete(self.eligible, self.start_status)

    def complete(self, eligible, reason):
        self.pending = False
        self.eligible, self.reason = eligible, reason
        self.status_changed.emit(reason)

    def usage_eligibility(self):
        if self.failure:
            raise self.failure
        return self.eligible, self.reason

    def configuration_changed(self):
        pass

    def meter_observed(self, _slot):
        pytest.fail("Recorded scheduler must not produce a meter observation")


class RecordedPolling(QObject):
    """Record dispatch eligibility instead of opening a printer or worker."""
    reading_saved = pyqtSignal(int)
    shared_settings_applied = pyqtSignal()

    def __init__(self, *_args, parent=None, **_kwargs):
        super().__init__(parent)
        self.started = False
        self.is_paused = False
        self.reason = ""
        self.requests = []

    def start(self):
        self.started = True

    def pause(self, reason):
        self.is_paused, self.reason = True, reason

    def resume(self):
        self.is_paused, self.reason = False, ""

    def tick(self):
        if self.started and not self.is_paused:
            self.requests.append("scheduled read")


class NoListener(QObject):
    newConnection = pyqtSignal()


@pytest.fixture
def agent(monkeypatch):
    monkeypatch.setattr(background_agent, "V52RuntimeCoordinator", Registration)
    monkeypatch.setattr(background_agent, "BackgroundPollingCoordinator", RecordedPolling)
    monkeypatch.setattr(background_agent, "DeviceConfigRepository", lambda: None)
    monkeypatch.setattr(background_agent, "V52ContractClient", lambda *_args: None)
    monkeypatch.setattr(background_agent, "web_service_manager", lambda: SimpleNamespace())
    monkeypatch.setattr(background_agent, "get_cfg", lambda *_args: "0")
    monkeypatch.setattr(background_agent.BackgroundAgent, "_install_network_recovery_monitor", lambda self: None)
    return background_agent.BackgroundAgent(NoListener())


def test_headless_start_keeps_persisted_eligible_state_paused_until_fresh_status(agent):
    agent.start()
    assert agent.registration.pending
    agent.polling.tick()
    assert agent.polling.is_paused
    assert agent.polling.reason == "registration_status_pending"
    assert agent.polling.requests == []
    assert not agent._collection_gate_retry.isActive()
    agent._collection_gate_retry.timeout.emit()
    assert agent.polling.is_paused and agent.registration.pending


def test_fresh_eligible_completion_resumes_headless_collection(agent):
    agent.start()
    agent.polling.tick()
    assert agent.polling.requests == []
    agent.registration.complete(True, "registered")
    agent.polling.tick()
    assert not agent.polling.is_paused
    assert agent.polling.requests == ["scheduled read"]


def test_deactivated_startup_completion_stays_paused_then_reactivation_resumes(agent):
    agent.start()
    agent.polling.tick()
    agent.registration.complete(False, "deactivated")
    agent.polling.tick()
    assert agent.polling.is_paused and agent.polling.reason == "deactivated"
    assert agent.polling.requests == []
    agent.registration.complete(True, "registered")
    agent.polling.tick()
    assert agent.polling.requests == ["scheduled read"]


@pytest.mark.parametrize("eligible,reason", [(True, "offline_license"), (False, "offline_license_required")])
def test_synchronous_offline_status_is_respected_before_scheduler_starts(agent, eligible, reason):
    agent.registration.eligible = eligible
    agent.registration.start_status = reason
    agent.start()
    assert not agent.registration.pending
    agent.polling.tick()
    assert agent.polling.is_paused is (not eligible)
    assert agent.polling.requests == (["scheduled read"] if eligible else [])


def test_late_status_after_agent_shutdown_cannot_resume_collection(agent):
    agent.start()
    # Represent stop's closed scheduler and stopping flag without quitting
    # pytest's shared Qt app. A queued eligibility signal must not reopen it.
    agent.polling.pause("shutdown")
    agent._stopping = True
    before = agent.polling.is_paused, agent.polling.reason
    agent.registration.complete(True, "registered")
    agent.polling.tick()
    assert (agent.polling.is_paused, agent.polling.reason) == before
    assert agent.polling.requests == []


def test_unavailable_eligibility_closes_the_agent_gate(agent, caplog):
    agent.start()
    agent.registration.complete(True, "registered")
    agent.registration.failure = RuntimeError("synthetic eligibility failure")
    # Invoke the same connected gate directly so a regressed uncaught exception
    # fails normally instead of aborting Qt's signal dispatch in the test process.
    agent._apply_collection_gate()
    agent.polling.tick()
    assert agent.polling.is_paused
    assert agent.polling.reason == "registration_unavailable"
    assert agent.polling.requests == []
    assert "cannot verify registration eligibility for agent polling" in caplog.text
