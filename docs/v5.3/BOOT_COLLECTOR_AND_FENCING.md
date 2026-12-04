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
release. Test Online and authorized Emergency paths of the unified product. Do not shut down a production VM for this evidence.

Cloud tests exercise the real CLI, Qt scheduler and SQLite save with synthetic
printer/identity/vault. One positive collection test explicitly substitutes IPC
listen because this Cloud denies even Python AF_UNIX creation with EPERM. The
unmodified IPC/handoff suite is retained for native Windows. Cloud failure in
those five socket/subprocess cases is reported separately, not relabeled as a
Windows pass. The Windows-only vault test uses an ephemeral synthetic credential,
reads it through the real CLI in a child, and deletes it; it covers the current
logon session only. Cross-day restart and tick use the same business clock, and
rollover defers a slot whose worker is still writing.

## Writer admission after interrupted maintenance

For the configured local DB, Desktop and Collector (including boot and tray handoff)
hold their existing lifetime owner lock when inspecting the existing update journal,
before opening the DB for writes. A new owner may proceed with no active transaction
or a complete, well-formed prepared release. A damaged, unknown, interrupted or
terminal transaction still in the prepared directory holds startup until recovery
archives it. The startup check never clears the journal. It requires no schema change.

The restore snapshot must be captured under continuous maintenance ownership. A
writer can complete before the external owner confirms exclusion. Recovery ignores
the provisional snapshot while arming and uses the final snapshot only after the
applying record has been written. A failed continuity check must preserve the DB.
The applying journal records `backup_admission_id` only after the final snapshot
and the following continuity check both complete. Recovery requires it to match
the original `admission_id`. Older pending applying/recovery-required journals
without this evidence stop with `backup_admission_unverified`, retaining the
live database and pending transaction for investigation. A valid backup hash or
a newly quiet Collector alone cannot establish that the backup includes its
last commit. This journal field does not change the database schema.

This scoped check assumes the same configured DB path and an intact journal.
Raw SQLite clients, a standalone Web process with an existing handle, old binaries,
switching database profiles, filesystem aliases and loss or rewind of the journal
require independent admission and recovery verification before native deployment.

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

The durable process lab runs with `python tools/lab/roaming_cluster_lab.py`.
It creates a temporary local directory owned by a third coordinator process.
Two independent collector processes communicate through OS pipes. The launcher
binds each pipe to a member and supplies the enrolled group, serial, slot,
settings revision and epoch. The coordinator holds an exclusive OS lock,
persists a new term before serving, and uses its monotonic clock for expiry.

The scheduler persists each planned poll ID. The coordinator checks the current
grant and replaces its local snapshot with a flushed, durable copy before
acknowledging a sample. A retry with the same scope, poll ID, total and observed
time returns the original writer attribution. A changed payload for an existing
ID is rejected. The sample's timestamp records when the collector observed it,
including a later read after a missed poll. A restarted coordinator rejects old
tokens and recovers both committed samples and pending poll IDs.

The scenario checks two simultaneous contenders, severs a collector's pipe,
kills that collector, advances ownership, submits a delayed stale result,
discards a commit acknowledgement and kills the coordinator without a graceful
shutdown. It repeats with each collector as the initial owner. Tests also
exercise refusal of a second authority for the same directory, an interrupted
snapshot replacement, and a corrupt ledger. A damaged ledger fails closed
and requires recovery; never initialize an empty replacement as a takeover.

The loopback mTLS integration in `tools/lab/roaming_mtls.py` uses the real
`PeerHTTPSClient` and `PeerHTTPSServer`. The lab pins the authority certificate,
validates its CA and hostname, and maps approved client fingerprints to members.
Revocation, an unknown client, a claim to another member's identity, a wrong
server pin or hostname, and a foreign scope are covered by tests. Each collector
independently attempts to acquire or renew the bounded lease. Tests start both
collectors, terminate the owner, and verify that the waiting process acquires
ownership and publishes the next scheduled reading by itself in either direction.

The TLS path submits the complete product `MeterReading` to the authority.
Its configured scope, device host and enrolled writer origin bind the evidence.
One snapshot replacement saves both the poll receipt and the immutable Web
observation. Standbys can replay accepted events through `WebObservationStore.receive`
into separate, already provisioned local databases. Replaying from zero twice
leaves the reviewed baseline and one event per scheduled sample; the existing
shared-meter view returns the same final per-user counters and timestamp on
both copies. The lab also opens the ordinary desktop Users report snapshot and
runs its Excel export worker against each independent database. The synthetic
standby reverses the order of two Account Track IDs. Across the two scheduled
readings the deltas are 2 + 1 for the first account and 1 + 6 for the second.
Tests check the IDs, names and distinct totals in the report and re-opened
workbooks, and check the two daily device deltas of 3 and 7. The tests use
synthetic PKI, devices and customer-free data.

The restore lab provisions an independent witness directory outside the authority
backup tree. Each authority has a unique lineage. The witness holds an exclusive
ownership lock and the digest of the last acknowledged authority state. For
each transition it durably records the old and proposed digest, the authority
persists the ledger, and the witness confirms the new digest before any ACK.
After a crash during that transition, either exact on-disk outcome can be
recovered. A correctly checksummed older backup is fenced. Restoring the latest
witnessed history advances the term before serving workers. An unreachable
witness stops scheduling, leasing and appending. Both the synthetic witness
and ledger run on local test storage; a deployment needs an independently
retained witness that survives restoration of the authority volume.

**Acceptance remains open.** An interrupted or uncertain durable write returns
no success. On restart, the previous or new complete snapshot determines
whether the pending work needs collection or a duplicate submission receives
its original acknowledgement. A physical sample that never reached durable
storage cannot be reconstructed after a collector dies. Its poll remains
pending and requires a new, independently timestamped reading. In particular,
an unattended gap across midnight cannot prove the exact split of physical
pages between the two days. Production still requires an independently
provisioned coordinator for both VMs, enrollment and current scope revocation,
bounded storage and backup restoration with fresh fencing terms, integration
with the installed polling workflow, a Windows report/Excel acceptance run,
and physical reconciliation.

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

Feature development runs the Windows, web and release test suites on branch
pushes. An acceptance build requires a separate manual request after a feature
readiness review. Earlier packaging runs are historical lab evidence.

The single installer starts with Online registration. Emergency mode exports a
request signed by a dedicated device key, which the Windows account stores in
Credential Manager with local-machine persistence. The request carries a public
key and request identity without needing printer or customer data. An authorized
issuer returns a permanent grant bound to that request and key. The client
checks the issuer signature against its pinned public-key bundle and proves
possession of the local device key each time it checks the grant.
The issuer validates the signed request with the operator-only tool
`tools/issuer/issue_emergency_grant.py` on an authorized workstation. Its
encrypted private key stays with the issuer. The program accepts only public
verification keys at packaging. Retain previously approved public keys across
upgrades to continue validating existing permanent grants. Desktop and the
optional pre-sign-in collector run as the same Windows account.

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
