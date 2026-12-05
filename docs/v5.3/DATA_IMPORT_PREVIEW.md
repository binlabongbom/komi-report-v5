# Separate-install data import: read-only preview slice

Base is [`d1d89038`](https://github.com/binlabongbom/komi-report-v5/commit/d1d8903853443042e5c2e57acebc3b49ddcb1b4a),
which includes the pre-build candidate and separate 5.2.4 source baseline.
This command previews a disposable sanitized data copy. It cannot activate a
database, migrate a schema, import into reports, transfer a Collector, copy a
vault, or approve an upgrade. No installer or deployment is produced here.

## Operator entry point

The existing offline recovery utility provides a new explicit command. From a
source checkout, use the locked interpreter; the same direct-script layout is
verified against source-only Windows payload staging without building a binary:

```powershell
python source/tools/db_recovery.py preview-import --source-root C:\KomiLab\source-copy --database data/baseline.sqlite3 --provenance baseline.json --output C:\KomiLab\preview-001 --sanitized-copy
```

Database and provenance paths are relative to `source-root`. For a copy with its
DB at the root, pass its relative filename instead. The output parent must exist,
the output directory must be new, and it must not overlap the input directory.
`--sanitized-copy` is the operator's scope acknowledgement, not proof of privacy,
Collector drain or source-version origin. Only synthetic data is used in CI.

Open `preview.html` locally for a static bilingual summary and file inventory;
`preview.json` is the machine-readable counterpart. Neither has an import/apply
button, JavaScript, external resources or an activation command. The tool returns
0 for a completed preview and 2 for a blocked one. Completion never means
permission to import: `import_allowed=false` and `database_activated=false` always.
The existing V4.6 UI importer writes aggregate history into the current DB and is
therefore not connected to this separate-install preview. Its menu and behavior
are unchanged.

## Known version evidence, not schema inference

The single reviewed catalog now lives at
`source/services/upgrade_baseline_catalog.json`, so source-only payload staging
includes it. The historical generator reads the same catalog; no parallel list
of supported versions or source pins was created.

| Declared source version | Exact source | Schema cross-check |
| --- | --- | ---: |
| 5.2.4 | `6c8c3c35a14c0f95ba34572cc11925640ccfd91f` | 19 |
| 5.2.12 | `2e4d1a51c23ec9656664b28e9352105aa3cdd2bd` | 34 |
| 5.2.17 | `af5c1f77d77a3d92454a04c26340a963e3e05835` | 35 |

This first adapter accepts the existing **catalogued source-fixture record**:
exact version/ref/tree, ten historical module blob pins, schema and original
projected row/count hashes must agree. All checks read the scratch DB, never
the selected input DB through SQLite. Schema alone or a version label is
insufficient. Unknown/missing/mismatching records block, including schema 35
without a matching version/source record.

The record is an internally checked fixture claim, not a signed installed-build
receipt. `installed_origin_verified=false` remains explicit. A schema plus copied
metadata can never authenticate which program produced a real customer's DB.
Actual installed-copy admission still needs a reviewed provenance adapter tied
to approved package/build/About evidence; it is not invented or enabled here.
The current tool does not accept an arbitrary About label as verified origin.

Reproducible synthetic inputs use the existing old-source generator:

```powershell
python tools/acceptance/upgrade_baselines.py generate --version 5.2.4 --output C:\KomiLab\source-524
python tools/acceptance/upgrade_baselines.py generate --version 5.2.12 --output C:\KomiLab\source-512
python tools/acceptance/upgrade_baselines.py generate --version 5.2.17 --output C:\KomiLab\source-517
```

All three versions now exercise their own historical ImportWorker persistence
sub-entry point and create four synthetic imported files. Original row semantics
and historical arithmetic assertions remain intact. No fixture is labelled as an
installed release, and no old installer/executable is downloaded or run.

## Snapshot, inventory and file checks

The selected scope is the DB, WAL/SHM metadata, provenance record, `imported/`
and `archives/` under the DB parent. Inventory includes relative names, file count,
byte sizes and SHA-256. Runtime caches, Collector/task/service configuration,
vault/credential files and other folders are explicitly outside this inventory.
This is not a whole-workspace migration or a guarantee that pending cache data
has been committed. Custom/external `imported_path` blocks for separate review;
the tool never follows it or guesses a substitute directory.

Selected paths must be ordinary local files/directories. Symlinks, junctions,
hard links, traversal, drive/UNC paths, Windows reserved names and normalized
case/Unicode collisions are refused. Identical leaf filenames in different
valid folders are listed separately; they are not collapsed. If `readings` does
not identify a unique archive file, the preview reports unresolved links. It
does not invent a printer/user identity, suffix mapping, usage total or charge.

The tool opens original files as binary readers only. It takes bounded verified
copies of the DB and WAL into an owned private temporary directory, discards the
source SHM, and lets SQLite reconstruct SHM on scratch. It then calls the existing
`tools.db_recovery.backup_database` to produce and inspect a WAL-inclusive SQLite
backup on scratch. Original DB/WAL/SHM content, file identities and modification
metadata are rechecked; change or unavailable stability evidence blocks preview.
This proves stability of the selected copy during this operation, not that a
live Collector drained or that this is its latest commit. Those flags stay false.

The source DB is not opened through SQLite, initialized, migrated, checkpointed
or selected as effective. No current-report totals are calculated. Known stored
credential fields block the preview; two audited report invalidation `token`
fields are revision nonces, not authentication credentials. Separate credential
files/vaults and Collector configuration are never copied or loaded. Inputs must
already be sanitized; this utility is not a general-purpose sanitizer.

Imported files must match the provenance inventory. Modern web/report archive
references use the existing recovery helper's fixed archive folders. Paths,
presence and SHA-256 must agree before backup; duplicate references block.
The preview reports exact safe relative paths of missing/changed files. It does
not decode archive business payloads or promise completeness of historical
usage. Unreferenced files are inventory only, not inferred report data.

All raw copies and SQLite snapshots are temporary and removed before return.
Only JSON/HTML metadata remain, including snapshot digest, integrity, schema and
observed critical row counts. They are not an activatable staging DB. A later
import step must revalidate source/admission and create its own reviewed snapshot;
it cannot treat this preview or a manual flag as import authorization.

## Verification boundary and following slices

```powershell
python tools/ci/run_desktop_tests.py --batch-size 1 --output-dir import-preview-ci --files test_import_preview.py test_prebuild_pilot_contracts.py test_upgrade_524_baseline.py test_integration_candidate.py test_archive_recovery.py
```

The focused suite checks all three historical sources, direct/module and
source-only packaged entry points, repeated preview, committed WAL, whole-source
hash/mtime preservation, effective DB preservation, missing/tampered imported
and referenced files, duplicate names, linked/escaping paths, malformed records,
credentials, active-source change and new-output admission. No customer data or
real Collector/service/printer is used. Hosted Windows CI is separate from Cloud
and from installed Windows UAT.

Separate following work remains: actual installed-build provenance, complete
cache and external-storage inventory, reviewed import/apply/recovery admission,
historical-total comparison UI, and Collector ownership transfer. None of those
are exposed through this preview command. Existing closed Update policy/native
apply, release/signing gates and schema version remain unchanged.
