# Import a verified copy into a new inactive folder

This slice adds an operator CLI to the existing recovery tool. It creates a
separate data package and verifies the supported `database.init_db()` upgrade
on that package only. It never changes the application's DB path/configuration,
starts Collector, restores over an existing DB, or enables historical apply.
The Reports menu continues to provide the existing native read-only historical
preview. A native import/cutover adapter is not enabled by this slice.

## Accepted input and limits

Only sanitized, disposable **exact-source synthetic fixtures** for 5.2.4,
5.2.12 and 5.2.17 currently pass the existing provenance contract. Version,
source ref/tree and module pins must match the catalog; matching SQLite schema
alone cannot establish a version. Installed-copy provenance and Collector drain
remain unproven. Do not use `--sanitized-copy` to approve an unknown installed
copy or customer data. It is an acknowledgement, not a sanitizer.

The original copy must stay quiet throughout review and staging. The tool copies
DB and available WAL bytes to private scratch storage before opening SQLite,
then uses the existing SQLite backup/archive path. It never connects SQLite to
the selected source. It checks imported originals and all DB-referenced archives,
then rechecks provenance, inventory, content and filesystem state before final
publication. Source data/configuration outside the selected inventory is not
copied. Credential-bearing copies are rejected rather than silently edited.

Each original user-table row must survive the supported migration; the eight
critical business-table projections must remain exactly equal. Existing default
settings/schema-migration bookkeeping may be added by `init_db()`. Existing
schema definitions and target version 35 remain unchanged. A version that cannot
retain those rows fails closed; there is no substitute schema or data repair.

Limits inherited from preview include 10,000 input files, 1 GiB total and
256 MiB per file. Staging adds a 100,000-row-per-table retention limit and a
20,000-file output limit. Exceeding a limit is a hold, not partial success.

## Windows source-runner example

Use the project Python environment and an authorized disposable fixture. These
commands do not run an installer, application, service or native update adapter.
The selected destination's parent must exist; the destination itself must not
exist, even if empty. It must be outside the selected source and active app data
folder, including their parent/child overlaps.

```powershell
$python = 'source/.venv/Scripts/python.exe'
$copy = 'C:/KomiLab/sanitized-5.2.17'
$new = 'C:/KomiLab/imported-5.2.17-new'
$common = @('--source-root', $copy, '--database', 'data/baseline.sqlite3',
    '--provenance', 'baseline.json', '--sanitized-copy')
$reviewText = & $python source/tools/db_recovery.py preview-copy-stage @common
if ($LASTEXITCODE -ne 0) { throw 'Copy review blocked' }
$review = $reviewText | ConvertFrom-Json
$stageArgs = @('stage-copy-import') + $common + @('--destination', $new,
    '--expected-inventory-sha256', $review.inventory_sha256,
    '--expected-snapshot-sha256', $review.snapshot_sha256,
    '--expected-source-state-sha256', $review.source_state_sha256,
    '--expected-schema-contract-sha256', $review.schema_contract_sha256,
    '--confirm-new-staging')
& $python source/tools/db_recovery.py @stageArgs
if ($LASTEXITCODE -ne 0) { throw 'Staging blocked; do not activate' }
& $python source/tools/db_recovery.py inspect-copy-stage --root $new
if ($LASTEXITCODE -ne 0) { throw 'Staging integrity blocked' }
```

Source-only interpreter use is deliberate. A frozen installed executable cannot
serve as the migration child: that adapter fails closed. The worker accepts only
its fixed owned staging layout, uses an environment allowlist and disabled socket
connections, and runs the existing startup migration. There is no CLI-supplied
command, Python module, selected old code execution, privilege elevation, UAC
bypass or current DB rebind.

The runtime source copier includes the fixed worker in its explicit tools
allowlist. A separate regression exercises that authored source-only layout
without checkout `PYTHONPATH`, downloads, payload assembly or installer creation.
CLI machine JSON uses ASCII escapes, preserving Thai text after JSON decoding
even when Windows isolated Python ignores UTF-8 environment settings. Encoding
must not turn successful publication into a reporting error.

## Output and meaning of success

