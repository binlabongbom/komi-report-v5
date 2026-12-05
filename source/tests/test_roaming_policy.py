"""Ephemeral keys only; no trust enrollment, service, issuer CLI or runtime use."""
import base64
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
import hashlib
import json
import os
import subprocess
import sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

import database
from services.contract_adapters.v1_draft import DraftV1SigningAdapter
from services.installation_identity import load_or_create_installation_identity
from services.reader_jobs import ReadScope
from services.registration_vault import SessionRegistrationSecretStore
from services import roaming_policy as policy

NOW = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)


def canonical(value):
    # Independent wire-reference calculation, not verify()'s digest result.
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def encode(value):
    return base64.urlsafe_b64encode(value).decode().rstrip('=')


def stamp(value):
    return value.strftime('%Y-%m-%dT%H:%M:%SZ')


@pytest.fixture
def documents():
    issuer = Ed25519PrivateKey.generate()
    authority = Ed25519PrivateKey.generate()
    identity = load_or_create_installation_identity(SessionRegistrationSecretStore(), '55555555-5555-4555-8555-555555555555')
    scope = ReadScope('fixture-lan-group', 0, 'FIXTURE-DEVICE', 'fixture-settings-revision', 'fixture-epoch')
    body = {'format': policy.POLICY_FORMAT, 'audience': policy.AUDIENCE, 'issuer': 'fixture-enrollment-issuer',
            'kid': 'fixture-policy-key', 'algorithm': 'Ed25519',
            'policy_id': '77777777-7777-4777-8777-777777777777', 'revision': 2,
            'installation_id': identity.installation_id,
            'installation_public_key_sha256': hashlib.sha256(identity.public_key_bytes).hexdigest(),
            'tenant_id': 'fixture-registered-tenant', 'registration_id': 'fixture-registration',
            'registration_revision': 3, 'scope': asdict(scope),
            'authority': {'id': 'fixture-authority', 'receipt_public_key_base64url': encode(authority.public_key().public_bytes_raw()),
                          'tls_spki_sha256': '1' * 64},
            'issued_at': stamp(NOW - timedelta(minutes=1)), 'not_before': stamp(NOW - timedelta(minutes=1)),
            'expires_at': stamp(NOW + timedelta(minutes=30)), 'mode': 'fenced-only'}
    signer = DraftV1SigningAdapter()
    def sign(doc, key=issuer):
        doc['signature'] = signer.sign_envelope(doc, signature_field='signature', private_key=key)
        return doc
    sign(body)
    digest = hashlib.sha256(canonical(body)).hexdigest()
    expected = policy.PolicyExpectation(body['issuer'], body['installation_id'], body['installation_public_key_sha256'],
        body['tenant_id'], body['registration_id'], body['registration_revision'], scope, body['policy_id'],
        body['revision'], body['authority']['id'], digest)
    challenge = os.urandom(32)
    status = {'format': policy.STATUS_FORMAT, 'audience': policy.AUDIENCE + '/status', 'issuer': body['issuer'],
              'kid': 'fixture-policy-key', 'algorithm': 'Ed25519', 'policy_sha256': digest,
              'challenge': encode(challenge), 'policy_state': 'active', 'registration_state': 'registered',
              'enrollment_state': 'roaming-enrolled', 'issued_at': stamp(NOW - timedelta(seconds=1)),
              'expires_at': stamp(NOW + timedelta(seconds=30))}
    sign(status)
    context = {'expected': expected, 'trusted_keys': {(body['issuer'], 'fixture-policy-key'): encode(issuer.public_key().public_bytes_raw())},
               'now': NOW, 'challenge': challenge}
    return body, status, context, sign


def verify(documents):
    body, status, context, _ = documents
    return policy.verify_authority_policy(canonical(body), canonical(status), **context)


