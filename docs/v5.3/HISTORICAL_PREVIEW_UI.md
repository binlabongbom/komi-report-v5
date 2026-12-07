# Reports: native historical comparison preview

Base: `37f18f378fbebb32aaf323e71a136c56d84496a2`.
The existing [read-only comparison](HISTORICAL_COMPARISON_PREVIEW.md) now opens
from the actual Reports workspace. No CLI is needed to inspect an already
prepared supported copy. There is no save/apply action, DB activation, Collector
startup, schema change or current-report replacement.

## Open and use

1. In **Reports**, open **⋯ → ตรวจและอ่านยอดย้อนหลัง** / **Review historical usage**.
2. Choose the disposable, sanitized **copy folder**. The default relative paths
   are `data/baseline.sqlite3` and `baseline.json`, matching the reviewed source
   fixture layout. Use the two native file pickers for other locations inside
   that folder. An outside file is rejected; paths embedded in reports are not
   used to discover files.
3. Acknowledge the copy's sanitized/disposable scope, then choose **ตรวจสำเนา /
   Check copy**. This acknowledgement does not prove origin or Collector drain.
   Existing provenance, credential, inventory, archive, stable-copy and SQLite
   backup gates still apply. Unverified installed copies remain rejected.
4. After verification, the source form collapses into a checked-copy summary.
   Choose **เปลี่ยนสำเนา / Change copy** to review another input. This clears
   displayed rows before any new operation.
5. Select the captured printer (slot + serial), exact account kind/ID or device
   total, and dates within the retained evidence. Maximum selection: 366 dates.
   There is no current-device/name lookup. `007` remains a string, and User,
   Track, Account, Public and different printers remain separate.
6. Choose **เปิดตัวอย่าง / Open preview**. The native table shows date, recorded
   name, old quantity, recalculated quantity, status and reason. Select a row to
   see its bounded evidence and hashes in a read-only plain-text field.
7. Close the window to return to Reports. Existing reports and the effective DB
   are preserved. Reopening starts with no selected copy or stale result.

| Status | Meaning in this UI |
| --- | --- |
| ตรงแล้ว / Matched | Old and recalculated retained-interval quantities agree. |
| คำนวณใหม่ได้ / Recomputable | A retained interval can be calculated; no repair is applied. |
| ข้อมูลไม่พอ / Insufficient evidence | No new quantity is confirmed; the cell shows `—`. |

A verified zero is shown as `0`. Neither a missing counter nor an empty scope is
converted to zero. The displayed rows are observed intervals, not full-calendar
or full-period billing approval. Reset, missing opening, out-of-window anchor,
identity/order review and unsupported epoch cases retain the service's holds.
There is no current SNMP/Web fallback, price calculation or initial-cumulative
usage addition.

## Input and rendering boundary

This slice selects **data copies**, not arbitrary saved HTML/JSON reports.
The manifest is read by the existing strict copy/provenance gate. A saved report
or HTML file cannot substitute for provenance. Supporting another report format
would require a separately reviewed input contract; no such loader is added.

The worker invokes the existing verified-copy service on private temporary
storage. Scope discovery uses retained raw/subject/archive/revision records and
captured ledger identity, not the active device list. The next preview rechecks
admission and binds both the snapshot SHA-256 and whole checked inventory digest
(paths, sizes, content hashes, including manifest/imported/archives). A copy or
manifest changed after review invalidates the selection and requires recheck.
The extra `inventory_sha256` JSON field is report metadata, not a DB schema field.

Only a validated immutable Python view model reaches Qt. It checks scope/date,
row count, status/value consistency, finite numeric quantities, evidence hashes
and read-only/partial-interval flags. External paths are never followed from
that model. The adapter's temporary HTML/JSON files are not read by the UI and
are removed before return. No external report loader, browser/webview, rich text,
embedded image decoder, shell command or URL opener is used. Source names and
references, including strings that look like HTML, stay literal native table or
`QPlainTextEdit` text. Data-derived tooltips or clickable file links are absent.

## Responsiveness, layout and language

Verification and comparison run in a single background worker. The Qt timer
collects completed results on the GUI thread; it never waits for unfinished
work. Concurrent submissions are refused. Controls reflect checking/reading,
blocked, empty and ready states; Close remains available. Closing or changing
selection invalidates pending results. Bounded read-only work finishes its own
private cleanup without updating a deleted window or activating anything.

