# Fenced authoritative append at the actual collector boundary

Base: `9003b45089a9d7dcca487871297f69ec469524a1` (local equivalent
`65370df29fa8723bb2417658bf4adf1da94dd8a1`). This is an isolated lab successor.
Production source, schema/version 35, migration definitions, registration,
activation, signing and update defaults remain byte-for-byte unchanged.

## Scope and decision

Implemented: `tools/lab/roaming_collector_adapter.py`, injected into the real
`BackgroundPollingCoordinator.shared_reads` boundary in synthetic tests.
The existing durable central authority is reused, including its OS ownership
lock, persistent term, serialized append and independent high-water restore
witness. Its pipe server now accepts the same approved Web targets as the
existing mutual-TLS lab server. No service is provisioned or network opened by
the new tests. The already-existing loopback mTLS regressions are also run.

**Production split-writer release gate remains HOLD.** A protected production
authority loader, approved service/deployment/trust contract and installed
acceptance do not exist. This slice proves the mechanism at the collector
boundary, not that an installed collector can load or safely trust this adapter.
There is no production import, configuration option, environment switch or
registration bypass that attaches it. `collection_permitted()` remains false.

## Append and projection contract demonstrated

1. A member-bound channel obtains a lease for the canonical
   company/serial/slot/settings/epoch scope and the next centrally scheduled key.
   An existing live owner denies the other reader; there is no local fallback.
2. The existing collector `prepare` / `finish_probe` / `collect` interface is
   reused. A meter callback can run after a grant; the grant itself is not
   sufficient to approve its eventual result.
3. The parsed reading is validated and written to a separate checksummed
   `komi.lab.pending.v1` quarantine. It is never recorded in the ordinary local
   Web observation store or fed into daily/subject/raw-counter caches yet.
4. Under the authority's single state lock, `publish` revalidates current
   member/scope/term/sequence/expiry, binds the scheduled key to the exact Web
   evidence, and durably persists it with the restore witness before replying.
   Lease validation plus authoritative append share that boundary. A stale
   writer resuming after takeover is rejected even for the same key/reading.
5. Only a valid response binding the event hash and observation time allows
   local `WebObservationStore.receive` and a `SharedWebResult` to reach the real
   collector's normal counter/report path. A new owner retry can receive the
   original writer's accepted event; writer attribution is not rewritten.
6. Fenced/unavailable/ambiguous responses leave quarantine separate and return
   no approved reading. An outage before acquisition makes no sensor request;
   an outage after the read preserves pending evidence without a new billable
   observation. Already-approved historical usage may still be displayed.
7. Explicit `sync_accepted` replays only the authority's validated pages, using
   the existing scope/epoch-aware idempotent receiver. It never reads quarantine.
   A lost/mismatched acknowledgement can therefore recover accepted history
   without silently promoting an uncertain sample. Quarantine remains held for
   review when the live acknowledgement was not verified.

The receipts here are trusted-channel lab responses, not portable signed
production approvals. No cryptographic receipt trust anchor is invented.
The authority also refuses simultaneous target registrations that alias one
company/device/epoch through different Slots/settings revisions; separate full
scope strings must not create two leases for the same physical history.

## Executable negative and positive evidence

The unchanged `test_shared_web_read.py` two-process counterexample still
reproduces two writers with the actual unfenced production adapter. It remains
a known limitation test, not a one-writer acceptance pass. At the base it passed
Windows run `47519992830`, proving that an assertion requiring one writer would
fail there. No production fix is claimed by replacing that assertion.

New `test_roaming_collector_adapter_lab.py` adds seven collected cases:

| Scenario | Required observation |
| --- | --- |
| Two spawned collector adapters, same device/epoch | B denied while A's central lease is live |
| A paused inside sensor read; B independently takes over after expiry | B's one append accepted; resumed A rejected at central commit, local store unchanged, pending retained |
| Authority process terminated during B's next read | No local accepted event returned; pending retained; no authority write acknowledged |
| Authority reopens with its original independent witness | Exactly two accepted observations restored; third scheduled reading remains uncommitted |
| Both independent local databases replay accepted pages twice | Exactly baseline plus two accepted events on each; no replay increment |
| Existing report snapshot, raw history and real Excel export on both DBs | Account `001`: 2+1=3; `007`: 1+6=7; device daily: 3+7=10; zero-padded IDs remain text |
| Lost or mismatched acknowledgement (two cases) | No immediate local event; one accepted central event recovers exactly once through page replay |
| Real `poll_now(0)` (three cases: success, acquisition outage, append outage) | Only acknowledged success emits `reading_saved` and creates a cache sample; refusals preserve DB daily/raw counts and no synthetic zero reading |
| Duplicate physical device/epoch scope registration | Refused before opening/writing authority state |