def test_valid_signed_exact_enrollment_is_read_only_and_not_admission(documents):
    from services.roaming_admission import ManagedScope, AppendReceipt
    before = database.get_db_path().read_bytes()
    result = verify(documents)
    body, _, context, _ = documents
    assert result.policy_sha256 == hashlib.sha256(canonical(body)).hexdigest()
    assert result.authority_id == 'fixture-authority'
    assert result.expectation.scope == context['expected'].scope
    assert result.expectation.tenant_id != result.expectation.scope.company_id  # No guessed LAN/tenant mapping.
    assert result.valid_until == NOW + timedelta(seconds=30)
    assert not isinstance(result, (ManagedScope, AppendReceipt))
    assert verify(documents) == result  # Pure recheck, no state or billable append.
    assert database.get_db_path().read_bytes() == before


@pytest.mark.parametrize('field,value', [
    ('issuer', 'other-fixture-issuer'), ('audience', 'other-product'), ('kid', 'untrusted-key'),
    ('algorithm', 'HS256'), ('policy_id', '88888888-8888-4888-8888-888888888888'), ('revision', 1),
    ('revision', True), ('installation_id', '66666666-6666-4666-8666-666666666666'),
    ('installation_public_key_sha256', '2' * 64), ('tenant_id', 'other-tenant'),
    ('registration_id', 'other-registration'), ('registration_revision', 2), ('mode', 'local-fallback'),
])
def test_wrong_policy_domain_or_registered_binding_is_rejected_even_if_signed(documents, field, value):
    body, _, _, sign = documents
    body[field] = value
    sign(body)
    with pytest.raises(policy.RoamingPolicyRejected):
        verify(documents)


@pytest.mark.parametrize('field,value', [('company_id', 'other-lan'), ('slot', 1), ('serial', 'OTHER-DEVICE'),
                                       ('epoch_id', 'other-epoch'), ('settings_revision', 'old-settings'), ('slot', False)])
def test_every_scope_component_is_exact(documents, field, value):
    body, _, _, sign = documents
    body['scope'][field] = value
    sign(body)
    with pytest.raises(policy.RoamingPolicyRejected, match='scope_mismatch'):
        verify(documents)


@pytest.mark.parametrize('field,value', [('id', 'other-authority'), ('receipt_public_key_base64url', encode(b'2' * 32)),
                                       ('tls_spki_sha256', '2' * 64)])
def test_authority_identity_and_approved_bytes_cannot_be_substituted(documents, field, value):
    body, _, _, sign = documents
    body['authority'][field] = value
    sign(body)
    with pytest.raises(policy.RoamingPolicyRejected):
        verify(documents)


@pytest.mark.parametrize('field,value', [('policy_state', 'revoked'), ('policy_state', 'unknown'),
                                       ('registration_state', 'revoked'), ('registration_state', 'unknown'),
                                       ('enrollment_state', 'standalone'), ('enrollment_state', 'legacy')])
def test_fresh_signed_status_still_requires_current_explicit_roaming_enrollment(documents, field, value):
    _, status, _, sign = documents
    status[field] = value
    sign(status)
    with pytest.raises(policy.RoamingPolicyRejected, match='not_current'):
        verify(documents)


@pytest.mark.parametrize('damage', ['old_challenge', 'old_digest', 'expired', 'future', 'too_long', 'wrong_audience', 'untrusted_signer'])
def test_revocation_status_must_be_live_challenge_bound_and_from_approved_issuer(documents, damage):
    _, status, context, sign = documents
    if damage == 'old_challenge':
        # Replay an otherwise untouched valid response to a new request nonce.
        context['challenge'] = b'x' * 32
    elif damage == 'old_digest':
        status['policy_sha256'] = '2' * 64
    elif damage == 'expired':
        status['expires_at'] = stamp(NOW)
    elif damage == 'future':
        status['issued_at'] = stamp(NOW + timedelta(seconds=1))
    elif damage == 'too_long':
        status['expires_at'] = stamp(NOW + timedelta(minutes=2))
    elif damage == 'wrong_audience':
        status['audience'] = policy.AUDIENCE
    sign(status, Ed25519PrivateKey.generate()) if damage == 'untrusted_signer' else sign(status)
    with pytest.raises(policy.RoamingPolicyRejected):
        verify(documents)


