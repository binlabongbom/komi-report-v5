# Missing imported original: recovery and retry instructions

Baseline: `a9738ef5dca7160d58cf10a40c0a2938dbaf0251`.
The supported copy-import UI could correctly refuse a missing separate imported
file, but only said "Imported files are missing or changed". It did not explain
how the operator could safely recover and retry. No backend refusal defect was
found; the fix adds a Thai/English next step shared by import/history views.

The operator now sees: restore the original file from their original archive to
the listed path **inside the selected disposable copy**, then check the copy
again. Do not alter the database/provenance to pass. Without the original file,
import remains blocked. No archive picker, extraction, source write, validation
override or automatic repair was added to the application.

The four new native Qt cases reuse exact-source synthetic 5.2.4 and 5.2.12
fixtures, Thai/English, through Reports -> Import a copy:

1. Keep DB/provenance intact, remove one separate imported CSV recorded by the
   manifest. Import has no admitted plan; the inventory shows missing size as
   unavailable, with actionable instructions. Historical preview/export is held.
2. An operator-supplied wrong file at that path still fails. Inspection does not
   change source or active database bytes.
3. The test simulates manual restoration of the exact original bytes from a
   synthetic ZIP outside the source. Clicking Check copy again in the same UI
   admits the same verified version and can create a new inactive staging set.
   The app itself does not read/extract that ZIP or write to the selected source.
4. The inactive target's real report worker and ordinary report Excel show the
   expected **19** total pages. No database activation or Collector starts.
5. Reports -> Review historical usage, on the restored original copy, compares
   device0 on31 August/1 September: **5->5**, **3->3**. Native Excel draft export
   has the same matched rows and differences0. No historical apply or monetary
   recalculation is enabled.
6. Old database/provenance bytes, restored source, inactive target and effective
   application database remain unchanged by subsequent reads/exports.

Restored bytes do not establish ambiguous row/file identity: all four unresolved
imported links remain explicitly unresolved. Historical comparison uses existing
paired counter evidence in the DB; no lost file/history/name/amount is inferred.
Installed-copy provenance is still unverified for these source fixtures, and
unverified installed copies remain refused under the existing admission contract.

The four cases failed before the change on the missing next-step wording, then
passed the entire failure/restore/retry/staging/report/export chain. Focused
regression includes163 import/history/Excel UI and preview cases. Completeness
inventory is maintained for the additional four cases (full expected3560),
without adding a duplicate baseline generator or a new recovery mechanism.

Only authored UI text changes in runtime. Schema35, migrations, file hashes,
source-stability/provenance/path checks, no-overwrite/activation and defaults are
unchanged. No installer, real VM/printer/customer data, credentials or release.
Synthetic offscreen screenshots are usability evidence, not installed Windows
upgrade/UAT. Actual installed provenance and customer-supplied archive integrity
still require independently authorized evidence.
