"""Actual loopback mTLS + policy/receipt transport; no installed/native trust."""
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import ssl
from threading import Event
from types import SimpleNamespace

from cryptography import x509
from cryptography.hazmat.primitives import serialization
import pytest

from services import roaming_admission as admission
from services.web_catchup import WebCatchup
from services.web_observations import WebObservationStore
from test_peer_https import make_certificates, context
from test_policy_commit_composite import composite as composite, documents as documents, registered as registered
from test_policy_commit_composite import configured as configured, certificates as certificates
from test_policy_commit_composite import accounting_snapshot
from test_roaming_policy import canonical, NOW, encode
from test_roaming_mtls_lab import check_report_and_workbook
from test_protected_peer_ingress import deliver


def der(pki, name='authority'):
    return x509.load_pem_x509_certificate(pki[name]['certificate'].read_bytes()).public_bytes(serialization.Encoding.DER)


def spki(raw):
    return hashlib.sha256(x509.load_der_x509_certificate(raw).public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).hexdigest()


@pytest.fixture
def loopback(composite, tmp_path):
    from roaming_policy_tls import LoopbackPolicyProofClient, MockTransportEnrollment, proof_endpoint
    service, broker = composite
    pki = make_certificates(tmp_path, ('receiver', 'authority', 'unknown'))
    leaf = der(pki)
    service.body['authority']['tls_spki_sha256'] = spki(leaf)
    service.issuer_sign(service.body)
    digest = hashlib.sha256(canonical(service.body)).hexdigest()
    service.expected = replace(service.expected, policy_sha256=digest)
    service.status['policy_sha256'] = digest

    @contextmanager
    def running(*, client_identity='receiver', approved=True, timeout=2, bind_host='127.0.0.1'):
        with service.running() as events:
            with proof_endpoint(context=context(pki, 'authority', server=True),
                    approved={pki['receiver']['fingerprint']: 'B'} if approved else {}, receiver='B',
                    installation_id=service.expected.installation_id, proof=service.proof,
                    authorize_sender=service.b.authorize_event, bind_host=bind_host) as origin:
                enrolled = [MockTransportEnrollment(origin, bind_host, service.expected.issuer,
                    service.expected.authority_id, service.expected.installation_id, pki['ca_file'],
                    hashlib.sha256(pki['ca_file'].read_bytes()).hexdigest(), leaf,
                    hashlib.sha256(leaf).hexdigest(), spki(leaf))]
                client = LoopbackPolicyProofClient(enrollment=lambda: enrolled[0], context=service.context,
                    receiver='B', certificate=pki[client_identity]['certificate'],
                    private_key=pki[client_identity]['private_key'], clock=lambda: NOW, timeout=timeout)
                broker.proof = client.proof
                yield SimpleNamespace(service=service, broker=broker, events=events, client=client,
                                      enrollment=enrolled, pki=pki, origin=origin)
    return running


@pytest.mark.parametrize('route', ['push', 'catchup'])
def test_real_tls_policy_commit_and_report_excel_round_trip_once(loopback, route):
    with loopback() as lab:
        deliver(lab.service.b, lab.events, route)
        check_report_and_workbook(lab.service.b.path)
        before = accounting_snapshot(lab.service.b.path)
        deliver(lab.service.b, lab.events, route)
        assert accounting_snapshot(lab.service.b.path) == before
        check_report_and_workbook(lab.service.b.path)
        assert len(lab.service.calls) >= 4 and len(set(lab.service.calls)) == len(lab.service.calls)
        assert admission.protected_scopes()  # Only the explicit lab monkeypatch.


