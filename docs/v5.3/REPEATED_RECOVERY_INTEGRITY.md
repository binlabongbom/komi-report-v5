# Repeated inactive recovery: preserve the original source boundary

Base: `980d4f4447f1a4deecc522631f289fd3c38fccd9`. Scope: inactive sanitized
source copies and existing `db_recovery.py` entry points only. No customer data,
DB schema/version change, installer/build/signing, VM, update/activation/cutover,
Collector start or release operation is involved.

## Existing coverage and the missing risk

`test_copy_import_staging.py` already covers all three source versions for normal
review/import/recovery, repeated requests to an existing destination, committed
WAL/archive retention, and TH/EN report/Excel reads. It also covers process death
before upgrade / after publication on the default 5.2.17 fixture. Other baseline
tests cover repeated current DB initialization and the 5.2.4 old-schema restore.
Those tests were reused; no new historical source fixture was invented.

The uncovered case was **recovery from an already recovered package when the
original selected source is outside the effective database directory**. Keeping
every fixture inside the effective DB's parent accidentally masks this risk:
the unrelated active-DB exclusion guard rejects it before the lost source
boundary becomes observable.

Before the fix, the first recovery recorded only its immediate input package as
`owner.source_root`. A subsequent recovery therefore forgot the originally
selected source and could publish a new directory *inside* that source. It did
not overwrite an existing DB, but it violated read-only source preservation and
changed the inventory/fingerprint used to review that source again.

The new test moves the existing generated fixture to a separate sibling before
review. Through the actual `recover-copy-stage` CLI, all three versions returned
**exit 0 instead of the required exit 2** before the fix. This is a reproduced
data-integrity defect, not an inference from schema equality.

## Bounded change

`source/services/copy_import.py` now retains `original_source_root` in the existing
local owner metadata for newly recovered packages, while keeping the immediate
`source_root` boundary. Initial and final publication checks exclude the current
input, its retained source and the original selected source. Pending-discard
inspection also respects that retained original boundary. Metadata paths remain
**deny-only**: no source traversal, credential discovery or historical evidence
reconstruction is added.

This is one additional local metadata field, **not a SQLite schema/migration or
version change**. Existing original staging packages remain usable. Previously
created recovered packages without the original-boundary field remain inspectable,
but further recovery fails closed with
`recovery_original_source_boundary_unverified`. Use the original checked staging
package and a new separate destination; do not edit metadata to manufacture a
missing boundary or use a current meter to replace absent historical evidence.

## Exact fixture provenance and expected values

The existing generator verifies Git object/blob bytes and executes pinned source
with the test interpreter. None of these fixtures proves an installed version,
official installer identity or bundled Python/SQLite equivalence.

| Version | Pinned source commit | Original schema -> existing target |
| --- | --- | --- |
| 5.2.4 | `6c8c3c35a14c0f95ba34572cc11925640ccfd91f` | 19 -> 35 |
| 5.2.12 | `2e4d1a51c23ec9656664b28e9352105aa3cdd2bd` | 34 -> 35 |
| 5.2.17 | `af5c1f77d77a3d92454a04c26340a963e3e05835` | 35 -> 35 |

Seven new collected cases reuse `old`/`baseline.generate`:

- Three cross-version end-to-end cases: stage; recover via CLI; refuse nested
  publication into the original source; successfully recover again to a new
  separate folder; compare every original row projection and imported-file SHA;
  inspect/reopen the inactive 5.3 report twice in each language and export Excel.
- Three compatibility refusals: simulate the prior recovered-owner shape by
  removing the new field in a disposable package; inspection remains possible,
  another recovery is blocked without modifying the package/source/destination.
- One pending-discard case: an owned pending fixture inside the retained original
  source is refused, preserving all bytes/timestamps.

The report helper is shared with the pre-existing TH/EN test. Independently fixed
expected daily quantities are **5 + 3** on machine A and **7 + 4** on machine B:
per-machine/user totals **8 / 11**, total quantity/cost **19**. Both account IDs are
the text **`007`**, with distinct Thai/English fixture names. The real report model,
native Qt Users table and localized Excel sheets agree, including Excel text cell
type for the leading-zero IDs. Missing imported/raw evidence remains explicitly
unresolved; no guessed rows, names, counters or quantities are created.

All new successful-path source/staging reads compare complete SHA-256 + mtime
inventories before/after. The effective DB bytes/path remain unchanged. Recovery
still returns the original schema and retains imported originals; it never
activates or migrates that recovered old snapshot as a live app database.

## Validation entry points and boundaries

From the repository root / prepared test environment:

```text
QT_QPA_PLATFORM=offscreen source/.venv/bin/python -B -m pytest source/tests/test_copy_import_staging.py -k repeated_recovery -q --tb=short
QT_QPA_PLATFORM=offscreen source/.venv/bin/python -B -m pytest source/tests/test_copy_import_staging.py -k 'repeated_recovery or older_recovered or pending_discard_respects' -q --tb=short
```

Before: 3 failed, actual CLI exit 0. After: 3 passed; focused new cases: 7 passed.
The existing validation-only `v53-copy-import-staging.yml` is extended to the
isolated branch. Its immutable preservation baseline is advanced to this task's
base, retaining the same protected DB/migration/UI/activation/packaging paths;
only synthetic JSON/XML/log output is retained. No installer workflow is called.
Its three exact-count groups are 108 import contracts, 75 upgrade/recovery/report
and 93 historical preview/UI cases. The full-desktop plan gains the same seven
cases in its existing shard (364 -> 371), rather than excluding any test.

The closed-pilot proposal's frozen Git-blob inventory is refreshed for these
reviewed source/test/validation-workflow changes. Its false job/HOLD barriers,
production trust pins, signing requirements and private-delivery hold are intact.

Actual local/Windows results and exact revision are recorded in the handoff, not
assumed from collection or from an earlier CI run. Remaining lab gates: authorized
installed 5.2.4/12/17 provenance and WAL-safe customer snapshots with imported/
archive completeness; real Windows storage/permissions/power-loss behavior;
installed upgrade/coexistence and rollback; genuine Excel/MFP and checked
Collector boot/midnight/roaming cutover. Synthetic source fixtures prove none of
those installed or physical acceptance claims.
