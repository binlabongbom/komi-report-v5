# V5.3 boot collector and roaming lab — HOLD

This document describes an opt-in candidate and a safety model. It is not a
Windows pre-sign-in pass, printer UAT result, service deployment, schema approval
or production release. No production machine is restarted or changed by these
tools. The existing per-user installation and Startup registration stay intact.

## Current boundaries and account requirements

| Component | Existing scope | Consequence |
| --- | --- | --- |
| Windows Startup | `%APPDATA%` Startup CMD for the signed-in user | Starts after sign-in; it cannot satisfy pre-sign-in collection. |
| Headless agent | `services/background_agent.py`, QCoreApplication | Supports a noninteractive session; no tray is requested by the boot task. |
| Database | `runtime_config.py`: environment, local `runtime.toml`, user-profile default | Boot must resolve the exact same existing local DB as desktop. It refuses a missing, moved, network or older/newer-schema DB. |
| Settings/cache | Settings in that SQLite DB; runtime files alongside the local data/profile | Do not move these to a writable share or another account profile. |
| Printer credential | Windows Credential Manager through keyring; DB stores only the reference | Use the same Windows account/SID that saved the printer credential. No reconstruction from a public password/index. |
| Online identity | Installation key/token in that account's registration vault | Existing online registration gate still applies. Boot does not bypass it or mint an alternative identity. |
| Desktop handoff | Database-derived file locks and user-restricted IPC; stop ACK followed by worker drain | File ownership must remain held until current writes finish. Startup duplicates now test ownership before `init_db()`. |
| Installer | Inno `PrivilegesRequired=lowest`, optional elevation dialog, user-local program directory | No automatic boot-task/service registration is added. Boot-trigger registration needs a separate administrator action. |

The account needs its **Windows account password**, not a PIN/Windows Hello code,
and permission to log on as a batch job under the machine's policies. Its stored
printer Administrator credential is a separate credential and is read only from
its Windows vault. A SYSTEM, service, different user, interactive-only or S4U task
is not an equivalent setup. A batch-logon vault read must still be proven in a
Windows lab; a same-session vault test does not prove that.

