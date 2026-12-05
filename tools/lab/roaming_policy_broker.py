"""Lab-only double for existing protected verified_receipt(member,scope,event).

No production factory, trust source, endpoint, enrollment or activation. The
fixture installs this method in memory only, retaining the managed inventory
on revocation/outage so it cannot fall through to unmanaged admission.
"""
from secrets import token_bytes

from services.roaming_commit_proof import verify_policy_commit
from roaming_fencing import Fenced


class CompositePolicyBrokerLab:
    def __init__(self, *, membership, context=None, proof=None, clock=None):
        self.membership, self.context, self.proof, self.clock = membership, context, proof, clock

    def verified_receipt(self, member, managed, event_id):
        if not all(callable(f) for f in (self.context, self.proof, self.clock)):
            return None
        try:
            # This callback stands in for a protected registration/broker
            # snapshot, NOT local cfg or the peer-supplied policy document.
            expected, keys = self.context(self.membership.member_id)
            keys = dict(keys)
            if (expected.scope.document() != managed.scope.document()
                    or expected.authority_id != managed.authority
                    or self.membership.current_scope(expected.scope.slot).document() != expected.scope.document()
                    or self.membership.authorize_event(member) is not True):
                raise PermissionError('lab_registered_context_mismatch')
            policy_nonce, receipt_nonce = token_bytes(32), token_bytes(32)
            response = self.proof(member, event_id, policy_nonce, receipt_nonce)
            if not isinstance(response, dict) or set(response) != {'event', 'policy', 'status', 'proof'}:
                raise PermissionError('lab_proof_bundle_invalid')
            event = response['event']
            if event['id'] != event_id or self.membership.authorize_event(member, event) is not True:
                raise PermissionError('lab_registered_event_mismatch')
            receipt = verify_policy_commit(event, response['policy'], response['status'], response['proof'],
                expected=expected, trusted_keys=keys, now=self.clock(),
                policy_challenge=policy_nonce, receipt_challenge=receipt_nonce)
            current, current_keys = self.context(self.membership.member_id)
            if (current != expected or dict(current_keys) != keys
                    or self.membership.current_scope(expected.scope.slot).document() != expected.scope.document()
                    or self.membership.authorize_event(member, event) is not True):
                raise PermissionError('lab_registered_context_changed')
            return receipt
        except (Fenced, OSError, PermissionError, ValueError, TypeError, KeyError, AttributeError):
            raise PermissionError('lab_policy_commit_proof_unavailable') from None
