# KOMI V5.3 second review

Scope: follow-through on the verified remote `codex/komi-v5.3-meter-audit`
`b54ba9d6dd763d082cff941216dad656df14d1cb`, CI
[`47397780161`](https://github.com/binlabongbom/komi-report-v5/actions/runs/47397780161).
Local equivalent base is `f7dcf47871b17264ef38eb583019c9a35aac1ccf`; removing only
its previously unpushed readiness checklist produces the exact remote tree
`fe52c2ba1258127099d16ab09520d9b4f5b375d9`.

The prior branch is preserved. This work uses `codex/komi-v5.3-second-review`.
All new inputs are synthetic. No schema/version, business allocation policy,
installer, release, license/signing, VPN, customer system or hardware is changed.

## Confirmed defects and bounded corrections

### Conflicting aliases can manufacture first-observation usage

In one accepted Web response, Track ID `007` under names A and B with totals 100
and 200 produced two SubjectCounter objects, but both were applied to the same
cached account. It manufactured 100 pages between entries of one observation.
Equal-valued aliases also doubled the sample count.

A shared semantic consistency check now rejects unequal values for one
kind/ID/canonical counter before updating live or persistent projections.
Display names/source paths cannot establish separate cumulative readings.
Equal aliases produce one subject observation and retain genuine-name preference
and leading zeroes. Missing IDs retain the existing standalone name fallback.
The original rejected response remains in the immutable observation journal.
Direct Daily/Subject/Raw entry points also validate before mutation.

Nine cases: 7 failed / 2 passed before, then all passed within the related
55-case selection. Input-order permutations cover conflicting/equal aliases.
The two existing passes are meaningful negative findings: identical-source
device-counter duplicates were already rejected by wire validation. Reviewed
shared epochs already reject semantic conflicts through `counter_values`; no
wire/index schema or shared billing policy was changed.

Commit: `4228704b6bd0448f98acc9cb8db5da3580809838`.

### Delayed results rewind live information despite protected history

Actual manual `poll_now(0)` sequence: 100 at 08:00, 130 at 10:00, then a delayed
115 at 09:00 delivered at 10:15. Daily/Subject/Raw correctly retained 130, but
live RAM displayed 115 and `last_success_at` moved back to 09:00. A stale higher
Web value could also override the current SNMP total.

Live snapshots now reject older observations only within the same nonempty
physical serial and epoch. This is timestamp ordering, independent of the
existing peer-only value guard: a genuinely newer lower reading remains visible
and is held for baseline review by the existing counter logic. Invalid semantic
readings do not advance live RAM. Physical/epoch transitions remain independent.

After restart, a scalar slot timestamp alone is insufficient proof. At most one
dated cache and one frozen daily source are read to establish matching serial
and epoch; no live reading is reconstructed and no journal scan/history rewrite
occurs. Actual checked time follows the request/observation boundary, and stale
Web cannot overwrite accepted success time or current SNMP evidence.

Final 11 fixtures: 6 failed / 5 passed before, 11 passed after. Related 8-file
selection passed 54; separate shared/slot selection passed 64. Tests include
late higher/lower values, replay, true newer reset, serial/epoch change,
restart/frozen-source proof, cross-day delivery, and rejected response followed
by a valid delayed observation. A legacy test assertion was changed to compare
parsed instants; its counter/date/scheduling expectations remain intact.

Commit: `3088d71814a11bad5d8ae157beeea3af4e5edddf`.

### Same-widget language switching leaves authored states behind

The actual `MainWindow._language_changed` route on an already loaded clean
report left Month/Total/Cost, full empty tooltips and retained-data error status
in the previous language. The correction uses the existing i18n hook to update
headers/actions/status in place. It does not reload or aggregate report data.
Source names/error details, numeric item identities, dates and selected period
remain unchanged, including expanded/collapsed matrices.

Ten state cases failed before; final 14 dedicated cases and the broader
64-case locale/UI selection passed. Evidence is offscreen Qt, not installed
Windows visual acceptance.

Commit: `6f90a772178eaf7c6bd1532c6654aa36ca377578`.

## Users measurements and accepted optimization

Real persisted data flows through `load_report_snapshot(1)` and the prepared
Users model into the staged Qt table. Five alternating baseline/current samples
per mode use the same disposable data. Only the name-index implementation is
replaced for the reference comparison. Costs, counter grouping and cooperative
cancellation boundaries are untouched.

| Workload | Model baseline -> current | Cold projections | Warm projections |
| --- | ---: | ---: | ---: |
| 90 users, 3 printers, 30 days | 0.395990 -> 0.369533 s | 0.969462 -> 0.946000 s | 0.592951 -> 0.560635 s |
| 90 users, 3 printers, 90 days | 1.184799 -> 1.074253 s | 3.294484 -> 3.128191 s | 1.903958 -> 1.768131 s |

Model time falls 6.68% / 9.33%; 90-day warm snapshot falls 7.13%. Small
3-user/1-printer/7-day differences are immaterial. Table rendering is about
20-34 ms, outside the measured model hot path. SQLite execution count stays 46
between the two large sizes; no growing per-user query pattern was observed.

The accepted change memoizes physical description normalization within one
name index and skips adjacent identical name witnesses. It preserves A-B-A ties,
same-day subject priority, later genuine raw names, ambiguous slot identities,
kind/physical separation, ID `007`, and exact cancellation checkpoints.
All full snapshot/model and table cell/header/role/tooltip hashes matched.
Independent expected pages were 168 / 64,800 / 194,400 with matching print/copy
and daily category prices. Focused name/report selection: 83 passed.

Reproduce locally:

```sh
source /workspace/komi-cloud/env.sh
unset KOMI_DB_PATH KOMI_PROJECT_ROOT KOMI_SOURCE_ROOT
source/.venv/bin/python tools/benchmark_users_pipeline.py --compare-ref f7dcf47871b17264ef38eb583019c9a35aac1ccf --runs 5 --output /workspace/scratch/second-review-users-reproduced.json
```

For a GitHub-only checkout, use available remote `b54ba9d...` as the comparison
ref; its name-index module is byte-identical. The output path must be new.
Cold refers to cleared derived day projections; OS/module caches can remain
warm. Dispatch latency is excluded. These are Linux timings, not Windows gains.

Raw pipeline evidence SHA-256:
`db95e3c203c22c8bd572969e2ec331db0753e5cd550c1319359f0584bee22966`.
Raw isolated model evidence SHA-256:
`b0e3cb38b11e4fd670be1970435c79863240f9b44a97937d8b0ba56c4db5dc24`.
Compact samples/hashes/source pins are in
`evidence/second-review-users-performance.json`.

Commit: `5f9242c7e678aa7a67a748112af9be697f376fcb`.

## Export compatibility and upgrade coverage

Two current-schema fixture formats (legacy second-only timestamps and explicit
microseconds) pass through manual collection, finalization and selected-period
export. Each workbook is reopened, then replaced/exported and reopened again.
Independent expected printer result: Print 20 + Copy 10 = 30 pages, Scan 9
separate, paper quantity/rate calculation `4*8 + 4*2 + 8*4 + 14*1 = 86 THB`.
Track `007` remains text and 30 pages. Its first-day charge remains unavailable
and Review under the existing missing-opening policy; no rule was altered to
force a charge. Frozen daily source and every ledger row remain unchanged.
Both cases passed. These are format fixtures, not installed old releases.

Commit: `9519edf02278b4ce9dbd6b80fec5ba7d1c5ca679`.

Historical CI `47397780161` independently confirms selection and execution of
both `test_approved_updates.py` and `test_update_upgrade_compatibility.py`,
including all four rejection/rollback compatibility cases. Native Authenticode
and actual-account-vault CLI child cases passed; the one Windows skip is the
Linux-only unsupported-OS refusal case. This does not prove KOMI installer
signing, pre-sign-in/reboot collection, or installed 5.2.12/5.2.17 upgrades.

## Final verification boundary

The dedicated workflow retains both upgrade suites, adds the new tests and
existing related projection/runtime/slot/mapping cases, and runs only hosted
Windows tests with read-only repository permissions. Reader fixtures remain a
separate parallel job. No installer/release workflow matches this new branch.
Require this branch's new exact-head CI result; the historical base result is
not a pass for these corrections.

Local consolidated verification at source/test commit
`40de492d484478e0cde41a14a04f947c6ce28d60`:

- Main selection: 647 collected, 645 passed, 2 Windows-only skips, 0 failed/errors;
  all 66 selected files completed under the isolated runner.
- Reader selection: 91 collected/passed, 0 skipped/failed/errors, 7 files.
- Combined: 738 collected, 736 passed, 2 skips. Both runner exit codes were zero.
- The first combined run exposed an old parser rebaseline assertion comparing
  timestamp strings after the prior precision correction. Commit `40de492`
  compares parsed instants, preserving its normalization/delta/hold checks;
  the complete main selection was then rerun successfully.

Commands are the exact file lists in the workflow using
`python tools/ci/run_desktop_tests.py --output-dir <fresh-directory> --batch-size 8 --files ...`.
Linux used batches of 8; the Windows main job retains per-case fresh processes.
The evidence workflow/docs commit changes no tested source/test bytes.
Machine-readable local records are `v53-second-core-green/results.json` and
`v53-second-reader-final/results.json` in the workspace scratch evidence.

Runtime lint uses `F401,F811,F821,F822,F823,F841`; diff checks pass. Installed
upgrade/rollback, independent deployed Roaming, real boot and physical print UAT
remain outside these synthetic/loopback results. The main workstream retains
those acceptance gates. No approval to operate that hardware is implied here.
