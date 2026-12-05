# Roaming ingress audit and admission contract

Base app/lab revision: c6c30963d533703529661a352f9660c467a669ed (local
byte-equivalent d290e8b8743a77356fd6de7e4b80289847ac033f). This successor
keeps production source and schema/version 35 unchanged. Collection remains
closed. No offline registration, key/vault rules, release or trust gate changes.

## Finding and scope of proof

The fenced reader adapter alone cannot establish billable-history admission.
`PeerWebDelivery.receive` and `WebCatchup.receive_page` validate membership and
immutable event structure, then call `WebObservationStore._insert`. Membership
does not prove that a central authority committed the sample. The event can
affect derived report quantities even if it never passed the fenced adapter.

The new negative characterization uses real offline membership invitation and
contact registration, no listener or customer data. An authorized A records an
unapproved synthetic sample 503 after the existing baseline 500. B's unchanged
public peer receiver accepts it; the real report snapshot shows account
`001 = 2`, `007 = 1`. This is derived/provisional usage, **not proof of an
automatically issued invoice or duplicate charge**. `shared_report_history`
explicitly distinguishes derived usage from issued ledger rows. Operator review
and accounting reconciliation remain additional steps.

The new gate is a **lab-only testable contract**, not a deployed fix. No
production loader, callback replacement or roaming mode switch is added.
Connecting it only to peer ingestion would still leave direct polling,
existing caches, accounting, import and restoration paths uncovered. Those
guarantees cannot presently be established by a bounded production patch.

## Source audit: entry to report/accounting state

The audit follows the requested user entry points and searches SQL writers for
readings, observations, daily meter/raw/subject records and billing ledger.
It is not a proof that arbitrary code with DB write privileges is constrained.

| Entry/path | Actual state transition | Roaming requirement still missing |
| --- | --- | --- |
| `BackgroundPollingCoordinator.poll_now` / `tick` | Default collection gate, then `_poll_device`; parsed results enter observation store, raw history and subject/daily caches | Fenced authority must cover manual and scheduled reads; unset `shared_reads` currently means local legacy read, not a protected Roaming fallback |
| Poller rollover/startup | `DailyCacheStore.finalize` -> `post_daily_record`; startup `repair_pending_ledger` can post previously persisted daily data | Evidence admission must be retained/rechecked through finalization and crash repair, not just at the sensor callback |
| `PeerWebDelivery.receive` | Registered event insert into Web store/index in a local transaction, including authorization recheck | Central append receipt per active-scope event; valid member/hash alone insufficient |
| `WebCatchup.receive_page`, `PeerSyncSession` resync/rejoin | Same insert plus durable page/cursor transaction, idempotent replay | Same central admission; refusal must roll back events and cursor together |
| Standby peer ingest | No physical sensor read, but still writes history/index and affects reports | Standby is not automatically read-only or exempt from receipt validation |
| `reader_status`, report snapshots/Excel, history/reconciliation preview | Read/display/export existing data; metadata/manifest handshakes may write progress only | Keep diagnosis available; viewing is not admission and cannot promote pending evidence |
| `SharedBillingService.confirm` | Explicit first accounting of reviewed shared history -> daily source and immutable ledger | Receipt/approved historical checkpoint must bind all contributing evidence before posting in future Roaming mode |
| `BillingWebAmendmentService`, `BillingRepricingService`, `billing_correction_transfer.apply` | Reviewed replacement/reversal/reprice or peer accounting correction | Preserve operator/revision checks; future Roaming policy must verify underlying evidence, not treat a peer correction as an authority receipt |
| `ImportWorker` -> `save_import` -> `database.save_reading` | Legacy imported readings and price snapshots; `legacy_history_import` also imports historical rows | Preserve old non-Roaming behavior; no automatic promotion of a legacy import into newly fenced billable history |
| `LiveMeterService.read` / `save` | Explicit live preview then legacy `save_reading` and price snapshot; separate from `poll_now` | Preview is not admission; this direct save also needs an explicit future Roaming policy, while existing non-Roaming validation/duplicate checks must remain |
| `SetupMeterBaselines.apply` -> `record_in_transaction` / epoch confirmation | Reviewed opening/reset/replacement evidence and baseline/outbox | An opening meter is not usage; bind cutover/epoch baseline provenance separately, never manufacture a central usage receipt |
| `copy_import` preview/recover/create staging | WAL-safe source copy and supported migration on isolated destination; no activation/collector/history apply | Installed provenance and cutover authority still required; source receipt/inventory is not a central append receipt |
| Settings restore / `tools.db_recovery.restore_database` / UpdateManager rollback | Restore/copy whole prior rows and referenced archives; Settings stages next DB; supported recovery preserves integrity/rollback | Restored rows may predate the authority checkpoint. Reconcile against trusted high-water/history evidence before any new Roaming posting or collector admission |
| `migrations` / archive reconstruction | Retain/transform historical stored data | Schema equality or successful migration never proves authority provenance |
| `tools/benchmark_five_years` | Developer synthetic generator, not an app ingress | Must never be a production admission path; not executed here |

