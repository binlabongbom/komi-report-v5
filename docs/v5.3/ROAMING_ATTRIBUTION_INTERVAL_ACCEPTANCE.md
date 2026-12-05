# Separate acceptance requirement: explain unattributable meter intervals

Requirement owner: product owner. Source reviewed at local commit
0b16b65408ffede43995561f1deef08b084abdbf, successor of c6c30963.
This is an additional acceptance note, not an implementation or test pass.
The committed ingress patch and the previously delivered ZIP are unchanged.

## Current evidence

- `source/ui/network_activity.py` displays last received shared-reader phase,
  timestamp and a partial-coordination warning. It explicitly does not claim
  that the displayed status is a live connectivity check.
- `source/services/shared_web_read.py::snapshot` exposes recent in-memory job
  state, expiry and coordination_partial; it does not record a durable central
  authority outage interval or per-interval attribution resolution.
- `source/services/background_polling.py` records generic read/preparation
  failure, checked time and diagnostic error. These do not establish when a
  central authority outage actually started or when historical coverage resumed.
- `tools/lab/roaming_collector_adapter.py` preserves separate unacknowledged
  files, but supplies no installed operator UI, outage start/end journal or
  pending/unattributable interval display. It remains unwired in production.

Finding: some generic operator-visible failure/status signals exist, but the
required Roaming authority outage and affected-attribution interval signal is
NOT implemented or proven. Production acceptance remains HOLD for this item.

## Required behavior before Roaming pilot acceptance

1. Show a persistent, operator-visible authority-unavailable / attribution-held
   state per canonical device/epoch and affected account scope where known.
   Show last verified authoritative observation, first detected failure,
   last attempted read and the time/evidence bounds of the affected interval.
   Detection time is not the exact physical outage start. If an endpoint is
   unknown, display unknown explicitly instead of inventing a start/end time.
2. Distinguish connectivity recovery from data recovery. Record/display the
   first verified authoritative recovery and catch-up result. Restored network
   connectivity alone must not close an unresolved attribution interval.
3. Show pending/unacknowledged count, reason and reconciliation status using
   safe identifiers. Distinguish a failed acquisition (no sample), a captured
   pending sample, an ambiguous/lost acknowledgement and an accepted historical
   sample. None may be rendered as an observed zero or silently made billable.
4. Preserve interval/status evidence across app/service restart and avoid
   duplicate outage episodes during retries. Clearing a transient error must
   not erase the gap or pending history. Keep original detection evidence if
   later catch-up resolves the uncertainty.
5. Explain what is known about cumulative meter change and what cannot be
   attributed to account/day/time. Do not backdate a fresh reading, distribute
   usage across the gap, substitute the current meter for an absent old record,
   combine devices/epochs or infer account attribution from an aggregate total.
6. Provide a safe next step: inspect pending/authority history, retry approved
   catch-up, or request evidence review. No activation/apply/charge action is
   implicitly authorized by viewing or acknowledging the warning.
7. Present equivalent Thai/English explanations with the app's Gregorian dates,
   Arabic digits and explicit relevant timezone (including Asia/Bangkok).
   Keep read-only diagnosis available on standby. Report/Excel should disclose
   affected coverage rather than implying complete attribution; issued history
   remains distinct from pending/provisional quantities.

## Evidence to collect in a separately authorized acceptance run

- Acquisition outage: no sensor sample or new billable row; visible unresolved
  interval and last-good/detection timestamps, not zero usage.
- Authority loss during a real sensor callback: pending evidence remains held;
  UI count/reason and interval survive process restart; report totals do not
  acquire the pending reading.
- Recovery with successful authoritative catch-up: accepted event IDs reconcile
  idempotently; connectivity and data-recovery timestamps remain distinguishable.
- Recovery with missing/reset/ambiguous evidence: connectivity may show healthy,
  but attribution remains explicitly unresolved with the affected interval.
- Lost ACK subsequently found committed: display resolution without admitting
  the reading twice or deleting the original uncertainty trail.
- Cross-midnight Asia/Bangkok and old-writer rejoin: no invented per-day/account
  allocation, no duplicate episodes/charges; consistent read-only UI/Excel state.

Required proof: exact revision, synthetic or separately authorized sanitized
inputs, interval/status transition evidence across restart, safe UI captures
in both languages, accepted/pending event IDs and before/after report/ledger
counts. Existing c6c30963 failover/Excel tests prove data-path safety only;
they do not prove this missing operator-visible feature.

No code, schema, VM, printer, customer data, notification recipient, service,
build, publication or runtime default was changed for this note.

Successor presentation work is described in
[ATTRIBUTION_STATUS_PRESENTATION.md](ATTRIBUTION_STATUS_PRESENTATION.md): a
read-only TH/EN status block displays Unknown until a protected persistent
witness can establish the bounds. Synthetic restart/rejoin presentation tests
do not close the real persisted-interval/installed acceptance requirement above.