| Path | Meaning |
| --- | --- |
| `data/database.sqlite3` | Upgraded inactive DB; target version 35. |
| `data/imported/` | Verified original imports, retaining relative paths/bytes. |
| `data/archives/` | Verified archives explicitly referenced by the snapshot. |
| `recovery/source.sqlite3` and `recovery/archives/` | Consistent pre-upgrade logical backup and its references. |
| `source-inventory.json` | Checked source files, hashes, references and unresolved evidence. |
| `source-projection.json` | Column/row fingerprints for original-row retention; no raw row values. |
| `receipt.json` | Output inventory, schema/code hashes, review items and inactive flags. |
| `owner.json`, `upgrade-request.json` | Local operation ownership/fixed migration contract. |

DBs are checkpointed and switched to DELETE journal mode only on owned staging
copies before sealing, so later read-only report/Excel access need not touch WAL
shared-memory files. This changes no schema or business rows. The recovery DB is
a logical SQLite backup, not a byte-identical image of the original DB/WAL set.

`staged_ready` means this inactive package passed its consistency/retention gates.
Its receipt is local hash evidence, **not signed origin or an activation grant**.
`installed_origin_verified`, `business_completeness_proven`, `activation_allowed`,
`database_activated`, `collector_started` and `history_apply_allowed` stay false.
Ambiguous imported links remain unresolved; missing raw history is surfaced and
not reconstructed. Unreferenced archive files are inventoried and explicitly
reported as inventory-only, not copied by guessing their meaning. Required
missing/changed imported files or referenced archives block the entire operation.

Publication is an atomic no-replace directory rename: Windows `os.rename`, or
Linux `renameat2(RENAME_NOREPLACE)`. Unsupported filesystems/platforms fail closed;
there is no overwriting fallback. See [Python's rename contract](https://docs.python.org/3.14/library/os.html#os.rename)
and [Linux rename flags](https://man7.org/linux/man-pages/man2/rename.2.html).
This protects against concurrent destination creation, not sudden power loss
durability or hostile same-user filesystem replacement. A quiet authorized local
workspace remains a precondition.

## Interruption and recovery

A normal error/cancellation removes only the operation's private sibling folder.
Abrupt process death can leave `.komi-copy-stage-<nonce>`. It is never considered
published or resumed. Inspect it, then explicitly discard only its verified owned
layout after both operation and worker leases are inactive:

```powershell
& $python source/tools/db_recovery.py inspect-pending-copy --root $pending
# Exit 2 is expected: incomplete staging is not a green import.
& $python source/tools/db_recovery.py discard-pending-copy --root $pending --confirm-discard-owned
# Review the original copy again and choose a new/nonexisting destination.
```

A crash after publication leaves the complete destination intact. A second run
refuses that destination. A dead sibling lease can be identified using QLockFile's
normal PID/host checks; the tool does not break live worker leases. An incomplete
folder lacking valid ownership metadata is held for manual investigation rather
than deleted by guessing.

Recovery also creates a **new** inactive folder:

```powershell
& $python source/tools/db_recovery.py recover-copy-stage --root $new --destination 'C:/KomiLab/recovered-old-new' --confirm-new-staging
```

It verifies the sealed package, copies the old schema/data/imported originals and
referenced archives, and proves the original row projection. It never migrates
that recovery DB or replaces the staged/current DB. Any changed/newer staged DB,
changed archive, extra file or invalid receipt blocks recovery. Existing recovery
destinations are preserved.

## Verification and remaining gates

Synthetic tests exercise CLI review/import/inspect/recovery for all three source
versions; WAL commits, archives, imports, invalid provenance/credentials, source
races, no-replace publication, process death, worker leases, migration failure,
row loss, repeated calls, unchanged source/effective DB and schema definitions.
The real report model/native Users table and Excel exporter are read against the
explicit inactive DB in both languages: daily 5/3 and 7/4; period 8/11; 19 pages
and 19 baht total; `007` stays a text ID.

Windows CI is source/Qt fixture evidence only. Installed 5.2.4/12/17 provenance,
shipped SQLite/bundled runtime behavior, actual installation, native import UI,
activation/cutover, Collector drain/handoff and real-machine UAT remain separate.
No installer/release or original-data apply is authorized by a successful import.
