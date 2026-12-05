# Legacy/Public account evidence intersection

Starting app: `79e41f2431d4ee132ddb39b1c08a4c73ae3d488d`.
Synthetic data only; no customer snapshot, device/VM access, installer/build,
signing, activation, update/provisioning change, schema change or release.

## Missing intersection and bounded defect

Existing coverage was reviewed first:

- `test_legacy_user_identity.py`: same-slot `007`, replaced printer, exact 5/7
  Legacy Qt and Excel columns; placeholder/real-name combinations.
- `test_report_subject_names.py`: missing/numeric names, different slots,
  physical printer and subject-kind scope; real-name preservation.
- `test_report_public_users.py` / `test_report_public_snapshot.py`: unattributed
  printer display group, overlapping named history, zero/missing operation flags.
- `test_public_user_checkbox.py`: native table toggle and unavailable Public cost.
- `test_report_wal_account_evidence.py`: committed WAL export and inconsistent
  zero subject versus positive raw counter cannot acquire a printer charge.
- Profiler `test_attribution_diagnostics.py`: explicit disabled auth/track modes
  versus missing metadata or enabled-but-empty user directory.

These did not compare the exact physical cost cell in the full Qt/selected-Excel
path for a real zero-use account named **Public User**, an unattributed positive
printer and unnamed `007` subjects together, with/without trustworthy baselines.
Summing cells with `value or 0` would hide a blank versus known-zero disagreement.

The new test reproduced a display defect: when the real zero-use account had
matching prior-day baseline and complete zero operation counters, Qt showed
`0.00` but its own historical printer column in Excel was blank (`None`). The
export's per-account cost list was never populated for complete zero usage.
Missing-baseline cases already refused costs correctly and require no loosening.

The runtime fix adds two lines in `_write_user_sheet`: append zero only for a
complete zero local account with actual raw subject evidence. Existing `complete`
checks retain subject/raw review, operation, identity and total consistency.
No subject evidence remains blank; incomplete/reset/missing-baseline records
remain unavailable. This is not a rule that every account called Public User is
free: real named accounts still require their own matching historical evidence.

## Executable scenario and independent expectations

`test_legacy_public_intersection.py` runs eight combinations: Thai/English,
second `007` is a User/Account, and trusted prior-day closes present/absent.
It uses actual daily/subject/raw stores, real device reconciliation, report
snapshot readers, native offscreen Qt Users/Legacy tables and
`export_report_selection`, not injected prepared presentation rows.

- Synthetic old physical printer has subject-only historical evidence, a real
  user `007` named Public User, 06:00-07:00, delta zero. No old printer ledger is
  invented. The slot's new physical printer has its own 08:00-09:00 opening/close,
  100 to 111, with no subject counters. Both scope names/serials are frozen.
- Two other devices each have `007`, names empty/numeric, 100 to 105 and 100 to
  107. They remain two rows, **5 and 7**, never duplicated as 12. User/Account
  types cannot borrow each other's name or counters. Excel IDs remain text `007`.
- All 23 new pages are A4 color, two THB/page, zero waste: device amount
  **46 THB**. Matching named subject amounts are **10/14 THB**, not 46.
- Positive unattributed **11 pages / 22 THB** stay a printer charge. Optional
  virtual Public display shows 11 and unavailable cost, never a named/public
  billable login. Export retains its existing policy excluding this virtual row.
- With verified subject closes, the real zero account's own UI/Excel cost is
  **0.00 / numeric 0**. Without those closes all three named costs stay
  **unavailable / blank with Review**, despite visible measured 0/5/7 quantities.
- Repeated snapshots agree. Legacy body cells agree with Excel. Source main DB,
  WAL and working cache bytes are unchanged after previews, toggles and export;
  shared-memory lock bookkeeping is excluded from hashes. Only the explicitly
  requested workbook is created. The unchanged checkpointed main file plus
  nonempty WAL proves the readers used committed WAL evidence in this fixture.

This does not prove physical replacement/cutover. Existing live ledger identity
conflict guards still hold an unreviewed replacement; the fixture deliberately
does not assert that historical subject-only data grants a replacement approval.
Nor does a `PUBLIC_FALLBACK` Web session prove Public User Access permissions or
Print without Authentication settings. Those flags are not reconstructed here.

## Red/green and validation commands

Before the fix: eight exact-cell cases, **4 passed / 4 failed** solely because
verified zero was `None` in Excel. After the fix: **8/8 passed**. The earlier
fixture-development failures (missing devices, reconciliation or first-observation
baselines) are not reported as product regressions.

```sh
TMPDIR=/workspace/scratch source/.venv/bin/python tools/ci/run_desktop_tests.py --batch-size 1 --output-dir /workspace/scratch/legacy-public-validation --files test_legacy_public_intersection.py test_report_wal_account_evidence.py test_public_user_checkbox.py test_report_public_users.py test_report_public_snapshot.py test_legacy_user_identity.py test_report_subject_names.py test_report_subject_breakdown.py test_report_excel_export.py test_users_report_views.py test_meter_pipeline_audit.py test_report_export_job.py
source/.venv/bin/python -B -m unittest discover -s tests/acceptance -v
```

The validation-only Windows workflow requires exactly **128** related cases,
root acceptance, unchanged runtime outside the two-line exporter change, schema
35 and closed collector/update/authority defaults. The future full-suite inventory
includes the eight cases; that is not a claim that the full suite was rerun.
Consult the exact run's result for Windows counts and skips.

## Evidence still required from the original authorized installed snapshot

The synthetic proof resolves the known-zero display inconsistency and protects
against cross-slot/physical/kind attribution. It cannot decide the original
customer's name or Public billing disagreement without original evidence.
An authorized administrator must prepare evidence through the existing backup/
inventory workflow, privately, without posting database contents or identifiers:

1. Installed app build/version provenance, configured source DB location and
   schema separately. Preserve an untouched original. Create a consistent
   SQLite Backup API snapshot with its manifest/source fingerprint. Copying the
   main file alone while committed WAL is present is insufficient. If collecting
   a crash set instead, DB/WAL must be one coordinated set with collection times
   and documented writer state; do not attach an arbitrary WAL from another DB.
2. Selected period/timezone and original per-day device and subject records:
   physical identity, slot, exact kind/leading-zero ID, observed name source/time,
   opening and closing counters, success/error/missing-baseline/reset flags and
   timestamps. Include source JSON/raw files and referenced imported/archive
   inventory with hashes. Redaction must preserve consistent identity joins.
3. Evidence binding those observations to the same historical device/epoch,
   replacement/reset/cutover boundaries and any held/pending intervals. Neither
   today's serial/settings nor today's cumulative meter supplies an old baseline.
4. Effective historical rates/category mapping, waste adjustment, ledger posting/
   hold/reversal state and requested UI/Excel range/locale, so monetary expectations
   can be calculated independently. Explicit zero must remain distinct from absent
   category/counter evidence.
5. Timestamped original Auth/Track counter responses and attribution diagnostics;
   for Public User Access versus Print without Authentication disagreement,
   historical setting evidence from that same interval and parser response shape.
   A current settings screenshot, a successful Public session, an empty directory
   or device total alone cannot prove which account owned historical pages.

If these witnesses are absent or ambiguous, preserve the device delta and mark
account attribution incomplete. Do not manufacture a name, zero charge or epoch,
replay current settings over history, apply reconciliation, or activate collection.