@pytest.mark.parametrize('damage', ['expiry', 'not_yet_valid', 'too_long', 'naive', 'signature'])
def test_policy_time_bounds_and_signature_are_checked(documents, damage):
    body, _, _, sign = documents
    if damage == 'expiry':
        body['expires_at'] = stamp(NOW)
    elif damage == 'not_yet_valid':
        body['not_before'] = stamp(NOW + timedelta(seconds=1))
    elif damage == 'too_long':
        body['expires_at'] = stamp(NOW + timedelta(hours=2))
    elif damage == 'naive':
        body['issued_at'] = '2026-12-05T14:59:00'
    else:
        body['signature'] = encode(b'0' * 64)
    if damage != 'signature':
        sign(body)
    with pytest.raises(policy.RoamingPolicyRejected):
        verify(documents)


@pytest.mark.parametrize('missing', ['expected', 'trusted_keys', 'now', 'challenge', 'status'])
def test_missing_trusted_input_never_uses_local_fallback(documents, missing):
    body, status, context, _ = documents
    if missing == 'status':
        raw = None
    else:
        context[missing] = None
        raw = canonical(status)
    with pytest.raises(policy.RoamingPolicyRejected):
        policy.verify_authority_policy(canonical(body), raw, **context)


@pytest.mark.parametrize('damage', ['unknown_field', 'duplicate', 'oversized', 'empty', 'signature_padding'])
def test_strict_parsing_and_canonical_wire_encoding(documents, damage):
    body, status, context, sign = documents
    if damage == 'unknown_field':
        body['enabled'] = True
        sign(body)
    elif damage == 'signature_padding':
        body['signature'] += '='
    raw = canonical(body)
    if damage == 'duplicate':
        raw = raw.replace(b'{', b'{"revision":2,', 1)
    elif damage == 'oversized':
        raw = b' ' * 16385
    elif damage == 'empty':
        raw = b''
    with pytest.raises(policy.RoamingPolicyRejected):
        policy.verify_authority_policy(raw, canonical(status), **context)


def test_fresh_json_serialization_preserves_canonical_approved_policy_digest(documents):
    body, status, context, _ = documents
    result = policy.verify_authority_policy(json.dumps(body, indent=2).encode(), json.dumps(status, indent=4).encode(), **context)
    assert result.policy_sha256 == context['expected'].policy_sha256


def test_context_rollback_or_unknown_enrollment_is_not_inferred_from_database(documents):
    body, status, context, _ = documents
    context['expected'] = replace(context['expected'], registration_revision=4)
    with pytest.raises(policy.RoamingPolicyRejected, match='binding_mismatch'):
        policy.verify_authority_policy(canonical(body), canonical(status), **context)


def test_local_files_settings_and_environment_cannot_open_production_providers(documents, tmp_path):
    body, status, _, _ = documents
    private = tmp_path / 'not-a-trust-source.json'
    private.write_bytes(canonical({'policy': body, 'status': status, 'enabled': True, 'allow_local_fallback': True}))
    code = '''import sys
from services.roaming_policy import verify_authority_policy,RoamingPolicyRejected
from services.roaming_admission import protected_scopes,verified_receipt
from services.collector_activation import collection_permitted
from services.attribution_status import verified_interval_witnesses
try:
 verify_authority_policy(b'{}',b'{}')
except RoamingPolicyRejected:
 pass
else:
 raise AssertionError('Missing protected context accepted')
assert protected_scopes()==() and verified_receipt(None,None,None) is None
assert collection_permitted() is False and verified_interval_witnesses(None)==()
print('production providers closed')
'''
    result = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, timeout=15,
        env={**os.environ, 'KOMI_V53_ROAMING_POLICY_FILE': str(private), 'KOMI_V53_ROAMING_ENABLED': '1',
             'KOMI_V53_ROAMING_LOCAL_FALLBACK': '1'})
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == 'production providers closed'
