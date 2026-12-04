"""Exercise the lab safety model; no production/schema/failover claim."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import importlib.util
from pathlib import Path
import sys

import pytest

_SPEC = importlib.util.spec_from_file_location(
    'komi_fencing_lab', Path(__file__).resolve().parents[2] / 'tools/lab/roaming_fencing.py',
)
_LAB = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _LAB
_SPEC.loader.exec_module(_LAB)
Coordinator, Journal, Fenced, Unavailable = _LAB.Coordinator, _LAB.Journal, _LAB.Fenced, _LAB.Unavailable
SCOPE = 'synthetic-group/printer-serial/settings-revision'
AUTH = [('primary', SCOPE), ('standby', SCOPE)]


def cluster():
    now = [100.0]
    journal = Journal()
    coordinator = Coordinator(journal, clock=lambda: now[0], authorized=AUTH)
    return now, journal, coordinator


def test_simultaneous_acquisition_has_one_owner_and_authoritative_writer():
    _, journal, coordinator = cluster()
    def contend(member):
        try:
            lease = coordinator.acquire(member, SCOPE)
            coordinator.commit(member, lease, 'one-observation', 100)
            return member
        except Fenced:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(contend, ['primary', 'standby']))
    assert len([owner for owner in results if owner]) == len(journal.events) == 1


@pytest.mark.parametrize('stopped', ['primary', 'standby'])
def test_either_vm_can_stop_and_other_takes_over_with_old_worker_fenced(stopped):
    now, journal, coordinator = cluster()
    other = 'standby' if stopped == 'primary' else 'primary'
    old = coordinator.acquire(stopped, SCOPE, ttl=10)
    coordinator.commit(stopped, old, 'before-stop', 100)
    now[0] += 10
    new = coordinator.acquire(other, SCOPE)
    assert new.sequence > old.sequence
    coordinator.commit(other, new, 'after-stop', 110)
    with pytest.raises(Fenced):
        coordinator.commit(stopped, old, 'delayed-in-flight-result', 105)
    assert len(journal.events) == 2


def test_partition_cannot_create_two_writers_even_if_both_vms_keep_reading():
    now, journal, coordinator = cluster()
    old = coordinator.acquire('primary', SCOPE, ttl=10)
    # Primary cannot reach the coordinator. Its local cached grant is not
    # authority to write SQLite. Standby can reach the independent coordinator.
    with pytest.raises(Fenced):
        coordinator.acquire('standby', SCOPE)
    now[0] += 11
    lease = coordinator.acquire('standby', SCOPE)
    coordinator.commit('standby', lease, 'standby-result', 120)
    with pytest.raises(Fenced):
        coordinator.renew('primary', old)
    with pytest.raises(Fenced):
        coordinator.commit('primary', old, 'partition-result', 115)
    assert len(journal.events) == 1


def test_coordinator_outage_blocks_both_writers_and_recovery_fences_old_process():
    now, journal, old_process = cluster()
    lease = old_process.acquire('primary', SCOPE)
    journal.available = False
    for operation in [lambda: old_process.acquire('standby', SCOPE),
                      lambda: old_process.renew('primary', lease),
                      lambda: old_process.commit('primary', lease, 'outage-result', 100)]:
        with pytest.raises(Unavailable):
            operation()
    assert not journal.events
    journal.available = True
    new_process = Coordinator(journal, clock=lambda: now[0], authorized=AUTH)
    new = new_process.acquire('standby', SCOPE)
    assert new.term > lease.term
    for operation in [lambda: old_process.acquire('primary', SCOPE),
                      lambda: old_process.commit('primary', lease, 'old-process', 100),
                      lambda: new_process.commit('primary', lease, 'old-lease', 100)]:
        with pytest.raises(Fenced):
            operation()
    new_process.commit('standby', new, 'recovered', 101)
    assert len(journal.events) == 1


def test_expiry_is_checked_on_commit_and_renewal_without_client_clock():
    now, _, coordinator = cluster()
    lease = coordinator.acquire('primary', SCOPE, ttl=10)
    now[0] += 10
    with pytest.raises(Fenced):
        coordinator.commit('primary', lease, 'arrived-at-expiry', 100)
    with pytest.raises(Fenced):
        coordinator.renew('primary', lease)
    new = coordinator.acquire('standby', SCOPE)
    renewed = coordinator.renew('standby', new)
    now[0] -= 1
    with pytest.raises(Unavailable):
        coordinator.commit('standby', renewed, 'backwards-clock', 100)


def test_scope_caller_and_payload_are_bound_and_retry_is_idempotent():
    _, journal, coordinator = cluster()
    lease = coordinator.acquire('primary', SCOPE)
    for forged in (replace(lease, scope='other'), replace(lease, sequence=999), replace(lease, expires=999)):
        with pytest.raises((Fenced, PermissionError)):
            coordinator.commit('primary', forged, 'forged', 100)
    with pytest.raises(PermissionError):
        coordinator.commit('standby', lease, 'wrong-caller', 100)
    event = coordinator.commit('primary', lease, 'same-id', 100)
    assert coordinator.commit('primary', lease, 'same-id', 100) == event
    with pytest.raises(Fenced):
        coordinator.commit('primary', lease, 'same-id', 101)
    assert len(journal.events) == 1
