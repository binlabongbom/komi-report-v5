# Settings operator review — pass 2

## Follow-up: refresh completes inside Save As

App source **ed05f9f986e1dc219d9817d68d8a0750bba3f323**, successor of
`48b461e4` (tested source `c6d5ba25`). Scope is the existing report Export path,
not a new import, activation or database handoff protocol.

A new actual Qt/SQLite/workbook test covers a modal-picker event window that
none of the earlier tests covered. Two disposable schema-35 databases both use
Slot 0 and text account `007`, with the same selected day 01/07/2026: Synthetic A
has 5 pages; Synthetic B has 7 and a distinct serial. The Save As answer pumps
the normal background snapshot completion after changing the synthetic report
DB scope. Date/save answers and message-box delivery are fixture-controlled;
the page handler, loader, exporter and workbook writer are real production code.
No deployed Settings cutover, Collector, network or customer database is used.

Before the fix, a successful B refresh produced a coherent B workbook; this did
**not** prove mixed monthly/daily arithmetic. More importantly, a failed B
preview still allowed the already-open export handler to overwrite the existing
file with B=7 and announce success, even though the normal Export button was
now disabled and the B preview was unavailable. Reopening that workbook proved
the write. The English failure case printed:
`B_preview_failed=True, exported_pages=7, completion=['saved'], export_button_enabled=False`.
The before-fix success/Thai and failure/English checks each failed the existing-
file-preservation assertion. This is distinct from the earlier late-A tests,
which start Export only after the selected B preview has finished.

The fix captures the report context and export metadata before either picker,
and rechecks the selected DB, preview revision, load generation, selected
period, language and waste-display option after Save As, before creating an
export worker or touching a destination. Changed context now returns a short
Thai/English warning to review the report and export again; no saved-success
message is issued and the existing workbook bytes are preserved. A failed new
preview still requires the ordinary Retry. After a successful review/retry,
clicking Export again creates a workbook matching B's displayed 7 pages, B's
printer name, the selected day and text `007` in Users, Daily and Legacy users.
Both source database hashes remain unchanged. The test reuses the earlier meter
seed helper rather than adding another version/data fixture.

Cloud Python 3.12: four new cases (success/failure × Thai/English) pass; the
combined `test_everyday_report_context.py`, `test_reports_background_loading.py`
and `test_report_export_job.py` slice passes **34 / 0 failed / 0 skipped**.
Command: `QT_QPA_PLATFORM=offscreen KOMI_DISCOVERY_DISABLED=1 source/.venv/bin/python -m pytest -q source/tests/test_everyday_report_context.py source/tests/test_reports_background_loading.py source/tests/test_report_export_job.py --tb=short`.
The full-suite inventory is increased by four to 3,714 planned cases, not a new
full-suite result. Schema 35, billing rules, defaults and service activation are
unchanged. No additional A→B→A test was added: this finding is the modal-export
admission window, not evidence of a new late-result ordering defect.