The application uses the shared Prompt font helper, `tr`/language hook and
`NumericDateEdit` (`en_US`, `dd/MM/yyyy`): Gregorian years and ASCII digits.
Switching Thai/English relabels authored controls, headers, statuses and reasons
without rereading data or translating source names/IDs. The source form
collapses after checking so themed layouts keep rows visible; evidence scrolls
in its own bounded plain-text area. Native screenshot assertions cover Thai and
English at 1060×760 and 800×680 on the offscreen Qt test platform.
The Reports header starts in its narrow layout and expands only when measured
control hints fit. This prevents native Windows fonts from widening a requested
794px report before the first layout timer. Original loading/Retry geometry
assertions are retained, with additional wider-control regressions.

## Evidence and remaining acceptance

```powershell
python tools/ci/run_desktop_tests.py --batch-size 1 --output-dir history-ui-ci --files test_history_preview_ui.py test_history_preview.py test_import_preview.py test_prebuild_pilot_contracts.py test_upgrade_524_baseline.py test_integration_candidate.py test_archive_recovery.py test_cloud_reports_ui.py test_cloud_reports_staged.py test_reports_responsive_layout.py test_report_loading_layout.py test_report_language_switch.py test_numeric_inputs.py test_i18n.py
```

The new UI suite exercises the actual Reports menu/button connection and real
copy/preview workers on pinned 5.2.4, 5.2.12 and 5.2.17 synthetic source fixtures,
in both languages. Expected device/account intervals are independently fixed
at 5/3 and 7/4 pages on separate printers. It also checks wrong projection9 vs
retained5, missing evidence, zero, repeat, changes to DB/manifest, source/effective
DB preservation, bounded dates, literal rich-looking data, invalid model rejection,
worker heartbeat, duplicate submissions, close/reopen and stale-result discard.
The empty-language-state case supplies an explicitly empty presentation model;
it never deletes or disables the append-only ledger. Delayed-worker tests wrap
the real service with a test barrier, rather than replacing its calculation.

Optional `V53_HISTORY_UI_EVIDENCE_DIR` makes the UI tests save native PNGs and
synthetic result summaries; the dedicated Windows workflow sets it to its
artifact folder. Screenshots are Qt offscreen captures of the real native UI
with fixture data. They do not establish an installed upgrade or real-machine
UAT. Runtime/signing/installer/app identity and closed Update gates are untouched.

Still separate: actual installed-copy provenance, physical Windows/UAT and DPI
acceptance, reviewed epoch/original-export adapters, full-period/billing review,
apply/recovery and Collector handoff. This UI does not broaden admissibility or
resolve those gates by guessing a version from schema.

## Historical comparison clarity pass — 2026-12-07

Base runtime is the verified `f5cf36dbe14916999c3b9c671121e23171084b37`.
The published successor is based on its `71f38a2ace7351666f394647eab457cb4a748e4e`
handoff; only the two historical-preview UI files change runtime behavior.

Open **Reports → report tools → Review historical usage**. Choose and check a
sanitized disposable source fixture before selecting the printer, account and dates.
The primary action now says **Compare usage** / **เปรียบเทียบยอด**.

The selected row's saved pages and evidence-based pages appear first, separately
from the original opening/closing cumulative counters. A synthetic saved **3**
with surviving original **1000 → 1010** evidence shows **3 pages / 10 pages**.
Selecting the insufficient row shows **Unverified**, never a fabricated zero.
A verified zero remains **0 pages**. These are retained observed intervals;
neither a complete calendar day nor a billable amount is approved.

The permanent notice says this is a preview from a copy and actual usage is
unchanged. Source limitations, meter endpoints and exact technical evidence have
explicit disclosures; technical text remains read-only, selectable and copyable.
**Save review Excel…** creates the existing review-only workbook/evidence bundle,
using the displayed scope. No apply, activation or database switching is added.
Insufficient/Public/ambiguous rows retain the existing exclusion rules.

A reproduced error in the old screen used “Preview unavailable” for both copy
inspection and historical reading. Four actual-menu tests failed before the fix
(Thai/English × check/preview). The screen now names the failed operation and
shows the next step directly, while still discarding stale rows and disabling
export. Existing refusal tests are retained with the new copy-check wording.

| Screen | This pass | Evidence |
| --- | --- | --- |
| Historical comparison | Changed | Actual Reports menu; 3→10, missing, verified zero, source hashes, locale switch, keyboard disclosures, clear-on-scope-change |
| Users report | Checked unchanged | Synthetic accounts `007`, separate 5/7 pages, displayed scope and exported workbook; existing clean date controls |
| Import a copy | Checked unchanged | Shared scoped style remains compatible; readable review, collapsed exact evidence, keyboard reachability, source hash unchanged |
| Meter schedule | Checked unchanged | Saved active schedule remains visible during invalid unsaved edits; cancellation leaves saved values intact |
| Overview, devices, first setup, registration failure, Excel selection | Captured | Actual Cloud production page/dialog widgets in a new isolated profile; all network operations blocked; synthetic only |

