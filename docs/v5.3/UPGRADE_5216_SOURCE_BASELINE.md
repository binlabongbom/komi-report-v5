# 5.2.16: distinct source compatibility target

Base app: `625b2f6096d4c7a7941b43629bbde7ec6909b5f8`.
5.2.4, 5.2.12 and 5.2.17 remain separate unchanged catalogue entries and test
parameters. This adds 5.2.16, not an alias for another release/schema.

## Provenance established

The operator's installed version/Online Registration label is a compatibility
request, not proof of the installed executable's source or data layout. No real
machine, records, package or credential was accessed here.

The owner-repository version-change source is
[`4b13023d6dda3ec82386b5a3dd26b45b33f7944e`](https://github.com/binlabongbom/komi-report-v5/commit/4b13023d6dda3ec82386b5a3dd26b45b33f7944e),
"Preserve account counters and expose partial user reads in 5.2.16".
It is reachable in an owner-repository history outside the current main-line
version history. Do not substitute the 5.2.15 branch tip, which declares 5.2.15.

| Evidence | Exact value |
| --- | --- |
| Source tree | `ec4f127ef5c6694c37fa2db8b697b0c62696a6c8` |
| `source/komi_version.py` blob | `1672562af2d65c28553abef13f796fceee7328e0` |
| Runtime version declaration | `APP_VERSION = "5.2.16"` |
| `source/migrations.py` blob | `593e999bf022d471801e7a6faf23d2480b634791` |
| Source schema declaration | `CURRENT_SCHEMA_VERSION = 35` |
| Last migration | `35 / add_explicit_device_web_protocol` |

The schema is read from these exact source bytes and then observed in the
source-generated SQLite fixture. It is not inferred from the version label or
from matching 5.2.17. Every extracted runtime file is Git-blob checked before
execution; the child verifies both version and schema and records the actually
loaded module hashes. Only the current isolated test interpreter executes the
old source; no historical executable or bundled SQLite is launched.

No named 5.2.16 tag/release was found in the inspected seven tags, six release
records and 65 head refs. The source commit is unsigned. No installer checksum,
package/source join, shipped Python/SQLite equivalence, edition equivalence or
installed build match is claimed. No installer assets were invented or copied
from 5.2.17. This is exact-source fixture provenance only.

Cloud Git fetch returned CONNECT 503 once and was not retried. Public commit,
tree and missing source blob bytes were obtained through the authorized GitHub
connector and independently matched to their Git object SHA before local use.
No replacement commit identity, graft, TLS override, VPN change or executable
transfer was used. Windows checkout fetches all repository source history and
must find the exact object/tree; absence fails rather than selecting another ref.

## Reused executable path and independent expectations

`tools/acceptance/upgrade_baselines.py generate --version 5.2.16 --output <new>`
uses the existing generator. The disposable fixture has an empty in-memory
credential store and synthetic `.invalid` devices, Thai/English names, four
imported originals, four raw daily snapshots/ledger rows and ID text `007`.
The same source post-parse `save_import`, counter caches and ledger finalization
create the data before current-version migration/recovery/report code is used.

Expected independent arithmetic: machine A days **5 + 3 = 8**, machine B days
**7 + 4 = 11**, total **19** pages. At fixture THB 1/page and zero waste, immutable
ledger amounts are **500, 300, 700, 400 satang**; an independent `Decimal` oracle
sums to **THB 19.00** and agrees with report and Excel amounts. These simple
fixture prices do not claim exhaustive fractional-rate or installed billing UAT.
On the first day the two `007` accounts remain **5 and 7**, not 12 on both rows;
for the two-day range they remain **8 and 11**, with text leading zeros retained.

Existing test parameterizations now include 5.2.16 for:

- Normal app DB-init/migration on an owned disposable copy, Thai/English report
  UI/Excel, replay and failed/interrupted inert-adapter rollback retaining latest
  10 rather than an older 3. The same app schema source remains version 35.
- Read-only preview and inactive staging through `db_recovery.py` public CLI,
  source fingerprints, referenced files, repeat/no-overwrite and repeated recovery.
  Active/source DBs and all retained rows/files remain unchanged; no activation.
- Historical comparison and read-only installed-evidence inventory/capture.
  Missing or ambiguous imported evidence stays explicit, not reconstructed.
- Independent Decimal/ledger cents and reopened Excel totals, text `007` and
  cross-machine separation. Existing old-version cases remain included.

Three additional negative cases give 5.2.16 the same schema 35 as 5.2.17 but swap
its declared version, source ref or version-module blob. Actual preview CLI must
refuse each before report/import, leaving source/effective DB hashes unchanged.
Declaring 5.2.16 in the read-only evidence kit remains an unverified claim;
latest-data preservation and all trust/admission gates stay mandatory.

The validation-only Windows workflow runs 12 relevant files in data (233 cases)
and UI/reconciliation (169 cases) groups, root acceptance and closed-default/source
guards. Its final job requires all 402 exact-head cases without omissions/replays. The full integration plan is also
updated from actual collection; its new inventory is not itself a full-suite run.
See run evidence for actual pass/skip counts; source fixtures are not installed UAT.

## Still needed for the actual installed 5.2.16 Online build

The authorized operator/release owner must retain privately:

1. Exact About/build/edition and scoped uninstall registration evidence, executable
   and original package hashes, signing status and owner build/source manifest.
   Neither DisplayVersion, filename nor bundled `pythonw.exe` version is enough.
2. The authenticated join to this or another exact source commit; if different,
   catalogue and fixture provenance must be reviewed separately, never relabelled.
3. Configured data location (without config/vault dump), consistent WAL-safe copy,
   imported/archive inventory and references, final writer/drain chronology and
   separate runtime/SQLite identity. No real capture is performed by this task.
4. Later authorized side-by-side installed upgrade/reopen/recovery and genuine
   Office/Collector acceptance. This patch does not admit installed data, enroll
   registration/authority, activate Collector/native update, or authorize build,
   release, customer delivery or a real machine action.
