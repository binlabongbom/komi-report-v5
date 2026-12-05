# Later authorized Windows VM acceptance: coexistence and evidence

**Read-only plan, not execution.** Base contract is
[SIDE_BY_SIDE_CONTRACT.md](SIDE_BY_SIDE_CONTRACT.md); release inputs and exact
public checksum references are in [RELEASE_INPUT_READINESS.md](RELEASE_INPUT_READINESS.md).
No VM, installed application, customer data, service, printer or installer is
accessed in preparing this runbook. All observation slots below remain pending.
Do not copy synthetic values into an installed-lab acceptance record.

## Preconditions and stop conditions

A release owner must separately approve the exact source/CI and future installer
hash, approved public issuer digest, signing/distribution profile and dedicated
disposable VM/account. Keep a hypervisor snapshot under the authorized lab
procedure; use artificial fixtures only, never customer DBs or credentials.
Treat 5.2.12 Online/Offline and 5.2.17 Online/Offline as separate baselines with
actual installer/version evidence. A tag, source fixture, matching schema or
Python runtime FileVersion is insufficient. Keep 5.2.4 blocked until its actual
installed provenance/layout can be established independently.

This candidate has no trusted cutover authority. The new Collector, boot task
and native update remain closed. A disabled/missing new task is expected and is
**not** evidence of working boot collection. No preference, copied owner file,
synthetic receipt or manual task enablement may substitute for the missing gate.

Stop if artifact/hash/version/public trust differ, paths overlap or redirect,
source snapshot changes unexpectedly, keys/identity are borrowed from 5.2,
Setup attempts to stop/uninstall old software, a new writer starts, old/new
writer exclusion cannot be proven, or backup/recovery chronology is missing.
Record HOLD with the reason; do not change policy/UAC/ACL to make a capture green.

## Read-only preflight before any later install

Reuse the existing tools, with private concrete values supplied by the operator:

- `tools/acceptance/installed_evidence.py` and
  `INSTALLED_EVIDENCE_AND_BACKUP.md`: capture installed About/build and approved
  package/executable hashes, configured DB location, WAL-safe disposable copies,
  imported/archive inventory and redacted summaries. No config/vault dump.
  Inventory is not installed-provenance admission; unresolved version stays HOLD.
- `tools/acceptance/collect_windows_readiness.ps1`: **queries** the exact named
  task/optional service, boot metadata, bounded local executable/log hashes.
  It never starts/registers/stops them or reads a DB/vault. Keep actual names,
  paths, SID/account checks and original logs private. Its positive boot criteria
  intentionally remain incomplete for the current closed Collector.
- `tools/acceptance/windows_acceptance.py init --workspace <new-private-evidence-folder> --mode real`
  creates pending evidence, without touching the application. `check` tests
  completeness/arithmetic; even a complete real record returns `accepted=false`
  and requires review. `make-fixture` is a syntax example, not actual evidence.
- Inspect only the two exact uninstall registrations and named task/service
  metadata in the authorized VM. Do not dump all registry/config/environment,
  task arguments, process command lines or Credential Manager. Never execute an
  UninstallString/command collected from a file or low-privilege process.

