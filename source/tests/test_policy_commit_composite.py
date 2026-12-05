"""Actual peer write hooks + policy + signed durable receipt; LAB trust only."""
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import timedelta
import hashlib
import sqlite3

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from services import roaming_admission as admission
from services.roaming_commit_proof import FORMAT
from services.web_catchup import WebCatchup
from services.web_observations import WebObservationStore
from test_roaming_policy import documents as documents, canonical, encode, stamp, NOW
from test_roaming_ingress_contract_lab import configured as configured, certificates as certificates, registered as registered
from test_roaming_ingress_contract_lab import usage, unapproved
from test_roaming_collector_adapter_lab import adapter, run_read
from test_roaming_mtls_lab import check_report_and_workbook
from test_protected_peer_ingress import deliver


def accounting_snapshot(path):
    # Hash fixture accounting rows without dumping peer/credential metadata.
    tables = ('web_observations', 'daily_raw_counter_records', 'daily_subject_records',
              'daily_meter_records', 'billing_ledger')
    with sqlite3.connect(path) as conn:
        return {table: hashlib.sha256(repr(conn.execute('SELECT * FROM ' + table).fetchall()).encode()).hexdigest()
                for table in tables}


class SyntheticProofService:
    """Fixture issuer and lab authority signer; never a production key source."""
    def __init__(self, documents, registered):
        from services.contract_adapters.v1_draft import DraftV1SigningAdapter
        self.body, self.status, context, self.issuer_sign = documents
        self.directory, self.a, self.b, self.scope, self.target = registered
        self.signer = DraftV1SigningAdapter()
        self.authority_key = Ed25519PrivateKey.generate()
        self.body['scope'] = asdict(self.scope)
        self.body['authority']['receipt_public_key_base64url'] = encode(self.authority_key.public_key().public_bytes_raw())
        self.issuer_sign(self.body)
        digest = hashlib.sha256(canonical(self.body)).hexdigest()
        self.expected = replace(context['expected'], scope=self.scope, policy_sha256=digest)
        self.keys = context['trusted_keys']
        self.status['policy_sha256'] = digest
        self.mode = None
        self.calls = []
        self.authority = None
        self.context_missing = False
        self.response_change = None

    def context(self, receiver):
        assert receiver == self.b.member_id == 'B'  # Explicit synthetic registry binding, not inferred registration.
        return None if self.context_missing else (self.expected, self.keys)

    def proof(self, member, event_id, policy_nonce, receipt_nonce):
        from roaming_ingress_contract import lookup_lab_receipt
        assert member == 'A'
        self.calls.append((policy_nonce, receipt_nonce))
        # The signer only sees the already-committed actual fenced ledger.
        # Inspection rechecks the separate restore witness/availability.
        receipt = lookup_lab_receipt(self.authority, self.expected.authority_id, self.scope, event_id)
        if receipt is None:
            raise PermissionError('Synthetic observation has no durable authority append')
        event = next(e for e in self.authority.request(None, {'op': 'inspect'})['web_events'][self.scope.document()]
                     if e['id'] == event_id)
        status = dict(self.status, challenge=encode(policy_nonce))
        proof = {'format': FORMAT, 'audience': 'komi-report-v53/roaming-receipt-admission/commit-proof',
                 'algorithm': 'Ed25519', 'authority_id': self.expected.authority_id,
                 'policy_sha256': self.expected.policy_sha256, 'installation_id': self.expected.installation_id,
                 'tenant_id': self.expected.tenant_id, 'receipt': asdict(receipt), 'challenge': encode(receipt_nonce),
                 'issued_at': stamp(NOW), 'expires_at': stamp(NOW + timedelta(seconds=20))}
        if self.mode == 'revoked' or self.mode == 'revoked_before_commit' and len(self.calls) > 1:
            status['policy_state'] = 'revoked'
        if self.mode == 'unknown_policy':
            status['policy_state'] = 'unknown'
        if self.mode == 'standalone':
            status['enrollment_state'] = 'standalone'
        if self.mode == 'old_status':
            status['expires_at'] = stamp(NOW)
        if self.mode == 'stale_receipt':
            proof['expires_at'] = stamp(NOW)
        if self.mode == 'wrong_receipt_challenge':
            proof['challenge'] = encode(b'x' * 32)
        if self.mode == 'other_authority':
            proof['authority_id'] = 'other-fixture-authority'
        if self.mode == 'wrong_policy_digest':
            proof['policy_sha256'] = '2' * 64
        if self.mode == 'wrong_receipt_installation':
            proof['installation_id'] = '66666666-6666-4666-8666-666666666666'
        if self.mode == 'wrong_receipt_epoch':
            proof['receipt']['scope'] = replace(self.scope, epoch_id='other-epoch').document()
        if self.mode == 'wrong_receipt_sequence':
            proof['receipt']['sequence'] = False
        self.issuer_sign(status)
        proof['signature'] = self.signer.sign_envelope(proof, signature_field='signature',
            private_key=Ed25519PrivateKey.generate() if self.mode == 'wrong_receipt_key' else self.authority_key)
        result = {'event': event, 'policy': None if self.mode == 'missing_policy' else canonical(self.body), 'status': canonical(status),
                  'proof': None if self.mode == 'missing_receipt' else canonical(proof)}
        if self.mode == 'context_disappears':
            self.context_missing = True
        if self.response_change:
            self.response_change(result)
        return result

    @contextmanager
    def running(self):
        from roaming_authority import open_authority
        with open_authority(self.directory, [('A', self.scope.document())],
                            web_targets={self.scope.document(): self.target}) as self.authority:
            runtime = adapter('A', self.scope, self.target, lambda r: self.authority.request('A', r),
                              self.a.path, self.directory.parent / 'pending')
            events = []
            for key in ('first', 'second'):
                self.authority.request(None, {'op': 'schedule', 'scope': self.scope.document(), 'id': key})
                events.append(run_read(runtime, key).event)
            yield events


