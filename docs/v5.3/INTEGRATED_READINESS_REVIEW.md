# Integrated 5.3.0 readiness review

## Follow-up full validation: corrected synchronous export

Exact application **f5cf36dbe14916999c3b9c671121e23171084b37**, tree
`5e0affe342e97eed527242d29c5fd4b8c4f9da06`, isolated branch
`codex/komi-v5.3-report-export-integrated`. This follow-up is specifically
requested after the existing 36-case Windows correction check. No application
code, fixture, case count, schema or default is changed for this full run.
Only its CI controller is updated to select the approved corrected app SHA.

Before launch, connected GitHub ancestry/diff confirms that the only production
change since full-run source `786dac3e` is the conditional generation read in
`source/ui/reports/page.py`: staged pages still use their actual generation;
synchronous pages use None while retaining the DB/revision/period/language/waste
context checks. The other differences are the pre-existing full CI definition
and the reviewed acceptance inventory hash. Core services, database/migrations,
settings defaults, activation, packaging, Web, trust/signing/update/lab tooling
and toolchain pins are unchanged. Schema remains 35 and runtime gates remain
closed. The strict protected inventory at this frozen source remains
`4b8796565d28cd41e68f5ef576380e010992f878c0c354647f3e756c325bc380`.

Single exact-source full run, attempt 1:
[47658169075](https://github.com/binlabongbom/komi-report-v5/actions/runs/47658169075),
CI-only controller `2ea74dd5cd2f027b0fef013fd39e5bfa2f8b0ff5`.
The full plan is unchanged: 319 non-release desktop files / 3,714 cases,
canonical-LF plan SHA-256
`6ffaf0c8d35b0d9f4c93a0e9003983388e8b1a3f8dc2b2780ffa88d43f9d8f85`.
Exact app/tree, reviewed file diff, clean tree, unchanged core/defaults and full
file/case union are checked by the same gates; no omission or expected failure
is introduced. Existing Linux-only skip and five release/packaging-file
exclusions remain explicit. The 16-node metadata selection is preflight-only.
All Python steps compile and the Linux Bash aggregation passed syntax checks
before launch. Only this validation workflow matches the changed path; scoped,
audit, installer/build/deployment workflows are not triggered.

**PASS for the exact corrected app source.** All 13 jobs succeeded in this
single run, including [completeness job 146116698823](https://github.com/binlabongbom/komi-report-v5/actions/runs/47658169075/job/146116698823).
The strict union verifies 319 files / 3,714 unique cases executed with no missing,
unexpected or repeated node/shard, all on `f5cf36db`: **3,713 passed / 0 failed /
1 skipped**, plus **29 passed subtests**. No expected failure or suppression was
added. The only skip is
`test_windows_boot_collector.py::test_real_cli_entry_refuses_unsupported_os_without_creating_database`,
reason **Linux failure path only; Windows uses SID/vault checks**. This skip
proves nothing about installed Windows boot; the native PowerShell fixture in
root acceptance ran and passed.

| Same-head suite | Actual Windows result |
| --- | --- |
| Full non-release Desktop / 8 shards | 3,713 passed, 0 failed, 1 documented skip; 29 passed subtests |
| Web | 22 passed (security 10, numeric/date 4, report users 8), TypeScript passed |
| Root acceptance | 110 passed, no skip; synthetic read-only CLI/PowerShell evidence |
| Reviewed metadata-only nodes | 16 passed, no skip; no installer or package build |
| Changed UI at Qt 125% | 47 passed, no skip; native_DPI_proven=false |
| Existing completion/fencing gate | 33 passed, no skip; native_installed_proven=false |

The extra scopes overlap desktop cases and are not added to a grand total.
Desktop shards 0–7 collected respectively 419 / 439 / 488 / 468 / 440 / 423 /
616 / 421 cases. Shard 3 contains the single documented skip; all others pass
without a skip or failure. The existing synchronous clicked-Export regression
that failed at `786dac3e` is unchanged and now passes within shard 7's 421 cases.
The staged Users/A–B/Save As/workbook checks pass within shard 1's 439 cases and
the 125% UI selection. This confirms both report constructor paths in the same
full source, not only the earlier 36-case scoped result.

The preflights retain source version 5.3.0/schema 35, clean state,
installer_built=false, production_go=false, native_installed_uat_proven=false
and release_decision=HOLD. Unified readiness still rejects missing real public
issuer input (`authorized_public_issuer_bundle_required`). A source-only closed
profile's metadata readiness is not authorization or proof of an actual build.
Collector/authority/default Update activation stays closed. This full validation
closes the corrected-source regression check; private-build and installed/field
gates below remain HOLD. Only CI/docs changed in this follow-up task.


The prior failed source/run and independent no-rerun completeness audit below
remain historical evidence. The scoped 36-case result alone is not relabeled as
this full result. Both constructor paths are covered in the full plan: the
existing clicked Export regression in `test_history_v5_current.py` uses the
synchronous constructor; the real Users date/late-result/Save As and workbook
checks in `test_everyday_report_context.py` use staged pages. Qt and workbook
checks use disposable synthetic data, not customer or installed data.

Installed gates remain separate: approved private build/trust/access inputs,
side-by-side legacy-source identity and WAL-safe copies, maintenance handoff,
same-DB commit before interactive Sign-in and legacy writer exclusion afterward,
real enrolled Roaming authority/two-host rejoin, native Windows/Excel/DPI/tray
checks, independently confirmed physical jobs and five-day acceptance. No VM,
printer, installer, signing, deployment or main merge is performed by this run.

## Full validation after report-context / Save As fix

Exact app **786dac3e3aaeaff294f50bd7aab2b35bba511eff**, tree
`1734a726a87cae3609673513bbdfd388760c495a`, isolated branch
`codex/komi-v5.3-report-export-integrated`. This is a linear successor of the
full-tested `fdfb2ee9`, latest report fix `ed05f9f9` and handoff `e4493754`.
All application source is byte-identical to `ed05f9f9`; the single source-
preparation change updates the strict acceptance-test inventory hash to
`a5c2cb0ca713bb09944495b4a010dbf10068f47fae0b0b50d214d97cab6d04ae`.
It does not change the inventory guard's protected paths or clean-tree checks.

Before dispatch, the GitHub ancestry/diff review found only one application
runtime file changed since `fdfb2ee9`: `source/ui/reports/page.py` (localized
failed-read guidance and the modal export-context recheck). The other changes
are the existing synthetic report UI regression, exact case inventory, CI and
handoff documents, plus that test-only inventory pin. Services, database/schema,
config/runtime defaults, packaging, Web, issuer/update/lab tooling and toolchain
pins are unchanged. Schema is 35; collection, protected authority and native
Update apply remain closed. No new application fix was introduced into that frozen full-run source; the
subsequent correction is recorded separately below.

One full validation run, attempt 1:
[47655076011](https://github.com/binlabongbom/komi-report-v5/actions/runs/47655076011),
controller `2ba94f10c3cd8d0be6cdcdb5f68d1ce6bdae618e`. Every job checks out the
app SHA above rather than the workflow-controller SHA. The plan covers all
319 non-release desktop files exactly once, **3,714 planned cases** (eight more than the
previous full run: late-A/B/export and Save As refresh × success/failure ×
Thai/English). Its canonical-LF SHA-256 is
`6ffaf0c8d35b0d9f4c93a0e9003983388e8b1a3f8dc2b2780ffa88d43f9d8f85`.

**Full-run status: NOT PASS.** All 319 files / 3,714 cases executed; the actual
result is **3,712 passed / 1 failed / 1 skipped**, plus **29 passed subtests**.
Seven desktop shards passed; shard 7 failed. The sole skip is the same Linux-only
unsupported-OS CLI case documented below, with reason `Linux failure path only;
Windows uses SID/vault checks`. It is not native boot proof.

| Same-source suite at `786dac3e` | Actual result |
| --- | --- |
| Desktop full / eight shards | 3,712 passed, 1 failed, 1 skipped; 29 subtests passed |
| Web | 22 passed: security 10, numeric/date 4, report users 8; TypeScript passed |
| Root acceptance / PowerShell fixture | 110 passed, no skip; the native PowerShell metadata probe ran against synthetic fixture metadata |
| Metadata-only contracts | 16 passed; source-only preflight kept installer_built=false and release_decision=HOLD; Unified-no-real-issuer rejected as expected |
| Qt 125% | 47 passed: prior Settings 29 plus the whole report-context file's 18; native_DPI_proven=false |
| Existing completion / fencing scope | 33 passed, no skip; no production Roaming authority activation |

These scopes overlap desktop cases and are not summed into a grand total.
Every job's exact source/tree and clean-checkout guard passed. The
[original completeness job 146107173462](https://github.com/binlabongbom/komi-report-v5/actions/runs/47655076011/job/146107173462)
correctly rejected the failed shard with `ValueError: Incomplete, failed or
different-head shard`. Its subsequent summary upload also failed because no
success summary had been generated. That secondary upload error is not an
additional application failure or a missing desktop artifact: all eight
partition artifacts were retained.

### Reproduced application regression and bounded correction

[Failed shard 7 / job 146100107990](https://github.com/binlabongbom/komi-report-v5/actions/runs/47655076011/job/146100107990),
batch 202, failed the existing
`test_history_v5_current.py::test_report_center_replaces_legacy_reports_with_cloud_overview_users_and_printers`.
The top-level symptom was a missing `_export_controller`. Captured Qt stderr
identified the cause earlier in the clicked Export handler: `export_context()`
accessed `_snapshot_generation`, which exists only after async/staged setup.
The supported default synchronous `PageHistoryV5(staged=False)` constructor
never initializes it. The main app uses `staged=True`; this finding does not
claim that every user's normal async report page had the same exception.

The same existing test failed on Cloud with the identical AttributeError before
the fix. This is a reproduced source regression introduced by the new report
context guard, not a timing or missing-worker assumption. The correction reads
the generation only for staged pages and uses None for the synchronous page,
which continues to check its real data revision, DB, period, language and waste
selection. Staged pages still require their actual generation; no cancellation,
context-change refusal, file protection, billing or permission gate is bypassed.
No new test fixture or test count was added: the existing red case supplies the
regression, together with the prior real Export/Save As cases.

Corrected app **f5cf36dbe14916999c3b9c671121e23171084b37**, tree
`5e0affe342e97eed527242d29c5fd4b8c4f9da06`, is a linear successor of the full-run
controller. Its only production diff is that conditional generation read;
the reviewed acceptance inventory is updated to
`4b8796565d28cd41e68f5ef576380e010992f878c0c354647f3e756c325bc380`.
Cloud: the original failure and inventory guard pass (2), and the context / late
result / real workbook regression slice passes (34), with no failures or skips.
Windows exact corrected source: **36 passed / 0 failed / 0 skipped** in
[47657089621](https://github.com/binlabongbom/komi-report-v5/actions/runs/47657089621),
[job 146105912771](https://github.com/binlabongbom/komi-report-v5/actions/runs/47657089621/job/146105912771),
controller `147027b72fb13b539cf3a1babdad1a1d94e0741e`.
This ran only the original failing node, the existing inventory node, and the
34 context/export cases, in isolated synthetic homes. No full suite was rerun.
**At that scoped checkpoint the corrected SHA had no same-head full PASS.**
The later exact-source follow-up above now supplies its first full result.
Results from the failed full source and the corrected narrow source were not
combined into one green result and do not supply private-build approval.

### Read-only completeness audit of the original failed run

[Audit 47657542166](https://github.com/binlabongbom/komi-report-v5/actions/runs/47657542166),
[job 146107333819](https://github.com/binlabongbom/komi-report-v5/actions/runs/47657542166/job/146107333819),
controller `96846c4d12853f566197fb84171d54869b6be480`, downloaded only the eight
original synthetic artifacts for run 47655076011. It checked their source SHA,
plan/file sets, collection and actual executed node IDs, per-batch outcomes,
unique global union, source-owned exclusions, skip reason, and subtest counts.
It confirms execution_complete=true, all_desktop_files_included=true, 3,714
unique cases / 319 files, the counts above, exactly the one failed node and the
one documented skip. It also calls the unchanged strict success verifier and
requires it to reject this failed run: successful=false. The audit job's success
means the failed-run evidence reconciles; it does not turn the original full
run green. tests_rerun=false; no tests, app runtime, build or installer run there.
Direct materialization of one downloaded artifact into Cloud returned URLError;
no network/VPN change or retry was made. The hosted read-only audit closed that
evidence-access gap without relying on scratch files or rerunning the suite.


The five release/packaging files excluded by the existing desktop runner remain
excluded; the separate 16-node metadata selection does not run their build
fixtures. No desktop file or case was newly excluded.

The Ubuntu union verifier checks identical app SHA, expected file and node-ID
sets, exact collected counts, successful execution of every batch, no duplicate
case or shard, and success of Desktop/Web/acceptance/UI/fencing jobs. Linux Bash
aggregation syntax and every Python step were checked before launch. Artifacts
contain only synthetic validation logs/JSON/XML; no workbook binaries, customer
evidence, installer, signing output or private build file is uploaded.

Cloud validation is separate: root acceptance ran 110 cases, 109 passed and one
skipped (`Native PowerShell metadata probe requires hosted Windows`). The earlier
scoped source `ed05f9f9` passed 34 Windows checks in run 47654210616. Neither is
substituted for the full run above.

### Native gates remaining after this code check

The detailed end-of-code checklist below still applies. **Installed lab/client
GO stays HOLD**: private build authorization and real public trust/signing/
private-recipient inputs; actual side-by-side upgrade/import evidence for
5.2.4/5.2.12/5.2.16/5.2.17; latest WAL-safe data/baselines and approved maintenance
handoff (next-launch automatic switching remains HOLD); same-DB pre-sign-in
commit with independent session timing, legacy Startup/task/service exclusion
after the ordinary user's sign-in and first poll; deployed authority/enrollment
and two-host failover/rejoin with unique deltas/pending attribution intervals;
native Windows tray Exit/drain, DPI and licensed Excel checks; independently
confirmed physical Account Track jobs and the five-day observation window.
An unresolved queue/unnamed error is still HOLD and must not be reprinted just
to obtain a green result. No real VM, printer, installed runtime or customer data
was accessed for this validation. No installer/build/install/deploy/sign/release
or main merge occurred. Metadata commands run preflight-only.

## End-of-code checkpoint: combined setup wording and offline evidence kit

Candidate app **fdfb2ee96885a3e4517ea474a222b2132d76d8dd**, isolated branch
`codex/komi-v5.3-final-code-integration`. GitHub ancestry is linear through
`2226b08c`, handoff `6071c6d4`, offline kit `c0f04298`, its Windows controller
`985b1c07`, first-launch fix `4464e9d9` and handoff `e536d200`.
No cherry-pick or merge conflict exists. Runtime source is identical to
`4464e9d9`; offline-kit files are identical to `c0f04298`. The sole integration
adjustment refreshes the strict reviewed-source inventory checksum in the
existing acceptance guard. It retains the exact file inventory/clean-checkout
checks; no trust, schema, default or feature is weakened or enabled.

One exact-source full run completed successfully, attempt 1:
[47642331054](https://github.com/binlabongbom/komi-report-v5/actions/runs/47642331054),
CI-only controller `1b2c70fca43d4bb37902e2d248a068b2db902ca4`.
All jobs select the same app/tree, not the workflow controller. The desktop
inventory is 3706 cases / 319 files; schema remains 35. Ubuntu completeness
uses the corrected Python verification step, with its Bash aggregation syntax
checked before launch. All 13 jobs succeeded, including
[completeness job 146065540128](https://github.com/binlabongbom/komi-report-v5/actions/runs/47642331054/job/146065540128).
The verified union is **3705 passed / 0 failed / 1 skipped**, plus 29 passed
subtests. The only skip is
`test_windows_boot_collector.py::test_real_cli_entry_refuses_unsupported_os_without_creating_database`:
**Linux failure path only; Windows uses SID/vault checks**. No failed job,
partial union or no-change rerun is substituted for this result.
No installer or private evidence is an Actions artifact; retained artifacts
contain synthetic validation text/JSON/XML only.

Already verified focused evidence is preserved, not relabeled as installed UAT:

| Feature checkpoint | Exact evidence and limit |
| --- | --- |
| Completion/notification ordering, existing meter/report/Collector/recovery line | App `2226b08c`: full execution 3701 passed / 1 Linux-only skip. Producer 47635776849 retains its CI aggregation-shell failure; [verifier 47638337223](https://github.com/binlabongbom/komi-report-v5/actions/runs/47638337223) strictly verified the same artifacts without rerunning tests. The original worker state was not retained, so its exact historical cause is not retrospectively asserted |
| Offline witness reconciliation and PowerShell metadata probe | Kit `c0f04298`, [Windows run 47640119470 / job 146052350820](https://github.com/binlabongbom/komi-report-v5/actions/runs/47640119470/job/146052350820): 20 passed, no skip. Unnamed-error/queue-only synthetic example is blocked; a positive match still requires review. Both keep accepted=false, five_day_count_eligible=false and count=0 |
| First setup / online registration / Emergency request copy | App `4464e9d9`, [Windows run 47641529486 / job 146056778594](https://github.com/binlabongbom/komi-report-v5/actions/runs/47641529486/job/146056778594): 13 passed, no skip; Cloud separately 13 passed. Failure/retry/success headings agree; missing inputs and request-only Emergency remain blocked. No live registration, identity or grant operation |
| Integrated full desktop, Web, root acceptance and metadata | **PASS:** 3705 desktop / 1 documented skip, 29 subtests; Web 22 plus TypeScript, root acceptance 110, metadata 16, Qt 125% 29, completion/fencing scope 33. The latter scopes overlap desktop cases and are not added to a grand total. All execution and completeness jobs passed in the single run above |

Production Collector cutover/authority loading and native updater apply remain
closed. The verified contracts, protected admission boundaries and lab adapters
do not constitute an enrolled production provider or installed broker. Any
remaining production wiring/provisioning choice needs separate review before a
real pilot; a local setting or a green test cannot supply that missing authority.

This is the end-of-code decision checklist, not an installer-ready checklist:

| Stage | Required gate / disposition |
| --- | --- |
| Code feature tests | **PASS within synthetic scope:** exact combined run/completeness and scoped witnesses above. Fixtures cover counting/Decimal, identity/Public, report/Excel, restart/replay, recovery/import and fail-closed authorization. They do not establish a physical print, installed upgrade or deployed authority |
| Before any private build | **HOLD:** release owner supplies approved real public Emergency trust inputs, distinct Authenticode/signing ownership and an explicit build-only authorization for the exact revision. No synthetic/dev issuer becomes production trust; no real key is generated or enrolled by this work |
| Before any private build handoff | **HOLD:** approved private destination, current recipient/access evidence and provenance; bind the manifest and checksum to the **final signed file bytes**. A public GitHub binary/release/ordinary artifact is not a private destination. No destination or trust input means HOLD |
| Supported migration scope | **Installed handoff HOLD:** recommend the verified inactive import-copy route plus an explicitly approved maintenance handoff (A); seamless next-start/cross-path switching (B) stays HOLD. Current per-path locks and a Settings save do not protect two database copies of one physical stream. No activation or new durable selection protocol is supplied here |
| Installed legacy compatibility | **HOLD:** Separately establish actual 5.2.4/5.2.12/5.2.16/5.2.17 package/source identity and configured DB/archive/imported locations. Use authorized consistent WAL-safe copies; prove newest committed rows/baselines and UI/Excel survive import/reopen/retry. Schema equality or a source fixture is not installed proof; missing later evidence cannot be fabricated |
| Installed boot and sign-in | **HOLD:** Same-DB P/N durable commit witnesses, independent first-interactive-session timing and clock bounds, actual batch identity/vault/task binding. Then verify legacy triggers remain excluded after the already planned ordinary collecting-user Sign-in and first normal poll, as specified below |
| Installed Roaming / five days | **HOLD:** Approved company-controlled authority, real policy/enrollment/receipt trust, both host directions, outage/stale return/replay and one unique billable delta; disclose pending attribution intervals. No trusted authority means no new billable commit. Native provisioning and host identity are still unproved |
| Installed UI / Microsoft Excel | **HOLD:** Real licensed Windows/Excel, including clean Excel without Prompt installed: Thai/English 04/12/2026, ID 007 as text, real date sort/filter, numeric/Decimal totals, unknown distinct from zero and Thai vowel marks. Bundled app Prompt is not global Excel font installation or proof of substitution |
| Physical Account Track / authentication | **HOLD:** Independent matching job token/paper and same-device/account/epoch Print deltas, report/Excel and Public/other-account comparison. Queue accepted/cleared or unnamed Deleted Due To Error is HOLD. Reuse observations; do not reprint unresolved AT1. Keep two account aliases/day × one page, including uncertain attempts. User Authentication is later and separately authorized |
| Installed exit / rollback / support | **HOLD:** Manual tray Exit confirm/cancel and drain are separate from reboot; preserve latest DB and pending evidence. Once new data exists, rollback cannot overwrite it with an older snapshot. Retain an approved recovery/support owner and originals privately |
| Customer GO / enabling updates | **HOLD:** All applicable installed/field gates and explicit release approval remain required. Real update delivery/policy/protected native broker are independent gates; receiver/coordinator tests and a closed adapter do not enable production apply |

### Legacy sign-in startup readback within the existing planned window

The V5.3 separate-install contract leaves legacy Windows startup triggers alone.
The exact [5.2.17 source](https://github.com/binlabongbom/komi-report-v5/blob/af5c1f77d77a3d92454a04c26340a963e3e05835/source/services/autostart.py)
uses a per-user Startup **KOMI Report V5.cmd** when enabled. That filename is
only a source lead: it is **not** a discovered entry on 5.2.16, 5.2.4, another
release or either lab host. Do not infer an installed absence/presence from it.

Before the separately authorized maintenance handoff, the operator must read
back the ordinary collecting user's actual legacy Startup entry and any relevant
task/service, identify its program/DB/scope privately, and retain the approved
exclusion plus final drain/last-commit evidence. Merely closing its window or
showing new pre-sign-in collection is insufficient. Do not delete/rename or
retarget legacy entries as an automatic side effect of installing/importing 5.3.
Any required OS change belongs to that separately approved maintenance window.

After the **already planned** normal Sign-in and first regular poll, compare
consistent committed snapshots for both bindings: only the new intended
DB/scope advances; the old last committed observation remains present and
unchanged, with no old-writer/pending-cache advance or duplicate billable row.
Retain times and writer identities privately. If either writer/binding cannot be
proved, or the old trigger restarts it, HOLD and preserve both states; do not
enable another writer or infer zero usage. This is docs-only installed evidence,
not a new reboot, print, host access or task/service action in this code task.

Earlier reviews below are historical and retain their original exact sources.

This review starts from GitHub `663ddf75a4af7d362360d9baaee92ddb8a26c9e7`
on a separate `codex/komi-v5.3-integrated-readiness` branch. The full regression
exposed two version guards that unintentionally reopened legacy registration in
5.3; the bounded follow-up restores their fail-closed current-release behavior.
Other runtime source is frozen. No installer, executable, Web production build, release,
publisher, activation, real VM, printer, customer database or credential is
operated. A passing source regression permits review of the next gate; it does
not grant installed-lab acceptance, a private build authorization or client GO.

## Exact integration and schema evidence

[Source proof](evidence/integrated-readiness-source.json) records full commit,
tree, critical Git blob and SHA-256 identities, pinned historical source refs
and connected GitHub compare results. The remote base tree is
`864e77a15929e09ce6193be6158e6e73ffed0caa`. The tested local equivalent is
`ce93cc8206d4872c183979c8db7e21a87d0dc0c3`; its only extra inherited file is
`WINDOWS_RELEASE_READINESS_CHECKLIST.md`. A temporary Git index excluding that
one document proves the complete remote tree; the real index and file are kept.

For every row below GitHub reports the named base as merge base, status ahead,
and behind=0. This proves inclusion, not that every old implementation remained
unchanged or that an integrated feature is installed. Current behavior is tested
by the complete same-head regression rather than inferred from commit subjects.

| Included milestone | Verified ancestor | Commits ahead at 663ddf75 |
| --- | --- | --- |
| Recovery/latest Collector commit, padded-ID Legacy separation, startup gate | `908ae386b5dfcd93b4e1af9f2ef0620845530e53` | 29 |
| Meter/rollover/order, report/Public/locale and Users second review | `8bf8d776713e514112c1fca09371433435677d8a` | 25 |
| Windows acceptance kit | `6a856c6d0be89c1f5315a4e31a8192cf786de3dc` | 21 |
| Offline signed test-ring tooling | `f25c62eb1f135f8f502a59eb466d4445ae333f73` | 20 |
| Settings receipt receiver | `30bc434a09c1d63b925256ebec5c71000bbe8eb8` | 19 |
| Closed native apply coordinator contract | `115fdf3af7b6b17a9737831bf44676fb39e78e1f` | 18 |
| Pre-build 5.3.0 identity and separate 5.2.4 baseline | `d1d8903853443042e5c2e57acebc3b49ddcb1b4a` | 13 |
| Read-only installed inventory, copy staging/history UI and cutover plan | `ed8eab896b351a6ad7f0ecb008e8d5c84252e3cd` | 2 |
| Deterministic review-only reconciliation service | `fc3ba7addb57253b387725a0b3144533af57a24b` | 1 |
| Current cancellable native reconciliation export | `663ddf75a4af7d362360d9baaee92ddb8a26c9e7` | 0, frozen base |

5.2.12/5.2.17 source baselines were integrated by cherry-picking their pinned
source tooling into the earlier candidate, not by merging that separate branch.
The catalog now also pins 5.2.4 independently: source schemas 19 / 34 / 35.
Equal schemas do not prove equal installed builds or bundled SQLite. No old
installer is downloaded or executed by this review.

Current schema remains **35**. `source/migrations.py` is byte-identical to the
foundation `cca1882` (blob `593e999bf022d471801e7a6faf23d2480b634791`). All 25
DDL/user-version string literals in `database.py` match that foundation; its only
diff is the existing maintenance writer-admission import/call before `init_db`.
That admission change protects recovery and does not change the schema.
The new CI guard requires all other runtime, schema, packaging, Web, tools,
root acceptance tests and toolchain pins to remain identical to `663ddf75`.
Its named exceptions are the two reviewed registration guards, their regression
tests, native-layout/watchdog test fixes and the explicit +4-case partition plan.
Canonical-LF hashes pin the two production changes in the source proof.

## Evidence levels and acceptance matrix

Code means implementation and executable synthetic checks exist. Windows CI
means the complete same-head run and its artifacts actually succeed. Installed
lab means an approved built artifact passes on isolated real Windows hosts.
Client GO additionally requires reviewed physical and operational acceptance.
Missing evidence stays HOLD. Earlier CI is scoped historical evidence only.

| Area and executable evidence | Code / frozen source | Same-head Windows CI | Installed lab / client GO still required |
| --- | --- | --- | --- |
| Collector startup / before Sign in: `test_background_agent_startup_gate`, `test_windows_boot_collector`, `test_background_agent_lifecycle` | Fresh eligibility gates dispatch; opt-in task/readiness and same-owner checks exist | All selected in full desktop union. Native current-logon vault checks are not reboot/batch-logon proof | **HOLD:** approved task/account/SID/DB/vault; independent boot/save/first-Sign-in timestamps proving boot < durable save < Sign-in, restart/network recovery |
| Daily rollover/order: `test_meter_subsecond_observations`, `test_collector_live_observation_order`, `test_daily_cache_partial_observations`, `test_meter_pipeline_audit` | Counter-specific missing/zero anchors, exact instants, no invented midnight split | Complete union includes old/new-format exports, retries and cache/raw comparisons | **HOLD:** independently observed Asia/Bangkok midnight and restart; missing observations/reset remain Review, never fabricated exact pages |
| Reports/Excel: `test_legacy_user_identity`, `test_report_public_users`, `test_report_locale`, `test_report_language_switch`, `test_report_excel_export` | Physical identity and padded 007 isolated; Public/User/Track separated; Thai/EN states and Gregorian ASCII dates | Qt/offscreen and workbook-file comparisons, including latest export UI, run on Windows | **HOLD:** native pickers, Microsoft Excel application, installed UI/ACLs and independently measured actual counters/pricing; fixture 007=5/7, not 12 repeated |
| Roaming: `test_roaming_fencing_lab`, `test_roaming_durable_lab`, `test_roaming_restore_witness`, `test_roaming_mtls_lab`, `test_agent_handoff` | Guard/lab contracts exist. Existing ReaderElection favors availability; lab fencing is not installed runtime authority | Local processes/loopback/TLS/durable-witness/replay checks only | **HOLD:** independent deployed authority/witness/enrollment/revocation and installed collector integration; real handoff both directions, stale writer rejected, one authoritative commit after retries |
| Auto Update: `test_approved_updates`, `test_update_upgrade_compatibility`, `test_update_receipt_admission`, `test_update_coordinator`, `test_update_test_ring` | TRUSTED_POLICY_SHA256=None, no native broker; receipt/version/expiry/digest/backup recovery fail closed | Synthetic keys/payloads/fake adapter; rejection retains 10, unproven 3-page backup never replaces 10 | **HOLD for enablement:** real approved policy, provenance/publisher/signing, private delivery/revocation, protected broker/cache/IPC/journal and continuous writer exclusion. Keep runtime disabled for the closed pilot |
| Device-bound emergency: `test_emergency_activation`, `test_offline_license_keys`, `test_emergency_grant_issuer` | Signed installation/device request, dedicated local vault key, pinned public issuer bundle; no central password | Fixture keys and copied/tampered identity rejection, native checks where selected | **HOLD:** authorized real public-key bundle/pin and private issuer custody; actual installed restart and copied/roamed-profile rejection on each host |
| Old-source preview/import: `test_upgrade_524_baseline`, `test_historical_upgrade_baselines`, `test_import_preview`, `test_copy_import_staging`, `test_copy_import_ui`, `test_installed_evidence` | Exact-source synthetic 5.2.4/12/17; isolated WAL-safe copies, archives/imported inventory, no activation or credentials copy | UI/service/CLI fixtures and source/effective DB integrity assertions | **HOLD:** actual About/source/package/bundled runtime evidence and configured data roots. Installed provenance has no provisioned trust anchor; inventory alone cannot admit an installed source |
| History/reconciliation: `test_history_preview`, `test_history_preview_ui`, `test_historical_reconciliation_draft`, `test_history_draft_export_ui` | Native Reports preview/export; review-only bound selection, reload on changed source, cancel/new folder, no overwrite or apply | Earlier base run [47492122007](https://github.com/binlabongbom/komi-report-v5/actions/runs/47492122007) passed 216/216; full current union must also pass | **HOLD:** real-source admissibility and installed/native Excel acceptance. No approval/apply/monetary authority is produced by a draft |
| Schema/version/release boundary: `test_migrations`, `test_prebuild_pilot_contracts`, version gate and 16 fixed metadata nodes | 5.3.0 identity, schema 35, default/customer Update rejection; narrowly byte-pinned closed-pilot profile | Metadata-only preflight and negative Unified-no-issuer check; no compile/download/installer workflow | **HOLD build authorization:** clean reviewed exact candidate, real approved public issuer input and approved private build host/profile. Closed profile never promotes to client output |

## Exact regression selection and reproducibility

Use `.github/workflows/v53-integration-candidate.yml` on this review branch.
The plan has **291 desktop files / 3,210 cases** in eight partitions
(313, 364, 482, 463, 394, 399, 432, 363). The two existing registration-gate tests
now cover 5.2.17, 5.3.0 and 5.3.17, adding four cases to the original 3,206.
`load_plan` requires every discoverable non-release file exactly once;
the completeness job checks exact source HEAD, collection/execution equality,
no repeated cases, all zero-exit batches and successful Web/kit jobs.
Each desktop case gets its own disposable home/data and Qt process with external
traffic disabled. Report actual passed/skipped and subtest counts separately;
a platform skip never proves the skipped behavior. Do not call 3,210 planned
cases passed before the attached run and completeness artifact confirm it.

All three Web suites (security, numeric, report-users) plus TypeScript no-emit
run on **Windows**, pinned Node 24.22.2 / npm 12.2.2. Locked dependency install
disables lifecycle scripts; no Next production build or server is started.
Python is pinned 3.14.10 on Windows. Root acceptance-kit tests and its normal CLI
also run there; a complete dry run must stay `accepted=false`, while empty
actual-evidence fields must return blocked/exit 2. The old kit baseline/version
paragraph describes its historical source, not current 5.3.0 identity.

The same workflow runs only the 16 fixed metadata nodes in
`tools/ci/run_prebuild_contracts.py` from otherwise excluded release test files.
The five full release/build suites remain excluded. No installer/executable
assembly, actual update download or live endpoint is invoked. The source-only
closed preflight is not Unified readiness: the negative Unified preflight must
hold with `authorized_public_issuer_bundle_required`, installer_built=false and
production_go=false. Default/customer safety gates remain strict in regressions.

Useful local commands, with fresh evidence destinations:

```powershell
python tools/ci/run_integration_candidate.py --shard 0 --output PRIVATE_EVIDENCE
# Repeat for shards 1..7, retaining all eight distinct shard directories.
python tools/ci/run_integration_candidate.py --verify PRIVATE_EVIDENCE --output PRIVATE_SUMMARY.json
python -m unittest discover -s tests/acceptance -v
python tools/ci/run_prebuild_contracts.py --output PRIVATE_METADATA_EVIDENCE
npm --prefix web run test:security
npm --prefix web run test:numeric
npm --prefix web run test:report-users
npm --prefix web run lint
```

Collection/result JSON, case logs/JUnit, toolchain/HEAD, root CLI results and
metadata reports are retained for 14 days in this same run. The completeness
summary explicitly records installed_lab_proven=false and client_go=false.
Final run URL, actual counts, skip reasons and artifact digests belong in the
handoff. GitHub-reported artifact digests are not a separate ZIP readback.

The first integrated run (`47494136116`, head `1c406ede`) exposed a CI-only
orchestration error: acceptance evidence inside the checkout correctly triggered
`clean_committed_source_required` at preflight. Root fixtures (32), metadata (16)
and Windows Web (21 plus TypeScript) had passed; the whole run is still failed.
The bounded follow-up moves evidence to RUNNER_TEMP, preserves the clean-source
guard and records each skipped Windows node/reason. An actual metadata CLI
reproduction on Cloud shows that untracked evidence alone adds that blocker;
removing it restores the original clean state. This CI fix changes no app/schema.

Full-suite results then exposed a real version-bump regression: both
`registration_policy` and `RegistrationCoordinator` tested only `5.2.*`, so 5.3
could return the old built-in bootstrap policy and enable its legacy sender.
The original transport test crashed on Windows and Cloud; the policy assertion
also failed. The expanded tests fail as four ordinary 5.3 assertions before the
fix. Both guards now include the canonical current RELEASE_LINE and retain the
5.2 exclusion. No network call, credential, activation, issuer, license, signing
or new registration policy is involved; the existing public-client contract
remains authoritative. Their exact before/after hashes are in the source proof.

Two test-harness defects are kept separate from that behavior change: the narrow
Users layout test assumed that a requested 650-pixel window was not clamped by
Qt's native minimum. It now measures actual page-area growth and still requires
full height, no outer scrollbar, bottom-gap bounds and sticky headers. The
synthetic boot fixture's signal-driven completion was cut off by its 8-second
watchdog on one loaded Windows run; the bounded watchdog is now 60 seconds with
a 90-second parent bound. All exact meter/daily/ledger assertions remain intact.
Neither change alters production UI, polling, timing or counting behavior.

## CI partition timing and unchanged coverage

The initial successful 652-case partition took 2,183 measured seconds between
case records, while the other seven observed partitions took 424-791 seconds.
This left little margin under its 45-minute job limit. Repartition only the file
placement by deterministic longest-observed-file-first assignment. The source
proof retains run/job IDs, measured group durations, exact unchanged file/case
union and its node-ID digest. All 291 files and 3,210 cases remain selected once,
with the same fresh-process isolation and completeness checks. Runtime is
unchanged from the registration-fix commit `7603a4ba`.

The eight projected loads are approximately 767 seconds each. Those are estimates
from mixed predecessor/current-family observations, not a repeated application
benchmark or a passed future run. Retain actual exact-head Windows durations and
results in the handoff before claiming an improvement. No test is skipped,
weakened or retried by the repartition.

## Go/no-go before a private pilot installer

1. Review successful exact-head desktop union, Windows Web/TypeScript, root kit,
   metadata and source proof. Resolve failures or explicitly retain their gate
   as HOLD; no bypass or success inferred from a prior different-head run.
2. Approve the frozen 5.3 scope and **separately authorize a private build** on
   an approved Windows x64 build host. Use the existing closed Update Unified
   profile only with an authorized public issuer bundle and its approved pin.
   No synthetic test key, fake receipt or operator checkbox replaces it. Do not
   create or obtain credentials in this review. Review the authentic build/
   signing/distribution profile; do not label an unsigned artifact signed.
3. Keep Auto Update/native apply/publisher closed. A private fixture pilot must
   explicitly exclude real-source import until installed provenance admission
   has a trusted anchor, and exclude production Roaming until installed writer
   fencing has approved integration/evidence. CI models cannot supply these.
4. Before installing even a private candidate, retain exact package/source/
   runtime identity, hashes, inventory/SBOM, private storage/access and previous
   approved program. Verify rollback ownership and latest WAL-safe DB/archives/
   imported backup captured after proven final Collector save. Source and
   destination must be separate; no overwrite or old-backup rollback over new
   readings. Current absence of an installer is intentional.

The current decision is **reviewable source; HOLD for private Unified build
without real issuer input and explicit authorization; HOLD for installed lab
and client GO**. A green CI does not change those independent prerequisites.

## Five-day installed-lab window, still unperformed

The authorized main workstream must supply a single private five-day record for
the exact built bytes and host aliases. This review does not access hosts or
start the window. Retain each day's offsets/Asia-Bangkok dates, physical serial/
epoch aliases, active Collector, full scope, independently observed opening and
closing counters, per-job evidence, source commit/package and report/Excel hashes.

| Check | Required actual evidence / stop condition |
| --- | --- |
| Separate install and legacy copies | Clean/new destination, old program/data untouched; separately verified actual 5.2.4/12/17 starting evidence, copied imported/archives and semantic totals; reopen/replay does not add rows. Same schema or a source fixture is insufficient |
| Boot / midnight / restart | Durable save before first Sign-in, same account/DB, no interactive prompt; observed pages on both sides of Bangkok midnight retain exact day allocation after restart/replay. Unknown gap/reset stops exact allocation |
| Real handoff and downtime | Both host directions, independent fencing/witness receipts and late-old-writer refusal. One observation retried at least twice yields one authoritative commit, UI/Excel delta 1; no authoritative commit while ownership/authority is unknown |
| UI / Microsoft Excel | Open actual exported files in Excel, compare selected machines/accounts/days, 007 as text, User/Track/Public isolation, true zero vs unavailable, Thai/EN Summary/Empty/Error/Loading, repeated export/cancel/no overwrite. No silent fabricated or billable Public usage |
| MFP / genuine paper | Approved physical Account Track first, browser Ctrl+P or app route, actual corresponding account Print/device counters +1, unique paper/job evidence and unchanged other-account/Public counters where expected. Spooler cleared, queue submission, a PDF or synthetic SNMP/Web values are not a print pass |
| Recovery / emergency | Latest 10 retained when an old/unproven backup has 3; stop without overwrite if Collector drain/admission cannot be proven. Real device-bound emergency survives restart and refuses a copied/roamed identity; retain real authorized public trust provenance |
| Every day / final review | Check no duplicate/double charge, no unrecorded job, source/epoch drift, missing physical baseline or failed save. Stop/preserve current data/evidence on ambiguity; rollback cannot overwrite later new observations |

There are incompatible historical paper plans: the older boot/fencing guide and
`meter_pilot_matrix.py` describe 50 planned pages, while the later acceptance kit
limits the campaign to **two stable account aliases per Bangkok day, one page
per account/day, one copy**, including Authentication. Do not execute the
50-page generator as approval. Before any real job, the main operator must
approve one schedule consistent with the current page cap and actual MFP mode;
five days do not waive that cap. Reuse an existing physical observation for
midnight/replay/handoff tests, never reprint it. User Authentication is separate
and later, after completed/reviewed Account Track and its own authorization.
The kit's 15-case completeness checker does not itself attest five observed
days or a deployed authority: retain separate daily originals and reviewer signoff.

Client GO additionally requires all installed/physical cases, both-direction
handoff, recovery, operational support and actual artifact/build/signing/
distribution approval. Update enablement needs its own real policy/broker/
delivery gate. Current inventory, read-only cutover/reconciliation tooling and
synthetic approvals cannot close any of these real evidence gaps.