@pytest.mark.parametrize('damage', ['issuer', 'hostname_context', 'ca_pin', 'certificate_pin', 'spki_pin', 'nonloopback'])
def test_wrong_mock_enrollment_refuses_before_any_rpc_or_projection(loopback, damage):
    with loopback() as lab:
        e = lab.enrollment[0]
        changes = {'issuer': {'expected_issuer': 'other-fixture-issuer'},
                   'hostname_context': {'expected_hostname': 'localhost'},
                   'ca_pin': {'ca_sha256': '0' * 64},
                   'certificate_pin': {'certificate_sha256': '0' * 64},
                   'spki_pin': {'tls_spki_sha256': '0' * 64},
                   'nonloopback': {'origin': 'https://fixture.invalid:443', 'expected_hostname': 'fixture.invalid'}}[damage]
        lab.enrollment[0] = replace(e, **changes)
        before = accounting_snapshot(lab.service.b.path)
        with pytest.raises(PermissionError):
            deliver(lab.service.b, [lab.events[0]], 'push')
        assert not lab.service.calls
        assert accounting_snapshot(lab.service.b.path) == before


def test_actual_tls_hostname_verification_fails_even_with_correct_ca_and_leaf_pin(loopback):
    with loopback(bind_host='127.0.0.2') as lab:
        # Same valid CA and pinned leaf, but its SAN contains only 127.0.0.1.
        with pytest.raises(ssl.SSLCertVerificationError):
            lab.client.proof('A', lab.events[0]['id'], b'a' * 32, b'b' * 32)
        assert not lab.service.calls
        assert len(WebObservationStore(lab.service.b.path).page()['events']) == 1


def test_actual_tls_ca_verification_fails_with_untrusted_authority_root(loopback, tmp_path):
    with loopback() as lab:
        other = tmp_path / 'other-root'
        other.mkdir()
        pki = make_certificates(other, ('receiver',))
        e = lab.enrollment[0]
        lab.enrollment[0] = replace(e, ca_file=pki['ca_file'],
                                   ca_sha256=hashlib.sha256(pki['ca_file'].read_bytes()).hexdigest())
        with pytest.raises(ssl.SSLCertVerificationError):
            lab.client.proof('A', lab.events[0]['id'], b'a' * 32, b'b' * 32)
        assert not lab.service.calls


@pytest.mark.parametrize('approved,identity', [(False, 'receiver'), (True, 'unknown')])
def test_ca_valid_but_unenrolled_client_certificate_never_dispatches(loopback, approved, identity):
    with loopback(approved=approved, client_identity=identity) as lab:
        before = accounting_snapshot(lab.service.b.path)
        with pytest.raises(PermissionError):
            deliver(lab.service.b, [lab.events[0]], 'push')
        assert not lab.service.calls
        assert accounting_snapshot(lab.service.b.path) == before


@pytest.mark.parametrize('mode', ['wrong_receipt_challenge', 'revoked_before_commit', 'stale_receipt'])
def test_tls_success_cannot_bypass_nonce_revocation_or_fresh_commit_checks(loopback, mode):
    with loopback() as lab:
        lab.service.mode = mode
        before = accounting_snapshot(lab.service.b.path)
        with pytest.raises(PermissionError):
            deliver(lab.service.b, [lab.events[0]], 'catchup')
        assert lab.service.calls
        assert accounting_snapshot(lab.service.b.path) == before
        assert WebCatchup(authorize=lab.service.b.authorize_event, path=lab.service.b.path).progress('A')['after'] == 0


def test_signed_policy_tls_spki_must_match_the_verified_transport_enrollment(loopback):
    with loopback() as lab:
        lab.service.body['authority']['tls_spki_sha256'] = '2' * 64
        lab.service.issuer_sign(lab.service.body)
        digest = hashlib.sha256(canonical(lab.service.body)).hexdigest()
        lab.service.expected = replace(lab.service.expected, policy_sha256=digest)
        lab.service.status['policy_sha256'] = digest
        before = accounting_snapshot(lab.service.b.path)
        with pytest.raises(PermissionError):
            deliver(lab.service.b, [lab.events[0]], 'push')
        assert lab.service.calls  # Chain/name/cert pin passed; signed-policy join refused.
        assert accounting_snapshot(lab.service.b.path) == before


