# Administrator UI: import a copy into a separate test package

Open **Reports → ⋯ → Import a copy (administrator)** / **รายงาน → ⋯ →
นำเข้าจากสำเนา (ผู้ดูแล)**. This is separate from the existing read-only
historical-usage preview. It creates a new inactive package, never a replacement
installation or active app database. There is no activate, cutover, restore-over,
historical apply, service-management, installer or elevation action.

The administrator label describes this desktop operator workflow; it does not
grant an OS role or add a new authentication bypass. Normal filesystem rights and
all existing copy admission rules apply. No credential or customer database was
used to develop or test this slice.

## Steps

1. Choose an authorized sanitized disposable **source fixture** folder. Select
   its copied SQLite database and provenance JSON within that folder using the
   native selectors. The default relative paths name the existing synthetic
   baseline layout, not a guessed installed-product data location.
2. Acknowledge the disposable-copy prerequisite and choose **Check copy**. This
   acknowledgement is not a sanitizer or proof of installed origin. Review runs
   on a Qt-polled background worker; the app remains responsive.
3. Review the admitted version, source-file inventory and missing/changed paths.
   A version is shown only when the existing service admits a complete plan.
   An asserted version, About label, filename or matching schema is insufficient.
   A real zero-byte file shows `0`; an absent size shows `—`. Files on a blocked
   review remain unconfirmed, with missing/changed entries explicitly marked.
4. For an admitted copy, choose an **existing parent folder** and enter one new
   folder name. Choose **Check new destination**. The destination must not exist,
   even if empty, and cannot overlap the source or active app data folder.
   An existing destination is preserved; correcting the name allows recheck.
5. Read the displayed full destination. Check the explicit separate-test-package
   confirmation, then choose **Create separate test package**. Changing source or
   destination clears confirmation. Duplicate submissions are disabled.
6. Wait for completion. Source review, destination checks, migration and sealing
   run off the GUI thread. Closing this dialog is held while creation runs, so a
   completed destination is not silently hidden. There is no forced cancellation
   of the migration child. Closing a read-only inspection discards its result.
7. A successful result shows the actual created path and inactive status. The
   original source, effective DB path/config and Collector remain unchanged.
   Start a fresh review to create another new package; this result cannot be
   submitted again to overwrite the same destination.

The table describes checked **source files**, not a promise to copy every input
artifact. Imported originals and DB-referenced archives follow the existing
retention rules. Raw manifests, runtime/vault/config and unrelated files are not
copied. Unreferenced archives are inventory-only. Ambiguous imported row links,
missing raw-counter history and other optional evidence warnings stay visible
after creation; no name, quantity or missing relationship is invented. Business
completeness and installed provenance remain unproven even for `staged_ready`.

## Existing service and boundaries

The UI receives a bounded immutable presentation model from
`services.copy_import.review_copy`. `preview_copy`, the existing CLI, uses the
same review/plan construction and still rejects every blocked review. The UI
does not parse HTML, accept path instructions from a saved report, decode rich
content, read current meter values, or open external content. Inventory cells
use a virtual native table; evidence uses read-only plain text.

Creation invokes the existing `stage_copy` with the reviewed immutable plan and
explicit new destination. That service rechecks source fingerprints and schema
code, uses SQLite backup including available WAL, retains imported originals and
referenced archives, and invokes the same fixed isolated migration worker. It
checks original-row retention and inactive flags before atomic no-replace
publication. There is no second migration engine or bypass for UI input.

The existing migration/backup/retention/publication function ASTs are compared
against the service blob at verified base `7336f60b`; database.py, migrations.py,
worker, packaging, update policy and app startup definitions are unchanged.
Target schema remains35. See [the service/operator contract](INACTIVE_COPY_IMPORT.md)
for file limits, sealed-package inventory and old-schema recovery.

An incomplete success contract is displayed as an error, never green. Creation
failures clear confirmation and keep the new destination absent when the service
has not published it. The UI never removes an already published directory or
arbitrary unknown files. A whole-process interruption uses the existing owned
pending-workspace/inspection/recovery contract; native recovery controls are not
added here.

## Installed provenance remains a separate hold

Only catalogued exact-source synthetic 5.2.4/5.2.12/5.2.17 records are currently
admitted. Installed copies are still rejected; this UI does not broaden that
contract. Release metadata/source refs do not prove a particular installed DB,
its shipped SQLite build, archive set, final Collector commit or quiet copy.
About information and schema numbers alone cannot fill that gap.

Before installed/pilot admission, a separately reviewed origin/collection
contract and evidence adapter are needed: approved installed artifact identity,
source data/archive inventory and completeness, final-Collector/quiet-copy
evidence, and authorized sanitization without copying credentials. No such
evidence is fabricated or read from customer machines in this task. A frozen
installed executable without the supported migration runner remains rejected.

## Verification scope

Native menu/pickers, six version/language combinations, admission/missing files,
stored credential rejection, bad installed provenance, separate destinations,
confirmation invalidation, duplicate/racing writes, source mutation, failed
migration, frozen runner, event-loop heartbeat, close/stale inspection, plain
rendering and a virtual10,000-row inventory are exercised with synthetic data.
All three exact-source fixtures create inactive packages through the real
service; the existing Reports/Excel and recovery regressions are retained.

`V53_COPY_IMPORT_UI_EVIDENCE_DIR` captures real offscreen Qt PNGs and bounded
synthetic summaries. These are source/Qt fixtures, not installed upgrade or
real-machine UAT. Remaining pilot gates include installed provenance, supported
packaged-runner acceptance, authorized installation, DB/Collector cutover and
real Windows lifecycle/hardware evidence. This UI grants none of those actions.
