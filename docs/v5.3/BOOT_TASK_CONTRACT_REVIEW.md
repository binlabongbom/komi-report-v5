# Offline pre-sign-in task contract review (never runtime admission)

Parent application: `063dabc208b544e9092e3a5b541c0cc2da554b9c`.
No production source, installer recipe, task definition, activation default,
schema 35, vault boundary or registration policy is changed by this work.
No installed task/service/VM was queried, registered, started or modified.

## Audit result and coverage gap

The candidate installer is per-user (`PrivilegesRequired=lowest`), separate
`KOMI Report V5.3` program directory/AppId, and has no post-install collection,
service/task registration or legacy uninstall action. Runtime defaults use the
current account's `KOMI Report V5.3` home and `KOMI_V53_` configuration namespace.
They do not automatically resolve another account's or LocalSystem's database.

The opt-in boot XML has one BootTrigger (not LogonTrigger), Password principal
under the desktop owner's SID, LeastPrivilege, one headless `--run` action,
explicit database/owner SID, IgnoreNew and restart policy. Existing preflight
checks SID, owned local DB, configured DB equality, schema and printer-vault
readability before Agent.main; registration-vault eligibility follows in Agent.
The preceding local retry fix remains intact. We did not prove a new bounded
runtime mismatch in these definitions, and do not switch principals, copy vaults
or pin an arbitrary machine profile to make them run.

Existing tests already cover generated XML flags, wrong profile/account,
Credential Manager in an interactive Windows runner, source namespace isolation,
headless boot/retry/midnight and writer locks. The existing PowerShell metadata
probe intentionally redacts private bindings and labels account/database as
requiring operator verification. Its `capture_status=complete` is metadata
capture, not product acceptance; substring flags cannot prove exact bindings.
It cannot distinguish a different Python executable, script, owner or database
with the same flags. That specific offline diagnostic gap is addressed here.

## Executable read-only checklist

`tools/acceptance/boot_task_contract.py` compares a private exported task XML
against a private expected layout. It reuses inactive-copy ordinary/stable-file
checks and the same Windows argv encoder as the real task exporter. It never
runs the XML, follows any path named inside it, opens SQLite/config/vault, reads
log content, resolves account credentials or operates Windows task/service APIs.
Inputs are bounded local ordinary files; DTD/entities, duplicate JSON keys,
unknown expectation fields, links/reparse points and UNC metadata are refused.
Only a new redacted JSON report is written, with no input names, paths or SIDs.

Expectations are operator assertions, not trust inputs or installation proof.
Every result has `accepted=false`; no production code consumes this report.
Exit 0 means matching structural comparison only. Enabled XML never authorizes
activation; disabled XML is reported explicitly as `matching_disabled`.

Use the approved Python runtime and locally retained exports, without sending
private inputs or command history to Git/Page/public artifacts:

```powershell
& $ApprovedPython tools/acceptance/boot_task_contract.py --task-xml $PrivateTaskXml --expectations $PrivateExpectations --output $NewRedactedReport
```

The expectation JSON has exactly these fields (fixture values only below):

```json
{
  "format": 1,
  "owner_sid": "S-1-5-21-100-200-300-1001",
  "executable": "C:\\Fixture\\Program\\runtime\\python.exe",
  "entry_script": "C:\\Fixture\\Program\\source\\services\\windows_boot_collector.py",
  "working_directory": "C:\\Fixture\\Program\\source",
  "database": "D:\\Fixture\\Data\\KOMI_Report_V5_3.db"
}
```

Optional `batch_resolved_database` compares a separately supplied private
observation against the intended database. It is explicitly a *declared*
comparison, never independently verified execution context. Without it the
value remains null, not true. Independent batch-profile evidence stays unproven
even if the declared paths match. Do not dump configuration or credentials to
obtain this field, and never guess it from schema or a SystemProfile path.

The report distinguishes principal/Password/privilege mismatch, non-boot or
multiple triggers, wrong executable/working directory, wrong canonical
script/database/owner argv, extra actions/arguments, 5.3 XML URI/database identity,
writer/restart/network policy and inconsistent enabled flags. Different but
potentially equivalent argv quoting, account names instead of canonical SIDs,
8.3 aliases or noncanonical metadata are unverified rather than normalized into
approval. No automatic repair/re-export/enable action occurs.

The URI check is only XML metadata. Actual registered TaskPath/TaskName, running
process SID, installed revision/provenance, batch-vault access, pre-sign-in timing
and protected cutover authority always remain on the unproven list. A wrong
principal can explain why the existing SID preflight refuses; a mismatched
profile DB can explain `desktop_database_mismatch`. Neither synthetic example
proves the cause of the earlier deployed reboot incident.

## Evidence and remaining actual checks

23 new cases include wrong-account/LocalSystem, alternate runtime/script/data,
namespace collision, stale profile assertion, ambiguous/hostile metadata, no
source writes, no overwrite, no private echo and the real CLI subprocess.
Hosted Windows additionally compares the actual production `task_xml()` output
with the contract, including Windows path/argv/UTF-16 handling, with production
collection explicitly false and without registering any task. Existing boot,
side-by-side, runtime config and repaired Agent tests run alongside these.

Before an installed trial, independently prove the approved artifact/revision,
actual registered task identity and canonical paths, same user SID in Password
batch logon, effective runtime config under that logon, separate printer and
registration-vault readability, protected collector authority/writer exclusion,
and boot/task/first-save timestamps preceding any interactive sign-in. Collect
redacted failure codes and compare meter/report/Excel continuity across retry,
midnight and restart using the existing acceptance kit. Actual batch-logon vault
behavior cannot be inferred from XML or an interactive hosted runner.

No build, install, signing, deployment, real VM/printer, customer data or release
was used. Real task export/capture on an installed machine is a future separately
authorized operator step; this work used synthetic XML/local fixtures only.