def test_enrollment_rotation_during_tls_response_invalidates_otherwise_valid_proof(loopback):
    with loopback() as lab:
        def rotate(result):
            lab.enrollment[0] = replace(lab.enrollment[0], expected_issuer='other-fixture-issuer')
        lab.service.response_change = rotate
        before = accounting_snapshot(lab.service.b.path)
        with pytest.raises(PermissionError):
            deliver(lab.service.b, [lab.events[0]], 'push')
        assert lab.service.calls and accounting_snapshot(lab.service.b.path) == before


def test_replayed_signed_policy_status_over_valid_tls_cannot_satisfy_new_challenge(loopback):
    with loopback() as lab:
        saved = []
        lab.service.response_change = lambda result: saved.append(result['status'])
        deliver(lab.service.b, [lab.events[0]], 'push')
        previous = saved[-1]  # Previously accepted, unchanged valid signature.
        def replay(result):
            result['status'] = previous
        lab.service.response_change = replay
        before = accounting_snapshot(lab.service.b.path)
        with pytest.raises(PermissionError):
            deliver(lab.service.b, [lab.events[0]], 'push')
        assert accounting_snapshot(lab.service.b.path) == before


def test_transport_deadline_rolls_back_without_cached_or_local_fallback(loopback):
    release = Event()
    with loopback(timeout=.1) as lab:
        def delay(result):
            assert release.wait(5), 'Synthetic server delay not released'
        lab.service.response_change = delay
        before = accounting_snapshot(lab.service.b.path)
        try:
            with pytest.raises(PermissionError):
                deliver(lab.service.b, [lab.events[0]], 'push')
            assert accounting_snapshot(lab.service.b.path) == before
        finally:
            release.set()


def test_actual_same_ca_wrong_leaf_is_denied_by_live_pin_before_rpc(loopback):
    with loopback() as lab:
        e = lab.enrollment[0]
        other_leaf = der(lab.pki, 'unknown')
        lab.enrollment[0] = replace(e, server_certificate_der=other_leaf,
            certificate_sha256=hashlib.sha256(other_leaf).hexdigest(), tls_spki_sha256=spki(other_leaf))
        # Offline enrollment pins agree with each other. Actual TLS presents a
        # different CA-valid certificate, so the live peer callback must refuse.
        with pytest.raises(PermissionError, match='certificate'):
            lab.client.proof('A', lab.events[0]['id'], b'a' * 32, b'b' * 32)
        assert not lab.service.calls


def test_appending_a_ca_to_the_file_cannot_expand_the_enrolled_trust_store(loopback, tmp_path):
    with loopback() as lab:
        root = tmp_path / 'additional-root'
        root.mkdir()
        pki = make_certificates(root, ('other',))
        lab.pki['ca_file'].write_bytes(lab.pki['ca_file'].read_bytes() + pki['ca_file'].read_bytes())
        with pytest.raises(PermissionError, match='trust_pin'):
            lab.client.proof('A', lab.events[0]['id'], b'a' * 32, b'b' * 32)
        assert not lab.service.calls


@pytest.mark.parametrize('damage', ['unknown_operation', 'member_override', 'receiver_binding'])
def test_tls_endpoint_never_exposes_collector_or_privileged_operations(loopback, damage):
    from services.peer_https import PeerHTTPSClient
    from roaming_policy_tls import OPERATION
    with loopback() as lab:
        client = PeerHTTPSClient(lab.origin, member='fixture-authority', context=context(lab.pki, 'receiver'),
            authorize_certificate=lambda member, pin: pin == lab.pki['authority']['fingerprint'], timeout=2)
        data = {'sender_member': 'A', 'event_id': lab.events[0]['id'],
                'installation_id': lab.service.expected.installation_id,
                'policy_challenge': encode(b'a' * 32), 'receipt_challenge': encode(b'b' * 32)}
        operation = OPERATION
        if damage == 'unknown_operation':
            operation = 'roaming.poll'
        elif damage == 'member_override':
            data['member'] = 'B'
        else:
            data['installation_id'] = '66666666-6666-4666-8666-666666666666'
        with pytest.raises(PermissionError):
            client.call(operation, data)
        assert not lab.service.calls
