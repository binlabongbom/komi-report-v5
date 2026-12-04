# Recovery and Legacy Users regression evidence

Base: `cca1882c8cdda7e66704a16e62b0d7d877b376bf`, from
`codex/komi-v5.3-foundation`. Test branch:
`codex/komi-v5.3-recovery-legacy-fixes`.

## Recovery

Commit `50661e698fadd3e74843e4df9f5bff0fffd7b540` starts from the
Library draft `KOMI-V53-rollback-meter-draft.patch` and adds an explicit
post-admission backup journal check. Missing or mismatched
`backup_admission_id` stops recovery before either program or database
replacement. This includes pending journals created by older versions.

Tests drive `UpdateManager.apply()` and `recover()` with an inert maintenance
adapter. Synthetic Collector readings are committed through
`RawCounterHistoryStore`: the prepared backup has 3 pages; the final Collector
commit advances to 10 before admission. Failed apply and interrupted apply
followed by a new manager's recovery both retain 10. Old applying and
recovery-required journals with missing or wrong proof retain the live DB
hash and 10 pages, and leave recovery pending. Database schema definitions and
schema version are asserted unchanged by the update test fixture.

The updater still requires a platform maintenance adapter. These tests do
not establish production installer, external-writer exclusion, or native
deployment readiness; the desktop does not provide native apply.

## Legacy Users

Commit `2aa9424ab4aecb8db4fc1b6e3144a9bd4691c696` shares the physical printer
key with Excel and applies Excel's existing subject name resolution to the
Legacy screen. Device identity is part of every user cell key, even when the
same slot and subject ID are reused. A numerical placeholder is displayed as
the original text ID, including leading zeroes.

`test_legacy_user_identity.py` drives synthetic readings for two serials in
slot 0 with subject ID `007`, then uses `load_report_snapshot`, selects the
Legacy Users tab in `CloudReportsWidget`, and runs `export_report_selection`.
The produced workbook is reopened with openpyxl and compared with the
displayed cells. Both direct and prepared rendering paths show 5 and 7 pages
under their respective printer columns, without any duplicated 12-page cell.
The cases cover numeric placeholders, different real names, and a shared real
name. Shared real names retain the existing grouped presentation while each
printer's amount stays separate. All six cases failed against the old screen
implementation before this fix.

## Validation

On the Cloud Linux environment:

- Recovery and startup selection: 102 passed, 2 Windows-only skipped.
- Report selection: 104 passed.
- Combined selection using the repository's isolated desktop test runner:
  208 collected in 15 files, 206 passed, 2 Windows-only skipped, no failures
  or errors, across 26 fresh processes.
- Runtime undefined-name/unused-import lint and `git diff --check`: passed.

The dedicated `V5.3 recovery and Legacy regression` workflow runs the same
15 files on GitHub-hosted Windows, using one test per fresh process and the
existing hash-locked dependencies. Its artifacts include collection, batch
logs, JUnit, and `results.json`. The workflow has only a regression job and
uploads test evidence. Check its actual run result before claiming Windows
validation. No printer or external VM is used by these new tests.
