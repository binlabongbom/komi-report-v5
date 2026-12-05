# Collector cutover readiness: read-only plan and synthetic rehearsal

This slice reviews an inactive, sealed import created by the existing copy-import
service. It produces a bound plan and can rehearse fake Collector lifetimes using
the existing durable authority lab. It does not activate a database, stop/start a
service, schedule a task, launch the app, acquire a runtime reader job, read a
credential, or change source/staging/effective report data. There is no apply
command or UI button. No production adapter has been added.

Every plan and rehearsal keeps `physical_cutover_ready`, `cutover_allowed` and
`apply_available` false. An exit code of zero means the requested synthetic check
completed; it never authorizes physical cutover. The original installed versions
and physical service/authority providers still require the evidence below.

## Findings from the existing implementation

| Existing contract | Implication for a separate imported database |
| --- | --- |
| `background_agent.py`: `.background-agent.lock`, desktop `.instance.lock` and IPC identity depend on the DB path. | A lock at the new path cannot exclude a writer at the old path. |
| The stop IPC acknowledgement precedes the caller's wait for the agent lock. Polling pause cancels queued work but permits in-flight atomic writes. | An acknowledgement, pause, empty queue or ready file is insufficient drain evidence. |
| `background_polling.py` with `stop(wait=True)` drains polling, peer/runtime, history and archive work; agent finalization also calls registration `stop(wait=True)` before releasing ownership. | Final proof must cover all writers, including registration, web and settings, before closing the source snapshot. |
| Private `AgentHandoff` uses ready/commit/cancel for same-database desktop-to-agent handoff. | It is not a cross-database activation contract. Constructor readiness does not prove the old writer has drained. |
| `windows_boot_collector.py` preflight needs the exact current-user SID, fixed local DB/config, supported schema, configured devices, vault references and trusted TLS. | This tool does not call that preflight or claim installed Windows readiness. |
| The background agent starts with registration pending; collection resumes only after scoped registration/notice or a valid machine-bound offline entitlement. | A copied registry document cannot replace admission in the target account. |
| `maintenance_admission.py` checks approved prepared-journal shape and blocks interrupted states. | Journal admission does not prove unrelated/external writers are stopped. |
| `ReaderElection` is an availability election; partitioned peers can both elect themselves. `ReaderJobs` fences within one database. | Neither is an external fence spanning the old and new databases. A shared scope authority must reject stale ownership at the commit boundary. |
| `PeerMembership.current_scope` combines group, slot/serial, current settings head and active reviewed epoch, with authenticated local membership. | The public metadata checked here does not prove membership authentication or target vault readiness. |

The planner imports only pure/read-only inspection paths. It never constructs
`ReaderJobs`, an agent, a runtime election, or a vault provider. Schema definitions,
migrations, application services/UI, packaging, licensing and activation paths are
unchanged. Existing `roaming_authority`, fencing and restore-witness lab modules
are reused without modification.

## Bound inputs and refusal conditions

`tools/acceptance/collector_cutover.py` supports explicitly acknowledged disposable
sanitized copies only. It requires an upgraded `komi_inactive_copy_staging` receipt
that passes the existing `inspect_staging` checks. A source-recovery copy with an
old schema is not an activated target. The source inventory/fingerprint must still
match the snapshot receipt. The planner does not open the original SQLite file.

The target registry binds its nonce, owner/receipt, all sealed files, database and
source snapshot digests, target schema contract and destination identity. Identity
includes normalized location and directory/database file IDs: a byte-identical
copy in another folder needs a new plan. This binding identifies the selected
package; it is not a cross-database ownership fence. Source/target inventories are
rechecked after inspection. The plan also binds the evidence, planner bytes and
fixed runtime contract hashes. Any changed input or code requires a new review.

Evidence format is `komi.cutover.synthetic-evidence.v1`, with
`origin=synthetic_fixture`. Its exact fields are validated in `check_evidence` and
are exercised by `test_collector_cutover_plan.py`. Evidence includes:

- Full `ReadScope`: company/group, slot, physical serial, current settings revision
  and an existing reviewed epoch. Device/epoch/settings records must agree with the
  sealed target. A database path or account label is not a scope identity.
- Distinct old/new boot IDs; old scheduling disabled; zero remaining polling,
  peer, settings, history, archives, registration and web writers; new inactive,
  trigger disabled, no writers, and scoped synthetic admission.
