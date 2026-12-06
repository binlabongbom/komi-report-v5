# Windows acceptance kit: dry run and future installed acceptance

Application source baseline:
[`8bf8d776713e514112c1fca09371433435677d8a`](https://github.com/binlabongbom/komi-report-v5/commit/8bf8d776713e514112c1fca09371433435677d8a).
[Windows regression 47409278038](https://github.com/binlabongbom/komi-report-v5/actions/runs/47409278038)
completed with 737 passed / 1 skipped across 738 cases. That is hosted synthetic,
loopback and offscreen evidence, not an installed upgrade, reboot, deployed
two-host handoff or physical print result.

Latest validated application source: `2226b08cef1c06896a124b200231e24f217eeedb`.
[Windows execution run 47635776849](https://github.com/binlabongbom/komi-report-v5/actions/runs/47635776849)
passed all execution jobs: 3701 desktop passed / 1 Linux-only skip, 29 passed
subtests, 22 Web tests, 91 root acceptance and 16 metadata contracts. Its final
aggregation job failed from a CI shell syntax error; that run remains failed.
[Evidence-only verifier 47638337223](https://github.com/binlabongbom/komi-report-v5/actions/runs/47638337223)
successfully checked the exact original artifacts and all 3702 desktop case IDs
without rerunning tests. The original failure and controlled red reproduction
are retained in [the investigation handoff](SETTINGS_UI_PASS2.md). The offline
reconciliation addition below does not change application runtime and has only
the scoped Cloud checks recorded below; these earlier Windows counts must not
be presented as testing that addition.

Previous full-suite application source:
`5e4f76c87338514bdfbca9a0a0b0b84ae0a5b105`.
[Exact-source Windows integration 47615766213](https://github.com/binlabongbom/komi-report-v5/actions/runs/47615766213)
completed successfully at CI-only revision
`d2eef72390866093e7a4dcc9ad4b64692a1eeb2e`: 3624 desktop passed / 1 Linux-only
CLI skip, 29 passed subtests, 22 Web tests plus TypeScript, 91 root acceptance
and 16 metadata contracts. Completeness verifies all 3625 cases across 310
desktop files, each included exactly once, with the five existing release/build
assembly files explicitly excluded. All partitions check out that same app SHA;
the sole skip is the unsupported-Linux CLI case documented below. These results
include the Windows path fix, Settings coverage guard and next-launch boundary
cases. They do not establish activation-time freshness or installed acceptance.

The original baseline above and the following full result are historical.
Previous full-suite application source: `cbd169939326d933618633134863081661867939`.
[Exact-source Windows integration
47606325703](https://github.com/binlabongbom/komi-report-v5/actions/runs/47606325703)
completed successfully at CI-only revision
`3f941f58d1028f9b3b1da0528b4d9773eb90a91f`: 3580 desktop passed / 1 Linux-only
CLI skip, 29 passed subtests, 22 Web tests plus TypeScript, 91 root acceptance
and 16 metadata contracts. Completeness verifies 3581 cases across all 306
desktop files. All partitions check out the application source above. The sole
skip tests an unsupported-Linux CLI path; Windows uses SID/vault checks.
This source preserves the incomplete-category Excel fix at `fc9f410b` and
its [previous full integration 47602250469](https://github.com/binlabongbom/komi-report-v5/actions/runs/47602250469)
(3579 desktop passed / 1 skip), plus the Users request-local name-index
performance change and evidence notes at `60e47129`.
Preflight still reports HOLD with `installer_built=false`, `production_go=false`,
`native_installed_uat_proven=false`. These hosted results are separate from this
unexecuted native evidence sheet. No installer or runtime is started by preparing
these notes.

This kit adds documentation and offline evidence tooling. It does not change
application code/schema/version, build an installer, register/start/stop a task
or service, launch KOMI, access a vault, connect to a printer, operate a VM, or
perform an update/restore. Its fixture creator writes only a new disposable
workspace. No real acceptance was performed while preparing this kit.

## Preconditions and evidence ownership

An installed acceptance window is a separate main-workstream decision. Before
using the real checklist, its operator must supply an approved lab candidate,
candidate program/package hashes and source mapping, a rollback owner, and
independent customer-free starting fixtures from exact 5.2.4, 5.2.12 and 5.2.17
releases. Use both standalone and enrolled/shared modes for 5.2.12/5.2.17;
verify 5.2.4's actual starting mode before defining its applicable mode rows.
Do not relabel the minimal synthetic v7 fixture as either installed release.

The separate [5.2.4 source baseline](UPGRADE_5_2_4_BASELINE.md) verifies old source
at schema 19, not a customer's installed build. The new mandatory
`upgrade_5_2_4` case also requires imported-file inventory and meter-baseline
preservation. Existing 14-case records remain incomplete for this expanded
15-case checklist; no old acceptance is silently reused.

At the baseline, `source/komi_version.py` still identifies 5.2.18 and the
existing version gates retain the 5.2 line. This kit does not resolve or bypass
that separate 5.3 build-identity gate. An executable's FileVersion (possibly the
Python runtime's version) is not proof of KOMI's About version or package source.
Record all three independently before an installed acceptance decision.

Only use disposable sanitized copies in this kit's database inspector. Create
a consistent snapshot with the existing SQLite backup procedure; copying only
the main file of an active WAL database can omit committed readings. Sanitize
the copy privately. Neither a command-line assertion nor a marker proves that
sanitization or starting-version provenance was performed.

Keep original screenshots, logs, account mappings and physical printer evidence
in an approved private evidence location. Published material contains opaque
aliases, timestamps, counts and hashes only. Never commit databases, raw task
XML, principal identifiers, task arguments, credentials, network addresses,
printer names, account names or customer details. Map stable A/B account aliases
privately and never relabel an account to evade its daily print limit.

## Offline operator entry points

Run from the repository root with an available Python runtime. These examples
create a new evidence directory, not the installed application's data directory:

```powershell
python tools/acceptance/windows_acceptance.py init --workspace C:\KomiAcceptance\dry-001 --mode dry_run
python tools/acceptance/windows_acceptance.py make-fixture --workspace C:\KomiAcceptance\dry-001
python tools/acceptance/windows_acceptance.py inspect-fixture --workspace C:\KomiAcceptance\dry-001 --database C:\KomiAcceptance\dry-001\data\synthetic-v7.sqlite3 --source-release synthetic-v7 --sanitized-copy --output C:\KomiAcceptance\dry-001\counts.json
python tools/acceptance/windows_acceptance.py check --record C:\KomiAcceptance\dry-001\simulated-record.json --output C:\KomiAcceptance\dry-001\dry-result.json
```

Expected: one daily, one subject and one ledger row; schema user_version 7;
absent optional tables are `null`, not zero. `source_release_proven=false` and
`accepted=false`. The example record has 15 complete synthetic cases and returns
`dry_run_complete`, exit 0. This tests the kit, not KOMI's functional behavior.

Checking the untouched `record.json` instead returns `blocked`, exit 2: its
required fields are deliberately empty. Existing outputs/workspaces are never
overwritten. JSON with duplicate or unknown fields, naive timestamps, missing
checks or arithmetic contradictions is blocked. Errors use static codes and do
not echo private input, paths or SQL error text.

For a future real record, initialize a separate new workspace with `--mode real`.
Place only closed sanitized backup copies under its `data` directory, then use
`inspect-fixture` with declared `--source-release 5.2.4`, `5.2.12` or `5.2.17` and
`--sanitized-copy`. The inspector never imports KOMI or runs a migration. It
reads a bounded local regular file with SQLite read-only/immutable mode, first
rejecting WAL/SHM/journal sidecars, symlinks, hard links and paths outside the
workspace. It exports only a SHA-256, schema number, integrity boolean and
whitelisted table counts. Missing required tables produce an incomplete capture
and exit 2. Counts alone cannot prove that IDs, prices, row contents or totals
survived; retain separate semantic UI/Excel evidence.

Complete `record.json` from real observations. `checks` are operator attestations,
not discoveries made by the checker. Each case needs `state=recorded`,
`origin=operator`, an offset-aware `observed_at`, a private original artifact's
64-character lowercase SHA-256, every named check set to JSON `true`, and the
case's measurements. `make-fixture` supplies a **synthetic-only syntax example**;
do not copy its observations into real evidence. Real records require captures
after the baseline CI and reject future-dated captures/events. External host
clock synchronization must be verified privately; clock disagreement is a block.

The checker tests completeness, chronology, quotas and the prescribed arithmetic.
It does not open or authenticate the referenced original artifacts. A complete
real record returns `review_required`, exit 0, **always `accepted=false`**. A human
reviewer must inspect original evidence and authorize acceptance separately.
Missing evidence never closes a gate, and changing only `mode` cannot promote a
synthetic record. Exit 0 means the named tool operation completed, not product
acceptance. Preserve the JSON status, not just the process exit code.

## Offline witness reconciliation supplement

Inventory before this addition: `windows_acceptance.py check` already covers
the 15 cases, numerical handoff/replay, Bangkok day quotas and strict
boot/commit/Sign-in order. `collect_windows_readiness.ps1` captures metadata,
not print outcomes or a durable commit. `meter_pilot_matrix.py` creates planned
tokens, not observations, and its older 50-page plan is **not authorization**.
The same-DB and manual Exit sheets below already specify private source capture.
The missing executable part was joining job tokens/scope and explicit rejects,
and comparing independently captured durable records across reboot/replay.
The supplement reuses the existing CLI, bounded JSON reader, timestamp parser,
new-output-only writer and acceptance boundary; it never replaces the 15-case
record or its physical page cap.

First run the leak-free syntax example, from a normal local Python shell:

```powershell
python tools/acceptance/windows_acceptance.py reconcile --record docs/v5.3/templates/reconciliation-synthetic.json --output C:\KomiAcceptance\dry-001\reconciliation.json
```

Expected: `review_required`, exit 0; one `correlated_job_for_review`, one
`correlated_reboot_for_review`, one `correlated_handoff_for_review`.
Every witness is marked `origin=synthetic`. The three examples are separate
syntax demonstrations, **not three claims about the same printed observation**.
All results keep `accepted=false`, `five_day_count_eligible=false` and
`five_day_count=0`. A repeated output path fails instead of overwriting; a new
output for the same annotation has identical bytes. The canonical
`annotation_sha256` fingerprints the parsed annotation, not the referenced
artifacts, a raw file's whitespace, or the installed binary.

For an authorized real window, prepare a separate private annotated JSON from
the existing evidence sheet. Keep `mode=real`, exact reviewed
`application_source_sha`, and `origin=operator` on **each** referenced witness;
never relabel synthetic values. Empty `jobs`, `reboots` or `handoffs` lists leave
that category unassessed; this supplement is not a campaign completeness check.
Use the example's object shape, replacing all evidence from originals; omit or
use `null` for unavailable witnesses/measurements. Do not fill missing identifiers
from the expected account, inferred document title, filename or today's printer
settings. An alias/token in an annotation is the reviewer's mapping to a real
source; it is not something this tool discovers in a log. Retain the mapping and
originals privately. No protected log access, privilege change, host connection,
SQL read, artifact opening, commands from evidence or runtime start occurs here.

Each witness needs its original artifact's SHA-256, offset-aware `at`, measured
clock `uncertainty_ms`, and the exact same opaque device/account/type/epoch
scope and job/observation token. Only Account Track is assessed here; Public,
User and unknown epochs are not substituted. Unavailable clock bounds remain
unknown. UTC and Bangkok timestamps are normalized in output; interval ordering
uses the latest possible earlier event and earliest possible later event.

| Input from actual originals | Result / operator action |
| --- | --- |
| One-page job: queue acceptance, matching printer-completed token and observed paper token; exclusive opening/closing account **Print** and device +1, Public and other accounts +0; matching selected report and Excel +1 | `correlated_job_for_review` — หลักฐานที่บันทึกสอดคล้องกัน ให้ผู้ตรวจเทียบต้นฉบับ / annotations correlate; inspect originals. A physical-only match with missing report/Excel remains incomplete |
| Queue accepted/cleared but no confirmed sheet or job-specific printer outcome | `incomplete_or_ambiguous` — ยังยืนยันกระดาษไม่ได้ เก็บหลักฐานและหยุด / preserve; no confirmed sheet. Do not resend the unresolved AT1 job |
| Explicit printer refusal with the same document token, account/device/epoch and ordered queue/printer witnesses | `explicit_rejection_for_review` — เครื่องปฏิเสธงานที่ระบุได้ / identified refusal; preserve, do not reprint. Missing counters stay unknown, not zero; a contradictory sheet or positive known counter blocks this classification |
| Printer error with no document token or account, swapped account/device/epoch, reset, duplicate token or nonexclusive window | `incomplete_or_ambiguous` — หลักฐานยังจับคู่ไม่ได้ / cannot correlate. A generic error cannot be attributed to the expected account |
| Blank/null AT counter versus integer zero | Blank stays `counter_unknown`; a verified opening 0 and closing 1 can satisfy +1. Strings, booleans and blanks never become measured zero |
| Pre-shutdown P, first post-boot N and reopened consistent snapshots of the same DB; independently established post-commit/first-interactive-session witnesses | `correlated_reboot_for_review` only if P retains the same value once, N is new and once, reopen is identical, and `pre < boot < commit < first Sign-in <= reopen` despite uncertainty. Task success, sample/cache time or a later snapshot alone is not the required commit witness |
| Two real host aliases: verified authoritative commit, retry returning the same authority/commit identity, explicit stale-old-writer refusal; unique commits 1, old-owner commits 0, report/Excel +1 | `correlated_handoff_for_review`. Different authority, scope, second commit or missing refusal stays incomplete; sender and Collector identity remain separate. Repeat the record for each direction using existing observations, never another print |

The reboot `records` lists are **review-selected raw observation identities**,
their occurrence count and preserved counter value. They are not daily cache
rows. Use the P/N mapping described in the same-DB sheet; do not demand an
append-only record from a mode that has none. The `post` timestamp is an
independently witnessed completed commit, not the time somebody later opened
the snapshot. Record the actual first interactive session across all entry
paths; if that cannot be established, leave it incomplete. The approved console
alternative below still requires independent commit evidence and clock bounds.

Hash checks here validate syntax only. In particular, `authority_verified`,
`post_commit_witness`, `consistent_snapshot`, exclusive-window and session
coverage flags are explicit **operator annotations**, not cryptographic or OS
verification performed by this tool. Actual protected receipts, fresh policy,
registration, two-host provenance and source/package mapping need independent
review. The tool deliberately never declares real acceptance or five days
complete. An explicit reject, uncertain attempt, synthetic match or queue event
is not a completed job/day. Preserve every attempt and obey the current maximum
two accounts/day × one page, including failed/uncertain attempts. The acceptance
owner must review the actual five distinct Bangkok dates and every required
case in the existing campaign record; this tool issues no print authorization.

Results use zero-based input indices and static reason codes, not private paths,
device/account identifiers or raw log messages. `blocked` exits 2;
`review_required` exits 0 and still means manual review. Store inputs, results
and originals in the approved private evidence location, never GitHub artifacts,
git, Page or chat. Missing real sources remain: matched paper/Job List tokens
and Account Track before/after captures, same-DB durable P/N and independent
commit/Sign-in chronology, both deployed hosts' authentic authority receipts,
and actual selected report/Excel originals. No such sources were collected here.

Scoped Cloud verification (Python 3.12): new reconciliation suite **19 passed**;
existing kit **31 passed / 1 skipped**, the native Windows PowerShell probe.
These tests exercise the public CLI, preserve input hashes, compare repeat
outputs and refuse overwrite. No full suite/Windows rerun or installed/native
claim is made for this tools-only addition.

## Read-only native Windows metadata capture

Run only on an authorized lab host. Supply private paths/names locally; the
script emits none of them. It queries local Windows CIM/Task Scheduler/optional
service metadata and hashes bounded local executable/log files. It does not
export log content or access credentials. Fixed-drive/reparse-point checks keep
file capture local. Use an archived stable log; a changing or oversized log
produces incomplete evidence. Local policy/access failure remains incomplete;
do not change policy or elevate just to obtain a green capture.

```powershell
.\tools\acceptance\collect_windows_readiness.ps1 -TaskName "PRIVATE_TASK_NAME" -ExecutablePath "C:\PRIVATE\application.exe" -LogPath "C:\PRIVATE\archived.log" -OutputPath "C:\KomiAcceptance\real-001\native-before.json"
```

`-TaskPath` defaults to the local scheduler root; supply the actual private folder
when needed. `-ServiceName` is optional: this Collector uses an opt-in task, so
absence of a separate service is not itself a failure. If requested, its running
and automatic-start booleans are captured. No service name/account is exported.

Task evidence contains enabled BootTrigger, Password logon, least privilege,
expected entry-point flag booleans, last-run UTC timestamp/result and current
running boolean. Same Windows account and exact persisted DB still require
private verification. A zero LastTaskResult, a running task or a complete
metadata capture does not prove a durable collection before Sign in. A missing
task/boot trigger/version/log leaves an incomplete result (exit 2), never a pass.
Task result codes for an actively running task are recorded without pretending
they are completion codes. Capture executable and log hashes before/after the
window under new output filenames; retain all originals.

## Older backup: three pages versus the later confirmed ten

The recovery surfaces have different contracts; do not substitute one result
for another. This check uses disposable synthetic source fixtures for exact
5.2.4, 5.2.12, 5.2.16 and 5.2.17, plus a current schema-35 database. Altered
total-only legacy projections are explicitly declared test variants, not
installed backup provenance or billing approval.

| Checked input | Reports preview and review Excel | What it proves |
| --- | --- | --- |
| Older report 3; retained original 1000 to 1003 through 09:00 | 3 / 3, Matched | Three pages only in that observed interval; no claim about later usage |
| Newer report 10; retained original 1000 to 1010 through 10:00 | 10 / 10, Matched | Ten pages in the independently retained later interval |
| Stale report 3 with the same device's retained later original 1000 to 1010 | 3 / 10, Recomputable; draft difference +7 | Review-only comparison, never an additional posting or historical charge |
| Older report 3; original endpoints absent | 3 / unavailable, Insufficient evidence; excluded from draft changes | Neither zero nor ten can be reconstructed, even if today's device total is large |

The ordinary operator path is Reports > historical review > select the checked
copy, device and date > preview > explicit review Excel export. TH/EN labels,
Gregorian dates, observed end times, JSON evidence and Excel quantities agree.
Repeating preview/export produces the same draft content and never adds usage.
The other device and Account Track `007` remain separate inputs; none of their
quantities is borrowed for the selected device. Period totals remain unknown,
and neither billing repair nor full-day/epoch reconciliation is enabled.
Original copy inventories and the effective DB bytes remain unchanged.

The separate Settings > Backup / Restore test uses real current persistence,
SQLite snapshots and report reads: three pages in the first completed interval,
then seven more in another completed interval, for ten overall. Choosing the
older backup creates a **new three-page copy** and selects it for next startup;
the current ten-page DB and both original backup files remain intact. Choosing
the actual newer backup instead creates a separate ten-page copy. This is an
explicit snapshot selection, **not** automatic forward recovery or a merge.
At source `72e980fe`, Settings did not compare selected-backup coverage with the
latest confirmed report. Thus selecting an old snapshot could display only three
on next startup; preserving the original file is not proof that the selected
report retains ten. If all later records/archives are missing, the remaining
seven pages are unprovable. Retain the newer file, inspect both copies and use
actual later evidence; never compensate from today's meter or infer charges.
The follow-up below adds a default-Keep coverage review. Automatic forward
recovery and a writer-excluded cutover remain separate product gates.

Auto Update recovery has a stronger existing guard. Its six focused tests
`test_real_recovery_entry_preserves_ten_pages_after_final_collector_commit`
and `test_old_or_unproven_backup_never_replaces_latest_ten_pages` exercise
failure/crash, missing proof and wrong admission proof. A final backup after
the Collector's last durable transaction restores ten; an old/unproven backup
is refused before DB or program restore and leaves the ten-page DB intact.
These tests do not prove installed boot, an actual customer backup, native
cutover or completeness of unavailable evidence.

The first targeted Windows run
[47609325098](https://github.com/binlabongbom/komi-report-v5/actions/runs/47609325098)
at `a77970e6b06c22d43614f1280ff24d0bc524d87d` passed all eight preview/Excel
cases but failed the second Settings restore. This exposed a separate concrete
path-persistence defect: replacing an existing `db_path` assignment interpreted
the already-escaped Windows backslashes as regular-expression replacement
escapes. The saved TOML then failed parsing, causing the normal loader to fall
back to its default DB path. This could hide the correctly copied newer DB on
next startup; it did not erase or merge the original three/ten-page files.
A portable literal-backslash path round-trip also failed before the fix.
The bounded production correction supplies the replacement string through a
callable, preserving its literal bytes. New tests parse the actual saved TOML,
reload both selected paths, retain unrelated config keys and exercise the
second Settings restore against the real report reader. Defaults, namespace
ownership, schema 35 and financial policy remain unchanged. This fixes path
persistence; the subsequent coverage-review warning is described below, while
automatic forward recovery remains unavailable. Installed Windows acceptance
remains outstanding.

The targeted follow-up
[47609903451](https://github.com/binlabongbom/komi-report-v5/actions/runs/47609903451)
passed at exact source `72e980fed77da88e7d57a757f13973225377a7b0`: 15
config/paired-backup cases and four existing Setup/Settings entry contracts,
19 passed / 0 skipped. Cloud passed the same 15 plus four entry contracts,
and the six unchanged Auto Update recovery guards. Five delivered file blobs
were matched between the local checkout and GitHub. The production delta from
the full-suite source is the single replacement callback above. No new full
suite was run for this bounded fix; the earlier 3580/1 full result belongs to
`cbd16993`. These are synthetic/offscreen checks, not installed recovery/UAT.

## Settings snapshot coverage review: current database is the default choice

Settings > advanced > Restore Backup now reads consistent SQLite snapshots of
the current DB and selected owned 5.3 backup before offering a next-start change.
It reuses the existing conservative historical endpoint/report reader and
verified archive checks. Comparison never writes either input database and
includes committed WAL rows. This is not installed provenance, an age ranking,
whole-backup completeness, billing approval or a Collector cutover receipt.

The plain-text TH/EN dialog distinguishes:

- Currently confirmed observed intervals that the selected same device/account
  stream does not cover. It lists machine, account type/ID and the Bangkok time
  range that may be absent after restart. The three/ten fixture identifies the
  seven-page second interval separately for device and Account Track `007`;
  these are distinct scopes, never an additive charge.
- Coverage of the comparable original intervals. This does not assert that all
  imported files, historical data, credentials or calendar days are complete.
- Incomparable devices, account types, ambiguous observations, unknown epochs,
  resets or missing original evidence. No older/newer conclusion is invented.
- Unreadable, unverified or unsupported evidence, including inspection limits.
  Direct selection is unavailable; the existing Import a copy dialog is offered.

**Keep current database** is the default and Escape/Enter cancel without creating
a destination or changing existing next-start configuration. The operator may
open the existing **Import a copy** flow without selecting/activating its output.
For readable owned snapshots, an explicit, distinctly labelled choice remains
available: choose the checked copy, knowingly choose the copy with missing
intervals, or intentionally choose an independent database when comparison is
not established. Namespace ownership and the existing copy service still apply.
There is no inferred repair, merge, overwrite, historical charge or automatic
choice of the newest-looking filename. Choosing a known old snapshot remains
possible only through that explicit missing-interval choice; it still contains
its own three pages, not reconstructed ten.

After the new separate copy is created, both evidence fingerprints are read
again against the current DB and the actual created copy before configuration
is saved. A new commit or changed evidence since review leaves configuration
untouched and the created copy inactive, with guidance to review again. This
fresh recheck is point-in-time: it does not lock writers, stop services or close
the interval between the last read and a later application restart. Collection
may still advance afterward. A real cutover requires the separate admitted
writer-exclusion/stop-and-drain evidence and is not enabled here.

Synthetic checks include the genuinely older copy touched today (and with a
misleading future mtime), matching coverage despite misleading names, another
printer B observed later than A without concealing A's missing interval, same
slot/ID `007` across different printer or user/track types, unknown/reset/epoch
and conflicting same-time evidence, read-only WAL comparison, native TH/EN
cancel/default/explicit choices, reuse of Import a copy and a current commit
while the review is open. Inspection is bounded to 32 scopes and 366 days per
scope; unsupported or excessive evidence is reported unverified, not truncated
into a successful completeness claim. The path fix at `72e980fe`, schema 35,
activation/default settings and original databases/backups are retained. Existing
configuration is unchanged on cancellation; only the explicit accepted choice
may update its next-start path.
These are offscreen fixture checks, not an installed recovery or physical UAT.

[Targeted Windows validation 47612109821](https://github.com/binlabongbom/komi-report-v5/actions/runs/47612109821)
passed at exact source `d63a268a426bb02e8d85b31d918e142cd675977f`: 78 cases
across coverage/service, native choices, previous report/Excel, runtime config
and coexistence, plus two existing Setup contracts, **80 passed / 0 skipped**.
Cloud at equivalent local source `f82f04c728c8e1ec09fb64cbf0777d150ff58b35`
passed 79 / skipped one Windows-only short/long namespace-path case; that case
passed on Windows. All nine delivered file blobs match the local source.
This is targeted evidence; no new full desktop/Web, installed test, build or
cutover was performed. The earlier full-suite result still belongs to `cbd16993`.

## Next launch after Settings saves a different database path

The integrated source is a linear successor of the verified Users performance
line `cbd16993`, Excel integration/handoff `eaf86111`, path fix `72e980fe` /
handoff `02a00b26`, and coverage guard `d63a268a` / handoff `e6dcbc5b`. No
duplicate cherry-pick, main merge, runtime protocol, schema/default change or
new persistent review state is needed to bring those changes together.

Before path save, Settings checks owned/readable snapshot coverage, presents the
default-Keep native choice, creates a new separate copy only after explicit
selection, and rechecks current/copy evidence before atomically saving the
next-start path. It does not change `database.get_db_path()` in the running
process, stop its Collector or rewrite its database. Existing configuration is
unchanged on cancellation or refused recheck.

At a fresh process bootstrap, runtime configuration resolves environment > TOML
> defaults. `config.DB_PATH` and the database module capture that selected path.
**There is no new launch-time comparison with the previous live database.**
No former-path/evidence receipt is persisted by the advisory guard. A synthetic
test explicitly saves an accepted ten-page copy, commits two later pages to the
still-current original, then starts a fresh bootstrap/report reader: it selects
the ten-page copy, while a fresh read-only review can prove the original's
additional interval. Saving the path is therefore not an activation-time
freshness guarantee; even a successful full CI result cannot close this gap.
Adding such a guarantee needs a reviewed cutover/writer-exclusion contract, not
an implicit rewrite or an inferred historical charge.

The real `app.py` entry checks namespace ownership, the **selected DB's** desktop
lock, maintenance admission, and release of the **selected DB's** agent before
constructing MainWindow. These are per-path gates; they do not compare snapshot
coverage or fence a second database containing the same printer. An existing
desktop-to-agent handoff separately pins its current path through the existing
`KOMI_V53_DB_PATH` environment binding. Production collection remains closed by
the unchanged `collection_permitted()` gate. Native boot/task binding and a real
cross-path or cross-host cutover still need installed evidence and approval.

Five additional executable synthetic cases cover cancellation, the stale-copy
bootstrap above, and actual `app.py` rejection for damaged ownership, pending
maintenance and a selected agent that has not drained. A passive existing
QLocalServer/QLockFile owner for the old DB remains listening/locked with no stop
request; its database/config bytes stay intact. Drain refusal addresses only the
selected path. The failure children execute the real entry and real per-path
stop primitive, with OS autostart refresh stubbed and no MainWindow, polling or
network started. This proves routing/refusal behavior, not live installed
Collector uptime or Windows service behavior. Existing boot, handoff, tray,
registration, report/Excel and acceptance coverage remains in the integrated
inventory. The full non-release plan includes every desktop file exactly once;
release/package assembly tests remain explicitly outside that plan.

The first full integration run
[47613471329](https://github.com/binlabongbom/komi-report-v5/actions/runs/47613471329)
at `0fa35369dacf060fb9c6a06c85d75ac17da746c1` completed desktop collection with
3623 passed / 1 failed / 1 Linux-only skip. Web 22, root acceptance 91 and
metadata 16 passed, while completeness correctly rejected the failed shard.
The failed case was the unchanged two-process Roaming lab fixture: its ordinary
two-second lease could expire after the first commit before the next read. A
local 2.2-second controller pause reproduced the same `denied` response at the
same assertion. The authority/adapter correctly refused the expired grant.

The bounded correction is test-only: this spawned synthetic authority now uses
a test-owned elapsed-time value, advanced by three seconds only at the intended
partition/request-reply boundary. Lease TTL, production/lab authority code,
authorization and commit fencing are unchanged. The same injected controller
pause then passes, including denial before takeover, stale-writer rejection,
authority outage, restart/replay and unique Report/Excel delta. This does not
weaken real expiry or establish deployed Roaming acceptance. Final full evidence
must come from one corrected exact-source run, not a union of old/new SHAs.

That corrected run is
[47615766213](https://github.com/binlabongbom/komi-report-v5/actions/runs/47615766213),
app `5e4f76c87338514bdfbca9a0a0b0b84ae0a5b105`, CI-only
`d2eef72390866093e7a4dcc9ad4b64692a1eeb2e`. All eight shards and completeness
passed: 3624 desktop passed / 1 Linux-only skip, 29 passed subtests, all 3625
cases across 310 files. Web 22 plus TypeScript, root acceptance 91 and metadata
16 also passed. The formerly timing-sensitive case passed in shard 6 (609/609).
Cloud evidence is separate: next-launch cases 5/5, related Roaming cases 14/14,
and the same 2.2-second pause fails before the fixture correction and passes
after it. Runtime authority, schema 35, collection/update defaults and the
preflight HOLD remain unchanged. No installer, native update or installed
Collector/cutover was exercised. A later documentation-only handoff does not
change the tested app source or close the freshness gap described above.

### Why the existing handoff cannot authorize a next-start path switch

Review on the successor of `5e4f76c8` / documentation `bdd00d9f` found no
durable staged database-switch contract to reuse. This review changes tests
and documentation only; it does **not** implement a launch-time fallback.

| Existing mechanism | Actual boundary | Missing for this switch |
| --- | --- | --- |
| `runtime_config.save_runtime_database_path` | Atomically replaces the selected `db_path` in TOML, preserving unrelated keys; environment still takes precedence | No previous effective path, reviewed stream facts, consent scope or pending activation is retained |
| `AgentHandoff` / `background_agent.main` | Temporary `ready`/`commit`/`cancel` rendezvous and existing per-path locks; child environment pins the still-active database | No durable switch across reboot, comparison of two databases, or exclusion of another path containing the same physical scope |
| `copy_import.plan_record` / `inspect_staging` | Fingerprinted inactive source/staging receipts; `activation_allowed`, `database_activated` and `collector_started` must remain false | No authority to consume staging as a live selection, retain the former runtime path or coordinate writer admission |
| `maintenance_admission` / update coordinator | Checks the selected database's existing update journal; native apply requires a trusted broker and remains closed | An update transaction is not database-selection consent; reusing its journal would conflate recovery and path activation |
| `tools/acceptance/collector_cutover.py` | Synthetic-only read-only plan, final-snapshot and writer-fence requirements | Explicitly cannot activate, stop a writer or enroll a real target |
| Windows boot definition | Explicit original `--database` plus owner SID; read-only preflight requires that path to equal runtime configuration | Saving another path does not retarget the task or prove that its original database stopped changing |

The existing stale-copy test now joins the actual Settings save, fresh report
bootstrap and boot CLI preflight. A disabled synthetic task definition still
points to the original. After the old stream advances 10 to 12, two fresh
report processes select the saved copy at 10, while the original task's real
`--check` refuses `desktop_database_mismatch`. Its `--run` remains blocked by
the unchanged production collection gate. Only identity is substituted in the
diagnostic child; no SID command, credential/vault access, network, task
registration or polling occurs. Original/candidate/config bytes and pending
cache bytes remain unchanged; the passive old owner receives no stop request.
The preserved cache is explicitly nonempty: an actual unfinalized first sample
has opening/latest cumulative 1012 and sample count 1, without another posting.
This exposes both stale selection and the task/profile disagreement. It does
not prove a successful scheduled Collector resume or physical writer exclusion.

Closing this boundary needs an explicitly reviewed persistent **selection**
contract, even if stored outside SQLite: previous effective path, candidate,
canonical reviewed evidence and consent meaning, with crash-safe preparation,
cancellation and consumption shared by desktop and boot entry points. Recheck
must run before binding/opening the candidate; environment overrides and an
unreadable original cannot silently manufacture consent. A fingerprint recheck
alone still has a race while an old writer can commit. Final drain/snapshot and
cross-path writer exclusion must be established through the approved cutover
contract. No such new state, lock or protocol is introduced by this review.

Keeping the current path until that checked cutover avoids a stale automatic
switch; changing every existing saved selection to a refusal or choosing an old
path heuristically would break legitimate same-path/independent deployments.
Existing explicit independent-database consent must stay distinct from a
same-stream recovery. Do not infer a former path from names, timestamps, totals,
an arbitrary neighboring database or task arguments. Do not copy missing pages
or absolute cumulative counters into the candidate as an automatic repair.

Native follow-up, on disposable installed copies only: capture the old task's
disabled definition and verified effective path, confirm a new separate copy,
commit a known later same-stream observation on the old path, then compare the
next desktop selection and read-only task preflight. Record stale selection and
`desktop_database_mismatch` as **HOLD**, not a successful transfer. Include
cancel/recheck refusal, same-path ordinary launch, explicitly independent
selection, restart and crash windows; original/pending baselines must remain
available and replay must add no posting. Existing cancellation/entry-refusal,
runtime-config precedence, agent handoff and boot duplicate-owner regressions
are reused; they cannot close the missing persistent activation contract.

Exact-source scoped evidence for this review:
[`a081739d2b91b5b64ba4766509bff339ec173018`](https://github.com/binlabongbom/komi-report-v5/commit/a081739d2b91b5b64ba4766509bff339ec173018)
on `codex/komi-v5.3-next-launch-boundary-review`,
[Windows validation 47618811098](https://github.com/binlabongbom/komi-report-v5/actions/runs/47618811098).
All 64 selected cases completed: 63 passed / 1 unsupported-Linux CLI skip.
The same six-file suite on Cloud Linux at local commit
`ab648ba375ca80c9a52538fb11cbb27db5db7f96` completed 63 passed / 1 skip requiring
actual Windows SID/Credential Manager. Modified file blobs were checked equal
between the local and hosted revisions. Settings cancel/default Keep, explicit
independent selection, runtime precedence, handoff cancellation/drain, boot
duplicate-owner refusal and midnight/pending replay are existing cases reused
in this focused suite. The extended case adds the Settings-to-task connection
and nonempty baseline preservation, without adding duplicate fixtures/cases.
This is not a new full-suite run; the most recent full result remains pinned
to `5e4f76c8` above. Only tests, this kit and the validation workflow changed.
Production path selection, collection gates, schema 35 and app defaults are
unchanged. Both summary flags `launch_freshness_proven` and
`installed_acceptance_proven` remain false. A docs-only handoff after the tested
revision changes neither runtime nor those conclusions.

## Historical preview presentation review

The integrated successor of `d7efb5ea`, `ce4abcf6` and handoff `2b1c18b4`
keeps their linear ancestry; no cherry-pick or merge into main is required.
A follow-up changes only two authored Thai strings: a shorter preview-only
notice and plain Thai wording for verified test-copy provenance. English text,
copyable raw evidence, approval/validation state and comparison/export logic
are unchanged. Cloud offscreen checks at 100% and 125%, including an 800-pixel
logical window, passed 6/6 each: the main Thai notice fits one line, both labels
fit vertically, and keyboard/disclosure behavior stays intact. These are not
native Windows DPI or installed acceptance results.

Reports > Review historical usage retains its checked-copy admission,
scope/date selection, comparison model and explicit review-draft export.
Presentation changes are confined to this dialog: shared report palette,
thin neutral borders, labels above equally sized controls, visible keyboard
focus/disabled states and flat read-only path text. The checked-copy name is
shown compactly; its full location remains in the existing copy selection.

Default evidence is a selectable plain-text summary of retained endpoints,
offset-aware observation times and reference count, with existing review
guidance where applicable. Unknown endpoints remain unavailable, never zero.
The existing TechnicalDetails component retains the original evidence text
and copy function behind an explicit collapsed keyboard-operable disclosure.
No raw HTML/paths are interpreted and no data is reloaded on language changes.
TH/EN, empty/insufficient evidence, ID `007`, keyboard traversal, repeated
preview/export and source preservation use the existing synthetic fixtures.

Cloud Qt offscreen captures and hosted Windows interaction tests cannot attest
native installed DPI or ClearType. At installed UAT, inspect Prompt marks and
focus/calendar/dropdown behavior at 100%, 125%, 150% and the supported small
display with the same synthetic comparison; confirm all actions remain visible
and raw evidence remains selectable after opening Technical details. Compare
the draft quantities with the unchanged preview. No global stylesheet, schema,
source/counter/billing/export rule or collection/update default is changed.

Verified presentation source:
[`d7efb5eab1511a864dbdeab0a62eb768eb1b6014`](https://github.com/binlabongbom/komi-report-v5/commit/d7efb5eab1511a864dbdeab0a62eb768eb1b6014),
[Windows 47620871235](https://github.com/binlabongbom/komi-report-v5/actions/runs/47620871235):
91 passed / 0 skipped in the four-file Reports interaction/evidence/export
selection. Cloud's final presentation selection at scale factor 1.5 passed
6/6; a separate real Qt fixture capture before export shows the same synthetic
one-day old 3 / new 10 comparison as the retained before image. No raw evidence
was redrawn and no installed Windows DPI result is implied. The later update
wording change preserves both historical UI module blobs exactly.

## Local approved-update preparation: interrupted copy and repeated checks

The current receiver copies from a provisioned **local folder**. It has no live
network downloader, resume offset, remote poll transport or private publisher
delivery adapter. `TRUSTED_POLICY_SHA256` remains unset in this candidate;
the production Update panel/timer therefore stays disabled. Synthetic receipt
fixtures are not an enrollment or trust input for a real installation.

One operator defect was reproduced through the actual Settings worker/button:
an early end of local copy, an I/O interruption and an expired/not-newer package
all displayed the same generic failure, referring to a backup that might never
have been created. Only result wording changes: incomplete/local preparation
errors ask the operator to check the complete source/access before checking
again; an expired/not-newer input asks for a newer approved release. Existing
pending/recovery and withdrawn outcomes tell the operator to review the old
state, without replacing it. Unknown rejection codes stay plain generic text;
no private exception string is rendered. Button availability, polling cadence,
approval, digest, receipt, publisher checks and apply behavior are unchanged.

Executable acceptance slice (new disposable output directory):

```powershell
python tools/ci/run_update_transfer_status_checks.py --output local-update-status-evidence
```

The fixed 15-node selection reuses existing synthetic receipt/policy and UI
fixtures, not the broad signature/rollback suites. The new interruption fixture
passes real approved bytes through the digest and synthetic publisher checks,
then injects EOF or OSError into the subsequent **local copy** read. Reopening
Settings and retrying the same input leaves no prepared/pending/backup files,
no changed current-version input and no changed database bytes; the current
app's settings remain readable. Once the same complete source is readable,
one preparation backup is published and a repeat check reuses it. Apply is
never reached. This proves zero apply calls in preparation, not exactly-once
native installation. A separate current-version fixture refuses an obsolete
signed package after reopening without creating a transaction.

The real automatic timer is also exercised twice against the same incomplete
local file: both diagnostics reject before preparation/backup and preserve the
current data/version. **Those timer signals are not currently connected to the
Settings panel's separate controller or persisted as an operator result.** The
wording fix improves results delivered to an open panel; it does not close
background outage/retry visibility after restart. A future reviewed transport
and result-delivery contract must preserve that distinction, transfer completion
evidence, expiry/supersession and current operation state. No shipped downloader,
remote retry/resume, native update or installed uptime is attested by this slice.

Verified scoped source:
[`ce4abcf6438459f49620325db8cc64deba371b81`](https://github.com/binlabongbom/komi-report-v5/commit/ce4abcf6438459f49620325db8cc64deba371b81),
[Windows 47621866088](https://github.com/binlabongbom/komi-report-v5/actions/runs/47621866088):
15 passed / 0 skipped, including the same real timer rejection on repeated
partial input. Cloud at local commit `7be4fe63a157b5e4024b6473b29724bba97f5abc`
passed the same fixed selection 15/15. The six new panel wording checks failed
against the earlier generic text and passed after the wording-only change.
UpdateManager, receipt/publisher checks, backup/recovery, native adapter and
schema modules have no changes in this slice. Summary evidence explicitly
keeps `live_download_proven`, `native_apply_proven` and
`automatic_operator_status_proven` false. A final docs-only handoff does not
alter either scoped source above or turn these results into a full regression.

## Prompt and numeric/date fixture review at cbd16993

The restored original Cloud checkout was checked against GitHub, without old
scratch dependencies. App `cbd169939326d933618633134863081661867939` is integrated
by fast-forward on the existing `codex/komi-v5.3-excel-integrated` line, preserving
`fc9f410b` and `60e47129`. Full validation is pinned to that exact app in
[run 47606325703](https://github.com/binlabongbom/komi-report-v5/actions/runs/47606325703);
its hosted result does not attest the native rows below.

Cloud Linux offscreen review reused the established report fixtures. Existing
locale/responsive/numeric tests passed 17/17. Prompt Regular/Bold loaded from the
bundled assets; the tested Thai vowels/tone marks had no missing glyphs and the
sample runs resolved to Prompt. Four TH/EN views at 1440x900 and 800x700 had no
vertical ink-height proxy flags. Viewed offscreen captures showed no obvious
missing/clipped Thai marks. At 800px, intentional horizontal scrolling exposes
the complete final cost cell in both languages; a partial viewport is not a
changed numeric value.

For the unchanged two-user/two-device/two-day fixture, 8 counters x 2 days x 2
devices gives 32 pages/user, at 2 THB/page gives 64.00; UI and Excel agree. IDs
`007`/`008` stay text, dates stay Gregorian `01/07/2026`-`02/07/2026` with Arabic
digits, and workbook cells declare Prompt. Source fixture hashes stay unchanged.
No narrowly reproduced product defect was found, so production UI was not changed.
See [redacted synthetic evidence](evidence/users-integrated-prompt-review.json).

This is glyph/geometry/offscreen and workbook-structure evidence, not native
Windows display, DPI scaling, Office font rendering, installed GUI or physical
proof. Those remain operator acceptance requirements; no font installation,
runtime/Collector activation, customer data or lab machine was used here.

### Planned native Excel font-substitution and date check

**Unexecuted native acceptance:** use a clean, licensed Windows Excel profile
with Prompt **not pre-installed**. Record Windows/Excel versions, display scale
and that starting font state privately. The app loads its bundled Prompt into
its own Qt process; this does not install a system font or supply Prompt to
Excel. An `.xlsx` cell declaring `Prompt` does not embed the font or prove which
font Excel renders. Do not register fonts globally to make this check pass.

Use one synthetic data set and **one workbook exported through the ordinary
Reports route**, without changing cells, copying sheets or adding hidden date
conversion logic. Compare that same workbook with both Thai and English app
views; record the export's selected language separately. Include Thai stacked
vowel/tone-mark text (for example `ผู้ใช้ กุ้ง น้ำ ขึ้น`) in an ordinary label/name,
English text and text account ID `007`. Use verified same-stream daily rows on
30/11/2026, **04/12/2026**, and 05/12/2026 with quantities 1, 5 and 7, at an
explicit price of 2.00 and zero waste/discount for this isolated fixture:
expected quantities 13 and charge 26.00. The December 4 row must show
`04/12/2026` in both app languages and Excel (Gregorian, Arabic digits), quantity
5, charge 10.00; the ID must remain text `007` after close/reopen. These are
fixture expectations, not readings from a printer or a change to app defaults.

In native Excel, retain a screenshot of the same Thai cells at normal zoom and
a larger zoom, note the font declaration **and separately observed substitution**
where available, and inspect vowel/tone marks for clipping, overlap or unreadable
shaping. A substituted font can pass legibility; an unverified actual font stays
unknown. App Prompt glyph/offscreen evidence cannot stand in for this result.

Use Excel's normal date sort/filter controls on that workbook: ascending must
be Nov 30, Dec 4, Dec 5; descending the reverse; filtering Dec 4 must return
quantity 5 / charge 10.00, and clearing the filter restores 13 / 26.00. Record
cell value type and number format, numeric quantity/cost types, and filter
behavior. A date-looking string that only sorts lexically, a text quantity or
silent zero replacing unknown fails this row; do not manually convert it and
report the original export as passed. Save/reopen the same workbook and repeat
ID/date/numeric checks. Preserve its hash and private screenshots with the
selected app revision/locale. No workbook or native Excel/font result has been
produced by preparing this plan.

## Same-DB minimized/reboot evidence sheet

Use this section within the existing acceptance record, not a second checklist
or an activation instruction. All rows remain **pending installed evidence**.
Positive collection requires an independently approved, already admitted lab
writer and exact approved artifact/source mapping. The current candidate's
default Collector gate is closed. If the task, batch identity/vault or writer
admission is unavailable, mark HOLD; do not enable a task, override a gate or
start a second writer to complete this sheet. This code-only preparation grants
no machine access. Reuse an existing authorized observation, never another
physical print job or the unresolved AT1 job.

Retain the filled sheet and original artifacts privately. Publish only opaque
aliases, offset-aware timestamps, counts and hashes; no database, account/SID,
paths, task XML, device identifiers, event payloads, recordings or credentials.
Record clock source, UTC offset and uncertainty for every witness. Hash only a
consistent completed snapshot, not the main file of a live WAL database.

| Window / private field to fill | Observation through the normal installed path | Required comparison; otherwise HOLD |
| --- | --- | --- |
| Binding: approved artifact/source, DB alias, owner alias, physical/epoch/account aliases | Independently map desktop and batch task to the same intended DB and account; retain task-contract/native-probe evidence | Exact program/source and DB bindings before/after, no legacy 5.2 path adoption, no overlapping writer; matching schema/path text alone is insufficient |
| A: minimized save (`pre_shutdown_save_at`, prior sample alias P, committed counts/value/delta) | With a working tray, use X/minimize, not manual Exit; observe a normal collection and restore UI if needed | P is visible from a separate committed read of the same DB/WAL-safe snapshot while UI is minimized; capture source/report totals and private evidence hash before shutdown. A RAM card, Read now completion or running PID is insufficient |
| B: shutdown and boot (`shutdown_at`, final drain/commit witness, `boot_at`) | Separately authorized operator performs ordinary Windows restart; no KOMI manual Exit in this window | Final writes are accounted for, ownership stays exclusive, and old P is retained. Save boot/session chronology independently; do not reuse shutdown as a manual-Exit result |
| C: no interactive session (`collector_saved_at`, first post-boot sample alias N) | Already approved boot path, no desktop login or interactive credential prompt; capture real post-commit evidence | A newly durable post-boot observation row N in the same DB, distinct from P, precedes the first actual interactive Sign-in. Identify its real producer/read ID and physical/epoch scope; do not manufacture a meter delta just to create N |
| D: first Sign-in (`first_signin_at`, witness method/reference/hash) | Record the first actual interactive session, then open the normal UI and inspect a consistent read-only snapshot | Strict `boot_at < collector_saved_at < first_signin_at`, established independently with clock bounds; task/batch logon and merely unlocking/restoring an existing session are not this first-Sign-in proof |
| E: reopen/replay (P/N counts, Raw/Daily/Report/Excel values) | Same DB and selected dates/device/account; normal reopen and report/export without replaying a physical job | P still occurs exactly once in its original observation scope, N occurs exactly once, reopening adds no duplicate billable delta, quantities and known/unknown money agree. Preserve old totals rather than adding cumulative readings |

`web_observations` identifies durable Web rows by `event_id` and
`(origin_id, read_id)`. `daily_raw_counter_records` is a per-day/per-field
aggregate with a uniqueness key, not an append-only poll journal: do not demand
one new daily row per sample or treat `sample_count` as an independent commit
witness. Use only the real persistence path for the tested mode. If that mode
has no independently evidenced new durable row, leave row C unproven instead of
substituting a modified cache timestamp or a row from another DB.

`observed_at` is the sample time; `recorded_at`, a file mtime or a log line whose
timestamp was captured before transaction completion is not by itself a commit
timestamp. Correlate a genuine post-commit witness with a separate committed
read/WAL-safe snapshot and the same row identity. A row first inspected only
after Sign-in proves persistence then, not a pre-Sign-in commit. If the available
producer logs do not establish the post-commit boundary, retain the data but mark
the timing check HOLD pending an approved independent commit witness. Do not
add instrumentation or run a new privileged helper under this sheet.

### Approved console witness when Security-event access is unavailable

Keep normal permissions and auditing unchanged. Record the unavailable Security
event evidence as such; a zero task result or guessed event time is not a
replacement. The acceptance owner may instead approve a private console-witness
method **before** the window: a continuous physical/hypervisor console view from
before reboot through the first interactive session, an independent synchronized
clock reference, and an identified operator's timestamped session chronology.
Frame/extract evidence without exposing credentials and retain original evidence
privately. Record approval reference, witness identity alias, coverage interval,
clock uncertainty, artifact hash and any interruption in this same sheet.

The console view must be corroborated by independently reviewed coverage of all
interactive entry paths, including remote or other-account sessions; a visible
login screen alone does not exclude them. The boot task's batch logon is not an
interactive Sign-in. A viewer that itself authenticates to the guest changes
the window and cannot silently count as a pre-login witness. Approval of the
console method does not approve Collector activation or supply missing DB
commit evidence. If coverage is discontinuous or another session cannot be
excluded, keep the first-Sign-in check HOLD and preserve the partial evidence.

Where timestamps are only bounded, prove the latest possible commit precedes
the earliest possible interactive Sign-in. Do not invent an exact timestamp to
fill the JSON fields. Leave the machine-checkable case pending until its strict
timestamp/check requirements can be honestly satisfied; additional private
witness notes do not change the tool's record format or turn `accepted=false`
into acceptance.

## Separate manual tray Exit evidence sheet

Perform this as a separate approved window **after** the minimized/reboot case,
with its own times and artifact references. It does not require another print.
Use the actual current owner (desktop or background agent), same DB/scope and
normal tray menu. Confirm tray availability and owner before each choice.

| Deliberate action | Evidence to retain | Required result |
| --- | --- | --- |
| Tray Exit -> `เปิดทำงานต่อ` / `Keep running` (default/Escape or explicit choice) | Actual warning/choice, owner and committed sample evidence before/after | No intentional shutdown, same owner retains collection; next authorized observation persists once. Warning cancellation is independent from canceling a Settings-discard prompt |
| Tray Exit -> `ปิดโปรแกรม` / `Quit application` | Warning accepted, any separate unsaved-Settings choice, in-flight read state and final commit/drain/owner-release times | Exit only after required confirmations; a Settings-discard cancel keeps the app working. On completed Exit, retain final durable samples and prove no worker is writing before ownership is released |
| Reopen through the normal installed path | Latest completed sample and pending-evidence identities, same DB, Raw/Daily/Report/Excel comparison | Prior completed samples remain exactly once; pending/in-flight reads are explicitly accounted for, not silently declared committed or discarded. No inferred account/usage for the closed interval |
| Tray unavailable | Actual warning and Keep running/cancel evidence in a separately permitted setup | Window stays accessible when hiding is unavailable; do not change Shell policy or simulate a hidden window to force a pass. If no authorized no-tray setup exists, leave that native row unproven |

A stop request/ACK, disappeared window, empty worker queue, released PID or
shutdown/reboot result alone does not establish completed commit/drain. Record
the last confirmed commit, pending evidence disposition and writer-release
order. If any is unknown, preserve the latest state and HOLD; do not retry Exit
by killing the process, replace it with an OS reboot, copy an older backup over
new data or authorize a competing Collector. Use the existing stopped-interval
warning: reconnection/reopen does not reconstruct attribution for missing time.

These detailed observations support the existing `boot_before_signin`,
`midnight_restart` and `ui_excel` checks where applicable; manual Exit remains
independent native evidence. Do not add ad hoc fields to the strict kit JSON or
attest every check merely because hosted CI is green.

## Acceptance matrix and expected outcomes

All rows below are **pending real evidence**. The current tools do not execute
these operations. The installed application's ordinary UI is the entry point;
manual reboot, host ownership changes, MFP mode changes and physical jobs belong
to the separately authorized main-workstream operator.

| Record case | Operator route and preconditions | Required outcome/evidence |
| --- | --- | --- |
| `clean` | Approved candidate, new disposable Windows profile/data fixture; normal first launch and Reports | Correct About/source/package identity, intended empty DB, no automatic customer enrollment, no stale history or hidden error |
| `upgrade_5_2_4` | Independently verified installed build and separate copied data; check actual imported/cache roots before computing usage; standalone and any applicable shared mode | Old schema 19 source fixture is a reference only; imported file hashes, meter opening/closing, historical IDs/prices/ledger, UI/Excel and restart/replay stay intact. No missing metadata may be treated as zero or as an installed-source match |
| `upgrade_5_2_12` | Independent exact-release fixture, standalone **and** enrolled/shared copies; normal approved upgrade/first launch/relaunch | Same intended DB/profile/enrollment, supported schema, historical IDs/prices/ledger and selected UI/Excel results unchanged; restart adds no migration/duplicate |
| `upgrade_5_2_17` | Repeat with separately generated exact-release fixtures in both modes | Same expectations; no reused already migrated starting copy |
| `reject_unapproved` | Normal Settings update check against inert local unapproved fixture | Program hash and closed DB hash unchanged, latest selected value stays 10, `installer_entered=false`, `backup_attempted=false`; no restore/rollback is needed because installation never began |
| `reject_corrupt` | Same normal route, inert corrupt package | Same unchanged state; rejection is explicit and usable UI remains; no live update download |
| `failed_upgrade_rollback` | Disposable-copy test only; failed/crashed inert upgrade after final Collector save and proven drain/admission | Previous supported program restored, latest 10 pages retained, final backup closed after Collector save, continuous admission proven; record failure and crash variants privately |
| `unproven_backup` | Disposable-copy recovery with a backup containing 3, latest state containing 10, missing/old admission proof | Recovery blocks without restoring; 10 remains 10; `restore_attempted=false`. A valid hash alone does not authorize overwrite |
| `boot_before_signin` | Approved lab task under the same desktop account/DB; authorized reboot with independent first Sign-in witness; no interactive credential prompt | Strict `boot_at < collector_saved_at < first_signin_at`, actual durable commit and private source proof, native probe hash, same account/DB. Task/preflight success alone is insufficient |
| `midnight_restart` | One controlled page on each side of Asia/Bangkok midnight, same physical/epoch scope; normal restart/replay of observations, no reprinting | 1 page on day D, 1 on D+1, total 2 before and after replay/restart, 2 distinct day postings. No fabricated midnight allocation through a missing observation |
| `handoff_103_105` | Two genuinely separate authorized hosts, aliases VM103 -> VM105, same enrolled physical scope; close/open Collector through supported UI/ownership flow | For one already produced observation: at least 2 delivery attempts, exactly 1 authoritative commit, UI/Excel delta 1, old-owner commits 0; source/receipt/lease evidence private |
| `handoff_105_103` | Repeat in reverse with the next authorized observation; retain fencing evidence | Same 1/1/0 outcomes; total remains unchanged on replay and after both host restarts. One-process models/hosted CI do not close either row |
| `ui_excel` | Normal Reports -> selected period/device -> Printer/Users/Daily/Legacy -> Excel; reopen and repeat export replacing existing workbook | Historical synthetic ID `007` is text; two physical identities in one slot show 5/7 (total 12). Separate operation fixture: Print20 + Copy10=30, Scan9 separate, charge86. First-day user charge remains unavailable/Review. Thai/English Summary/Empty/Loading/Error coherent; zero differs from unavailable |
| `account_track_print` | Physical Account Track first, ordinary browser Ctrl+P or app print, A4 BW, one page, one copy; privately verify selected physical queue | Physical output seen; corresponding account and physical meter before/after +1; timestamps and private evidence hash. Cleared spooler, PDF output or submitted queue alone is insufficient |
| `user_authentication` | Only after completed Account Track evidence and separate approval for the lab MFP mode; normal authentication and print flow | Authentication timestamp follows completed Track record; physical output and corresponding meter +1. Historical Track evidence remains intact and separately identified |

For each exact old release, retain four private matrix records: standalone/shared
before and after. The three aggregate upgrade cases may be attested only after
their applicable mode rows are reviewed; 5.2.12/5.2.17 require both modes, while
5.2.4's actual starting mode must be established independently. Record zero separately from an unread counter;
unknown pricing/baselines stay unavailable/Review. Do not change the pricing or
Public-user policy to force the expected fixture charge.

## Physical page budget and minimal sequence

Maximum **two stable account aliases per Asia/Bangkok calendar day, one page per
account per day, one copy** across the entire campaign, including User
Authentication. The checker enforces A/B aliases, page/copy=1, measured delta=1
and the shared per-day quota across Track and Authentication entries. It cannot
discover unrecorded jobs; the operator must include every actual page and check
the independent physical counter. The selected single-MFP window must be exclusive:
successive recorded physical totals must connect exactly; unrelated pages or a
reset block continuity instead of being silently accepted. A failed/uncertain output consumes its attempt;
stop and defer a retry rather than sending another page under that account.

A minimal plan reuses printed observations rather than printing for each row:

1. Day D: Track account A prints one page before midnight; observe/record it.
2. Day D+1: Track A prints one page after midnight; observe/record it. Use these
   existing two observations for midnight, restart, both handoffs and export
   comparisons. Replay an observation, never the physical print job.
3. After Track evidence is complete and reviewed, the main operator may authorize
   the lab User Authentication mode and account B's one-page job on D+1. Total
   day D=1, day D+1=2, each account/day=1. Keep scope changes explicit; never
   merge incompatible account/epoch identities to manufacture continuity.

The record supports one or two Track jobs and one or two Authentication jobs;
each job needs `account_alias`, offset-aware `at`, integer physical `before` and
`after`, `pages=1`, `copies=1`, `route=browser_ctrl_p` or `app_print`, and private
`artifact_sha256`. For example the two Track dates can be recorded in one Track
case, followed by the later authentication case. Do not substitute a spooler
event for either physical counter or output evidence.

## Stop, preserve and rollback

Stop on mismatched source/version/DB/scope, clock ambiguity, unavailable counter,
unexpected page, duplicate commit, unsupported rollback schema, lost ownership
or admission proof, or private-data exposure. Preserve current/latest state and
all evidence. Never force an older backup over newer readings. Counts alone,
file hashes alone and a manual confirmation flag do not prove Collector drain.

Before any future installed upgrade, the separate operator must hold a verified
latest SQLite backup including committed WAL, referenced archives/witness state,
the separately preserved legacy `imported` inventory/files (including custom paths),
the exact previous approved program, and the existing supported offline recovery
procedure. Preserve current data again before a deliberate historical restore.
Resume only after intended state and same-account ownership are reviewed. Use
ordinary supported UI/procedures; this kit provides no stop/start/register,
forced migration, enrollment reset, task modification or restore command.
Roll back a lab authentication configuration only under its existing owner,
retaining private before/after evidence. Do not change license/signing policy.

## Kit verification boundary

```powershell
python -m unittest discover -s tests/acceptance -v
```

The dedicated test-only workflow checks the public CLI with disposable fixtures,
missing fields, old-format counts, WAL refusal, path/row privacy, day arithmetic,
replay, rollback/rejection, physical page quotas and Track/Auth ordering. On
Windows it also runs the actual PowerShell entry point with mocked task metadata
and local executable/log copies, then queries an intentionally nonexistent
synthetic task with real local cmdlets. It never registers a task or starts KOMI.
Hosted native probe success still does not close any real matrix row above.
