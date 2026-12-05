"""Synthetic headless-agent readiness; no installed/pre-sign-in claim."""
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtTest import QTest
import pytest

import database
from komi_snmp_profiler.credential_store import CredentialStoreError
from services import background_agent
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.subject_history import SubjectDailyCacheStore
from services.web_observations import WebObservationStore
from test_background_polling import FakeProbe, FakeReader
from test_emergency_activation import lab as lab
from test_peer_history_runtime import until


class NoListener(QObject):
    newConnection = pyqtSignal()


class DelayedVault:
    def __init__(self, original):
        self.original, self.available = original, False
        self.loads = 0

    def load(self, reference):
        self.loads += 1
        if not self.available:
            raise CredentialStoreError('Synthetic boot vault not ready')
        return self.original.load(reference)

    def save(self, reference, secret):
        return self.original.save(reference, secret)

    def delete(self, reference):
        return self.original.delete(reference)


@pytest.fixture
def waiting_agent(lab, tmp_path, monkeypatch):
    # Reuse the existing test-key grant fixture and actual entitlement verifier.
    # No production issuer, registration result, clock or activation bypass.
    runtime, vault, _, grant, _, _ = lab
    runtime.activate_emergency(grant)
    delayed = DelayedVault(vault)
    runtime.vault = runtime.processor.vault = delayed
    repository = DeviceConfigRepository()
    repository.replace_all([DeviceConfig(0, 'Synthetic printer', '192.0.2.10', serial='SERIAL-1')])
    for key, value in (('web_service_enabled', '0'), ('snmp_interval_minutes', '1'),
                       ('web_interval_minutes', '1'), ('sync_schedule_windows', '')):
        database.set_cfg(key, value)
    monkeypatch.setattr(background_agent, 'V52RuntimeCoordinator', lambda *_a, **_k: runtime)
    monkeypatch.setattr(background_agent, 'V52ContractClient', lambda *_a: None)
    monkeypatch.setattr(background_agent, 'web_service_manager', lambda: SimpleNamespace())
    monkeypatch.setattr(background_agent.BackgroundAgent, '_install_network_recovery_monitor', lambda self: None)
    agent = background_agent.BackgroundAgent(NoListener())
    now = [datetime.fromisoformat('2026-12-04T23:59:00+07:00')]
    class Reader(FakeReader):
        calls = 0
        def read(self, host):
            self.calls += 1
            return replace(super().read(host), collected_at=now[0].isoformat())
    agent.polling.probe = FakeProbe()
    agent.polling.reader = Reader()
    agent.polling.clock = lambda: now[0]
    agent.polling.cache = DailyCacheStore(tmp_path / 'cache')
    agent.polling.subject_cache = SubjectDailyCacheStore(tmp_path / 'subject-cache')
    try:
        yield agent, delayed, now
    finally:
        agent._stopping = True
        timer = getattr(agent, '_collection_gate_retry', None)
        if timer is not None:
            timer.stop()
        agent.polling.stop(wait=True)
        runtime.stop(wait=True)


def test_real_offline_verifier_recovers_delayed_vault_without_status_or_network_signal(waiting_agent):
    agent, vault, now = waiting_agent
    agent.start()
    assert agent.polling.is_paused and not agent.registration.timer.isActive()
    assert agent.polling.reader.calls == 0
    now[0] = datetime.fromisoformat('2026-12-05T00:01:00+07:00')
    vault.available = True
    assert agent.registration.usage_eligibility() == (True, 'emergency_offline')
    # Bound the synthetic retry interval, leaving the production interval intact.
    timer = agent._collection_gate_retry
    assert timer.isActive() and timer.interval() == 30_000
    timer.setInterval(20)
    QTest.qWait(150)
    assert not agent.polling.is_paused, 'No later registration/network signal exists in offline boot'
    until(lambda: agent.polling.reader.calls == 1 and not agent.polling.active_slots())
    assert len(WebObservationStore().page()['events']) == 1
    assert agent.polling.cache.load(0, now[0].date())['sample_count'] == 1
    assert agent.polling.cache.load(0, datetime.fromisoformat('2026-12-04').date()) is None
    assert not timer.isActive()
    for _ in range(3):
        agent._apply_collection_gate()
        agent.polling.tick()
    QTest.qWait(100)
    assert agent.polling.reader.calls == 1
    assert len(WebObservationStore().page()['events']) == 1
    assert not agent.registration.timer.isActive()  # Retry is local verification, no Host send.
    assert agent.registration.processor.client.operations == []


@pytest.mark.parametrize('failure', ['unavailable_vault', 'missing_grant'])
def test_local_retry_cannot_turn_missing_evidence_into_permission(waiting_agent, failure):
    from services.emergency_activation import grant_reference
    agent, vault, now = waiting_agent
    agent.start()
    if failure == 'missing_grant':
        installation = agent.registration.state_repository.internal()['installation_id']
        vault.original.delete(grant_reference(installation))
        vault.available = True
    now[0] = datetime.fromisoformat('2026-12-05T00:01:00+07:00')
    loads = vault.loads
    assert agent._collection_gate_retry.isActive()
    agent._collection_gate_retry.setInterval(20)
    QTest.qWait(150)
    assert agent.polling.is_paused and agent._collection_gate_retry.isActive()
    assert vault.loads > loads
    assert agent.polling.reader.calls == 0
    assert not WebObservationStore().page()['events']
    assert not agent.registration.timer.isActive()
    assert not agent.registration.processor.client.operations


def test_local_readiness_retry_cannot_open_closed_cutover_gate(waiting_agent, monkeypatch):
    from services import collector_activation
    agent, vault, _ = waiting_agent
    agent.start()
    monkeypatch.setattr(collector_activation, 'collection_permitted', lambda: False)
    vault.available = True
    assert agent._collection_gate_retry.isActive()
    agent._collection_gate_retry.setInterval(20)
    QTest.qWait(150)
    assert agent.polling.is_paused
    assert agent.polling.reader.calls == 0
    assert not WebObservationStore().page()['events']


def test_agent_stop_cancels_local_retry_and_queued_callback_cannot_resume(waiting_agent, monkeypatch):
    agent, vault, _ = waiting_agent
    agent.start()
    assert agent._collection_gate_retry.isActive()
    agent.server.close = lambda: None
    agent.server.serverName = lambda: ''
    agent.web_service.stop = lambda: None
    quits = []
    monkeypatch.setattr(background_agent, 'QCoreApplication', SimpleNamespace(instance=lambda: SimpleNamespace(quit=lambda: quits.append(True))))
    agent.stop()
    assert quits == [True]
    assert not agent._collection_gate_retry.isActive()
    vault.available = True
    agent._collection_gate_retry.timeout.emit()
    QTest.qWait(50)
    assert agent.polling.is_paused and agent.polling.reader.calls == 0
    assert not agent._collection_gate_retry.isActive()