Microsoft specifies that Password logon requires the password at registration,
whereas S4U has no network or encrypted-file access. It also specifies that only
administrators can create a BootTrigger:
- [Task logon types](https://learn.microsoft.com/en-us/windows/win32/api/taskschd/ne-taskschd-task_logon_type)
- [RegisterTaskDefinition requirements](https://learn.microsoft.com/en-us/windows/win32/taskschd/taskfolder-registertaskdefinition)

## Opt-in workflow on an approved Windows lab installation

1. Complete desktop setup under the intended Windows account. Save the correct
   local DB path in its `runtime.toml`; retain the existing application directory,
   vault references, Online registration or verified Emergency activation. Confirm
   printer HTTPS trust using the normal system trust or configured valid pin.
   Never disable certificate verification to get a pass.
2. From that same account, export a definition using the **installed** runtime.
   Substitute the actual local installation and DB paths privately:

   ```powershell
   $install = 'C:\path\to\installed\KOMI Report V5'
   $database = 'C:\path\to\existing\KOMI_Report_V5.db'
   & "$install\runtime\python.exe" "$install\source\services\windows_boot_collector.py" --export-task "$env:USERPROFILE\KOMI Report V5\collector.boot-task.xml" --database $database
   ```

   Export validates SID, current schema and every enabled printer's saved vault
   reference read-only. It does not migrate a vault, initialize a DB, contact a
   printer, import a task, or overwrite an existing XML file. Output XML contains
   local paths/SID only and belongs in private local evidence, never GitHub.
   Nondefault config locations and environment-only runtime overrides need an
   explicit lab review: the task must resolve the same persisted config after a
   cold boot. A mismatch blocks collection rather than opening another DB.
3. With administrator authority, import that local XML in Windows Task Scheduler.
   Preserve its target SID and select **Run whether user is logged on or not**;
   keep **Do not store password** unchecked and **Run with highest privileges**
   unchecked. Enter the target account password only in Windows' native dialog.
   Never put a password in a shell, script, XML, report, issue or chat. No service
   is installed. No registration/start command is provided by this Python tool.
4. Review the imported action and settings. It must run the installed Python and
   `windows_boot_collector.py --run`, with explicit DB and owner SID, after boot,
   least privilege, IgnoreNew, no execution time limit, no network-start gate,
   and a one-minute failure restart (999 attempts). On exhaustion or account
   password change, fix the task in Windows. Existing polling/network retry and
   registration fail-safe remain responsible once the process is running.
5. Before any upgrade/uninstall, disable **only this opt-in task**, drain the
   collector and verify the backup. The existing installer stops only processes
   from its selected installation, but does not manage this opt-in task; leaving
   its restart policy active during replacement is not approved UAT. Re-export
   and verify the task if installation/config/database paths change. Disable or
   remove only this task to roll back; leave the old Startup entry and DB intact.

`--check --database <local DB>` performs the same read-only preflight without
registering or starting anything. Exit 3 with a static code means blocked; errors
never echo database contents, account names, credentials or exception details.
A scheduled `--run` also requires the pinned owner SID. It runs the existing
agent without `init_db()` only after validation. The agent's local ownership and
registration gates remain in effect.

## Evidence still required for pre-sign-in acceptance

On a disposable or explicitly approved Windows lab VM, record build SHA/edition,
local task identity, LastTaskResult/history, collector timestamps and synthetic
meter baselines. Without signing in, prove a new meter observation is saved after
boot, including network/printer unavailable at boot and later recovery. Then sign
in, open desktop during an in-flight write, close desktop into agent mode, and
prove no overlapping writer, lost sample, duplicate posting or premature lock
release. Test both editions. Do not shut down a production VM for this evidence.

Cloud tests exercise the real CLI, Qt scheduler and SQLite save with synthetic
printer/identity/vault. One positive collection test explicitly substitutes IPC
listen because this Cloud denies even Python AF_UNIX creation with EPERM. The
unmodified IPC/handoff suite is retained for native Windows. Cloud failure in
those five socket/subprocess cases is reported separately, not relabeled as a
Windows pass. The Windows-only vault test uses an ephemeral synthetic credential,
reads it through the real CLI in a child, and deletes it; it covers the current
logon session only. Cross-day restart and tick use the same business clock, and
rollover defers a slot whose worker is still writing.

## Roaming: independent coordinator and enforced commit boundary

Existing `ReaderElection` explicitly favors availability and permits both sides
of a partition to read. Its tests cannot prove a single writer. Do not wire it
as a fencing authority or use a network-writable SQLite file between machines.

The proposed authority must live outside either collector VM. A single external
service or a consensus-backed service provides one durable, linearizable grant
and ingestion transaction. Each scope binds enrolled group, printer serial/slot
assignment and configuration revision. Authenticated members receive increasing
term/sequence tokens and a bounded lease evaluated by the coordinator's clock.
No client wall clock grants authority. No coordinator reachability means no new
authoritative writes, including during an existing cached lease.

Fencing must be enforced where an observation becomes authoritative: validate
caller, full scope, current token, lease expiry and observation ID atomically with
the durable journal append. Checking a lease and then writing independent local
SQLite is unsafe: a delayed worker can resume after ownership moved. The old VM's
late result must be rejected at ingestion. Local read-only report projections
would consume accepted journal events idempotently, using their own local DBs.
No unaccepted draft may enter final billing/report totals. Printer HTTP/SNMP does
not understand fencing tokens, so simultaneous physical reads cannot be ruled
out merely by this write-fencing design.

`tools/lab/roaming_fencing.py` is an executable **in-memory safety model**, with
RLock and Journal standing in for that external durable transaction. It has no
runtime imports, network service, deployment or SQLite schema. Tests cover:

- simultaneous acquisition, either collector VM stopping, lease expiry at commit;
- partition, stale/delayed worker, forged scope/token and wrong member;
- coordinator outage (both fail closed), new coordinator term fencing old process;
- backwards coordinator clock, duplicate event retry and conflicting event IDs.

The model proves its transition rules only. It does not prove distributed
consensus, crash-durable storage, TLS identity, real network partitions, or the
existing runtime's multi-machine safety. A real coordinator, durable ingestion
and idempotent local projection are still blocked on architecture/deployment and
any required schema approval in the main chat. **No schema, table, column,
migration or Schema Version is changed here.**

## Physical Account Track pilot gate

Use Account Track **AT1–AT10**, not User Authentication. These are different MFP
features. No Account Track password is entered if the verified matching Konica
Minolta driver permits it; do not change authentication/password/device settings
to force a pass. Confirm both approved VM environments, matching model driver,
queue, account binding, trusted HTTPS and complete before/after counter baseline
before any real print is sent. Use files with no customer data.

Read the live Account Track Input Method without changing it before assuming
blank password fields are accepted. Start with four **planned Day 1** one-page
jobs: primary sends AT1 then AT2; standby sends AT6 then AT7. Send serially and
capture evidence after each job before the next one. Print the unique worksheet
`sheet_job_token` on the page and in the driver job title. Match each job in Job
List or prove its exact per-account **Print** counter difference, while retaining
Public and every other account baseline without clearing counters. Equal final
one-page totals alone cannot detect swapped accounts.

These four successful jobs already belong to the 50-page schedule; do not add
another smoke allocation or print them again. Record failed/retried attempts
separately so they cannot silently inflate the counted schedule. Continue the
five-day plan only after the per-job gate: ten one-page jobs per day, five from
each VM, AT1–AT5 and AT6–AT10 alternating sender groups. Compare physical paper,
device Account Track Counter, report and Excel. Log sender VM separately from
the active Collector writer during takeover. Never substitute a synthetic pass.

`tools/qa/meter_pilot_matrix.py` emits 50 planned rows; `--smoke` selects the four
Day 1 rows above. Reuse `--pilot-id <nonsecret label>` on both exports so their
sheet/job tokens agree. The worksheet has explicit Account Track Input Method,
driver/queue, baseline and matched-per-job evidence fields, Public/other-account
deltas, and separate sender/collector fields. All observed results/verdicts start
blank. It does not issue print jobs. TLS trust, driver/account binding, baseline
and isolated per-job counter validation remain physical lab gates.

## Unified installer and release boundary

Current delivery is **one Unified installer**. It starts with Online registration.
If registration cannot complete, Emergency mode presents masked code entry.
Successful verification grants permanent local offline use, retained in the
account's OS vault across restart/update; it requires no repeated code entry or
Host license exchange. The same Emergency button is present in Settings on every
installation. Offline state is shared by the desktop and boot collector. Existing
SQLite mode fields are reused: no table, column, migration or Schema Version is
added. A settings flag or selecting Offline alone cannot activate the app.

Verification input is generated privately outside the public source checkout and
supplied to packaging through a private build channel. No entered code, its
origin, or real verification data is committed, logged, or shown in the UI.
Only a validated verifier is bundled; the entered code is never bundled. The
activation receipt is installation-bound and stays in the OS vault. A successful
activation stops future registration/status/meter Host traffic; it waits for an
in-flight send to drain before committing. The default path still fails closed.

The foundation branch's Desktop regression runs Windows, web and release checks
before invoking one Unified installer build. The candidate remains artifact-only
**HOLD**, unsigned, with source SHA and SHA-256 in manifest/checksum files. It is
not an approved signed update, production feed or customer delivery. Main is
neither modified nor merged. Five-day physical UAT, WAL/name/Slot/Public billing,
emergency persistence, signed/approved auto-update and backup behavior retain
their acceptance gates. Older separate-edition artifacts are superseded and are
not current delivery candidates.

Round 2 is a separate **User Authentication** pilot after the Account Track
round finishes. Its Windows-driver users, names/IDs and Public User must be
checked independently against device Counter, KOMI report and Excel. Its count
and duration have not been specified; do not generate a schedule, change the MFP
or start that round yet. Never pool its pages/results with the 50 Account Track
pages. The primary VM's signed Konica Minolta Universal PCL v3.9.13 test queue
and RAW port were confirmed separately without printing. The second VM is now connected and a separate driver worker is checking its
permissions and queue; do not change or test that VM concurrently. No physical
print is authorized until driver/counter evidence and isolation are ready. The
baseline, HTTPS and account-binding gates still apply.

The Windows CI workflow also runs `tools/lab/windows_boot_task_lab.ps1` only on a
disposable GitHub-hosted runner with administrator authority. It creates a unique
standard lab account and task using a runtime-generated password that is never
logged or serialized. The account prepares a synthetic local DB and Windows vault,
exports the real BootTrigger/Password XML, and runs the real CLI `--check` in a
new Password batch logon without any interactive sign-in. Only the action mode is
changed from `--run` to `--check`, so this test contacts no printer and does not
reboot. It then deletes the synthetic vault credential, task, account and private
lab directory. Only static result booleans/codes and the source SHA are uploaded.
This isolates native task XML and cross-logon vault behavior from physical boot
and meter collection, whose acceptance evidence is still required separately.

The disposable Windows batch-logon lab also verifies that a synthetic Emergency
activation remains valid after a fresh batch logon and uses the normal Unified
runtime profile. It removes the synthetic activation receipt during cleanup.