- The last committed retained web observation, final commit time, drained time,
  lock release and snapshot close, plus the exact consistent snapshot digest.
  The final observation must be the latest retained event for that slot/serial in
  its reviewed epoch. Archived/missing final evidence is held for resolution.
- A verified, warning-free same-device/epoch probe with the same counter keys,
  subject kinds and padded IDs. Unknown counters, Public fallback, unverified
  confidence, missing/reset/decreasing values and inconsistent total/breakdown
  evidence are blocked. Existing counter reconciliation/profile rules are reused;
  this slice does not change billing or infer an epoch/reset.
- An explicit aware simulation clock and a declared existing-lab scope fence that
  validates ownership in the same transaction as append and has a separate lab
  backup witness. Declaring these fields never establishes a physical provider.

The checked order is observation <= final commit <= drain <= lock release <=
snapshot close <= probe <= evaluation time. The synthetic profile permits at most
90 seconds between the retained observation and probe and 300 seconds of evidence
age. These are bounded rehearsal inputs, not an approved production SLA. Production
clock trust, interval limits and drain attestations remain unimplemented gates.

The positive fixture uses 1008 at 23:59:58 and 1010 at 00:00:10 Asia/Bangkok:
the observed 12-second interval is **2 pages**, with replay adding **0**. It does
not assign all 2 pages to either calendar day or establish a complete daily total.
An explicitly verified zero increment remains zero; missing evidence remains
blocked. Track `007` stays distinct from other subject kinds/machines. Absolute
initial cumulative totals are never added as interval usage.

The ordinary exact-source 5.2.4/5.2.12/5.2.17 fixtures can be staged but lack
reviewed scope/epoch evidence and therefore remain blocked. Positive fixtures
explicitly derive synthetic reviewed runtime state through existing APIs; this is
not a claim that an installed legacy source had that state or supports cutover.

## Operator entry points for the disposable lab

Run from the checked-out repository using its locked Python environment. Supply
existing disposable source/staging packages and test evidence only. Paths below
are placeholders for operator-selected local data; none are taken from HTML or
executed from manifest contents. Keep JSON outputs outside both packages.

```text
python -I tools/acceptance/collector_cutover.py registry --target SEALED_TARGET --source-root DISPOSABLE_SOURCE --database data/baseline.sqlite3 --provenance baseline.json --sanitized-copy
python -I tools/acceptance/collector_cutover.py plan --target SEALED_TARGET --source-root DISPOSABLE_SOURCE --database data/baseline.sqlite3 --provenance baseline.json --sanitized-copy --evidence evidence.json --at 2026-09-02T00:00:11+07:00
python -I tools/acceptance/collector_cutover.py recheck --target SEALED_TARGET --source-root DISPOSABLE_SOURCE --database data/baseline.sqlite3 --provenance baseline.json --sanitized-copy --evidence evidence.json --previous-plan plan.json --at 2026-09-02T00:00:20+07:00
python -I tools/acceptance/collector_cutover.py rehearse --target SEALED_TARGET --source-root DISPOSABLE_SOURCE --database data/baseline.sqlite3 --provenance baseline.json --sanitized-copy --evidence evidence.json --previous-plan plan.json --at 2026-09-02T00:00:20+07:00 --workspace NEW_SIBLING_LAB_FOLDER --scenario rollback_after_new_commit
```

Save the full plan JSON as `plan.json` before recheck/rehearse. The registry command
alone is inventory, not readiness. `status=blocked` exits 2 and contains fixed
issue codes; unavailable input never defaults to ready. JSON inputs are bounded,
ordinary files with unique fields. Missing evidence is not manufactured.

The rehearsal writes only to a new, nonexisting lab workspace outside the source,
sealed target and effective database directory. It never overwrites an existing
workspace. Rejected recheck creates no workspace. A later interrupted/failed lab
can leave its own marked folder for evidence; it must not be mistaken for a
completed result or reused as a new workspace.

Scenarios are `handoff`, `restart_before_commit`, `restart_after_commit` and
`rollback_after_new_commit`. Two fake candidates contend against one shared lab
authority. Exactly one receives a grant. Old terms and stale capabilities are
fenced; durable replay returns the original receipt; the existing pure epoch
projection checks the expected delta. A valid old checkpoint restored into a new
lab copy is rejected by the existing newer witness while the latest ledger and
witness remain byte-identical.