Shared quantities may acquire provisional costs only under existing safe
evidence/price rules; closed ledger rows take precedence. Existing
`test_shared_billing` proves explicit reviewed posting and idempotence without
a central authority requirement. That is current non-Roaming behavior, not
new Roaming authorization. It must not silently change for legacy customers.

## Smallest testable admission contract

`tools/lab/roaming_ingress_contract.py::LabReceiptAdmission` implements the
existing `authorize(member,event)` callback shape, exercised through the real
public peer and catch-up receivers. It requires:

- Existing `PeerMembership.authorize_event` and current canonical scope.
- A receipt from a separately trusted provider, matching authority identity,
  full company/device/slot/settings/epoch scope, event hash, origin, timestamp,
  scheduled key, positive term and sequence.
- The existing authority's scope/key-derived immutable read ID, plus a second
  registration/scope check after lookup. The receive APIs recheck authorization
  before committing their own transaction.

No provider, unknown event, mismatched scope/hash/origin/key/authority or lookup
outage means refusal. Registered metadata/status can remain available without
granting any meter event. Repeated accepted event delivery/catch-up stays
idempotent. Revoking the sender still denies it even with a valid append receipt.

`lookup_lab_receipt` reuses the existing durable authority's inspect control
channel, which rechecks its witness, and returns only already accepted work
and event pairs. This control channel is **not** an approved production receipt
endpoint. The dataclass is an interface value, not a signature or trust anchor;
a peer-provided object must never instantiate a trusted provider. No simulated
issuer, credential or production approval is created.

This contract handles one current canonical scope. Historic scope transitions,
previous settings revisions, previously issued ledger rows and imported
pre-cutover baselines require an explicitly approved history/checkpoint policy.
Do not drop valid old history, invent receipts, or relax matching to accept it.
The test provider is intentionally not exposed or selectable from app config.

## Exact predeployment gates (read-only until separately authorized)

1. Release/operations owner identifies the company-controlled third authority
   host, protected service owner, independent restore witness and backup boundary.
   Do not provision it in this task. Two independent local fallback writers remain
   excluded; authority unavailability must deny new Roaming admissions.
2. Approve the authority identity/transport pins, real receipt lookup or signed
   receipt protocol, membership/revocation and canonical scope transition policy.
   Preserve existing offline registration; neither discovery nor a local file/env
   flag can select or enable a trusted authority provider.
3. Define a protected active-scope policy and historical cutoff/checkpoint that
   separates old non-Roaming issued history from new authoritative observations.
   Inventory a disposable authorized copy: DB/archive hashes, evidence IDs,
   pending caches, daily sources and ledger parent/revision links. Any missing
   provenance remains unresolved, never inferred from schema/version/time alone.
4. Cover every row of the audit above in one runtime design: all new meter
   ingress, caches, finalization/repair, operator posting/amendment, peer
   corrections, imported rows and restore/reopen. Validate contributing evidence
   at the applicable commit boundary; a reader-only gate is insufficient. Choose
   durable proof storage/lookup without changing schema 35 unless approved.
5. Before enabling, prove transactional refusal for mixed valid/unapproved
   batches, lost ACK, stale writer, expired/changed scope, rejoin, revocation,
   authority outage and restored old checkpoint. No partial page/cursor advance,
   no hidden local fallback, and no new billable rows from quarantine.
6. Reuse the exact c6c30963 synthetic failover (A paused, B takeover, stale A
   refused; service death; repeat replay; accounts 3/7 = 10), then repeat through
   the complete protected runtime and all relevant ingress paths. A contract test
   plus a separate adapter test is not proof of that missing combined rollout.
7. Preserve diagnostic/standby read access; distinguish pending/unverified from
   zero and from issued amounts in UI/Excel. Specify slow-read lease renewal,
   cancellation, quarantine retention/ACLs and recovery without overwriting newer
   data. The previous lab adapter does not implement installed lifecycle/UI.
8. Only after approved cutover/exclusion, real trust/service inputs and an
   independently authorized installed-lab plan: test the two authorized nodes' boot, simultaneous
   start, failure/rejoin and five-day rollover; compare event IDs, report/Excel
   quantities and issued rows. Signing/private delivery is a separate gate.

Until these are proven, production runtime remains closed. No schema changes,
VM/printer/customer access, service provisioning, build, signing, release,
publication or workflow dispatch is part of this work. Local tests/patch are
the deliverable; prior Windows CI for c6c30963 is not a result for this successor.
