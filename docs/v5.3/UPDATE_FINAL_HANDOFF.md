# Update verification after final backup

Starting app: `f4511861582f6f9eaa1548140fc21ffa7ac623cf`.
Only synthetic inert regular files, ephemeral existing test-fixture authorities,
disposable SQLite and in-process fake maintenance/broker are used. No package
content is executed. No native installer, real signing, provisioning, endpoint,
customer data, VM/printer, schema/default activation or release action is involved.

## Reviewed existing coverage

- `test_update_receipt_admission.py` already denies missing/modified/expired
  admission before preparation, checks its frozen bytes/policy and rechecks after
  maintenance admission before the final backup. It covers the Settings entry.
- `test_update_coordinator.py` already requires exact review/confirmation/broker,
  rejects changed artifacts and expiry before stopping, rehearses a real disposable
  restore, serializes transactions and preserves final Collector rows/recovery.
- `test_approved_updates.py` already covers failed/interrupted final backup,
  pre-install admission loss, 3-to-10-page recovery and rejection of old/unproven
  snapshots. These cases are reused rather than added again.
- `test_update_upgrade_compatibility.py` exercises rejected/failed updates through
  Settings and recovery with old-format synthetic rows and committed WAL.

The missing point was **after the final backup succeeds, before installer entry**.
The manager had last checked package bytes and receipt before that backup. Backup
duration could cross receipt expiry; receipt/package files could also change.

## Reproduced result and minimal fix

Three new parameter cases in the existing coordinator test use the actual
`ApplyCoordinator.apply` -> cloned `UpdateManager.apply`, actual backup and existing
fake protected broker. A callback changes one inert artifact byte, advances the
synthetic clock past admission expiry, or removes the frozen admission file only
after the admission-scoped final SQLite backup has completed. No link, launcher,
command payload or real installer is created.

Before: 35 existing coordinator cases pass, all three new cases fail.
Expiry/missing receipt still reached the inert installer and reported applied.
For the changed artifact, the fake broker's independent digest check refused it,
but manager rollback ran even though installer entry had never occurred.

The six-line production addition reuses `_plain_file`, `_check_file`,
`_prepared_release` and continuous admission checks immediately after backup.
Failure remains inside the existing pre-install abort block, before journaling
`applying`. It must restore the original service pattern without installing or
restoring the program/database. Successful backup bytes and exact version/data
remain preserved; retry returns the broker's cached terminal result.

The exact closed-pilot source allowlist correctly refused this changed module
until its canonical-LF source hash was refreshed for the reviewed six-line diff.
Only that source entry changes. The allowlist/checking logic, all other entries,
default/customer absence gates and HOLD prerequisites remain unchanged. Existing
pre-build source contracts verify further source drift or enabled wiring is
still rejected; no real build is run.

After: all 38 coordinator cases pass. New cases each observe one final backup,
status `aborted`, zero installer calls, no program restore, identical logical DB
digest (including the latest 10 value), original version/service state and a
terminal aborted journal. Correct approved packages still use the existing
success/rollback tests. No approval/key/signature/digest check is relaxed.

This is a bounded freshness improvement, **not atomic file-to-native execution
pinning**. Another path-based recheck cannot eliminate all possible substitutions
between checking and a later path open. No such production native adapter exists
here, and this change does not add one or claim that boundary is ready.

## Validation and safe selection

```sh
TMPDIR=/workspace/scratch source/.venv/bin/python tools/ci/run_desktop_tests.py --batch-size 1 --output-dir /workspace/scratch/update-apply-validation --files test_update_coordinator.py test_update_receipt_admission.py test_update_upgrade_compatibility.py
TMPDIR=/workspace/scratch source/.venv/bin/python tools/ci/run_update_handoff_checks.py --output /workspace/scratch/update-backup-validation
TMPDIR=/workspace/scratch source/.venv/bin/python tools/ci/run_prebuild_contracts.py --output /workspace/scratch/update-metadata-validation
TMPDIR=/workspace/scratch source/.venv/bin/python tools/ci/run_desktop_tests.py --batch-size 1 --output-dir /workspace/scratch/update-closed-profile-validation --files test_prebuild_pilot_contracts.py
source/.venv/bin/python -B -m unittest discover -s tests/acceptance -v
```

The new fixed eight-node CI selector reuses existing fresh homes, loopback guard,
exact collection and per-process outcome verifier. It selects only inert backup/
recovery cases from the approved-updates file; its native OS-signer test is not
selected. The shared node runner's default metadata selection remains unchanged
and is validated separately. No package/config may choose nodes.
Future full-suite expected inventory grows by three, not a full-suite rerun claim.
Windows evidence must be reported separately from Cloud results and installed UAT.

## Exact remaining trust/native gates

- `TRUSTED_POLICY_SHA256` remains `None`; `configured_policy()` remains unavailable.
  The normal Settings/manager receives no trusted policy or maintenance adapter;
  default coordinator broker is `None`. Local config cannot enable these paths.
- Production needs real approved public authority/policy/publisher inputs for the
  exact product, ring, version, revision, receipt and artifact. Existing synthetic
  keys and fake broker journals provide no enrollment or production authorization.
  There is no live remote revocation/withdrawal provider to infer here. Local
  missing/invalid/expired frozen evidence is rejected; that is not proof of remote
  last-minute revocation delivery.
- A future installed trusted broker must independently authorize the exact review,
  serialize one-shot execution, resolve **its own protected immutable payload**
  and bind publisher/digest/size to the exact file it opens for native handoff.
  Passing an ordinary desktop-writable path is not privileged permission. An
  open-file/file-identity contract, protected cache ACL/parent/reparse handling,
  write/delete exclusion through verification and native consumption, and actual
  Windows account/UAC/service identity tests are still absent/unverified here.
- That broker/runtime must hold durable writer exclusion across stop/crash/rejoin,
  attest the final backup under the same admission generation, authorize the
  prior program and attest completion before services resume. A valid hash of a
  stale backup or an unrelated quiet session is insufficient.
- Real Authenticode/publisher and native-handoff verification belongs to the
  authorized installed lab with actual approved artifacts. This turn neither
  signs nor builds/downloads/launches one, and does not provide deployment proof.
