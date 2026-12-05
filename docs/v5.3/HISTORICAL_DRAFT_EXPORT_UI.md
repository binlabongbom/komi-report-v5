# Export a review draft from the historical preview

Entry point: **Reports → Review historical usage / ตรวจและอ่านยอดย้อนหลัง**.
The existing preview dialog now exports its displayed selection without a CLI.
No apply, report repair, approval, signature, database migration or Collector
action has been added. Installed origin and full-day/billing approval stay false.

## Operator steps

1. Choose the disposable sanitized copy, database and provenance files with the
   existing native pickers. Acknowledge the copy and select **Check copy**.
   The unchanged admission still supports only verified exact-source fixtures
   for 5.2.4/5.2.12/5.2.17; an unverified installed copy remains blocked.
2. Select the retained printer, account/counter and dates, then **Open preview**.
   Review the old/new/status/evidence rows. Changing the selection clears the
   preview and disables export until a new preview has completed.
3. Select **Export review draft… / ส่งออกร่าง Excel…**. Choose an existing private
   parent folder, then enter a new single-level draft folder name. The prompt
   explains that the package contains draft.xlsx and evidence and changes no usage.
   Cancelling either picker creates nothing; no export starts automatically.
4. Wait for the explicit success status and the read-only location field showing
   `NEW_FOLDER/draft.xlsx`. The displayed export scope retains the same printer,
   padded ID/type and Gregorian date range as the completed preview. The scope is
   observed intervals, not a full-day or monetary approval.

The destination is a new three-file package: **draft.xlsx**, **draft.json**, and
**SHA256SUMS**. This preserves the existing [draft contract](HISTORICAL_RECONCILIATION_DRAFT.md).
Existing folders/documents are refused without replacement or an automatic suffix.
Choose another name explicitly. Outputs must be outside the source, active DB
directory and checkout/program directory. The UI never opens the workbook or an
external application automatically.

The workbook keeps Changes, Matched and Excluded separate. Public/unsafe/reset/
ambiguous/unavailable evidence remains excluded with reasons; no grand total or
charge is produced. A draft can have only matched/excluded rows, and the completion
message states each count. `007` remains text and separate on each physical serial.

## Busy, cancel and error states

Reading/revalidation/workbook creation/publication run on the existing dialog's
background executor. Selection/copy/preview/export controls are disabled while
exporting, while Close and Cancel export remain usable. The currently reviewed
rows stay visible. Duplicate clicks cannot start a second export.

**Cancel export** is cooperative: the request is checked before/after bounded
preview calls, while assembling rows/cells/ZIP entries, while writing owned
temporary files and immediately before publication. A blocking filesystem/SQLite
or workbook-save step must return before the next checkpoint, but Qt remains free
to handle events. A cancelled queued/running job cleans its owned partial package
and leaves the preview available for retry. Closing/destroying the dialog signals
the same cancellation token and prevents late UI callbacks/publication at the
next checkpoint. No thread is force-killed.

Publication is the completion boundary. If publication already won before a late
cancel request, the UI reports **exported**, shows the result and preserves the
completed package. It never claims cancellation and then removes a completed
document. A hard process/power failure may still leave an owned temporary folder;
that is not an admitted package and requires private inspection rather than reuse.

If the selected source changes, disappears or becomes unreadable while exporting,
no package is published; checked copy/rows are cleared and the UI explicitly asks
to check the copy and reopen the preview. Service revalidation also compares the
fresh native model with the exact displayed HistoryView, preventing an export of
quietly different rows. Existing destination/write-access/free-space errors keep
the preview and display an actionable translated retry message without exposing
raw exception text. Unrepresentable recorded text uses its existing static code.

Scope/date/source changes invalidate in-flight generation results. This also fixes
a pre-existing preview race: a programmatic date change during a slow read could
previously render the old range after the selectors had changed. A test on the
parent checkout failed with stale rows; the same interaction now discards them.

## Existing access and privacy boundary

The Reports page and historical dialog have no separate administrator-role API
in the inspected implementation. This action reuses their existing access,
copy acknowledgement/admission and displayed-preview gates. An inherited disabled
Reports/dialog control cannot start export. No always-admin flag, alternate login,
license bypass, privilege elevation, service control, ACL change or new permission
model was created. Ordinary OS write permission still applies; a denied write
does not trigger elevation or a retry elsewhere automatically.

Only authored Thai/English labels/statuses are translated. Captured serials,
padded IDs, names, evidence and paths remain inert native text. Locale switching
does not re-read data or trigger an export. Dates use the existing Gregorian
NumericDateEdit/Arabic digit path and the dialog's existing Prompt font/layout.

Real draft packages can contain private account/evidence data. Keep them in
approved private storage; do not upload them to Git, CI, Page or public storage.
Development and screenshots use synthetic copies only. Original/effective DBs and
live reports remain unchanged; default CLI export/check continue to work.

## Verification scope and actual acceptance still missing

Qt interaction tests click the real Reports menu, choose source files, check a
copy, select Device/Track/ranges and export through the new button for all three
fixture versions in Thai/English. Native picker return values are stubbed to
disposable paths; the UI handlers, executor, preview, service, filesystem package
and Excel generation are real. File-level workbook checks use openpyxl and match
the displayed rows, padded ID and canonical serial. Microsoft Excel was not opened.

Additional cases cover picker/name cancellation, busy responsiveness/duplicate
rejection, source mutation during export, missing DB/unreadable provenance,
expected-view mismatch, no overwrite, simulated write denial, selection changes,
close/destroy, retry and late cancellation after publication. Source/effective
hash checks and source/model regression cases remain in the Windows test-only CI.

The workflow is source/fixture acceptance only. Actual installed provenance,
frozen installed runtime, real native file-picker/manual Office interaction,
customer ACL/environment, physical pilot/Collector cutover and any application
of reconciliation remain unverified and outside this task. No installer or schema
change is included.
