# Settings operator review — pass 2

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
