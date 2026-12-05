# Durable interval witness: isolated lab adapter

This is an executable test double on top of the existing fenced lab authority,
not a production trust provider or outage detector. It succeeds the read-only
presentation at remote `12a463a677faf17d02e0bc4118d213a026b38123`.
No app source, database schema (35), activation, service, registration, update
policy or default changes. No installer, endpoint, host or physical acceptance.

## Reused authority and exact joins

`tools/lab/roaming_authority.py` retains its existing exclusive owner lock,
serialized append, durable ledger and separate restore high-water witness.
No parallel database is created. Optional `interval_start` explicitly enrolls
one already authorized lab Web scope in monitoring. Unmonitored scopes and old
ledgers continue to use the existing collector behavior.

The same witnessed `ledger.json` gets a bounded `interval_events` hash chain:
start, accepted event ID/work key, detected failure, reconnection and review.
Accepted metadata is persisted with the actual fenced receipt/raw Web append,
before ACK. An uncertain metadata/ledger write disables the authority until
reopen; no in-memory receipt may leak as a successful append. Existing work,
raw observations and receipts remain authoritative. Reviews retain references
and a request fingerprint, not a second copy of raw counters. The fixture
journal has a 10,000-event hard bound, no deletion/compaction bypass.

Mutations require an existing member-bound lab channel, approved canonical
scope, current term and compare-and-swap revision. Repeated identical request
IDs return their original acknowledgement without adding metadata; conflicting
or stale observations cannot advance state. Restart increments the authority
term; the independent restore witness refuses an older authentic ledger.
Hash checks alone are not a real signature or a substitute for protected storage.

## What permits closing a declared range

1. A detected failure identifies the last durably accepted event and bounded
   unresolved scheduled work with exact expected content hashes. It does not
   claim the actual outage started at detection time.
2. Reconnection is a separate durable fact. It never resolves pending work.
3. An enrolled observer different from the closing writer replays accepted
   events into its own ordinary Web observation projection, then supplies exact
   raw events and the existing fenced receipts. Review checks them under the
   authority lock against the complete current declared work frontier. Missing,
   duplicate, foreign, changed, stale or still-uncommitted evidence is refused.
   Reviewed ranges cannot be reopened with older failure evidence.
4. A post-reconnection accepted checkpoint and complete ordered time bounds
   must be corroborated; the closing sample time must match its independently
   corroborated observation time. Out-of-order samples stay incomplete. The bounded lab verifier also refuses changed/missing
   counter identities or decreases; it cannot certify resets or infer missing
   account attribution from cumulative totals. No historical record is rewritten.
5. Review appends metadata only. It never calls collector publication, database
   projection or billing. A repeated zero-delta checkpoint/replay is idempotent.

Time comes only from an explicitly injected protected **fixture** clock callable
bound to lab observations. The default is `None`; peer/request timestamps,
wall clock, local files, empty queues or receipt time strings never fill bounds.
Missing, naive or backward clock evidence stays unknown and prevents closure.
The tests' predeclared clock is synthetic, not evidence of real clock provenance.
The review proves the declared scheduled frontier, not unseen physical activity
or any work that was never independently scheduled/captured. Such cases require
unknown/incomplete status and real operational evidence, never invented totals.

## Existing operator entry point, using a test double

`LabIntervalStatusAdapter` reads live authority status into the existing typed
`IntervalWitness`. It pins scope/lineage, rejects decreasing observed revisions,
and requires the normal SQLite query-only status connection. It has no cache
fallback on disconnect. Tests inject it into the existing provider in memory,
then use the actual asynchronous Network Activity panel and Refresh button.
Thai/English status shows detected failure, reconnect and reviewed times only
when known. A fresh spawned authority process reads the durable evidence.

The installed `verified_interval_witnesses()` remains `()`. There is no config,
environment variable, plugin selector, network route or CLI to enable this lab
adapter in the app. Without trustworthy bounds, the real app remains Unknown.
The adapter's in-process revision floor is not a replacement for the authority's
independent durable restore witness across reader restarts.

## Reproduce with synthetic data only

From the repository root and prepared test environment:

```sh
source/.venv/bin/python -B tools/ci/run_desktop_tests.py --batch-size 1 --output-dir /tmp/komi-interval-evidence --files test_roaming_interval_witness_lab.py test_roaming_collector_adapter_lab.py test_roaming_durable_lab.py test_roaming_restore_witness.py test_roaming_ingress_contract_lab.py test_roaming_fencing_lab.py test_roaming_mtls_lab.py test_attribution_status.py test_network_activity.py test_protected_peer_ingress.py
```

Expected: 104 cases, including 25 new cases. The positive fixture uses absolute
500 -> 503 -> 510 -> 510 across Bangkok midnight. Independent report and Excel
assertions remain `001 = 3`, `007 = 7`, total `10`, including leading zeros.
Lost ACK, restart and checkpoint do not add another billable delta. Other cases
cover unknown clocks, pre-commit disconnect, stale revisions/terms, duplicate
proof, missing work, reset/missing counters, restore rollback and failed metadata.
CI uses locked dependencies and Windows validation only. It preserves synthetic
JSON/XML/logs only; no databases, keys, executables or private evidence artifacts.

## Remaining production/provisioning gates

- A company-controlled authoritative service and protected durable restore
  witness in a separately recoverable failure domain; authenticated member
  identity, canonical device/epoch enrollment and linearizable fenced append.
  No two-node local fallback when the authority is unavailable.
- A protected persisted outage detector and independently corroborated clock,
  work frontier and observer/review policy. Define how missing samples, resets,
  unknown intervals and abrupt death before a failure record are surfaced.
- Authenticated read-only witness responses bound to authority identity,
  company/device/epoch, lineage, current frontier, time provenance and freshness.
  Cryptographic trust and replay/restore protection must be designed together;
  these local lab receipts do not supply production signatures.
- Provision through an approved installed protected broker/registration path
  and ACLs, with trust pins/public policy artifacts and protected host identity.
  Keep private keys/credentials outside the repository and ordinary user config.
  A future installer may provision the verified provider only after these gates,
  never by copying fixture clocks/issuers or setting a local enable flag.
- Review all billable ingress and projection joins with the same authoritative
  proof, then installed two-node failover/rejoin, pre-sign-in boot, clock/failure
  recovery and report/Excel evidence. Preserve pending raw evidence distinctly.
  No real service/installer/VM/customer acceptance was performed here.
