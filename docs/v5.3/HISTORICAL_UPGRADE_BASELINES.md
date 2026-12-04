# 5.2.12 / 5.2.17 upgrade data baselines

The separate [5.2.4 baseline](UPGRADE_5_2_4_BASELINE.md) pins its own verified
source/schema 19 and imported-file layout. It does not inherit either baseline
below or establish an installed upgrade. The generator supports all three;
the 5.2.4 report/Collector/offline recovery cases run separately.

Target application code:
[`8bf8d776`](https://github.com/binlabongbom/komi-report-v5/commit/8bf8d776713e514112c1fca09371433435677d8a).
Real Windows acceptance remains governed by the separate
[`6a856c6d` acceptance kit](https://github.com/binlabongbom/komi-report-v5/blob/6a856c6d0be89c1f5315a4e31a8192cf786de3dc/docs/v5.3/WINDOWS_ACCEPTANCE_KIT.md).
This branch adds exact-source synthetic data and focused tests, not an installer,
replacement release, runtime/schema/version change or installed-upgrade result.

## Verified release and source distinction

GitHub Release metadata and tag refs were read on4 December2026. Full pins,
asset IDs, byte sizes and metadata digests are in
`tools/acceptance/upgrade_baseline_catalog.json`.

| Version | Owner-published release | Source tag and edition source |
| --- | --- | --- |
| 5.2.12 | [Release396430261](https://github.com/binlabongbom/komi-report-v5/releases/tag/v5.2.12), immutable, not marked prerelease. Its notes explicitly retain unsigned Windows artifacts and technical HOLD; publication is not production/signing certification | Tag/Offline `2e4d1a51c23ec9656664b28e9352105aa3cdd2bd`; Online `9f678ec4c0dcb090644ece2edc3f3ea3565e384e`. Only a test file differs under `source`; selected runtime Python/QSS bytes match |
| 5.2.17 | [Release449714451](https://github.com/binlabongbom/komi-report-v5/releases/tag/v5.2.17), immutable **prerelease**, named Unsigned UAT. Its notes retain HOLD/production_go=false | Tag/Offline `af5c1f77d77a3d92454a04c26340a963e3e05835`; Online `ac0a144e8e706d9466053ad24db1f6e9c22d4a9e`. The two full commit trees are identical |

Both versions have listed Online/Offline Windows installer assets; neither is
represented by a fabricated substitute here. The selected fixture generator
uses each exact tag/Offline source, rechecking its full Git commit-tree SHA and
every extracted runtime blob. Edition-source equivalence does not establish
equivalent frozen edition configuration, bundled runtime or installer bytes.

Recorded Windows asset SHA-256 values (metadata only, not downloaded bytes):

| Version / edition | SHA-256 |
| --- | --- |
| 5.2.12 Online | `fb017e422432914043ac3ed9ca03edb529f285cec0757cf47e32757b0a9f7fc4` |
| 5.2.12 Offline | `c8ce15c8503ac2f4a95293ae56003980f16ea08ad32052a2ef530b83d1129543` |
| 5.2.17 Online | `3de78288613e458dadeec6c7cbb8e6ced2d6c0e791d3b3fc29ab580d7ccaa278` |
| 5.2.17 Offline | `e1340af900eec8aecd39d956a27cf6bd39c13346e92ed3044f1256b31c5f280e` |

No EXE was downloaded or executed. The connector returned404 for5.2.12's listed
`RELEASE_CONTENTS.json` download, so its bytes were not verified or retried.
The existing source-alignment document and current owner Release notes agree on
the source mapping. Build manifests/verification archives and installed runtime
identity remain separate evidence gaps, not missing-installer claims.

## What the generator does

Run from a checkout containing the pinned Git objects and the locked runtime/test
dependencies. The output's parent must exist; the output itself must be new:

```powershell
python tools/acceptance/upgrade_baselines.py generate --version 5.2.12 --output C:\KomiAcceptance\source-512
python tools/acceptance/upgrade_baselines.py generate --version 5.2.17 --output C:\KomiAcceptance\source-517
```

The generator never fetches refs or executables. If a pinned commit is unavailable
or its tree/blob check fails, it stops before creating a replacement database.
CI uses a full-history source checkout to supply those objects. Source runtime
Python/QSS files are extracted from Git; historical tests, scripts/binaries and
bundled Python/SQLite runtimes are not executed.
Extraction reads raw objects with `git cat-file --batch` and rechecks their Git
blob hashes; it does not rely on archive/checkout text conversion. The same
pinned source bytes must be used on Cloud and Windows.

A fresh Python child rechecks the source bytes, then imports those exact modules
without falling back to current application source. It runs historical
`database.init_db`, `save_reading`, device/price repositories, reconciliation,
Daily/Subject/Raw cache writes and finalization, then reads the result through the
historical report loader. No customer data is an input. All names/hosts are fake;
credentials use an empty in-memory store. The existing CI loopback-only audit
guard is inherited explicitly, with discovery disabled and app/legacy paths
redirected into the disposable workspace.

`data/baseline.sqlite3` and its historical caches are the resulting fixtures.
The native CI artifact retains these two synthetic databases with their metadata
for copying into later data-only rehearsals. They contain only the fixed fake
dataset, not customer data. Preserve the originals and operate independent
copies. Their source-generated label does not satisfy the kit's installed
starting-release provenance gate.
`baseline.json` records exact version/ref/schema, imported module blob SHAs,
original column projections/counts/row hashes, independent expected counters,
dates and the **actual generator Python/SQLite identity**. The internal `_seed`
phase is not an operator entry point. Generation is refused over an existing DB.

SQLite evidence includes version, `sqlite_source_id()` and compile options.
`matches_shipped_sqlite_build=null`, `bundled_runtime_executed=false` and
`installed_upgrade_proven=false` are deliberate. Schema34 for5.2.12 and schema35
for5.2.17 do not prove the DLL/build matches an installer. Both generators run
under the current test interpreter; Cloud and Windows identities are recorded
separately and must not be substituted for the original bundled runtime.

## Independent expected dataset

Two physical synthetic identities occupy different slots. Each has Account Track
ID **`007`**, with distinct Thai/English names. No credential is populated. All
usage is A4 B&W at1 THB/page, with waste0; other measured operation counters are
explicit zero. No absent counter is invented as measured zero.

| Accounting day (Asia/Bangkok) | Device A opening -> closing | Device B opening -> closing | Pages / printer cost |
| --- | --- | --- | ---: |
| 2026-08-31 | 1000 ->1005 | 2000 ->2007 | 12 /12 THB |
| 2026-09-01 | 1005 ->1008 | 2007 ->2011 | 7 /7 THB |
| Selected range | A8 pages | B11 pages | 19 /19 THB |

Subject counters independently use50 ->55 ->58 and80 ->87 ->91. Names and padded
IDs must survive. Legacy saved readings exercise `YYYY/MM/DD` and `DD/MM/YYYY`;
both must retain ISO dates2026-08-31 and2026-09-01 across the month boundary.
The generator checks these arithmetic expectations through old counters/report
code before accepting a fixture; row count alone is insufficient.

Per fixture:

| Table | Expected rows |
| --- | ---: |
| devices | 2 |
| readings / price_snapshot | 4 each |
| price_history | 2 |
| daily_meter_records / daily_subject_records | 4 each |
| daily_raw_counter_records | 136 (17 fields x device/subject x4 device-days) |
| billing_ledger | 4 |

Historical reconciliation evidence supplies the normal billing attestation.
The tool does not insert a forged safe attestation or edit a held ledger to force
the expected charge. Existing first-day subject cost review remains policy;
printer cost19 is not a claim that every user charge is available.

## Before/after and recovery entry points

The focused runner copies the entire synthetic data directory before operating.
The original DB must remain byte-identical. Tests invoke the application's normal
`database.init_db` sub-entry point on the copy:5.2.12 data migrates34 ->35, while
5.2.17's existing35 data is still checked, not assumed compatible.

Every original projected column/row hash must remain equal, including frozen
daily source JSON, prices and ledger rows. Thai/English Reports -> Users and the
ordinary selected-period Excel export are exercised; the workbook is reopened.
UI names, padded text `007`, totals8/11, cost19 and measured zero operations must
agree. These are offscreen source UI results, not installed Windows visual UAT.

The normal manual Collector `poll_now` path then receives a synthetic next-day
read at00:15 Bangkok. Old device closing1008 and subject closing58 must support
the new1010/60 reading: usage2, with exact replay adding no usage. Frozen old
daily/subject/ledger rows remain unchanged.

Recovery tests start from each actual historical schema and data. Existing
`UpdateManager` and its inert maintenance adapter prepare at marker3, retain a
later committed marker10, simulate migration failure/crash and recover. Old row
hashes/schema and the prior version stand-in5.2.12 or5.2.17 must return, while10
remains10. No installer executes. Ordinary `init_db` is correctly denied while
maintenance is applying; the admission-owning synthetic adapter uses the existing
migration primitive, without disabling that writer guard.

```powershell
python tools/ci/run_desktop_tests.py --output-dir historical-baseline-ci --batch-size 1 --files test_historical_upgrade_baselines.py
```

Only12 new cases run: two source versions x Thai/English report paths, two manual
continuations, four failure/crash recoveries and two provenance/fail-closed cases.
This does not repeat the earlier generic upgrade suite against a hand-built
schema. Missing source objects or changed code stop fixture creation.

## Evidence still needed for installed acceptance

The acceptance-kit installed-upgrade rows remain open. Before claiming those rows:

1. Verify actual old installer bytes against the recorded asset identity and
   owner-provided checksum/manifest, plus actual signing/approval status. Do not
   execute an unverified installer merely because a Git tag/version exists.
2. Obtain authorized independent clean5.2.12/5.2.17 installations for both editions
   and relevant standalone/shared modes, with customer-free data generated by
   those binaries. Record package/build/source lineage and frozen edition receipt.
3. Record bundled Python, SQLite version/source ID/compile options and runtime
   loading behavior. Same `user_version` is insufficient for binary equivalence.
4. Verify the independently approved target candidate/version, supported native
   migration/apply/rollback adapter, same-account configuration and latest-after-
   Collector backup/admission evidence. Counts or hashes alone do not prove drain.
5. Run the installed first launch/relaunch, report/Excel and rollback matrix in
   the separate authorized window. Real reboot, deployed handoff and physical
   printing remain the main workstream's gates. No VM or paper is used here.

No installer/build/release, main merge, schema change or customer-data operation
is authorized or performed by this source-fixture work.
