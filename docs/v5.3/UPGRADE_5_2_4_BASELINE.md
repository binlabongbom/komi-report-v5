# 5.2.4 upgrade baseline: source verified, installed build unverified

This follow-up starts after pre-build candidate
[`af39a5c8`](https://github.com/binlabongbom/komi-report-v5/commit/af39a5c8e54e922fcfb3baf0e68bf1240331904a)
passed [metadata-only Windows CI](https://github.com/binlabongbom/komi-report-v5/actions/runs/47446606024)
with 87 scoped regressions and 16 packaging metadata cases, zero skipped.
It does not alter that branch, runtime/schema, installer, signing or release gates.

## Provenance

Missing a `v5.2.4` tag did not establish missing source. The owner repository's
historical [build record](https://github.com/binlabongbom/komi-report-v5/blob/24c1a501240618db0b836157f6dbc4f95f58985e/work/01a03696-8cdf-7023-b5ce-58c090fd09f1/PROJECT.md)
names source commit
[`6c8c3c35a14c0f95ba34572cc11925640ccfd91f`](https://github.com/binlabongbom/komi-report-v5/commit/6c8c3c35a14c0f95ba34572cc11925640ccfd91f).
Its full tree is `422104230005ece5a43a351616efb96c26ba91eb`, verified independently
through local Git objects and GitHub's commit API. Its version blob is
`fe064dfc20c05c1119427c497a040d2e3045f49d` (`APP_VERSION="5.2.4"`), and migration
blob `40f26327a3d888e3aebc25470035098781cf8b29` declares **schema 19**.
This is a separate starting format from 5.2.12/schema 34 and 5.2.17/schema 35.

The earlier prepared commit `aa8bda3a7d4e4d43ed61611d158d64ac8d43fed8` has a
different full tree. Database, migration, version, configuration, import service,
pricing, daily/subject/raw caches and monthly-history blobs match the recorded
build source exactly. The generator pins the recorded build source, not an
assumed replacement tag or the whole prepared tree.

The build record lists an unsigned Windows artifact, 112805058 bytes, SHA-256
`21267193c13c9bb88448b50000416a75a0d5c166bbf15f0df9be4ed260c9ed5d`, built in
`windows-arm64-vm-preflight` with HOLD/production_go=false. That is historical
documentation, not independently verified artifact bytes or native UAT. No EXE
was downloaded or executed. The inspected GitHub Release list contains no
5.2.4 release; the connector disallows general `/tags` listing. Neither observation
is used to fabricate a release or infer the customer's installed build.

## Actual old storage before calculating totals

The existing pinned-source generator now accepts `--version 5.2.4`. It rechecks
the exact tree and every extracted Python/QSS blob before importing historical
modules in a disposable, discovery-disabled, loopback-guarded Python child.
It executes the old database/device/price/cache/reconciliation/finalization code;
the current 5.3 source never substitutes for the old format.

For 5.2.4, historical `services.import_service.save_import` (the ImportWorker's
post-parse persistence path) saves four synthetic parsed readings and archives
four synthetic inputs. The code uses `<DB parent>/imported/<card name>/` by
default, or the configured `imported_path`; same filenames receive `_1` suffixes.
This fixture covers the default path. A custom/external imported path remains
an installed-acceptance case. Synthetic CSV-shaped input is not claimed to be
a real printer export or evidence for parser compatibility.

Before current reports or calculations, the tool checks old opening/closing/
delta values, schema, independent row counts and each imported file's bytes and
SHA-256. Historical report calculation must also match the independent expected
arithmetic. No safety attestation or ledger result is patched to obtain a pass.

| Bangkok accounting day | Device A | Device B | Total |
| --- | --- | --- | ---: |
| 2026-08-31 | 1000 -> 1005: 5 | 2000 -> 2007: 7 | 12 pages / 12 THB |
| 2026-09-01 | 1005 -> 1008: 3 | 2007 -> 2011: 4 | 7 pages / 7 THB |
| Selected range | 8 | 11 | 19 pages / 19 THB |

Subject counters independently use 50 -> 55 -> 58 and 80 -> 87 -> 91, both with
text ID `007` and different Thai/English names. Other measured operations are
explicit zero. Counts: 2 devices, 4 readings/price snapshots/daily/subject/ledger
rows each, 2 price-history rows and 136 raw counter rows. The four import archive
hashes are recorded separately from the database rows.

## Executable checks on independent copies

```powershell
python tools/acceptance/upgrade_baselines.py generate --version 5.2.4 --output <new-disposable-directory>
python tools/ci/run_desktop_tests.py --batch-size 1 --output-dir <fresh-evidence-directory> --files test_upgrade_524_baseline.py test_integration_candidate.py
```

Four version-specific cases invoke current startup `database.init_db` (19 -> 35),
normal Reports -> Users and selected-period Excel export in Thai/English, and
the Collector's real manual `poll_now` with synthetic readers. Old row/column
hashes and imported bytes must remain equal. UI/Excel show 8 and 11 separately,
with `007` stored as text. Next-day 1008 -> 1010 gives 2; replay stays 2. Reopening
the upgraded database does not add imported readings or frozen ledger rows.
The six integration-plan checks guard inclusion of the new file, not six more
installed-upgrade cases.

The real offline backup/restore CLI is also exercised on a copy: latest marker
10 is backed up at schema 19, a synthetic failed-upgrade marker is written after
schema 35 migration, and restore returns schema 19/marker 10 and original rows.
Two subsequent startup/report reads remain 19 pages/19 THB. Original source DB
and imported files remain unchanged; no installer or executable fixture runs.

**Recovery scope:** the DB recovery helper's `archive_files` covers referenced
modern web/report archives. It returns 0 for this legacy data and does **not**
copy the legacy `imported` directory. The test retains the separate copied
directory and proves restore preserves it. Portable recovery must preserve its
inventory/files separately, including a configured external imported path.
A DB-only backup must not be represented as a complete legacy workspace backup.
This follow-up adds no new production backup mechanism.

## Evidence still required

Source compatibility is established independently of an installer. Matching
the customer's installation still requires authorized About/build identity,
original archive/manifest/checksum and actual bundled Python/SQLite identity.
No customer database is requested or used in this code task; any later authorized
copy must be sanitized and retained separately with its imported/cache inventory.
Same schema alone never establishes shipped runtime or file-layout equivalence.

Installed first launch, real upgrade/rollback and Collector-drain proof remain
open in the Windows acceptance kit. No test here proves a deployed service,
Roaming handoff, physical print, signed package or customer approval. The current
closed Update/native apply state and all pre-build HOLD conditions remain intact.
