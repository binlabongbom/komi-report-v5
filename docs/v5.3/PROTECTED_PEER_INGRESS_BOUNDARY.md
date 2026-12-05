# Dormant production peer-ingress boundary

This successor preserves local ingress commit 0b16b65408ffede43995561f1deef08b084abdbf
and its reviewed attribution-interval note in isolated local Git ancestry. The
public audit copy uses generic two-node lab labels instead of private node labels.
The prior reviewed original remains in the local checkpoint. No real host,
customer identifiers, credentials, customer files or binaries are published.

## What changed

`services/roaming_admission.py` adds a production commit boundary for future
explicitly authority-managed scopes. It is dormant: `protected_scopes()` returns
an empty tuple and `verified_receipt()` always returns None. Neither reads a
setting, DB flag, environment variable, path, incoming receipt or discovery packet.
There is no runtime UI/constructor argument to install policy or a proof provider.
`collection_permitted()` remains false. A real registered authority issuer,
protected policy loader and production receipt endpoint are still absent.

For a future protected device, the boundary requires current existing group,
member and canonical device/slot/epoch/settings state inside the receiver's
SQLite write transaction, plus a receipt from the trusted provider. The shared
receipt matcher is extracted from the reviewed lab contract, which now reuses
the production matcher and receipt data type. This type is not itself a trust
anchor, signature or approval; the production proof loader cannot return one yet.

`WebCatchup.receive_page` checks before each event insertion and again before
committing the page/index/cursor. `PeerWebDelivery.receive` checks at the same
pre/post points while preserving its existing registration authorization. Wrong
or missing proof, authority outage or scope mismatch raises and rolls back the
transaction, including the report index and catch-up cursor. A protected device
cannot evade the check by aliasing Slot/epoch or omitting epoch metadata.
An already completed duplicate page with no writes does not require re-admission.
New epoch bundles/adoptions for a protected current/parent/target device are
also held: they can carry evidence or alter branch state, and no trusted epoch
transition policy exists. Exact already-stored/no-change decisions can be read
or acknowledged without rewriting history.

No report read is filtered, no historic row is rewritten or hidden, no pending
sample becomes billable, and outgoing read/manifest paths are unchanged. Existing
unmanaged import/peer/read paths retain their previous behavior. A protected
history replay can be held without removing the already visible local history.

## Checked behavior and limits

`test_protected_peer_ingress.py` adds 15 cases using the real offline membership
fixture and existing durable authority. Only pytest replaces the two closed
provider functions; no test hook is packaged as an enable flag:

- Protected push/catch-up with no proof provider: refusal; report and cursor
  unchanged, despite valid member registration.
- Exact durable authoritative evidence: accepted; account 001=2 and 007=1;
  repeated push/rejoin does not add usage; revoked sender remains refused.
- Mixed valid/unapproved batch and proof outage before commit: entire event,
  report-index and cursor transaction rolls back.
- Existing non-Roaming history remains visible after protected admissions are
  held; no retroactive attribution or receipt is invented.
- Local settings/env values cannot install policy/provider or supply proof.
- Epoch/Slot/v1 aliases for a protected device are rejected.
- Managed epoch bundle receive/adoption is refused, preserving the active head
  and the already visible meter history.

The earlier lab and non-Roaming tests remain part of validation, including the
exact two-process takeover/stale return/outage/reopen/report-and-Excel scenario
(accounts 3/7, total delta 10) from c6c30963. This is not installed Windows UAT
or proof that the currently empty policy is activated on any real device.

## Remaining release gates

1. Approve protected authority/member registration binding, policy issuance,
   bounded authenticated proof lookup and durable recovery/witness contract.
   A local file/env/DB setting or a self-declared receipt is not acceptable.
2. Complete a reviewed runtime loader and explicit historical-scope/cutoff policy
   without weakening the existing offline registration or schema 35. Current
   active-scope matching intentionally does not invent policy for old revisions.
3. Cover direct collection, live save, cache finalization/repair, accounting
   confirmation/amendment and import/restore as listed in the ingress audit.
   This peer boundary alone is not complete billable admission or cutover.
4. Prove installed lifecycle/authority outage/rejoin/rollover and report/Excel
   against the full protected runtime on separately authorized synthetic lab
   nodes; no VM, device or company-host changes occur here.
5. The operator-visible affected-interval requirement is preserved separately in
   ROAMING_ATTRIBUTION_INTERVAL_ACCEPTANCE.md. No trustworthy interval UI/bounds
   are exposed by this change; generic read errors remain insufficient.

Windows CI is validation-only with synthetic inputs and read-only metadata
checks. It may upload JSON/XML/log test evidence, never DBs, keys, installer or
product files. No build, signing, release, merge, service provisioning, deployment
or real authority admission is part of this branch. Production Roaming stays HOLD.
