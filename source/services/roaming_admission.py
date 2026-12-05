"""Dormant peer-commit boundary. No production authority policy/provider exists.

Only future reviewed application code can supply a protected scope and trusted
receipt loader. Local settings, environment, incoming JSON and peer membership
cannot enable this policy or provide its proof. Collection remains separately
closed. Existing history reads and unmanaged legacy paths are not filtered.
"""
from dataclasses import dataclass
import hashlib
import json

from services.reader_jobs import ReadScope
from services.web_observations import _json, validate_event


@dataclass(frozen=True)
class AppendReceipt:
    authority: str
    scope: str
    event_id: str
    origin: str
    observed_at: str
    key: str
    term: int
    sequence: int


@dataclass(frozen=True)
class ManagedScope:
    scope: ReadScope
    authority: str


def protected_scopes():
    """No settings/DB/env loader; no real issuer/service binding is approved."""
    return ()


def verified_receipt(member, managed, event_id):
    """Closed until a protected registration/authority verifier is implemented.

    A caller-supplied dict, dataclass or local file is never a trusted receipt.
    Tests replace this in-process function with the isolated durable lab provider.
    """
    return None


def require_epoch_policy(*events):
    """No protected epoch-transition issuer exists; retain the current head.

    Epoch bundles can carry meter evidence or flag existing branches even before
    adoption. Hold those writes too, rather than allowing a receipt bypass.
    """
    serials = {event['payload']['serial'] for event in events if event is not None}
    if any(policy.scope.serial in serials for policy in protected_scopes()):
        raise PermissionError('roaming_authority_epoch_policy_unavailable')


def receipt_matches(scope, event, receipt, authority):
    """Shared data contract only; the caller must first trust the proof source."""
    validate_event(event)
    if not isinstance(receipt, AppendReceipt):
        return False
    p = event['payload']
    if (not authority or receipt.authority != authority
            or receipt.scope != scope.document() or receipt.event_id != event['id']
            or (p.get('meter_epoch_id'), p['serial']) != (scope.epoch_id, scope.serial)
            or p['slot'] != scope.slot
            or (receipt.origin, receipt.observed_at) != (p['origin'], p['observed_at'])
            or p['observed_at'] != p['reading']['collected_at']
            or type(receipt.key) is not str or not 1 <= len(receipt.key) <= 256
            or any(type(n) is not int or n < 1 for n in (receipt.term, receipt.sequence))):
        return False
    expected = hashlib.sha256(_json([scope.document(), receipt.key]).encode()).hexdigest()
    return p['read_id'] == expected


def require_peer_append(conn, member, event):
    """Validate a managed event inside the receiver's existing write transaction.

    Registered legacy events retain the old behavior. A protected device cannot
    evade the guard by changing Slot/epoch or omitting its epoch. Existing stored
    history stays visible, but re-admission still needs proof when protected.
    Returns True only for a protected, verified event; raises on a held event.
    """
    policies = tuple(p for p in protected_scopes() if p.scope.serial == event['payload']['serial'])
    if not policies:
        return False
    if not conn.in_transaction:
        raise RuntimeError('Managed peer admission requires a write transaction')
    group = conn.execute('SELECT document FROM lan_peer_group WHERE singleton=1').fetchone()
    group_id = json.loads(group[0]).get('group_id') if group else None
    current_member = conn.execute('SELECT 1 FROM lan_peer_members WHERE member_id=? AND revoked=0', (member,)).fetchone()
    p = event['payload']
    candidates = [m for m in policies if (m.scope.company_id, m.scope.slot, m.scope.epoch_id) ==
                  (group_id, p['slot'], p.get('meter_epoch_id'))]
    if not current_member or len(candidates) != 1:
        raise PermissionError('roaming_authority_scope_unverified')
    managed = candidates[0]
    scope = managed.scope
    device = conn.execute('SELECT serial FROM devices WHERE slot=? AND enabled=1', (scope.slot,)).fetchone()
    epoch = conn.execute('SELECT epoch_id FROM slot_meter_heads WHERE device_slot=?', (scope.slot,)).fetchone()
    revision = conn.execute("SELECT value FROM peer_settings_state WHERE key='head'").fetchone()
    if (not device or not epoch or not revision
            or (device[0], epoch[0], revision[0]) != (scope.serial, scope.epoch_id, scope.settings_revision)):
        raise PermissionError('roaming_authority_scope_changed')
    try:
        receipt = verified_receipt(member, managed, event['id'])
    except (ConnectionError, TimeoutError, PermissionError) as exc:
        raise PermissionError('roaming_authority_proof_unavailable') from exc
    if not receipt_matches(scope, event, receipt, managed.authority):
        raise PermissionError('roaming_authority_proof_unverified')
    return True
