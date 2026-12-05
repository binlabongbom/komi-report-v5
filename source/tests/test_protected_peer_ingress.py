"""Dormant production receiver boundary; scope/provider are pytest-only fakes."""
from dataclasses import replace
from datetime import datetime
import hashlib

import pytest

import database
from services import roaming_admission as admission
from services.peer_delivery import PeerWebDelivery
from services.web_catchup import WebCatchup
from services.web_observations import WebObservationStore, _json
from test_roaming_ingress_contract_lab import configured as configured, certificates as certificates
from test_roaming_ingress_contract_lab import registered as registered
from test_roaming_ingress_contract_lab import unapproved, usage
from test_roaming_collector_adapter_lab import adapter, run_read


def protect(monkeypatch, scope):
    monkeypatch.setattr(admission, 'protected_scopes', lambda: (
        admission.ManagedScope(scope, 'fixture-authority'),))


def deliver(b, events, route):
    if route == 'push':
        return PeerWebDelivery(authorize=b.authorize_event, path=b.path).receive('A', events)
    receiver = WebCatchup(authorize=b.authorize_event, path=b.path)
    previous = receiver.progress('A')
    state = receiver.begin('A', {'stream': 'fixture-stream', 'through': len(events),
        'after': previous['after'] if previous else 0, 'anchor': previous['anchor'] if previous else None})
    after, through = state['after'], state['through']
    page = {'stream': state['stream'], 'after': after, 'through': through, 'next': through,
        'complete': True, 'items': [{'sequence': i + 1, 'event': e}
                                  for i, e in enumerate(events) if after <= i < through]}
    return receiver.receive_page('A', page)


@pytest.mark.parametrize('route', ['push', 'catchup'])
def test_protected_scope_without_trusted_provider_denies_registered_event(registered, monkeypatch, route):
    _, a, b, scope, _ = registered
    event = unapproved(a, scope)
    before = WebObservationStore(b.path).page()['events']
    before_usage = usage(b.path)
    protect(monkeypatch, scope)
    with pytest.raises(PermissionError, match='roaming_authority_proof_unverified'):
        deliver(b, [event], route)
    assert WebObservationStore(b.path).page()['events'] == before
    assert usage(b.path) == before_usage
    if route == 'catchup':
        assert WebCatchup(authorize=b.authorize_event, path=b.path).progress('A')['after'] == 0


@pytest.fixture
def accepted(registered, monkeypatch):
    from roaming_authority import open_authority
    from roaming_ingress_contract import lookup_lab_receipt
    directory, a, b, scope, target = registered
    with open_authority(directory, [('A', scope.document())], web_targets={scope.document(): target}) as authority:
        authority.request(None, {'op': 'schedule', 'scope': scope.document(), 'id': 'first'})
        event = run_read(adapter('A', scope, target, lambda r: authority.request('A', r),
            a.path, directory.parent / 'pending')).event
        protect(monkeypatch, scope)
        def proof(member, managed, event_id):
            return lookup_lab_receipt(authority, 'fixture-authority', managed.scope, event_id)
        monkeypatch.setattr(admission, 'verified_receipt', proof)
        yield a, b, scope, event, proof


@pytest.mark.parametrize('route', ['push', 'catchup'])
def test_production_receivers_accept_exact_authoritative_evidence_once(accepted, route):
    _, b, _, event, _ = accepted
    deliver(b, [event], route)
    # Rejoin at the saved cursor does not project anything; push is idempotent.
    deliver(b, [event], route)
    assert len(WebObservationStore(b.path).page()['events']) == 2
    assert usage(b.path) == {'001': 2, '007': 1}
    b.remove('A')
    with pytest.raises(PermissionError):
        deliver(b, [event], route)


@pytest.mark.parametrize('route', ['push', 'catchup'])
@pytest.mark.parametrize('failure', ['unapproved', 'outage_before_commit'])
def test_mixed_batch_or_lost_verification_rolls_back_report_and_cursor(accepted, monkeypatch, route, failure):
    a, b, scope, event, proof = accepted
    before = WebObservationStore(b.path).page()['events']
    before_usage = usage(b.path)
    events = [event, unapproved(a, scope)] if failure == 'unapproved' else [event]
    calls = []
    def lookup(*args):
        calls.append(args)
        if failure == 'outage_before_commit' and len(calls) > 1:
            raise ConnectionError('Synthetic authority became unavailable')
        return proof(*args)
    monkeypatch.setattr(admission, 'verified_receipt', lookup)
    with pytest.raises(PermissionError):
        deliver(b, events, route)
    assert WebObservationStore(b.path).page()['events'] == before
    assert usage(b.path) == before_usage
    if route == 'catchup':
        assert WebCatchup(authorize=b.authorize_event, path=b.path).progress('A')['after'] == 0


