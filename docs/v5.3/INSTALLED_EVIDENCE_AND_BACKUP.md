# Installed-version evidence and private backup inventory

This operator tool inventories a prepared local copy for 5.2.4, 5.2.12 or
5.2.17. It can retain an integrity-checked backup for manual review. It does not
prove installed origin, approve an import, activate a database, stop/start a
Collector, migrate schema, open/build an installer or execute a selected binary.
The app's existing provenance admission is unchanged and accepts neither of the
new inventory formats.

**All successful results are `inventory_hold`.** `installed_origin_verified`,
`version_verified`, `import_allowed`, `activation_allowed`, `collector_drain_proven`
and `latest_commit_proven` remain false. Exit 0 means inventory or backup integrity
work completed, not that the installation/version is accepted. Exit 2 means blocked.

## Evidence to prepare privately

Use an administrator-authorized, sanitized, stable local copy, not a customer
database during development. Before copying a real installation later, arrange
approved writer closure and preserve its final-commit/snapshot timestamps using
the [Collector checklist](COLLECTOR_CUTOVER_READINESS.md). This tool never stops
writers. An unchanged copy during this operation is not proof of a final commit.

1. Record About/version/build evidence locally. Select the actual installed
   executable and the administrator's package/installer separately. Do not rename
   a file to make it match a release. Do not open/run the installer.
2. Retain the operator's approved release/build evidence: original source, approval,
   package byte size and SHA-256, plus a trusted relationship between those package
   bytes and the installed executable. A screenshot or executable version resource
   is a claim; a hash identifies bytes but does not establish approval or origin.
3. Verify the configured database location privately through the normal application
   configuration/account. Historical source uses environment > runtime TOML > local
   default. Process environment and running-account defaults are not captured or
   dumped by this tool. Missing TOML `db_path`, an unverified default or an unknown
   override requires HOLD; there is no path search or guess from the filename.
4. Prepare the selected database and its available WAL/SHM sidecars, `imported/`
   and `archives/` underneath its data directory, plus the reviewed runtime TOML.
   Do not copy credentials, vaults, keys, entitlement files or Collector configuration.
   The tool is not a sanitizer. Check that authorized sanitization preserves the
   row/file relationship and document any omissions privately.
5. Select a new private local backup folder outside the source, executable/package
   directories, checkout and active database directory. Verify account/NTFS ACLs
   on that parent and on the user's temporary directory before collecting. The
   tool does not change ACLs, elevate privileges or certify them.

Do not send raw configuration, environment, task arguments, paths with personal
names, row/user/account contents, binaries, database/archives or the private
manifest to Git, Actions artifacts, Page, chat or public storage. All retained
payloads are confidential even if known credential checks pass. Keep them in the
approved private storage. Share only the redacted summary after local review.

## Inventory and capture commands

Use a trusted operator-selected Python and the reviewed repository tools. No path
or command is taken from HTML, a package manifest or rich file contents. The CLI
does not load code from the selected old installation. Commands below are examples
for a later operator session; they were tested with local synthetic fixtures only.

```powershell
python -I tools/acceptance/installed_evidence.py inventory --source-root C:\PrivateKomi\prepared --database data/old.sqlite3 --config runtime.toml --declared-version 5.2.17 --prepared-copy --executable C:\PrivateKomi\binary\KOMI.exe --package C:\PrivateKomi\package\setup.exe
python -I tools/acceptance/installed_evidence.py capture --source-root C:\PrivateKomi\prepared --database data/old.sqlite3 --config runtime.toml --declared-version 5.2.17 --prepared-copy --private-output --output C:\PrivateKomi\backup-new --executable C:\PrivateKomi\binary\KOMI.exe --package C:\PrivateKomi\package\setup.exe
python -I tools/acceptance/installed_evidence.py verify --output C:\PrivateKomi\backup-new
```

`--declared-version` is an operator assertion independent of `schema_version`.
Choose each of the three versions separately; do not infer it from schema 19,
34 or 35. The source DB's schema is preserved. No definition/version bump occurs.

The selected config's absolute `db_path` must match the selected database. If the
prepared copy moved, retain the original configuration and supply
`--configured-database ORIGINAL_ABSOLUTE_DB_PATH` privately. This checks that the
config pointed to that operator-declared original location, while reading only
the selected copy. The result explicitly marks that mapping as operator-asserted;
it does not prove the copy came from that installation. No path value is printed.
Do not edit the original config merely to obtain a match.

Config is inspected only with the TOML parser and never retained. Only the known
runtime section/fields and simple value types are allowed. Secret-bearing keys,
unknown sections/fields, invalid config, external/custom imported paths and known
stored credential fields block. The stdout/error summary contains static codes,
counts, digests and fixed version claims; it excludes filenames, full paths,
configuration values and database rows. Even argument errors are redacted.

The optional executable/package are hashed as ordinary bounded files, without
copying/executing them. On Windows the tool reads only fixed numeric PE version
resources through the system version API. That resource remains an unauthenticated
claim. Non-Windows cannot capture it. The existing checked-in historical catalogue
can flag matching package bytes; its release metadata or 5.2.4 historical build
record is a review hint, not an approval/installed-runtime trust anchor. No external
endpoint or real update download is used. A misleading filename has no authority.

