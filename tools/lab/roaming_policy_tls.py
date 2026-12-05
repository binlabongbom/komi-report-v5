"""Loopback-only mTLS transport for the existing composite broker LAB double.

No production loader, public endpoint, trust enrollment, TLS bypass, retry,
redirect/proxy fallback, privileged operation or issuer exists here.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
import base64
import hashlib
import ssl
from threading import Thread
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from services.peer_https import PeerHTTPSClient, PeerHTTPSServer, tls_context
from services.roaming_policy import verify_authority_policy, _base

OPERATION = 'roaming.policyCommitProof'
_FIELDS = {'sender_member', 'event_id', 'installation_id', 'policy_challenge', 'receipt_challenge'}


@dataclass(frozen=True)
class MockTransportEnrollment:
    origin: str
    expected_hostname: str
    expected_issuer: str
    authority_id: str
    installation_id: str
    ca_file: object = field(repr=False)
    ca_sha256: str
    server_certificate_der: bytes = field(repr=False)
    certificate_sha256: str
    tls_spki_sha256: str


def _nonce(value):
    _base(value, 32)
    return base64.urlsafe_b64decode(value + '=')


def _wire(bundle):
    if not isinstance(bundle, dict) or set(bundle) != {'event', 'policy', 'status', 'proof'}:
        raise ValueError('lab_proof_bundle_invalid')
    return {'event': bundle['event'], **{k: None if bundle[k] is None else base64.b64encode(bundle[k]).decode('ascii')
                                       for k in ('policy', 'status', 'proof')}}


def _unwire(bundle):
    if not isinstance(bundle, dict) or set(bundle) != {'event', 'policy', 'status', 'proof'}:
        raise ValueError('lab_proof_bundle_invalid')
    result = {'event': bundle['event']}
    for name in ('policy', 'status', 'proof'):
        value = bundle[name]
        if value is None:
            result[name] = None
        elif not isinstance(value, str) or len(value) > 22000:
            raise ValueError('lab_proof_document_limit')
        else:
            decoded = base64.b64decode(value, validate=True)
            if not decoded or len(decoded) > 16384 or base64.b64encode(decoded).decode('ascii') != value:
                raise ValueError('lab_proof_encoding_invalid')
            result[name] = decoded
    return result


@contextmanager
def proof_endpoint(*, context, approved, receiver, installation_id, proof, authorize_sender, bind_host='127.0.0.1'):
    """Fixture service on ephemeral IPv4 loopback only; exactly one read RPC."""
    def dispatch(client, operation, data):
        if (client != receiver or operation != OPERATION or set(data) != _FIELDS
                or data['installation_id'] != installation_id
                or authorize_sender(data['sender_member']) is not True):
            raise PermissionError('lab_proof_request_not_enrolled')
        bundle = proof(data['sender_member'], data['event_id'],
                       _nonce(data['policy_challenge']), _nonce(data['receipt_challenge']))
        if authorize_sender(data['sender_member'], bundle['event']) is not True:
            raise PermissionError('lab_proof_event_not_enrolled')
        return _wire(bundle)
    if bind_host not in {'127.0.0.1', '127.0.0.2'}:
        raise ValueError('literal_loopback_bind_required')
    server = PeerHTTPSServer((bind_host, 0), context=context,
                            resolve_member=approved.get, dispatch=dispatch, timeout=3)
    worker = Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
    worker.start()
    try:
        yield f'https://{bind_host}:{server.server_port}'
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)
        server.wait_requests()


class LoopbackPolicyProofClient:
    """Read callback for CompositePolicyBrokerLab, not a native broker/provider.

    CA + hostname verification uses the existing mandatory-mTLS transport.
    A known certificate DER binds the actual leaf fingerprint to its SPKI. The
    signed policy is then required to name that same enrolled TLS SPKI pin.
    """
    def __init__(self, *, enrollment, context, receiver, certificate, private_key, clock, timeout=2):
        if not all(callable(f) for f in (enrollment, context, clock)) or not 0 < timeout <= 3:
            raise ValueError('explicit_mock_enrollment_context_and_deadline_required')
        self.enrollment, self.context, self.receiver = enrollment, context, receiver
        self.certificate, self.private_key, self.clock, self.timeout = certificate, private_key, clock, timeout

    def proof(self, member, event_id, policy_nonce, receipt_nonce):
        enrolled = self.enrollment()
        if not isinstance(enrolled, MockTransportEnrollment):
            raise PermissionError('lab_transport_enrollment_unavailable')
        origin = urlsplit(enrolled.origin)
        if (enrolled.expected_hostname not in {'127.0.0.1', '127.0.0.2'} or origin.hostname != enrolled.expected_hostname
                or origin.scheme != 'https' or not origin.port or origin.username or origin.password
                or origin.path not in ('', '/') or origin.query or origin.fragment):
            raise PermissionError('explicit_loopback_hostname_required')
        expected, keys = self.context(self.receiver)
        keys = dict(keys)
        if ((expected.issuer, expected.authority_id, expected.installation_id) !=
                (enrolled.expected_issuer, enrolled.authority_id, enrolled.installation_id)):
            raise PermissionError('lab_transport_registration_binding_mismatch')
        ca_bytes = enrolled.ca_file.read_bytes()
        x509.load_pem_x509_certificate(ca_bytes)
        leaf = x509.load_der_x509_certificate(enrolled.server_certificate_der)
        spki = leaf.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        if (hashlib.sha256(ca_bytes).hexdigest() != enrolled.ca_sha256
                or hashlib.sha256(enrolled.server_certificate_der).hexdigest() != enrolled.certificate_sha256
                or hashlib.sha256(spki).hexdigest() != enrolled.tls_spki_sha256):
            raise PermissionError('lab_enrollment_trust_pin_mismatch')
        tls = tls_context(certificate=self.certificate, private_key=self.private_key, ca_file=enrolled.ca_file)
        if tls.verify_mode != ssl.CERT_REQUIRED or not tls.check_hostname:
            raise PermissionError('verified_tls_required')
        def authorized(authority, fingerprint):
            current, current_keys = self.context(self.receiver)
            return (authority == enrolled.authority_id and fingerprint == enrolled.certificate_sha256
                    and self.enrollment() == enrolled and current == expected and dict(current_keys) == keys)
        client = PeerHTTPSClient(enrolled.origin, member=enrolled.authority_id, context=tls,
                                 authorize_certificate=authorized, timeout=self.timeout)
        bundle = _unwire(client.call(OPERATION, {'sender_member': member, 'event_id': event_id,
            'installation_id': expected.installation_id, 'policy_challenge': base64.urlsafe_b64encode(policy_nonce).decode().rstrip('='),
            'receipt_challenge': base64.urlsafe_b64encode(receipt_nonce).decode().rstrip('=')}))
        binding = verify_authority_policy(bundle['policy'], bundle['status'], expected=expected,
            trusted_keys=keys, now=self.clock(), challenge=policy_nonce)
        if binding.tls_spki_sha256 != enrolled.tls_spki_sha256:
            raise PermissionError('signed_policy_tls_pin_mismatch')
        if not authorized(enrolled.authority_id, enrolled.certificate_sha256):
            raise PermissionError('lab_transport_enrollment_changed')
        return bundle