Narrow-window inspection reproduced clipped date text and overlapping large value
labels during the UI change. Minimum date text clearance, font-metric assertions
and a scrollable body now prevent those overlaps at 720/800/1060 logical pixels;
footer actions remain available. Expanding details does not force content over
other controls. The app palette is scoped locally; no global style changes.

Validation commands:

```text
python tools/ci/run_desktop_tests.py --batch-size 1 --output-dir preview-ci --files test_history_preview_presentation.py test_history_preview_ui.py test_history_draft_export_ui.py test_older_backup_history_ui.py test_everyday_import_presentation.py test_settings_cross_screen_states.py test_sync_schedule.py test_everyday_report_context.py
QT_SCALE_FACTOR=1.25 python tools/ci/run_desktop_tests.py --batch-size 1 --output-dir preview-125-ci --files test_history_preview_presentation.py
python -m unittest discover -s tests/acceptance -p test_closed_pilot_workflow_proposal.py -v
```

The validation-only Windows workflow requires **135/135**, plus **14/14** at
125%, no skips, exact source provenance and closed-pilot guard success. It cannot
build, sign, install, deploy, publish a release or enable collection/update.
The full-suite inventory adds the eight new presentation cases (3714 → 3722).

Cloud images are real Qt offscreen captures on Debian GNU/Linux 13, not mockups
and not Windows installed acceptance. The screenshot helper's combined-page
process initially crashed during teardown after saving its page images; those
images are visual evidence only, not a successful lifecycle test. The actual
Reports interaction tests run separately with ordinary cleanup.
Native Windows per-monitor DPI, licensed Excel font substitution, real installed
backup provenance and physical collection/printing remain unverified here.
Schema 35, calculations, report/export data fields, defaults and trust gates are
unchanged; automatic next-launch database cutover stays on HOLD.

### Keyboard follow-up

A final actual-widget check reproduced another bounded UX issue: Tab stayed in
read-only table cells instead of reaching the evidence controls. The table now
uses `setTabKeyNavigation(False)`; Up/Down still selects records, Tab reaches the
evidence disclosure and then the technical disclosure, and the focused read-only
raw text scrolls into view. Copying it keeps the exact raw text. The one-case
regression was red before the one-line production fix; all 14 presentation cases
then passed on Cloud, without replacing any earlier failure evidence.

The existing 135-case Windows run on `60e1dd97` is preserved. Its nonvisual
keyboard-only successor uses the same validation workflow for 14 presentation
cases at each scale plus 23 closed-pilot guards; it does not repeat the broader
135-case selection. No report/export/model code or schema changes in the
follow-up. The original visual screenshots remain labelled with their exact
capture source, `60e1dd97`; keyboard-follow-up captures are separately retained.

### Confirmed Windows results

| Exact app source | Validation run | 100% | 125% | Closed-pilot checks |
| --- | --- | --- | --- | --- |
| [`60e1dd977b6e67b9b81af1d1b926a8f8984353c3`](https://github.com/binlabongbom/komi-report-v5/commit/60e1dd977b6e67b9b81af1d1b926a8f8984353c3) | [47742131568](https://github.com/binlabongbom/komi-report-v5/actions/runs/47742131568), job 146375502048 | 135 passed | 14 passed | 23 passed |
| [`f13690b98587b7412ec62ff26f070403a37f1929`](https://github.com/binlabongbom/komi-report-v5/commit/f13690b98587b7412ec62ff26f070403a37f1929) — keyboard successor | [47743344013](https://github.com/binlabongbom/komi-report-v5/actions/runs/47743344013), job 146379420033 | 14 passed | 14 passed | 23 passed |

Both runs finished successfully with zero failed/skipped cases, exact-source
completeness checks, schema/default/refusal guards and synthetic text evidence.
The 135-case selection was not rerun for the one-line keyboard-only follow-up;
only its affected presentation cases were repeated. This is scoped Windows CI,
not a new full desktop regression or installed Windows acceptance. The main Thai
comparison, narrow insufficient view and full-height image reproduced
byte-identically after the keyboard change, so existing saved visual evidence is
retained with its original capture revision rather than uploaded again.
