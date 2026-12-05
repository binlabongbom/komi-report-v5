# Actual Roaming writer boundary (review, not installed acceptance)

App base: GitHub `61f25d4dbe4d5302be33c1ff72c433b346c44866`.
Local byte-equivalent app ancestor: `75ef6d56034dcf106d8754a3a40cc3dee96c7c10`
(one inherited local-only checklist is not part of the remote source tree).
This successor changes tests, validation CI and documentation only. No runtime,
schema 35, migration, activation, trust or update default changes.

## Highest-impact gap

The application does not currently have a shared authoritative writer fence
for two independent node databases. `ReaderElection` explicitly permits both
partitioned nodes to read. `ReaderJobs._write` fences an old process using a
boot ID in **that node's SQLite database**, and checks its local election state
inside its transaction. A different node's grant cannot invalidate that boot ID
or election while peers are unreachable.

The actual wiring is `PeerNetworkRuntime` -> `PeerNetworkNode` ->
`ReaderElection` / `ReaderJobs` / `SharedReaderCoordinator` / `SharedWebRead` ->
`BackgroundPollingCollector.shared_reads`. Both authority jobs and observations
use `PeerNetworkNode.path`, the node's local database. `SharedWebRead.collect`
records immutable evidence before the authority acknowledges completion. No
production shared quorum/central writer-fence implementation is connected in
this path. Authenticated membership, matching epochs and eventual evidence
exchange do not provide a global atomic writer decision.

**HOLD: globally one-writer Roaming Meter history on two nodes is unproven and
contradicted under partition by the executable counterexample below.** This is
independent of private build destination or signing inputs. Collection remains
disabled by the existing production activation policy.

## New executable counterexample

`source/tests/test_shared_web_read.py::test_multiprocess_partition_counterexample_allows_both_writers_and_stale_resume`
uses Windows-compatible `multiprocessing` spawn, two independent SQLite copies
of the existing synthetic epoch fixture, and the public `SharedWebRead.collect`
adapter that the polling worker uses. It instantiates the production election,
job authority, routing and observation classes in each child process. Only
verified membership, peer unavailability and the meter read are injected.
There is no socket, real device, central lab coordinator or fabricated job reply.

1. Nodes A/B have the same company/serial/slot/settings/epoch, separate verified
   origins, baseline counter 90 and the same scheduled request string.
2. Peer transport reports a partition. Both children reach their meter callback
   with a real local durable grant before either callback returns.
3. B returns the cumulative counter 130 and completes its real job/observation.
4. A remains alive and paused. A then resumes, returns the same 130, and also
   completes a different job/observation for the same scope.
5. Each database has its original observation plus its own new observation;
   both report local ownership, partial coordination and durable job completion.

**A green test means this limitation reproduced; it is not a one-writer pass.**
A is a paused writer within its own live lease, not an expired-lease replay.
The test does not project billing, sum the two cumulative readings, prove a
double charge or test report convergence. The arithmetic for this source is
130 - 90 = 40, never 40 + 40; later catch-up correctness is a separate gate.
Full `poll_now` scheduling, real enrollment, TLS and installed Windows service
lifecycle are outside this fixture.

Run from the repository root:

```text
source/.venv/bin/python -B tools/ci/run_desktop_tests.py --batch-size 1 --output-dir /tmp/komi-roaming-evidence --files test_shared_web_read.py test_reader_election.py test_reader_jobs.py test_peer_network.py test_peer_network_runtime.py
```

On Windows use the locked runner's `python` instead of the POSIX venv path.
The validation-only `v53-roaming-writer-audit.yml` runs these 51 cases and emits
`global_one_writer_proven=false`. It builds, signs, installs and publishes no
product artifact; uploaded files are only synthetic JSON/XML/log evidence.

## Existing coverage and its limits

| Existing evidence | Proves | Does not prove |
| --- | --- | --- |
| Reader election simultaneous boot, power loss, restart, partition healing | Reachable peers converge to one elected authority; local loser rejects new authority requests after observing healing | Exclusivity during partition or before stale writer learns about a new owner |
| ReaderJobs simultaneous requests, lease expiry, authority restart | Local durable idempotence; expired jobs and old boot IDs on the same DB are refused | Fencing across independent SQLite DBs |
| SharedWebRead joined read, lost acknowledgements, scope invalidation | Same-authority join and retries; matching immutable evidence; scope checks | A globally unique grant under split brain |
| tools/lab/roaming_authority.py and durable/mTLS lab tests | Safety of a synthetic central authority, including its restart/witness model | That this authority exists in the installed collector path |
| Migration cutover/readiness rehearsal | Evidence requirements and refusal model before cutover | Physical exclusion or live writer fencing |

The exact app base previously passed integrated Windows run `47517114318`:
3258 desktop pass / 1 Linux-only skip, 29 subtests; 22 Web, 91 acceptance and
16 metadata checks. Those results remain prior evidence, not a run of this
new characterization or proof of VM103/105 behavior.

## Why no runtime patch in this slice

A local lease/status recheck cannot atomically fence a remote writer that a
partition hides. Denying every partial roster would change availability and
rollout semantics, and would also prevent intended takeover when the old node
is unreachable; it still needs an agreed authority contract. Introducing shared
storage, external authority admission or fencing terms is an architecture and
rollout change, not a bounded correction to this local test-only slice.

## Required before claiming real two-node acceptance

1. Agree the availability/safety contract and a deployed trusted authoritative
   fence (central or quorum), scoped to company/device/slot/settings/epoch.
   It must reject stale terms atomically at the authoritative commit boundary,
   persist its authority/recovery state and refuse unsafe rollback/clones.
   Read authorization alone does not fence an in-flight write after handoff.
2. Wire the real collector and immutable-history acceptance to that contract
   through approved registration/admission. No dev/synthetic trust or local
   writeable configuration may enable privileged collection or authority.
3. Prove continuity and deduplication through the real projection/report/Excel
   path after rejoin. With a fresh synthetic baseline 90, subsequent meter 130
   must yield 40 once on both nodes; initial baselines, missing/reset/epoch
   changes require their existing refusal semantics, not an inferred delta.
4. Only in a separately authorized installed lab, capture exact app revisions,
   sanitized scope/epoch, approved authority identity, service/boot IDs, fencing
   decisions, immutable observation IDs and report/Excel before/after. Exercise
   simultaneous start, graceful stop, process/power loss, old-node pause/resume,
   partition/rejoin, authority outage/restart and midnight/restart. Verify one
   authoritative acceptance, stale-writer refusal, recovery without overwriting
   newer history, and five-day continuity. Stop if trusted inputs are absent.

No VM103/105 operations, hardware, customer snapshots or production network
were used for this review. No installed or physical cutover acceptance claimed.

For the subsequent bounded proof at the real collector boundary, see
[fenced collector lab](ROAMING_FENCED_COLLECTOR_LAB.md). It reuses the durable
authority without production wiring; the installed one-writer gate remains HOLD.
