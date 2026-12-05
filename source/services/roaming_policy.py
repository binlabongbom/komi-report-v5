"""Dormant read-only signed Roaming policy contract; not a runtime provider.

No files/config/vault/network/DB writes, keys, registration, scope enrollment or
receipt admission are loaded here. Caller-supplied dataclasses are not proof of
protected provenance. Production gates remain closed independently of this API.
"""
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from collections.abc import Mapping
import base64
import hashlib
import json
import re
from uuid import UUID

from services.contract_adapters.v1_draft import DraftV1SigningAdapter
from services.reader_jobs import ReadScope

POLICY_FORMAT = 'komi.roaming.authority-policy.v1'
STATUS_FORMAT = 'komi.roaming.policy-status.v1'
AUDIENCE = 'komi-report-v53/roaming-receipt-admission'
MAX_POLICY_SECONDS = 3600
MAX_STATUS_SECONDS = 60
_COMMON = {'format', 'audience', 'issuer', 'kid', 'algorithm', 'issued_at', 'expires_at', 'signature'}
_POLICY = _COMMON | {'policy_id', 'revision', 'installation_id', 'installation_public_key_sha256',
                     'tenant_id', 'registration_id', 'registration_revision', 'scope', 'authority',
                     'not_before', 'mode'}
_STATUS = _COMMON | {'policy_sha256', 'challenge', 'policy_state', 'registration_state', 'enrollment_state'}


class RoamingPolicyRejected(PermissionError):
    """Static diagnostic codes only, never private policy fields or key data."""


@dataclass(frozen=True)
class PolicyExpectation:
    issuer: str
    installation_id: str
    installation_public_key_sha256: str
    tenant_id: str
    registration_id: str
    registration_revision: int
    scope: ReadScope
    policy_id: str
    policy_revision: int
    authority_id: str
    policy_sha256: str


@dataclass(frozen=True)
class VerifiedAuthorityPolicy:
    """Cryptographic comparison result only, not ManagedScope or AppendReceipt."""
    policy_sha256: str
    authority_id: str
    receipt_public_key_base64url: str
    tls_spki_sha256: str
    valid_until: datetime
    expectation: PolicyExpectation = field(repr=False)


def _fail(code):
    raise RoamingPolicyRejected(code)


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}', value):
        _fail('policy_identity_invalid')
    return value


def _uuid(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        _fail('policy_identity_invalid')


def _positive(value):
    if type(value) is not int or not 1 <= value < 2**63:
        _fail('policy_revision_invalid')


def _hash(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{64}', value):
        _fail('policy_digest_invalid')
    return value


def _base(value, length):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', value):
        _fail('policy_key_encoding_invalid')
    decoded = base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))
    if len(decoded) != length or base64.urlsafe_b64encode(decoded).decode().rstrip('=') != value:
        _fail('policy_key_encoding_invalid')
    return value


def _time(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', value):
        _fail('policy_time_invalid')
    return datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=UTC)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        _fail('policy_duplicate_field')
    return result


def _document(raw, fields):
    if type(raw) is not bytes or not 0 < len(raw) <= 16384:
        _fail('policy_document_invalid')
    doc = json.loads(raw.decode('utf8'), object_pairs_hook=_unique)
    if type(doc) is not dict or set(doc) != fields:
        _fail('policy_fields_invalid')
    return doc


def _signature(doc, expected, keys, *, audience, format):
    if doc['format'] != format or doc['audience'] != audience or doc['algorithm'] != 'Ed25519':
        _fail('policy_domain_invalid')
    if doc['issuer'] != expected.issuer:
        _fail('policy_issuer_mismatch')
    _id(doc['kid'])
    key = keys.get((expected.issuer, doc['kid']))
    if key is None:
        _fail('policy_issuer_unknown')
    _base(key, 32)
    _base(doc['signature'], 64)
    if not DraftV1SigningAdapter().verify_envelope(doc, signature_field='signature', public_key_base64url=key):
        _fail('policy_signature_invalid')