Expected 5.3 names:
`HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\{2977c0a7-1f44-57cc-92e7-f7412719fb67}_is1`,
program `%LOCALAPPDATA%\Programs\KOMI Report V5.3`, data
`~\KOMI Report V5.3\KOMI_Report_V5_3.db`, links `KOMI Report V5.3` and
`KOMI Report V5.3 Web`, startup `KOMI Report V5.3.cmd` (not created while closed),
task folder `\KOMI Report V5.3\` (disabled export only). No new NT service is
installed by this recipe. Legacy AppId is
`{9C32D937-21A5-4A3A-90AE-F0662E60F24A}`; record actual old version-specific
paths/shortcuts/task/service instead of guessing from that ID or schema.

Keep app About/source/artifact version separate from bundled `pythonw.exe`
FileVersion/SQLite source ID. Hash installers and installed files independently.
Never infer they are the same bytes. Record time with UTC offset and a separately
verified host clock; record Bangkok observation dates separately from UTC instants.

## Install/uninstall sequence for the later lab operator

Use the normal approved installer UI / Windows Apps & Features only after that
separate authorization. No install/uninstall/service-control launcher is provided
by this read-only runbook.

| Step | Expected result | Private evidence required |
| --- | --- | --- |
| Baseline inventory | Actual old edition/version/provenance; old DB/configured location and consistent fixture snapshot/imported/archive inventory known | About/build, installer and installed-file hashes, privacy-redacted version inventory, snapshot/writer state and hashes |
| Install 5.3 alongside old | Exact new default program folder/AppId/group/links; no previous directory reuse, old process stop, old shortcut rewrite, DB adoption or new Collector start | Setup log/hash, before/after exact uninstall entries and paths, process/task/service state, scoped writer evidence |
| Open 5.3 normally | Separate owned DB, own vault namespaces; empty data is not displayed as failed-read zero; old DB untouched by new app | About/UI, configured path privately checked, data/registration separation and source/effective DB inventory |
| Preview/import old **copy** | Verified copy preview and new nonexisting staging destination; source/effective reports unchanged, credentials not copied; imported output inactive | Source fingerprint, provenance status, staged inventory/receipt, repeated-run/no-overwrite result, missing evidence reasons |
| Repeat install / alternate `/DIR` | Refusal before replacing files/stopping a process; existing 5.3 directory is also refused | Setup refusal and program/data/task/service comparison; do not delete a folder to bypass refusal |
| Export/reopen report | UI and real Excel results match fixture scope/date/account, IDs retain zero; no data write or activation | Workbook hash, Office reopen evidence, safe UI selection/screenshot, before/after DB copies |
| Restart / boot | Old approved behavior continues; new Collector still closed, no task/service enabled or duplicate writer | Independent boot/restart timestamps, both app identities/DB locations, disabled new task and logs. Positive pre-sign-in collection remains HOLD |
| Uninstall **5.3 only** | Only its program/shortcuts/uninstall registration removed; old files/registration/tasks/services unaffected; all data/backups/vaults retained | Exact selected product/AppId and native uninstall result, before/after scoped file/registration inventory and old continuity |
| Return to old app | Old fixture totals, imported/archive references, identity and permitted collection still readable; no restore over newer records | Normal UI/Excel and consistent copied DB evidence, old task/service continuity |

Do not require a byte-identical live old DB while its legitimate Collector is
running. Use two distinct checks: (a) running-old coexistence observes continuity
and absence of interference; (b) closed-fixture data integrity compares approved
WAL-consistent snapshots with a separately authorized/proven writer boundary.
A PID/empty spooler/pause acknowledgement is not final commit/drain proof. Do not
stop the old Collector as a side effect of preflight or installation testing.

Old uninstaller behavior toward 5.3 is a separate unresolved native case. Do not
run it without an explicit disposable-lab recovery plan and authorization.

## Numerical and temporal evidence, never invented totals

- Reports/Excel fixture: distinct physical machines A/B using Track `007` have
  **5 and 7 pages**, total **12**. Expect two rows, not 12 in each. Check Excel
  ID cells are text `007`, Thai/English states, Gregorian dates/Arabic digits,
  zero distinct from missing, and no mixing of User/Track/Public or epochs.
- Read-only interval rehearsal: cumulative **1008 at 23:59:58 -> 1010 at
  00:00:10 Asia/Bangkok** means **2** observed pages and replay adds **0**.
  It proves neither a complete daily total nor an invented midnight allocation.
  Missing opening/reset/epoch or ambiguous Public scope must stay insufficient.
- Existing synthetic boot-scheduler oracle covers day deltas **4, 5, 6**, total
  **15**, final cumulative **115**, subject deltas 4/5/6 and no repeated ledger
  rows. These are fixture expectations, never observations of an installed host.
- Recovery fixture oracle: a final retained value **10** after preparing a
  snapshot at **3** must preserve **10** on failure/recovery; if snapshot-after-
  drain cannot be proven, refusal must leave latest data unchanged. Do not perform
  a real restore against a running DB to manufacture this evidence.

Positive boot-before-sign-in, midnight Collector and Roaming measurements require
trusted cutover/exclusion and per-machine registration first. Current source CI
or a disabled-task capture cannot close them. Retain independent event/commit
witnesses, same scope/epoch and final snapshot chronology, not just screenshots.
No genuine print or customer/MFP test is part of this runbook execution; any later
physical print acceptance remains a separately authorized parent lab activity.

## Rollback and review

Before cutover, retain the separate 5.3 evidence/data, close it normally and
continue the unchanged old application. A read-only preview needs no DB restore.
After any future new writer commits, preserve those new records and fence both
owners before reconciliation: never overwrite them with the old snapshot.
Missing writer/restore proof means HOLD, not a fallback restore.

Every installed case needs observed-at with offset, exact source/artifact hashes,
private original evidence hash, baseline/version/edition, pass/hold reason and
reviewer. Record `not_run`/`blocked` while evidence is absent. The case cannot be
accepted by filling JSON booleans or copying a synthetic record. Final release,
build, cutover and customer approval remain separate owner decisions.