Windows Python 3.14.10: **34 passed / 0 failed / 0 skipped**, exact source
`ed05f9f986e1dc219d9817d68d8a0750bba3f323`, controller
`1f52ca95508101654950d2a5681e315b3cee7d39`.
[Run 47654210616](https://github.com/binlabongbom/komi-report-v5/actions/runs/47654210616),
job `146096807907`, passed the source/tree/ancestry checks and all three files.
The emitted completion record confirms all 34 collected cases passed,
`modal_picker_refresh_verified=true`, `installed_excel_proven=false` and
`full_suite_rerun=false`.
Only the isolated branch workflow changes trigger validation, with exact app
SHA/tree, baseline ancestry and unchanged schema/activation checks. No build,
installer, signing, upload, release or deployment step exists in this workflow.

Limits: Qt pickers/message boxes are answered synthetically, not exercised as
native Windows dialogs. This proves context-change refusal and the subsequent
real workbook contents; it does not prove installed Excel rendering, physical
printing, native DPI, or a frozen transaction shared with a running Collector.
The existing worker reads its own safe read-only SQLite snapshot. Older full
Windows evidence and its own scope remain recorded below; no new full suite is
claimed for this bounded change.

## Late report A after B: actual Excel entry path

Final test source **c6d5ba255364aa40d95883a6a9cf60acbabbabff**, isolated successor of the
verified `fdfb2ee9` line via handoff `4c250e82`. No stale-data calculation defect
was found in this sequence. Production code is unchanged from
`ac14523a084354b9675921e13a02bc7e4187319d`; the final test refinement drives the
visible Users date controls and verifies both displayed endpoints. The runtime change only localizes the selected
report's read-failure guidance: English previously displayed a hardcoded Thai
error/advice line despite an English Retry button. Both languages now lead with
the failed selected report and the next action, Retry or change the date range;
the existing exception detail and blocking behavior are preserved.

Existing coverage was reviewed first: `test_reports_background_loading.py`
already rejects a late result, but its snapshot contains no quantities;
`test_everyday_report_context.py` tests a changed date and direct fixture export,
while `test_report_export_job.py` separately tests the actual background writer.
None joined a delayed A, completed/failed B and a click on the normal Export
button. One parametrized integration test adds that missing intersection, with
success/failure × Thai/English, reusing the real page fixture and SQLite readers.

Synthetic schema-35 database: A is 01/07/2026, device `Synthetic A`, 5 pages;
B is 02/07/2026, device `Synthetic B`, 7 pages. The unnamed account is text ID
`007`. Daily meter category/pricing snapshots and per-account raw evidence are
explicit fixture inputs, not reconstructed from a current physical meter.
Only provider completion of the already-read A snapshot is held; B completes
first through the real reader, then A returns. No Collector or network runs.

| Normal operation checked | Result |
| --- | --- |
| B succeeds before A returns | B's selected day and 7-page account remain after A returns; By printer view assigns 7 to B and does not restore A's 5 |
| Click Export → selected preview dates → save | Actual `PageHistoryV5` handler, background `export_report_selection`, real SQLite reads and workbook writer run. Only the date/save pickers and completion message are answered by the fixture. Reopened Users and Legacy users show 7; Daily shows 02/07/2026 and B=7. `007` remains Excel text |
| B fails before late A succeeds | Old quantities remain hidden, has_data=false, normal Export disabled. Clicking it opens no picker and creates no workbook. The same selected period/error survives A's late return; it is not shown as zero or a successful export |
| Retry after B failure | Normal Retry reloads B and permits export only after its 7-page result is displayed. The reopened workbook matches that B scope |
| Names / configured groups | UI and workbook intentionally retain both configured printer headings. A's heading is not an A observation: the selected Daily row has A unavailable and B=7. This test does not redefine per-printer visual filters as an export policy |
| Source preservation | Closed SQLite input SHA-256 is unchanged after the reads/export; no source repair, schema/default change or billable posting during reporting |

Before the text change the completed fixture produced **3 passed / 1 failed**:
only the English B-failure next-action assertion failed. Afterward all four
new cases passed; the pre-refinement context/background-loading slice passed
**20 / 0 failed / 0 skipped on Cloud Python 3.12**. The final visible-control
refinement separately passed all four new Cloud cases, and the complete 20-case
slice passed on Windows at the final source below. Earlier prototype mistakes
about the UI name column, configured Excel headings and incomplete category
snapshots were corrected in the fixture; they are not reported as product bugs.
The source-owned inventory adds four cases to the existing file (3710 planned
desktop cases, still 319 files), not a new full-suite execution claim.

The initial [Windows run 47652475242](https://github.com/binlabongbom/komi-report-v5/actions/runs/47652475242)
failed before dependency installation or tests: checkout depth 2 omitted the
required `fdfb2ee9` ancestor, so the unchanged ancestry assertion returned
`fatal: Not a valid commit name`. The correction changes only checkout to full
history and retains that assertion, exact app/tree and allowed-diff checks.
This is a CI setup failure, not a product test failure or a suppressed result.
The corrected [Windows run 47652634474 / job 146091897663](https://github.com/binlabongbom/komi-report-v5/actions/runs/47652634474/job/146091897663)
passed all 20 cases at `ac14523a`. The final visible-control test refinement
uses the same production code. Its own pinned [Windows run 47653016296 / job
146093081488](https://github.com/binlabongbom/komi-report-v5/actions/runs/47653016296/job/146093081488)
passed **20 / 0 failed / 0 skipped** at exact source `c6d5ba25`, controller
`920b72694289f2c16ee3a0ee93773207e3812266`. Source/tree, unchanged services,
schema 35, closed production collection and the final test-only delta are
checked before execution. No full regression was rerun.
This tests rapid **period** changes with different printer evidence on each
day. It does not prove every visual printer-checkbox/export combination,
live Collector changes while exporting, physical printing, installed Windows
interaction or licensed Microsoft Excel rendering. Previous full regression
remains the exact `fdfb2ee9` run; it is not relabeled as testing this text delta.

## First launch and registration copy follow-up

Application source: **4464e9d9c348fce500431ca4be91dd0806dadb5e**; predecessor
`985b1c07` retains the offline-kit Windows evidence. Only the setup registration
heading changes at runtime:
failure previously left **Registering online / กำลังลงทะเบียนออนไลน์** above an
error and hidden progress bar. Two ordinary Thai/English widget cases failed
before the correction. The heading now says **Registration not completed /
ยังลงทะเบียนไม่สำเร็จ**, resets on Retry, and says **Registered / ลงทะเบียนแล้ว**
only after the existing confirmed-success callback. No registration decision,
retry timer, mode, data, collection or licensing gate is changed.

| Existing synthetic/offline screen path | Observed result and disposition |
| --- | --- |
| First setup → company, empty/whitespace input | Inline **กรุณากรอกชื่อบริษัท / Enter the company name to continue**; remains on step 1, typing clears the error. Checked unchanged |
| Setup → devices, no printer configured | Zero rows, Next and Verify disabled; **Ready to search · the network has not been scanned yet**, distinct from collecting. No worker or network was started in this offscreen fixture. Normal native automatic discovery is deliberately not exercised or claimed |
| Online registration → unreachable-service response | Inert runtime supplies `retrying / host_unavailable`; actual dialog remains blocked, shows Retry, Cancel and Emergency; corrected heading agrees with the failure. No real service outage or cause is diagnosed |
| Retry → request still active past UI deadline → late success | Pending text keeps observing; no premature acceptance/offline switch. Only the fake confirmed success accepts the wizard. Saved settings and closed production collection gate are unchanged; a fake response is not activation proof |
| First setup → Emergency → Export request → Cancel | Inert local request file only, no key/identity/grant. **Request created… Emergency mode is not activated** in Thai/English; wizard remains rejected, online mode/settings unchanged. Checked unchanged |
| Hidden legacy Offline entry, local enqueue failure, registration cancel and deactivation gate | Existing focused regressions reused; none is an authorization shortcut. No real license or issuer operation runs |

Cloud Python 3.12: **13 passed / 0 skipped**, comprising the four new locale
cases and nine existing directly related cases. The source-owned full inventory
now includes the new file once (319 files / 3706 planned cases); this is inventory
maintenance, not a new full execution result.

Actual Cloud Qt offscreen PNGs were inspected before/after with synthetic data:
Thai failure SHA-256 before `7209a61eac0e566afa5520014293b466b583625d225dd071cb8bb21c159265cd`,
after `17f425a6bd835852d7469c96e51ea65f8f5a8c904f2dc957f0ade1331bcffd69`.
These are rendered widgets, not mockups, and are not native Windows/DPI proof.
The standalone empty-setup renderer initially exited 139 during Qt teardown;
disposing its own dialogs while QApplication remained alive made it exit 0.
Only that disposable renderer changed for cleanup; production cleanup is not
altered or diagnosed from that result. Its first draft also lacked the existing
test-font helper's import path; that local harness issue was corrected.

Pinned [Windows focused run 47641529486](https://github.com/binlabongbom/komi-report-v5/actions/runs/47641529486),
[job 146056778594](https://github.com/binlabongbom/komi-report-v5/actions/runs/47641529486/job/146056778594),
passed **13 / 0 failed / 0 skipped** at that same app SHA. CI-only controller
`57facaae396ec8df00ae5293cdd532ae4bff3670` checks the exact source/tree,
unchanged services/schema/defaults and all 13 JUnit records. No screenshots or
private evidence are uploaded by the workflow. No full suite, installer, live
server, printer, VM, customer data or activation is part of this follow-up.
Installed first-run routing, real discovery/registration,
trusted grants and native Windows scale/accessibility still need authorized
evidence separately.

## Previous full-suite evidence

> Previous full-suite code evidence: app **2226b08cef1c06896a124b200231e24f217eeedb** — the proven completion-wait defect is corrected in the test harness only. Existing full-run artifacts are strictly verified: **3,701 desktop pass / 1 Linux-only skip / zero fail**, plus 29 subtests. Scope 33, Web 22, acceptance 91, metadata 16 and Qt 125% 29 passed. The producer workflow's CI-shell failure is preserved; [evidence verifier 47638337223](https://github.com/binlabongbom/komi-report-v5/actions/runs/47638337223) succeeded without rerunning tests. This is not installed/native acceptance or release approval. Earlier failures and the limit on reconstructing the original worker state are retained below.


This bounded pass follows `69543b71` (app `e1e49c80`). It changes presentation only; schedule execution, registration, Emergency grant verification, update authorization, backup/recovery handlers, charges, schema 35 and saved defaults are retained.

| Normal navigation | Result | Evidence |
| --- | --- | --- |
| Settings → Automation | A sign-in registration is distinct from running collection. Unsaved edits and an unreadable registration are explicit. | Actual Qt settings fixtures, unchanged saved settings snapshots. |
| Automation plan | No global five-minute promise. Visible intervals use the existing polling policy for the displayed date, including custom SNMP cadence and selected weekdays. A gap or empty schedule says not scheduled. Highlighting never confirms successful collection. | Synthetic 17-minute SNMP / 29-minute conditional Web plan, empty plan and Monday/Tuesday comparisons. Four ordinary presentation cases failed before the cadence correction. |
| Settings → Advanced → Database | Current and next-launch filenames are separate; full locations are optional/selectable/copyable. Database actions precede optional change history. Four consistent actions retain existing handlers. | Thai/English keyboard expansion, cancellation, unchanged active path and settings. |
| Settings → Advanced → Application updates | No approved source, offline mode, unconfirmed registration, ready-to-check, incomplete copy and rejected approval have distinct next actions. A verified package is explicitly not installed. Live language switching retains the result. | Existing signed synthetic receiver interruption/reopen/replay tests plus availability and language fixtures. No real downloader or native apply is added. |
| Settings → General → Emergency | Entry opens request steps; request/export/import is distinct from activation. Cancellation changes nothing. | Actual dialog with an inert runtime; existing synthetic signed grant/restart/device-binding regressions. |
| Reports / reading status / Excel | Checked unchanged. Existing normal navigation selects a date range and exports its 100-page result, excluding 75 and 200 pages outside the range. | Existing app/report interaction and workbook assertions; historical test filename does not imply use of a Mac. |

The old `PageDeviceOverview` five-minute label is not in normal MainWindow navigation (normal overview is `PageOverview`). It remains unchanged. The reachable Automation presentation had the misleading global cadence and was corrected. The operator band and optional timeline interval columns both resolve the displayed date and cadence through the actual polling policy. Stored audit records and workbook fields are not relabeled or changed.

The reviewed closed-pilot source pins for Settings and UpdatePanel are refreshed to the exact presentation bytes. `_Result`, `_Work`, `ReleaseChecks`, `start_automatic_checks` and `_ActivationWorker` ASTs are unchanged. Unapproved source modifications, production profiles and absent native coordinator must still be rejected by the existing pre-build contracts.

## Verification and limits

Cloud Qt captures use synthetic data, bundled Prompt and the actual Settings widgets at 824 and 1100 logical pixels in Thai and English. Screenshots are delivered privately; they are not checked into the public code repository. Scoped Qt 125% interaction tests are separate from native Windows DPI/installed proof.

The prior full integrated Windows run is [47623865926](https://github.com/binlabongbom/komi-report-v5/actions/runs/47623865926), pinned to app `7db746ef87a4edd996e27def5aa8f8814698d4d2`: 3,637 desktop pass / one Linux-only refusal skip, 29 subtests; Web 22, root acceptance 91, metadata 16. This is historical evidence, not a full run of this pass. Pass 1 scoped evidence remains [47627259599](https://github.com/binlabongbom/komi-report-v5/actions/runs/47627259599), exact app `e1e49c80`, 103 affected cases plus 16 at Qt 125%.

Next-launch database cutover remains HOLD: a writer can advance the old database after saved confirmation. This pass does not add a handoff protocol or change activation. Real pre-sign-in durable collection, service account/vault identity, installed coexistence, native Excel font substitution and real hardware/roaming acceptance still require the existing authorized native evidence. No install, release, signing, service operation or production update was performed.

## Screen inventory for the next bounded pass

Reports/Users, normal collector result cards, history/import and export failure presentation retain Pass 1 behavior. This pass changes Automation, Database/Backup, update readiness and the Emergency request entry. Registration/privacy explanations, network permission statuses and advanced parser/maintenance tools remain queued for a separate UI pass; their underlying policy and actions are unchanged.

## Recorded scoped evidence

- Initial pass app `62d3e586906aa9885e00d58303d984a5265215fc`, CI controller `8ea4cd72710390b3c235c5b6aaca7bbc77995c18`: [Windows run 47630106263](https://github.com/binlabongbom/komi-report-v5/actions/runs/47630106263) succeeded: Settings 73, update/Emergency/closed-gate contracts 128, report/backup/navigation 42; **243 pass, zero skip**. A separate repeat of 21 Settings cases at Qt 125% also passed. These are affected suites, not the full desktop inventory.
- A final review found the collapsed timeline still showed the former global SNMP interval and scheduled Web text for a deliberately empty schedule. Four Thai/English tests failed before correction. Both visible and optional interval columns now reuse one read-only presentation resolver over the existing polling policy. No scheduler/service code changed. Cloud: **33 pass, zero skip** across `test_settings_operator_presentation.py`, `test_sync_schedule.py`, `test_sync_log_page.py`.
- Complete current inventory: **3,691 cases / 317 files, collection only**. No new full suite was started. Cloud compatibility run separately passed 169 cases, zero skip; its logs are not Windows/installed proof.

Reproduce the final affected slice from the repository root:

```text
python tools/ci/run_desktop_tests.py --batch-size 1 --output-dir settings-ci --files test_settings_operator_presentation.py test_sync_schedule.py test_sync_log_page.py
```

The validation workflow repeats `test_settings_operator_presentation.py` with `QT_SCALE_FACTOR=1.25`. It checks the exact source, bounded diff, schema/defaults, unchanged protected workers, complete inventory and runtime lint before running. It uploads synthetic text evidence only. Native DPI and installed acceptance remain unproven.

Final app **`48bdda336a099c84bfce17dd65d90548e1aab09e`**, CI controller `890a66f047f6672cd18af629cd1e5d97ad5586c4`: [Windows follow-up 47630723465](https://github.com/binlabongbom/komi-report-v5/actions/runs/47630723465) **succeeded: 33 affected cases plus 21 repeated at Qt 125%, zero skipped**. This follows initial scoped run 47630106263; the only intervening runtime change is the read-only Automation presentation in `source/ui/pages/activity.py` (plus its tests and this document). The unchanged approval/report suites were not repeated. Neither run is a full or installed acceptance run.

Final Cloud recapture passed both Thai/English navigation fixtures. Delivered Automation/Database/Update screenshot bytes matched the recapture after the detail correction. No fresh save/upload was needed. Emergency presentation is unchanged by that final correction.

## Final cross-screen review and integrated candidate

Reviewed the three reported candidates on exact app `48bdda33` / handoff `8f80ca02` before production changes. The Cloud baseline passed all 21 existing operator cases, including absent/unknown/present sign-in registration. Eight new tests failed: six network-state/locale cases and two saved-schedule/locale cases. A fixture initially omitted its synthetic installation ID and opened the existing refusal dialog; it was corrected, with unexpected dialogs now failing immediately. This was a fixture setup issue, not an authorization bypass or product change.

| Screen / candidate | Disposition | Operator result and preserved behavior |
| --- | --- | --- |
| Network: static “joining always open” while saved Off | Reproduced; changed | Current access comes from the existing saved pairing status. New-computer access, temporary expiry and always-open access are distinct. A changed selector says not saved until the existing Save action succeeds. Closing new access does not remove existing members. Live Thai/English changes do not save or authorize. |
| Automation: checkbox proving Windows sign-in launch | Already fixed in Pass 2; runtime unchanged | Absent, unknown and present OS registration remain distinct regardless of a checked unsaved box. Stronger assertions retain that proof and the explicit pre-sign-in limitation. GUI sign-in registration does not prove separate Collector startup or operation. |
| Invalid schedule draft obscures known saved schedule | Reproduced; changed | Show the valid saved window count and time span alongside the invalid-draft warning and Cancel action. Saved empty and unconfirmed/absent evidence remain separate. Nothing is saved, activated or repaired by this view. |
| Reports/Users, history/import, reconciliation, workbook quantities and old update/Emergency flows | Preserved from reviewed UI passes | Included through existing ancestry and the complete source-owned desktop inventory, with Web and acceptance suites in the integrated Windows run. |

Cloud focused regression: **69 pass, zero skip** (new eight + existing Settings/operator/navigation cases). Fresh images are only Network saved-Off and invalid draft with known saved schedule; real Qt, synthetic data, Thai/English at 824 and 1100 logical pixels. Prior Pass 2 images are not resent.

The source follows the reviewed UI line rather than merging main or importing another feature branch. Existing authorization, schedule Save/Cancel, OS startup write/read and update/Emergency worker ASTs remain unchanged. The exact Settings presentation pin is refreshed; native apply, issuer and collection defaults stay closed. The root acceptance inventory pin is refreshed to the reviewed integrated tree rather than weakening its comparison or overlaying source during CI.

Native limits remain: installed Windows 100/125/150% DPI and real interactive keyboard focus; licensed Excel without Prompt preinstalled (Thai stacked marks, 04/12/2026, text ID 007, date sorting/filtering and numeric totals); actual before-sign-in durable row on the same DB, manual tray Exit/drain, installed side-by-side coexistence and real hardware/Roaming acceptance. No installer was built or installed. Next-launch database cutover remains HOLD.

### Full exact-source result — HOLD

App **`2280afd08094acb0fac4c2db8b81cf5f5ba5fbcf`**, tree `b1fd28aae41046364c3748c0bccd976612f31508`, controller `14d1c1c8011a3b36ce145f441d4c1284887778fd`, isolated branch `codex/komi-v5.3-ui-final-integrated`. [Windows/Web/acceptance run 47632269986](https://github.com/binlabongbom/komi-report-v5/actions/runs/47632269986) **FAILED**; it is not a green integrated candidate. GitHub comparison confirms this app is two commits ahead of handoff `8f80ca02`, with no divergent history, and includes Pass 1 `e1e49c80` and Pass 2 `48bdda33`.

| Suite | Observed result |
| --- | --- |
| Full Windows desktop, 318 files | **3,697 passed / 1 failed / 1 skipped**, total 3,699 collected across all eight source-owned partitions |
| Changed UI at Qt 125% | **29 passed**, no skips; not native system-DPI proof |
| Web | **22 passed**, no skips; TypeScript check passed |
| Root acceptance kit | **91 passed** |
| Reviewed release metadata only | **16 passed**, no skips; no build |
| Unified source-only preflight without real issuer | Expected **HOLD**, `authorized_public_issuer_bundle_required`; no installer/native apply |
| Completeness success gate | Refused the failed desktop partition; no integrated success summary was produced |

Desktop per-partition counts (pass/fail/skip): 0 `419/0/0`, 1 `431/0/0`, 2 `488/0/0`, 3 `467/0/1`, 4 `440/0/0`, 5 `423/0/0`, 6 `608/1/0`, 7 `421/0/0`. These totals are derived from completed partition logs, not a green completeness result.

The failed case is `tests/test_roaming_collector_adapter_lab.py::test_real_poll_now_only_admits_acknowledged_observations[None]`, line 248: the collected `reading_saved` signals were `[]`, expected `[0]`. It exercises `BackgroundPollingCoordinator.poll_now` with a synthetic lab authority, without opening Settings. Its test and `source/services/background_polling.py`, `tools/lab/roaming_collector_adapter.py`, `tools/lab/roaming_authority.py`, `tools/lab/roaming_fencing.py` are byte-for-byte unchanged from the reviewed base. The available log does not establish whether the cause is timing, fixture behavior or a collector defect. Per the task boundary, this unrelated issue was observed only: no product/test edits, no retry to replace the failure with a green result. It needs a separate focused investigation before calling the integration green.

The single skip is `test_windows_boot_collector.py::test_real_cli_entry_refuses_unsupported_os_without_creating_database`: `Linux failure path only; Windows uses SID/vault checks`. No changed UI case was skipped. The already-fixed sign-in registration assertions were also exercised separately in Cloud: 3 passed, no runtime edits.

Reproduce the desktop partitions from the **app SHA above**, not the separate CI-controller/docs head:

```text
python tools/ci/run_integration_candidate.py --shard 0 --output candidate-ci
```

Use indices 0–7; the source-owned plan and exact LF-normalized SHA-256 `f2e3e7c6051324086fde90e46f4f2dbae8879ab2eb564b00bf4434e942fb431f` cover every desktop file once. The workflow uses locked dependencies, exact clean checkout and no source/test overlay. Packaging/release suites remain excluded; only the fixed 16 metadata nodes are selected separately.

The screen matrix above remains the UI disposition: Network and invalid-draft summaries changed; the reported checkbox/startup issue was already fixed and checked unchanged. Native Windows/Excel and cutover limitations remain open. This result does not authorize a build, rollout, activation or customer release.

## Roaming completion failure investigation

The original full-run failure 47632269986 is preserved above. Its batch-245 output shows `completed=[]`, expected `[0]`, in 1.26 seconds, but no durable ledger/cache snapshot or callback trace was retained before the first assertion. The test and collector/lab dependencies also match the green 7db746ef ancestry byte-for-byte; that comparison does not establish flakiness or root cause.

The failing test uses `open_authority` and direct in-process `authority.request`, not the spawned IPC or TLS transport. It schedules work before calling the real `BackgroundPollingCoordinator.poll_now`. The existing harness waits for `not worker.active_slots()` and then processes Qt events once. Production `_finished` clears active before `device_updated`, `activity_changed`, and finally `reading_saved`.

A test-only diagnostic records authoritative request/accept/reject phases, future result, callback return, direct signal emission, observed signals, a checksum-verified on-disk lab ledger, local observation count, pending count, probe/reader calls and persisted cache sample count. A controlled barrier holds after active is removed and before the completion signal; its initial gate is before lease acquisition, and its notification gate is after the read/commit. No runtime, lease TTL, fencing, approval or app defaults change.

Cloud controlled reproduction with the original wait: 5 passed / 1 failed. The failed success case has an acknowledged persisted authority commit, one durable authority event, two local observations (baseline plus new), cache sample count one, future result true, no pending evidence, callback-return false and no completion signal yet. It reproduces the assertion failure while proving the commit already exists. Unavailable-acquire/publish controls still admit no unacknowledged event. Two earlier local diagnostic attempts failed in diagnostic code (ledger envelope decoding and a misplaced import); those were corrected using the existing `read_record` validator and are not counted as product reproductions.

This proves that the previous wait predicate can produce the reported failure without a failed commit. It does not retroactively recover the original Windows worker state. Windows diagnostics next retain both ordinary runs and a controlled reproduction before selecting a correction; a no-change green retry alone will not close the issue.

### Windows diagnosis and narrow harness correction

[Windows diagnostic run 47635175056](https://github.com/binlabongbom/komi-report-v5/actions/runs/47635175056), source `895cda6784234634514c3b2266588e8de4c5574d`, retained a **red** original-wait result. Twenty ordinary instrumented success runs passed; that alone is not closure. The controlled original-wait case failed with the same empty completion signal while the checksum-verified on-disk authority had committed exactly one event, the local store had baseline plus one event, the cache had one sample, the future returned true and the callback had not yet emitted `reading_saved` or returned. No authority request was rejected. This rules out an uncommitted/rejected read in this observed reproduction, and the case has no IPC/session handshake. The sanitized actual witness is preserved in `docs/v5.3/evidence/roaming-completion-red.json`.

The harness now observes the return of the actual existing `_finished` callback and then drains its already-posted Qt signal. It no longer treats an empty active set as notification completion. The existing ten-second helper deadline is unchanged. A barrier before acquisition guarantees the asynchronous worker path without consuming lease time; a barrier after completed read/commit exposes the old race. The test verifies that the ledger bytes do not change while releasing the notification, exactly one publish and one success signal occur, and failed acquisition/publication still produces no admitted event. It neither retries the read nor lengthens/disables lease or fencing checks.

Cloud after correction: **26 passed**, no skips across the collector adapter, ordinary background polling and manual polling coordination suites. Production collector, lab adapter/authority, schema/defaults and runtime trust are byte-for-byte unchanged. The correction is test-only. The original Windows run still lacks a retained worker snapshot, so its exact historical state cannot be reconstructed; the claim is a demonstrated and corrected harness race, not a retrospective assertion that every such failure is harmless.

Next exact-source Windows validation gates the full desktop/Web/acceptance run on a focused collector/fencing suite first. No full run is started on an unexplained no-change retry. Existing installed/native Windows, hardware and provisioning limits remain unchanged.

### Evidence decision table

| Candidate explanation | Observed Windows diagnostic evidence | Limit for the original run |
| --- | --- | --- |
| Commit never occurred | Controlled failing assertion had a checksum-verified authority commit, one durable event, two local observations including baseline and cache sample count one. | Original run did not retain those snapshots before its assertion. |
| IPC/session not ready | Not applicable: this specific test calls the in-process authority directly after its context is open and work is scheduled. | Same test implementation in original and green ancestry; the spawned/TLS tests are different cases. |
| Validation rejected the read | All acquire/next/publish operations accepted and future result true in the controlled failure. Explicit denied acquire/publish controls still withhold admission. | The first failing log does not retain operation traces; no retrospective claim of its exact branch. |
| Harness observed too early | Proven: active set empty, callback-return false, `reading_saved` not yet emitted, while the durable commit already exists. The old assertion fails on Windows without altering any lease/clock. | A demonstrated cause of this assertion class, not proof that every empty signal result is harmless. |

Corrected source `2226b08cef1c06896a124b200231e24f217eeedb` uses test-only completion observation. [Windows run 47635776849](https://github.com/binlabongbom/komi-report-v5/actions/runs/47635776849) first passed the **33-case completion/fencing gate**, with zero skips, before starting any full-suite jobs. Its Web 22, root acceptance 91, metadata 16 and Qt 125% 29 cases also passed. Full desktop result is recorded below when complete; these partial results alone do not claim full readiness.

Scoped replay from that exact source uses the existing isolated runner:

```text
python tools/ci/run_desktop_tests.py --batch-size 1 --output-dir roaming-scope-ci --files test_roaming_collector_adapter_lab.py test_background_polling.py test_manual_polling_coordination.py test_roaming_fencing_lab.py
```

The original success variant `[None]` is retained as ordinary `[False-None]` and the deterministic notification-gap regression `[True-None]`; acquire/publish-denial variants also run both ways. Three additional cases bring the full plan to 3,702 across the same 318 desktop files. No case is xfailed or removed to obtain a green result, and no production or test-helper timeout was broadened.

### Full producers passed; aggregation workflow error preserved

All eight Windows desktop producers in run 47635776849 succeeded on app `2226b08c`: observed **3,701 passed / zero failed / one Linux-only skipped**, total 3,702. The former failing partition 6 passed all 612 cases. Scope 33, Web 22, root acceptance 91, metadata 16 and Qt 125% 29 also passed.

The run's overall conclusion is nevertheless **failure**: its Ubuntu `completeness` job 146044511122 received a PowerShell `$LASTEXITCODE` conditional appended to a Bash step. It failed with `syntax error near unexpected token '{'` before downloading or checking artifacts. This is an introduced CI-shell mistake, not a producer test failure, and is preserved as such. The CI-only correction removes that wrong-shell line while keeping both exact-source Python assertions under Bash fail-fast; `bash -n` passes. No application, helper timeout, lease or fencing changes accompany this correction.

A separate evidence-only verifier pins producer run 47635776849/controller `d649429e78be43fac204eb6ca78fb50c06b01873`, the exact app/tree, all 12 successful execution-job conclusions, and the 12 immutable artifact IDs/digests. It downloads those existing artifacts with digest mismatches rejected, runs the unchanged strict completeness checker from app `2226b08c`, checks the single exact skip reason, and joins the scope/scale/metadata, root-kit and Web evidence. It never re-executes desktop tests or hides/changes the original run's failed conclusion. Its final result is recorded after verification completes.

This CI-only work is isolated on `codex/komi-v5.3-roaming-completion-evidence-verifier`; changing the old full-workflow definition on this branch does not match the full-test branch trigger, so it does not launch a second full run.

### Final strict verification and handoff

[Evidence-only run 47638337223](https://github.com/binlabongbom/komi-report-v5/actions/runs/47638337223), controller `01922f06afe1cf7bdf7dd5ececc797cdfd464df6`, **succeeded**. It used the unchanged verifier from exact app `2226b08cef1c06896a124b200231e24f217eeedb`, tree `3988f923c7dfd713b5c6600d2ea368c44b21dfa4`, and checked all per-case outcomes and node IDs from the twelve pinned artifacts of producer run 47635776849. It confirmed every one of the 318 desktop files exactly once, 3,702 collected cases, 3,701 passed / one specified Linux-only skip / zero fail, with 29 passing subtests. It separately joined scope 33, Qt scale 29, Web 22 plus TypeScript, root acceptance 91 and metadata 16; all passed with no additional skips. **Zero tests were re-executed by the verifier.**

The single skip remains `test_windows_boot_collector.py::test_real_cli_entry_refuses_unsupported_os_without_creating_database`, reason `Linux failure path only; Windows uses SID/vault checks`. The original success case and deterministic callback-boundary success case both pass alongside acquire/publication-denial controls. Production `source/services`, `source/ui` and `tools/lab` subtree hashes match the failed candidate: this is a test-harness correction, not a runtime, schema, defaults, lease/fencing or access change.

| Preserved run | Meaning |
| --- | --- |
| 47632269986, app 2280afd0 | Original full run failed: completion signal empty in the old wait harness; original worker snapshot was not retained. |
| 47635175056, diagnostic app 895cda67 | Windows diagnostic red proof: controlled original-wait case fails although the commit is on disk; twenty ordinary runs pass and are not treated as closure alone. |
| 47635776849, corrected app 2226b08c | All execution jobs succeed, including all 612 cases in the former failing partition; overall workflow remains failed because of the introduced Bash/PowerShell aggregation mistake. |
| 47638337223, CI-only verifier 01922f06 | Strictly verifies those same immutable artifacts and producer provenance successfully, without a desktop rerun, source overlay or relaxed assertions. |

The observed and corrected defect is that an empty active-Slot set precedes delivery of completion notification. It is demonstrated using the actual collector boundary and durable evidence. The exact historical commit state in the first run remains unknown because it was not captured; no blanket “flaky” classification or claim of retrospective recovery is made. No genuine runtime defect was established or hidden by the correction: missing/rejected commits still fail the existing physical-state assertions.

Installed Windows pre-sign-in, real two-node/authority deployment, private build/trust inputs, physical device/print and native Excel/DPI evidence remain separate gates. The unified source-only preflight still holds for `authorized_public_issuer_bundle_required`; native apply and collection defaults remain closed. No installer, signing action, real infrastructure, main merge or production release was performed.