def _verify(policy_raw, status_raw, *, expected, trusted_keys, now, challenge):
    if (not isinstance(expected, PolicyExpectation) or not isinstance(trusted_keys, Mapping)
            or not trusted_keys or not isinstance(now, datetime) or now.utcoffset() is None
            or type(challenge) is not bytes or len(challenge) != 32):
        _fail('protected_policy_context_unavailable')
    keys = dict(trusted_keys)  # One protected caller snapshot, no implicit loader.
    for text in (expected.issuer, expected.tenant_id, expected.registration_id, expected.authority_id):
        _id(text)
    _uuid(expected.installation_id)
    _uuid(expected.policy_id)
    _positive(expected.registration_revision)
    _positive(expected.policy_revision)
    _hash(expected.installation_public_key_sha256)
    _hash(expected.policy_sha256)
    if not isinstance(expected.scope, ReadScope):
        _fail('policy_scope_invalid')
    expected.scope.document()
    policy = _document(policy_raw, _POLICY)
    _signature(policy, expected, keys, audience=AUDIENCE, format=POLICY_FORMAT)
    for name, actual in (('policy_id', expected.policy_id), ('revision', expected.policy_revision),
                        ('installation_id', expected.installation_id),
                        ('installation_public_key_sha256', expected.installation_public_key_sha256),
                        ('tenant_id', expected.tenant_id), ('registration_id', expected.registration_id),
                        ('registration_revision', expected.registration_revision)):
        if type(policy[name]) is not type(actual) or policy[name] != actual:
            _fail('policy_binding_mismatch')
    if (type(policy['scope']) is not dict or policy['scope'] != asdict(expected.scope)
            or type(policy['scope'].get('slot')) is not int):
        _fail('policy_scope_mismatch')
    if policy['mode'] != 'fenced-only':
        _fail('policy_fallback_forbidden')
    authority = policy['authority']
    if type(authority) is not dict or set(authority) != {'id', 'receipt_public_key_base64url', 'tls_spki_sha256'}:
        _fail('policy_authority_invalid')
    if authority['id'] != expected.authority_id:
        _fail('policy_authority_mismatch')
    _base(authority['receipt_public_key_base64url'], 32)
    _hash(authority['tls_spki_sha256'])
    issued, begin, expires = (_time(policy[k]) for k in ('issued_at', 'not_before', 'expires_at'))
    if not issued <= begin <= now < expires <= issued + timedelta(seconds=MAX_POLICY_SECONDS):
        _fail('policy_not_fresh')
    status = _document(status_raw, _STATUS)
    _signature(status, expected, keys, audience=AUDIENCE + '/status', format=STATUS_FORMAT)
    digest = hashlib.sha256(DraftV1SigningAdapter.canonical_bytes(policy)).hexdigest()
    if digest != expected.policy_sha256:
        _fail('policy_not_approved_bytes')
    if status['policy_sha256'] != digest:
        _fail('policy_status_digest_mismatch')
    _base(status['challenge'], 32)
    if base64.urlsafe_b64decode(status['challenge'] + '=') != challenge:
        _fail('policy_status_challenge_mismatch')
    if (status['policy_state'], status['registration_state'], status['enrollment_state']) != (
            'active', 'registered', 'roaming-enrolled'):
        _fail('policy_registration_or_enrollment_not_current')
    status_at, status_end = _time(status['issued_at']), _time(status['expires_at'])
    if not begin <= status_at <= now < status_end <= min(expires, status_at + timedelta(seconds=MAX_STATUS_SECONDS)):
        _fail('policy_status_not_fresh')
    return VerifiedAuthorityPolicy(digest, authority['id'], authority['receipt_public_key_base64url'],
                                   authority['tls_spki_sha256'], status_end, expected)


def verify_authority_policy(policy_raw, status_raw, *, expected=None, trusted_keys=None, now=None, challenge=None):
    """Compare two signed documents with explicit protected context, or refuse.

    This pure function does not establish the provenance of context/keys/time,
    consume a challenge, persist a rollback floor, fetch revocations or authorize
    any caller. Those protected deployment components do not exist here yet.
    No activated runtime calls this function or trusts its returned dataclass.
    """
    try:
        return _verify(policy_raw, status_raw, expected=expected, trusted_keys=trusted_keys, now=now, challenge=challenge)
    except RoamingPolicyRejected:
        raise
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError, AttributeError):
        raise RoamingPolicyRejected('policy_document_invalid') from None
