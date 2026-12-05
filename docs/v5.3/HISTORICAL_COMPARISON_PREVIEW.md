# Historical comparison preview

This slice starts at `ee55f9c9247c6b393e38238a60f2d92e431294e0`.
It extends the existing [verified-copy preview](DATA_IMPORT_PREVIEW.md) through
its existing recovery CLI. It does not wire the live Settings/menu, activate a
DB, amend a report, start a Collector, or provide apply. Inputs are disposable,
already sanitized, catalogued source fixtures for 5.2.4, 5.2.12 and 5.2.17.
Actual installed-copy provenance remains unimplemented and is rejected.

## Use

Use the locked interpreter in a source checkout or reviewed source-only payload:

```powershell
python source/tools/db_recovery.py history-preview --source-root C:\KomiLab\source-copy --database data/baseline.sqlite3 --provenance baseline.json --output C:\KomiLab\history-001 --sanitized-copy --slot 0 --serial FIXTURE-0 --start-day 2026-08-31 --end-day 2026-09-01 --kind track --subject-id 007
```

The output parent must exist and output must be new and outside input. Dates are
inclusive Bangkok calendar dates; offset-aware recorded times are required.
Select exactly one slot, captured printer serial, kind and exact account ID.
Kinds are `device` (omit account ID), `user`, `track`, `account`, `public`.
Zero padding is significant: `007` and `7` remain different. Selection is bounded
to 366 dates. This adapter compares only each kind's canonical total counter;
it does not sum colour/BW/copy/print breakdowns or calculate money.

Open `history.html` locally, alongside `history.json` (row evidence) and the
existing `preview.html/json` (inventory/provenance/snapshot). Exit 0 means the
preview completed, including rows marked insufficient. Exit 2 means blocked
copy/admission; computed rows are discarded. Read row statuses, not only exit 0.
No output is a billing approval, full-day total, period total or import authority.

| Row label | Meaning |
| --- | --- |
| ตรงแล้ว / matched | Retained interval calculation equals the available old projection. |
| คำนวณใหม่ได้ / recomputable | Retained interval can be calculated and differs from old projection, or old value is unavailable. No repair is applied. |
| ข้อมูลไม่พอ / insufficient | Scope, endpoints, identity, time, reset/review or evidence is unresolved. New value is null, never an invented zero. |

A genuine unchanged zero counter interval calculates zero. Missing counters,
first cumulative samples, decreasing counters, reset/review flags, conflicting
aliases, missing historical identity, naive timestamps and anchors outside the
selection cannot confirm usage. An intentional ledger reversal stays held.
An ambiguous name stays unresolved; no current device/account name is substituted.

## Reused paths and evidence boundary

The existing preview performs inventory, credential rejection, stable binary
source copies, WAL-aware SQLite backup and scratch cleanup. A built-in internal
callback reads only that verified snapshot under `mode=ro`/`query_only`; its hash
is checked after inspection. No CLI-provided callback/module/path is executed.
Existing report detail archive verification and effective revision precedence
are reused. Device old quantities use `monthly_history._load_ledger_days` under
`report_read_database(snapshot)`; this context restores without changing the
effective DB or report caches. Subject old quantities use the exact captured
kind/ID's effective saved projection.

New quantities use retained canonical opening/closing endpoints, never saved
`delta_value`, mutable device summary delta, current SNMP/Web meters, inferred
names, unrelated kinds or another printer. After independent scope/reset/time
checks, the existing parser's `compute_diff` handles the bounded total pair.
Its account-name joining and missing/reset defaults are not used. Multiple
identical aliases collapse; conflicting endpoint/time pairs hold. A carried
opening uses the actual previous captured closing timestamp. If that timestamp
falls outside the requested dates, the row holds instead of claiming a full day.
The current record's own timestamps must also be valid; an anchor cannot repair
malformed evidence. Initial cumulative readings never become added usage.

Each JSON row identifies old ledger/projection evidence and endpoint table,
row ID, origin, source reference and SHA-256 of the canonical row. Successful
rows include actual observed interval and endpoints. The snapshot digest ties
these references to the verified copy. These hashes bind retained evidence;
they do not authenticate a physical printer, installed build or original export.
The synthetic imported CSVs are toy persistence fixtures, not real export parser
UAT. Ambiguous imported filenames are not guessed or reparsed into counts.

`--epoch` does not select or bypass an epoch: the reviewed epoch-journal adapter
is not implemented. Explicit epoch selection, declared epoch metadata or an
epoch journal for the selected slot holds the row. No cross-epoch result is
confirmed. Each row is a retained observed interval, not a reconstructed full
calendar day; there is no automatic interval sum, full-period proof or money.

## Installed 5.2.4 preparation

[Blank metadata request](templates/installed-524-evidence-request.json) is a
read-only checklist for an administrator's later authorized preparation. It is
intentionally not an accepted provenance record. Filling in About/version or
schema cannot admit data, authenticate origin or prove Collector drain.

Before any future installed-copy adapter is reviewed, collect approved build or
package evidence and About evidence, exact source/module provenance if available,
offset-aware copy timestamps, final successful Collector commit and stop evidence,
and a sanitized DB/WAL/imported/referenced-archive inventory with SHA-256. A
qualified operator must prepare a consistent authorized copy; this slice does
not contact an installed machine or prescribe stopping its services. Missing
artifacts remain gaps, and there is no replacement installer or guessed version.
Do not put credentials, host addresses or customer records in this template or
shared evidence. It is not a sanitizer or permission to collect real data.

## Validation and remaining integration

```powershell
python tools/ci/run_desktop_tests.py --batch-size 1 --output-dir history-preview-ci --files test_history_preview.py test_import_preview.py test_prebuild_pilot_contracts.py test_upgrade_524_baseline.py test_integration_candidate.py test_archive_recovery.py
```

Tests exercise the real operator command on all three pinned old-source
fixtures, repeated preview, wrong old ledger projection (9 versus retained 5),
endpoints-only evidence, no evidence/current meter isolation, independent
User/Track/Public/account/serial/zero-padded IDs, alias replay/conflicts,
reset/missing/time/epoch holds, source/current-report preservation, and direct
source-only payload layout. No installer is built or run. Cloud, hosted Windows
CI and installed Windows acceptance are separate evidence categories.

Remaining work: actual installed-copy provenance, original-export/event adapter
where mapping is provable, reviewed epoch journal integration, interactive live
menu integration, reviewed apply/recovery and Collector handoff. Closed Update,
release/signing gates, DB schema and live Settings are unchanged.