def test_historical_reports_remain_visible_when_new_managed_events_are_held(registered, monkeypatch):
    _, a, b, scope, _ = registered
    event = unapproved(a, scope)
    deliver(b, [event], 'push')  # Existing unmanaged behavior is unchanged.
    before = WebObservationStore(b.path).page()['events']
    assert usage(b.path) == {'001': 2, '007': 1}
    protect(monkeypatch, scope)
    # Even replay requires proof, but refusal never hides/rewrites stored history.
    with pytest.raises(PermissionError):
        deliver(b, [event], 'push')
    assert WebObservationStore(b.path).page()['events'] == before
    assert usage(b.path) == {'001': 2, '007': 1}


def test_local_config_cannot_install_policy_or_trust_a_receipt(registered, monkeypatch):
    _, a, b, scope, _ = registered
    monkeypatch.setenv('KOMI_ROAMING_AUTHORITY', 'fixture-authority')
    monkeypatch.setenv('KOMI_ROAMING_RECEIPT', 'fixture-untrusted-json')
    database.set_cfg('roaming_authority_enabled', '1')
    database.set_cfg('roaming_authority_receipt', '{"authority":"fixture-authority"}')
    assert admission.protected_scopes() == ()
    assert admission.verified_receipt('A', admission.ManagedScope(scope, 'fixture-authority'), 'x') is None
    event = unapproved(a, scope)
    protect(monkeypatch, scope)
    with pytest.raises(PermissionError):
        deliver(b, [event], 'push')


@pytest.mark.parametrize('alias', ['epoch', 'slot', 'v1'])
def test_managed_device_cannot_evade_guard_with_scope_alias(registered, monkeypatch, alias):
    _, a, b, scope, _ = registered
    event = unapproved(a, scope)
    p = event['payload']
    if alias == 'epoch':
        p['meter_epoch_id'] = '0' * 64
    elif alias == 'slot':
        p['slot'] = 1
    else:
        p['format'] = 'komi.web.observation.v1'
        del p['meter_epoch_id']
    event['id'] = hashlib.sha256(_json(p).encode()).hexdigest()
    protect(monkeypatch, scope)
    with pytest.raises(PermissionError, match='roaming_authority_scope_unverified'):
        deliver(b, [event], 'push')
    assert len(WebObservationStore(b.path).page()['events']) == 1


@pytest.mark.parametrize('action', ['receive', 'adopt'])
def test_epoch_bundle_cannot_bypass_protected_history_policy(registered, monkeypatch, action):
    from services.slot_epoch_exchange import SlotEpochExchange
    from services.slot_epoch_store import SlotEpochStore
    from test_roaming_mtls_lab import sample
    _, a, b, scope, _ = registered
    reading = sample('first')
    reading = replace(reading, counters=tuple(replace(c, count=c.count // 10) for c in reading.counters))
    event = WebObservationStore(a.path).record(0, reading, serial=scope.serial,
        printer_name='Synthetic printer', epoch_id=scope.epoch_id,
        at=datetime.fromisoformat(reading.collected_at))
    store = SlotEpochStore(a.path)
    epoch = store.confirm(store.preview(0, event['id'], operation='reset', actor='A', reason='Synthetic review'))
    source = SlotEpochExchange(authorize=a.authorize_epoch, path=a.path)
    target = SlotEpochExchange(authorize=b.authorize_epoch, path=b.path)
    bundle = source.export('B', epoch)
    if action == 'adopt':
        target.receive('A', bundle)  # Old unmanaged evidence is retained, not erased.
    before = WebObservationStore(b.path).page()['events']
    before_usage = usage(b.path)
    protect(monkeypatch, scope)
    with pytest.raises(PermissionError, match='roaming_authority_epoch_policy_unavailable'):
        if action == 'receive':
            target.receive('A', bundle)
        else:
            target.adopt('A', epoch, expected_head=scope.epoch_id)
    assert SlotEpochStore(b.path).head(0)['id'] == scope.epoch_id
    assert WebObservationStore(b.path).page()['events'] == before
    assert usage(b.path) == before_usage