All contenders in a rehearsal share one authority for the full scope. Separate
workspaces are separate experiments, not mutually excluding deployments. The
witness is a sibling lab directory on the same filesystem: logical separation
does not prove independent physical durability or a production provider. The
crash scenarios close/reopen the durable authority and simulate lost acknowledgement;
they do not terminate an installed Windows service/process. Adjacent existing
durable/fencing/witness regressions also run in CI, using lab data only.

## Future physical acceptance checklist — currently HOLD

This is a checklist for a later authorized test, not commands to perform a
cutover. Every missing item keeps physical readiness false. Preserve timestamped
evidence locally with secrets/customer identifiers removed before sharing.

| Gate | Required evidence and expected outcome |
| --- | --- |
| Installed origin and supported activation | Exact installed version/About and authorized source/archive provenance for each legacy version; supported target activation and recovery contract. Source-generated fixtures do not prove installed upgrades. No inference from schema equality. |
| Old writer closure | Protected evidence tying old account, boot ID, DB identity and last committed event to disabled scheduled/manual/boot triggers; every writer drained; lock released only after drain; consistent WAL-aware final snapshot closed afterward. ACK/pause alone must HOLD. Rebuild staging if the source changed. |
| Windows identity/control | Authorized target account/SID and trusted service/task registration, executable and DB path; protected ACLs for configuration, task, IPC and authority; a verified control that prevents automatic old restart. No copied credentials, privilege bypass or launcher from writable metadata. |
| One cross-database owner | Installed trusted authority/broker covering the full same scope, validating current term/ownership atomically with commit; independent backup witness outside the rollback boundary. Alternate DB paths, simultaneous start, partition and old restart must permit at most one writer and zero stale commits. Current local locks/availability election are insufficient. |
| Target admission | Real target-local vault readiness, authenticated peer group and current settings/epoch; registration/notice or valid machine-bound entitlement; no interrupted maintenance/update journal. No central emergency code or copied secret. |
| Continuity and downtime | Fresh physical same-serial/epoch cumulative counters and trusted clocks across final snapshot/first admitted read. Test fixture expectation is 1008 -> 1010 = 2, replay 0. Confirm approved downtime limit. Missing/reset/inconsistent evidence must HOLD; crossing midnight alone must not claim a whole-day allocation. |
| Crash and rollback before new writes | Fence and fully drain the candidate first; establish a fresh exclusive owner before old collection may resume. Recheck all evidence after restart. A stale grant/ready file must never authorize resumption. |
| Rollback after new writes | Retain latest data and witness separately; refuse restoration of a stale snapshot over new commits. Reconcile into a new inspected destination through a supported recovery contract before any owner resumes. Verify new reads survive and replay adds 0. No current tool performs this physical reconciliation or switch. |

Record exact build/commit, old/new database identities, service/task identity and
ACL evidence, final observation/commit/snapshot timestamps and digests, shared
scope/epoch, authority term/witness, first read and unique committed event count.
Missing fields are HOLD, not skipped acceptance. Keep the original and the latest
new data intact on failure; preserve evidence before attempting a separately
approved recovery. Do not re-enable an old trigger while a candidate may write.

The machine-readable `physical_missing_evidence` list retains eight gates even
when every synthetic check passes. There is currently no trusted native activation
or cross-database cutover broker installed by this work, no physical drain receipt
provider, and no independent deployed witness. This slice is ready for offline
rehearsal, not physical cutover or customer delivery.

## Regression command and evidence scope

```text
python tools/ci/run_desktop_tests.py --output-dir CUTOVER_EVIDENCE --batch-size 1 --files test_collector_cutover_plan.py test_collector_cutover_rehearsal.py test_background_agent_lifecycle.py test_reader_election.py test_reader_jobs.py test_slot_epoch_store.py test_slot_meter_continuity.py test_roaming_fencing_lab.py test_roaming_restore_witness.py test_roaming_durable_lab.py test_maintenance_admission.py test_reconciliation.py test_integration_candidate.py
```

The dedicated `v53-cutover-readiness.yml` runs these 147 cases in three Windows
groups (49/34/64), with locked dependencies, loopback-only Python test networking,
fresh processes, exact coverage gates and synthetic log artifacts. It does not
build or publish anything. Cloud results and completed Windows results must be
reported separately with exact commit/run IDs; neither is installed UAT.

During development, a contradictory total/breakdown probe and a byte-identical
package copied to another destination each exposed an accepting prototype check.
Their regressions failed first and passed after reusing existing reconciliation
and binding destination identity. No production runtime behavior was changed.
