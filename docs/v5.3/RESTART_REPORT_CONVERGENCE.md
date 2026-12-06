# Restart persistence through the report boundary

Baseline app: `5153c925039aff8d75a688a125d0187ffcfa0af8`; prior integrated
CI-only successor: `6dc01f4bf9c6b3fc9937422c9c89815a8c32404d`.
This slice changes tests/CI/docs only. No production defect was reproduced.

The existing `test_registered_boot_scheduler_persists_meter_and_subject_through_midnight_restart_and_retry`
already runs three independent boot-entry processes against a real on-disk
schema35 database: midnight, restart/network delay and seal. It proved Daily,
Subject and ledger-row counts, but did not follow Raw or the user-facing report
worker into another process. The test is strengthened in place, without adding
a duplicate scenario or collector admission override.

The existing synthetic reader now supplies internally consistent paper/operation
counters and explicit fixture historical price evidence. Without a price snapshot
the original fixture correctly held observed 4/5/6 pages rather than billing them;
this was not lost data. Holds/reconciliation and pricing rules are unchanged.
No new credentials or trusted registration/activation provider are introduced.

Independent arithmetic for Bangkok UTC+07:

- 4 December: 100 -> 104 = **4** pages.
- The read starts 23:59 but is observed 5 December 00:01 at 107; later reaches 109.
  On exit, the pending JSON must contain opening104/latest109/delta5 and only
  4 December is finalized. A fresh application reopens that persisted state.
- First boot read fails, retry obtains112 and a later close115. Prior109 ->115 =
  **6** pages; 5 December remains104 ->109 = **5** pages.
- Seal produces three unique postings. Total **4+5+6=15**, never cumulative115.

Two additional fresh report-only processes load the actual Users/Legacy snapshot
workers twice each, using the saved database and schema35. Raw device/subject
totals and daily quantities must be4/5/6, Users15, with unique raw keys, stable
repeated results and unchanged database/cache hashes. These report processes
assert the real `collection_permitted()` remains false and use an empty session
credential store; they never poll or open the OS printer vault.

The existing collector children still use their previously documented synthetic
SID/vault/registration/authority boundary and inert probe/reader. Their fake
admission remains test-only and was not expanded. This is real process/disk
persistence through production collector/report code, not installed Windows
pre-sign-in, power-loss or real printer proof. It does not establish an atomic
transaction across every cache/journal during arbitrary forced termination.

`tools/ci/run_restart_report_contract.py` reuses the fixed-node isolated runner
to select only this existing boot scenario; unrelated native Credential Manager
tests are not selected. Windows validation also runs63 related tests covering
rollover repair, raw history, meter arithmetic, report snapshots and delayed
readiness. Artifacts contain synthetic text only; no DB/WAL/XLSX/key/binary.

Remaining installed gate: authorized Windows task/SID/vault identity before
sign-in, actual reboot/offline retry and end-of-day evidence, approved collector
cutover/writer exclusion, and attributable device readings. No installer build,
service operation, real network/device, schema/default change or production
activation occurs in this slice.
