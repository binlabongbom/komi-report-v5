"""Dormant policy + fresh authoritative commit attestation, no runtime wiring.

Pure verification only. Trust/context/nonces/time must come from a protected
caller that is not installed yet. No local settings, key enrollment or I/O.
"""
import base64
from datetime import timedelta

from services.contract_adapters.v1_draft import DraftV1SigningAdapter
from services.roaming_admission import AppendReceipt, receipt_matches
from services.roaming_policy import (
    _POLICY,
    AUDIENCE,
    RoamingPolicyRejected,
    _base,
    _document,
    _time,
    verify_authority_policy,
)

FORMAT = 'komi.roaming.commit-proof.v1'
MAX_VALIDITY_SECONDS = 30
_FIELDS = {'format', 'audience', 'algorithm', 'authority_id', 'policy_sha256',
           'installation_id', 'tenant_id', 'receipt', 'challenge', 'issued_at', 'expires_at', 'signature'}
_RECEIPT_FIELDS = {'authority', 'scope', 'event_id', 'origin', 'observed_at', 'key', 'term', 'sequence'}


class RoamingCommitRejected(PermissionError):
    """Static codes, never private signed payloads or registration metadata."""


def verify_policy_commit(event, policy_raw, status_raw, proof_raw, *, expected=None,
                         trusted_keys=None, now=None, policy_challenge=None, receipt_challenge=None):
    """Return existing AppendReceipt only after BOTH independent checks pass.

    Freshness belongs to the attestation, not the historical meter sample. No
    re-read, new counter delta, policy enrollment or commit happens here.
    """
    try:
        binding = verify_authority_policy(policy_raw, status_raw, expected=expected,
            trusted_keys=trusted_keys, now=now, challenge=policy_challenge)
    except RoamingPolicyRejected:
        raise RoamingCommitRejected('roaming_policy_unverified') from None
    try:
        if type(receipt_challenge) is not bytes or len(receipt_challenge) != 32:
            raise RoamingCommitRejected('commit_challenge_unavailable')
        proof = _document(proof_raw, _FIELDS)
        if ((proof['format'], proof['audience'], proof['algorithm']) != (FORMAT, AUDIENCE + '/commit-proof', 'Ed25519')
                or proof['authority_id'] != binding.authority_id
                or proof['policy_sha256'] != binding.policy_sha256
                or proof['installation_id'] != expected.installation_id
                or proof['tenant_id'] != expected.tenant_id):
            raise RoamingCommitRejected('commit_policy_binding_mismatch')
        _base(proof['signature'], 64)
        if not DraftV1SigningAdapter().verify_envelope(proof, signature_field='signature',
                public_key_base64url=binding.receipt_public_key_base64url):
            raise RoamingCommitRejected('commit_authority_signature_invalid')
        _base(proof['challenge'], 32)
        if base64.urlsafe_b64decode(proof['challenge'] + '=') != receipt_challenge:
            raise RoamingCommitRejected('commit_challenge_mismatch')
        issued, expires = _time(proof['issued_at']), _time(proof['expires_at'])
        start = _time(_document(policy_raw, _POLICY)['not_before'])
        if not start <= issued <= now < expires <= min(binding.valid_until, issued + timedelta(seconds=MAX_VALIDITY_SECONDS)):
            raise RoamingCommitRejected('commit_attestation_not_fresh')
        if type(proof['receipt']) is not dict or set(proof['receipt']) != _RECEIPT_FIELDS:
            raise RoamingCommitRejected('commit_receipt_invalid')
        receipt = AppendReceipt(**proof['receipt'])
        if not receipt_matches(expected.scope, event, receipt, binding.authority_id):
            raise RoamingCommitRejected('commit_receipt_event_mismatch')
        return receipt
    except RoamingCommitRejected:
        raise
    except (RoamingPolicyRejected, ValueError, TypeError, KeyError, OverflowError, RecursionError, AttributeError):
        raise RoamingCommitRejected('commit_proof_invalid') from None