## Backup method and completeness

The tool reuses the existing bounded file inventory, credential checks, SQLite
backup, archive resolver, inactive-copy sealing and no-replace publication helpers.
It reads original files as binary only. It never connects to original SQLite,
creates its SHM, checkpoints it or changes the app's effective path. It copies DB
and available WAL to owned scratch; source SHM is inventoried, not replayed/copied.

Closed WAL copies are checked for header/version/page/frame shape, salts and rolling
checksums before SQLite replay. Truncated/corrupt WAL blocks rather than silently
falling back to the main DB. The existing SQLite backup API then creates a consistent
scratch snapshot. The existing seal helper changes journal mode only on that owned
snapshot to DELETE, preventing later read-only verification from creating SHM.
Original schema definitions, `user_version`, logical rows and original files remain
unchanged. No migration/app initialization or billing/report calculation runs.

All imported originals are retained. Readings' `file_name` links are checked for a
unique exact basename, without guessing UUID/suffix mappings. Missing/ambiguous
links remain counted for review and do not prove complete history. Referenced web
and report archives must have safe paths and matching recorded SHA-256; missing,
changed, duplicate or escaping references block. Unreferenced archives are counted
and inventoried privately but not retained; unrelated installation folders are
outside scope. This is not a full machine backup or proof that pending Collector
caches were committed.

The source/config/sidecar/imported/archive inventory and executable/package bytes
are rechecked before publication. Any changed input blocks and removes only the
tool's owned partial output. A new destination is published without replacement.
Existing backup folders are never overwritten or merged. Symlinks, hard links,
junctions, generic Windows reparse points, traversal, nonlocal/fixed-drive Windows
paths and portable normalized filename collisions are refused.

The private backup contains:

- `payload/database.sqlite3`: a sealed, integrity-checked snapshot, preserving the
  original schema version. It is not activated or upgraded.
- `payload/imported/` and referenced `payload/archives/` with validated file hashes.
- `private-manifest.json`: local-only original relative file inventory, file
  metadata/digests, retained payload manifest and redacted inventory summary.
  Original names can contain private information; never publish this manifest.

`verify` first refuses an unsealed/WAL-mode backup header, before opening SQLite.
It copies only the hash-checked allowed payload to owned scratch; all SQLite
connections for verification are on that scratch, never the inspected backup.
It rechecks the original payload/manifest bindings afterward. A regression failed
before this guard and passed afterward, including a consistent rewritten manifest.

`verify` rechecks the complete allowed payload file set, every retained hash,
SQLite integrity/schema/counts and archive references without activation. It emits
a fresh redacted summary rather than echoing private manifest fields. A changed
file, unsupported extra payload or forged approval flag blocks. Manifest hashes
provide corruption detection, not authenticity; the manifest is unsigned and an
untrusted person could rewrite it. External trusted evidence is still necessary.

On a normal exception the owned partial directory is removed. A hard process/power
loss may leave a `.installed-evidence-*` folder in private storage; do not treat it
as a completed backup or automatically resume it. Inspect/discard it privately and
collect into another new destination. Re-run `verify` on a published backup after
an interruption. Preserve the source and latest new data; this tool does not restore
or overwrite any database. A separately approved recovery must use a new destination.

## Synthetic evidence stays separate

Developer/CI runs use `--mode synthetic`, format
`komi.synthetic.installed-lab.v1`. Operator inventories use the default `operator`,
format `komi.installed.inventory.v1`. Verification requires the expected mode and
refuses accidental mode mixing. Neither format is a provenance/admission record.
An unsigned mode marker is not a trust anchor and cannot establish real origin
against deliberate relabelling; all modes stay unadmitted. Do not put synthetic
records in a real operator case or label a fixture as installed evidence.

Exact-source fixtures for all three versions are generated by the existing
`upgrade_baselines.py` path. Tests cover the operator CLI, unchanged source/current
DB, independent expected rows (2 devices/4 readings), WAL-only committed data,
corruption, configuration secrets/redaction, reparse/link/collision refusal,
missing/referenced archives, interruption cleanup, no overwrite, tamper, unsigned
claims and rejection by the app's existing provenance gate. Hosted Windows tests
read their own interpreter's PE version and create a disposable junction; no KOMI
installer or installed customer application is executed.

## Actual installed evidence still required

There is no installed-executable/package trust anchor or approved installed-origin
provider in this slice. For 5.2.4 in particular, source/build records do not identify
the customer's installed binary or bundled SQLite. Before changing admissibility,
a reviewer must establish approved package/build bytes, exact installed executable
relationship, account/config/environment and copied-database chain, authorized
sanitization, final writer closure/latest snapshot and complete original/archive
links. About/release metadata/hash equality alone cannot establish all of these.
Until then use the inventory and private backup for review and keep import,
activation and physical Collector cutover on HOLD.