@pytest.fixture
def composite(documents, registered, monkeypatch):
    from roaming_policy_broker import CompositePolicyBrokerLab
    service = SyntheticProofService(documents, registered)
    managed = admission.ManagedScope(service.scope, service.expected.authority_id)
    # Persistent managed assignment is not filtered by currently valid policy;
    # revocation/unavailable policy never becomes unmanaged legacy fallback.
    monkeypatch.setattr(admission, 'protected_scopes', lambda: (managed,))
    broker = CompositePolicyBrokerLab(membership=service.b, context=service.context, proof=service.proof, clock=lambda: NOW)
    monkeypatch.setattr(admission, 'verified_receipt', broker.verified_receipt)
    return service, broker


@pytest.mark.parametrize('route', ['push', 'catchup'])
def test_composite_exact_policy_signed_ledger_receipts_project_report_and_excel_once(composite, route):
    service, _ = composite
    with service.running() as events:
        deliver(service.b, events, route)
        check_report_and_workbook(service.b.path)  # Independent quantities 001=3,007=7,total10; exact leading zeros.
        saved = accounting_snapshot(service.b.path)
        deliver(service.b, events, route)
        check_report_and_workbook(service.b.path)
        assert accounting_snapshot(service.b.path) == saved
        assert len(WebObservationStore(service.b.path).page()['events']) == 3
        assert len(service.authority.request(None, {'op': 'inspect'})['web_events'][service.scope.document()]) == 2
        assert len(set(service.calls)) == len(service.calls)
        service.b.remove('A')
        with pytest.raises(PermissionError):
            deliver(service.b, events, route)


@pytest.mark.parametrize('route', ['push', 'catchup'])
@pytest.mark.parametrize('mode', ['revoked', 'unknown_policy', 'standalone', 'old_status', 'missing_policy', 'missing_receipt',
                                'stale_receipt', 'wrong_receipt_challenge', 'other_authority', 'wrong_policy_digest',
                                'wrong_receipt_installation', 'wrong_receipt_epoch', 'wrong_receipt_sequence',
                                'wrong_receipt_key', 'revoked_before_commit', 'context_disappears'])
def test_either_missing_or_wrong_side_rolls_back_entire_observation_and_accounting(composite, route, mode):
    service, _ = composite
    with service.running() as events:
        service.mode = mode
        before = WebObservationStore(service.b.path).page()['events']
        before_usage = usage(service.b.path)
        accounting = accounting_snapshot(service.b.path)
        with pytest.raises(PermissionError):
            deliver(service.b, [events[0]], route)
        assert WebObservationStore(service.b.path).page()['events'] == before
        assert usage(service.b.path) == before_usage
        assert accounting_snapshot(service.b.path) == accounting
        assert admission.protected_scopes()  # Refusal must never unmanage the scope.
        if route == 'catchup':
            assert WebCatchup(authorize=service.b.authorize_event, path=service.b.path).progress('A')['after'] == 0


@pytest.mark.parametrize('damage', ['installation_id', 'tenant_id', 'epoch'])
def test_valid_authority_receipt_cannot_admit_a_signed_wrong_registration_policy(composite, damage):
    service, _ = composite
    with service.running() as events:
        if damage == 'epoch':
            service.body['scope']['epoch_id'] = 'other-epoch'
        else:
            service.body[damage] = '66666666-6666-4666-8666-666666666666' if damage == 'installation_id' else 'other-tenant'
        service.issuer_sign(service.body)
        with pytest.raises(PermissionError):
            deliver(service.b, [events[0]], 'push')
        assert len(WebObservationStore(service.b.path).page()['events']) == 1


@pytest.mark.parametrize('route', ['push', 'catchup'])
def test_mixed_approved_and_uncommitted_event_rolls_back_without_advancing_cursor(composite, route):
    service, _ = composite
    with service.running() as events:
        candidate = unapproved(service.a, service.scope)
        # Same raw first reading under another local read ID is not the central
        # accepted event, even though ordinary member authorization succeeds.
        assert candidate['id'] != events[0]['id']
        before = usage(service.b.path)
        accounting = accounting_snapshot(service.b.path)
        with pytest.raises(PermissionError):
            deliver(service.b, [events[0], candidate], route)
        assert usage(service.b.path) == before
        assert accounting_snapshot(service.b.path) == accounting
        assert len(WebObservationStore(service.b.path).page()['events']) == 1
        if route == 'catchup':
            assert WebCatchup(authorize=service.b.authorize_event, path=service.b.path).progress('A')['after'] == 0


def test_previous_valid_signed_receipt_cannot_be_reused_for_a_new_broker_challenge(composite):
    service, _ = composite
    with service.running() as events:
        saved = []
        service.response_change = lambda result: saved.append(result['proof'])
        deliver(service.b, [events[0]], 'push')
        proof = saved[-1]
        before = accounting_snapshot(service.b.path)
        def replay(result):
            result['proof'] = proof  # Valid signature, same event/policy, still within expiry.
        service.response_change = replay
        with pytest.raises(PermissionError):
            deliver(service.b, [events[0]], 'push')
        assert accounting_snapshot(service.b.path) == before
        assert usage(service.b.path) == {'001': 2, '007': 1}  # Existing history stays visible.