Rows describe properties, not separate collected counts; one multi-process case
covers several rows. Samples cross midnight in Asia/Bangkok: baseline
2026-09-18 23:50 (500), first 23:55 (503), second 2026-09-19 00:05 (510).
The third, unaccepted sample is 513. Reports/Excel must retain **10**, never 13.
The baseline is an opening value, not 500 pages of usage. Pending A's duplicate
and B's extra 3 pages are absent from accepted history. Fixtures contain only
synthetic accounts and the documentation-reserved host `192.0.2.10`.

`poll_now` uses the existing pytest-only fake collector admission; the test does
not add an activation mechanism. The positive multi-process test calls the new
adapter's public collector boundary; the separate Qt test exercises the real
poller, executor, cache and saved signal. Neither is an installed service test.

Run the nine selected files with the existing isolated runner:

```text
source/.venv/bin/python -B tools/ci/run_desktop_tests.py --batch-size 1 --output-dir /tmp/komi-fenced-evidence --files test_roaming_collector_adapter_lab.py test_shared_web_read.py test_reader_election.py test_reader_jobs.py test_roaming_fencing_lab.py test_roaming_durable_lab.py test_roaming_restore_witness.py test_roaming_mtls_lab.py test_background_polling.py
```

Expected collection: 84. Windows uses its locked `python` environment. New
validation-only `v53-fenced-collector-lab.yml` also checks unchanged runtime,
closed admission and root acceptance contracts. It cannot build/sign/install,
enable collection, publish a product artifact or deploy a service. Only public
synthetic JSON/XML/logs are uploaded; no installer, credential or real evidence.

## Architecture choice needed before production wiring

| Choice | Failure/takeover semantics | Decision |
| --- | --- | --- |
| Company-controlled third host, one durable authoritative append service | Either VM can take over if service is reachable; service outage stops new billable commits and holds pending evidence | Feasible bounded design, subject to owner-approved deployment and trust contract; not provisioned |
| Independent local authority on each of VM103/105 with fallback on timeout | A partition is indistinguishable from peer failure; both can approve writes; old node may resume | Unsafe for one-writer guarantee; explicitly excluded |
| Two-node quorum requiring both votes | Can preserve exclusion by refusing progress when either is absent | Does not meet takeover when one VM stops |
| Three-voter replicated quorum | Can tolerate one voter loss with durable fencing | Larger operational/consensus implementation; not supplied by the lab RLock/JSON ledger |

The third host is a trust/serialization authority, not just a heartbeat witness.
A shared folder or machine-clock comparison does not replace atomic commit.
Its restore witness must be independently protected from ledger rollback/clones
and backed up in a separate failure domain; a same-disk copy is not equivalent.
The lab's OS locks/witness files prove only single-host controlled ownership,
not protection against privileged host compromise or independent host clones.

Before a real pilot, the release/operations owner must approve:

- Authority hosting, persistence/backup/recovery and availability policy,
  independent restore boundary, monitoring and fail-closed outage handling.
- Real service identity and authenticated transport pins/CA, existing approved
  company/member/epoch registration integration, revocation/rotation and scope
  transition rules. No dev/test issuer may substitute for these inputs.
- A protected installed loader/admission contract for `shared_reads`; no
  lower-trust file/env/path may enable it. Admission must continue to block
  collection until checked cutover and writer exclusion are proven.
- Scheduling key/receipt/page protocol and bounded catch-up policy, pending
  retention/ACLs and diagnosis UX, including lost ACK, disk full, reset/epoch
  change and authority rollback recovery. Never infer an absent raw reading.
- Installed VM103/105 tests for boot, process/power loss, partition/rejoin,
  paused old writer, authority outage/restart and five-day midnight continuity,
  comparing accepted event IDs and real report/Excel quantities. Native service
  lifecycle, genuine installed trust, live clocks, and hardware remain untested.

No KOMI DB schema migration is needed for this lab: the authority ledger and
pending quarantine are separate disposable stores, and approved projection uses
the existing receiver/report path. That does not approve their production
storage/service contract. Signing/private delivery and hardware acceptance
remain separate gates; production Roaming cannot be marked fixed by this CI.
