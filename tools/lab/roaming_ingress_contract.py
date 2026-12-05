"""Lab-only admission contract, NOT a production trust loader or approval API.

Existing peer registration remains necessary. A trusted authority provider is
also necessary for every event, including replay. A peer-supplied receipt or an
event hash alone is not proof. No production code imports this module.
"""
from services.roaming_admission import AppendReceipt as LabAppendReceipt, receipt_matches
from services.web_observations import validate_event


class LabReceiptAdmission:
    """Plug into existing authorize(member,event) APIs in fixtures only.

    The provider is injected from trusted lab setup, never from incoming JSON.
    A production implementation needs a protected policy/authority binding and
    a real authenticated receipt endpoint; this class supplies neither.
    """

    def __init__(self, *, membership, authority, lookup=None):
        self.membership, self.authority, self.lookup = membership, authority, lookup

    def __call__(self, member, event=None):
        if self.membership.authorize_event(member, event) is not True:
            return False
        if event is None:
            return True  # Authenticated status/manifest only, never an event grant.
        validate_event(event)
        if self.lookup is None:
            return False
        p = event["payload"]
        scope = self.membership.current_scope(p["slot"])
        try:
            receipt = self.lookup(scope, event["id"])
        except (ConnectionError, TimeoutError, PermissionError):
            return False
        if not receipt_matches(scope, event, receipt, self.authority):
            return False
        # The normal receive APIs call authorization inside their DB transaction
        # and again before commit. Recheck registration and scope after lookup.
        return (self.membership.current_scope(p["slot"]).document() == scope.document()
                and self.membership.authorize_event(member, event) is True)


def lookup_lab_receipt(authority, identity, scope, event_id):
    """Fixture control-channel adapter, not an exposed production endpoint.

    request(inspect) rechecks the durable authority's witness/availability. Its
    accepted work records are immutable; an old valid append stays valid after
    takeover. No uncommitted or quarantine event can produce this receipt.
    """
    state = authority.request(None, {"op": "inspect"})
    for key, row in state["work"].get(scope.document(), {}).items():
        if row is not None and row[3] == event_id:
            event = next((e for e in state.get("web_events", {}).get(scope.document(), [])
                          if e["id"] == event_id), None)
            if event is not None:
                return LabAppendReceipt(identity, scope.document(), event_id,
                    event["payload"]["origin"], row[4], key, row[0], row[1])
    return None
