"""Real peer registration/ingest paths, synthetic central receipt contract only."""
from dataclasses import replace
from datetime import datetime
from threading import Event

import pytest

import database
from services.device_config import DeviceConfigRepository
from services.peer_delivery import PeerWebDelivery
from services.peer_settings_history import SettingsHistory
from services.report_snapshot import load_report_snapshot
from services.web_catchup import WebCatchup
from services.web_observations import WebObservationStore
from test_peer_https import certificates as certificates
from test_peer_membership import joined
from test_roaming_collector_adapter_lab import configured as configured
from test_roaming_collector_adapter_lab import adapter, run_read
from test_roaming_mtls_lab import sample


@pytest.fixture
def registered(configured, tmp_path, certificates):
    # Reuse the exact baseline/epoch fixture, then the real offline membership
    # invitation/contact path. No listener, generated production trust or VM.
    directory, _, target = configured
    database.set_cfg('company_name', 'Synthetic company')
    SettingsHistory().observe_current()
    a, b = joined(tmp_path, certificates)
    scope = b.current_scope(0)
    target['origins'] = {p.member_id: p.authorize_reader(p.member_id, 0).observation_origin for p in (a, b)}
    return directory, a, b, scope, target


def unapproved(a, scope):
    reading = sample('first')
    return WebObservationStore(a.path).record(0, reading, serial=scope.serial,
        printer_name='Synthetic printer', epoch_id=scope.epoch_id,
        at=datetime.fromisoformat(reading.collected_at))


def usage(path):
    snapshot = load_report_snapshot(1, ('2026-09-18', '2026-09-19'), cache=None,
        subject_cache=None, repository=DeviceConfigRepository(), cancelled=Event(), database_path=path)
    return {r.subject_id: r.period_usage for r in snapshot.data['subjects']}


def receive_page(receiver, event):
    manifest = {'stream': 'fixture-stream', 'after': 0, 'through': 1, 'anchor': None}
    state = receiver.begin('A', manifest)
    page = {'stream': state['stream'], 'after': 0, 'through': 1, 'next': 1, 'complete': True,
            'items': [{'sequence': 1, 'event': event}]}
    return state, page


def test_existing_registered_peer_ingest_without_authority_receipt_changes_report(registered):
    _, a, b, scope, _ = registered
    event = unapproved(a, scope)
    assert b.authorize_event('A', event)
    PeerWebDelivery(authorize=b.authorize_event, path=b.path).receive('A', [event])
    assert usage(b.path) == {'001': 2, '007': 1}
    # Characterization only: derived report quantities, not an issued invoice.


@pytest.mark.parametrize('route', ['push', 'catchup'])
def test_missing_authority_receipt_denies_real_ingress_and_keeps_cursor(registered, route):
    from roaming_ingress_contract import LabReceiptAdmission
    _, a, b, scope, _ = registered
    event = unapproved(a, scope)
    gate = LabReceiptAdmission(membership=b, authority='fixture-authority')
    assert gate('A') and not gate('A', event)  # Read-only status remains available.
    before = WebObservationStore(b.path).page()['events']
    if route == 'push':
        with pytest.raises(PermissionError):
            PeerWebDelivery(authorize=gate, path=b.path).receive('A', [event])
    else:
        receiver = WebCatchup(authorize=gate, path=b.path)
        state, page = receive_page(receiver, event)
        with pytest.raises(PermissionError):
            receiver.receive_page('A', page)
        assert receiver.progress('A') == state
    assert WebObservationStore(b.path).page()['events'] == before


def test_approved_receipt_allows_push_and_rejoin_once_but_not_revoked_member(registered):
    from roaming_authority import open_authority
    from roaming_ingress_contract import LabReceiptAdmission, lookup_lab_receipt
    directory, a, b, scope, target = registered
    with open_authority(directory, [('A', scope.document())], web_targets={scope.document(): target}) as authority:
        authority.request(None, {'op': 'schedule', 'scope': scope.document(), 'id': 'first'})
        runtime = adapter('A', scope, target, lambda r: authority.request('A', r), a.path,
                          directory.parent / 'pending')
        event = run_read(runtime).event
        gate = LabReceiptAdmission(membership=b, authority='fixture-authority',
            lookup=lambda s, key: lookup_lab_receipt(authority, 'fixture-authority', s, key))
        assert gate('A', event)
        receiver = PeerWebDelivery(authorize=gate, path=b.path)
        receiver.receive('A', [event])
        receiver.receive('A', [event])
        history = WebCatchup(authorize=gate, path=b.path)
        _, page = receive_page(history, event)
        history.receive_page('A', page)
        history.receive_page('A', page)
        assert len(WebObservationStore(b.path).page()['events']) == 2
        assert usage(b.path) == {'001': 2, '007': 1}
        b.remove('A')
        assert not gate('A', event)
        with pytest.raises(PermissionError):
            receiver.receive('A', [event])


@pytest.mark.parametrize('damage', ['scope', 'event_id', 'origin', 'key', 'authority', 'unavailable'])
def test_receipt_mismatch_or_authority_outage_never_admits(registered, damage):
    from roaming_authority import open_authority
    from roaming_ingress_contract import LabReceiptAdmission, lookup_lab_receipt
    directory, a, b, scope, target = registered
    with open_authority(directory, [('A', scope.document())], web_targets={scope.document(): target}) as authority:
        authority.request(None, {'op': 'schedule', 'scope': scope.document(), 'id': 'first'})
        runtime = adapter('A', scope, target, lambda r: authority.request('A', r), a.path,
                          directory.parent / 'pending')
        event = run_read(runtime).event
        def lookup(s, key):
            if damage == 'unavailable':
                raise ConnectionError('Synthetic authority unavailable')
            receipt = lookup_lab_receipt(authority, 'fixture-authority', s, key)
            value = replace(scope, settings_revision='different-settings').document() if damage == 'scope' else 'mismatch'
            return replace(receipt, **{damage: value})
        gate = LabReceiptAdmission(membership=b, authority='fixture-authority', lookup=lookup)
        with pytest.raises(PermissionError):
            PeerWebDelivery(authorize=gate, path=b.path).receive('A', [event])
        assert len(WebObservationStore(b.path).page()['events']) == 1
