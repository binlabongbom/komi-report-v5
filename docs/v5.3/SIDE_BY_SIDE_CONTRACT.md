# Windows 5.3 separate-install contract

This revision prepares source and a conservative Windows installer recipe only.
No compiler, installer, service, native updater, endpoint or installed machine
is exercised by these checks. Base: integrated candidate
`46c41294dc0cdae689ef5d3f6da0b96a92968e13` (local equivalent `c34da56f`).
Old reference: verified 5.2.17 source
`af5c1f77d77a3d92454a04c26340a963e3e05835` and the base recipe; never infer
5.2.4 installed layout from a shared schema. No historical source/tag is edited.

## Naming and ownership

| Surface | Existing V5 / 5.2.x default | 5.3 |
|---|---|---|
| Setup AppId | `{9C32D937-21A5-4A3A-90AE-F0662E60F24A}` | `{2977c0a7-1f44-57cc-92e7-f7412719fb67}` |
| Program folder | `%LOCALAPPDATA%\Programs\KOMI Report V5` | `%LOCALAPPDATA%\Programs\KOMI Report V5.3` |
| Program group | KOMI Report V5 | KOMI Report V5.3 |
| Desktop/Start Menu links | KOMI Report V5 / KOMI Report Web | KOMI Report V5.3 / KOMI Report V5.3 Web |
| Windows AUMID | KonicaMinolta.KOMIReport.V5 | KonicaMinolta.KOMIReport.V53 |
| Default DB | `~\KOMI Report V5\KOMI_Report_V5.db` | `~\KOMI Report V5.3\KOMI_Report_V5_3.db` |
| Runtime config / logs | under old data home | under new data home |
| Web cache/TLS/access state | `%LOCALAPPDATA%\KOMI Report V5\web-runtime` | `%LOCALAPPDATA%\KOMI Report V5.3\web-runtime` |
| Shared-source Windows Python cache | old `runtime-windows` | `%LOCALAPPDATA%\KOMI Report V5.3\runtime-windows` |
| API / internal Next / HTTPS | 8766 / 3001 / 3000 | 8873 / 3084 / 3083 |
| Discovery / peer listener | old V5 ports | UDP 37863 / TCP 37864 |
| Discovery/setup contracts | old discovery / `komi-secondary-setup/v1` | `komi-discovery/5.3/v1` / `komi-secondary-setup/5.3/v1` |
| Agent IPC | old `komi-report-v5-agent-*` | `komi-report-v53-agent-*` |
| Desktop IPC | old `komi-report-v5-*` | `komi-report-v53-*` |
| Lock files | `.background-agent.lock` / `.instance.lock` | `.v53.background-agent.lock` / `.v53.instance.lock` |
| Startup link | KOMI Report V5.cmd | KOMI Report V5.3.cmd (not created while closed) |
| Boot task URI | old task | `\KOMI Report V5.3\Boot Collector <db hash>` (disabled export only) |
| Vault services | old Registration Credentials / Printer Credentials / Device Authorizations | same roles prefixed `KOMI Report V5.3` |
| Update product / journal | KOMI Report V5 / `<db>.updates` | KOMI Report V5.3 / `<db>.updates-v53` |
| Browser session | old cookie/signature domain | `komi_v53_session` and distinct signed domain |

Setup's AppId gives a separate uninstall registration under the current user:
`HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\{2977c0a7-1f44-57cc-92e7-f7412719fb67}_is1`.
This is the recipe contract, not a registry inspection of an installed build.
The recipe uses `PrivilegesRequired=lowest`, no elevation override,
`UsePreviousAppDir=no`, no Restart Manager shutdown/restart, no `[Run]`, no
custom registry/uninstall/data cleanup and no shutdown helper. It accepts only
the exact new per-user default directory and refuses an existing directory,
even an empty one. `/DIR` cannot redirect it into an existing installation.
An in-place 5.3 reinstall/update is intentionally HOLD; do not delete a directory
to get around this guard. Shortcuts and uninstaller ownership remain separate.

[Inno AppId semantics](https://jrsoftware.org/inno-setup/documentation/topic_setup_appid.htm),
[previous-directory option](https://jrsoftware.org/inno-setup/documentation/topic_setup_usepreviousappdir.htm),
and [PrepareToInstall](https://jrsoftware.org/inno-setup/documentation/topic_scriptevents.htm)
explain the underlying recipe choices. The actual compiler/uninstall log and
junction handling still require authorized installed-lab evidence.

## No automatic adoption

Operational path/environment overrides are release-scoped: `KOMI_V53_APP_HOME`,
`KOMI_V53_DB_PATH`, `KOMI_V53_RUNTIME_CONFIG`, `KOMI_V53_LOG_DIR`,
`KOMI_V53_API_HOST`, `KOMI_V53_API_PORT`, `KOMI_V53_WEB_PORT`,
`KOMI_V53_PEER_SYNC_STATE_FILE`, `KOMI_V53_REGISTRATION_POLICY_FILE`.
Inherited V5 keys are ignored. Public Web settings in a newly generated private
5.3 runtime keep their wire-format key names; no old `.env.local` is discovered
or copied. Explicit paths through the known old V5 directory/database filename,
UNC/network drives, symlinks, junctions and hardlinked data files are held.
Custom ports still need site-specific collision review. An occupied listener
is never adopted, stopped or opened as an already owned service.

Before normal DB initialization or desktop/agent handoff, a new DB must have a
path-bound `<db>.v53-owner.json` namespace record. It is created only together
with a previously nonexistent DB, or after exclusive publication of a verified
snapshot of an already owned 5.3 DB. Existing unknown DBs, copied records with a
different path, malformed/partial records and abandoned claims are held.
**This record is ordinary user data, not identity, provenance, signature,
registration, privileged execution, writer exclusion or cutover authority.**
Never manufacture it to admit an old or staged database.

Settings -> move DB and Settings -> backup/restore use the existing SQLite
online backup/integrity/archive path on an owned 5.3 source and publish a new
nonexisting owned destination. The active DB stays unchanged; next-start path
changes remain explicit. Keep the namespace record with such a backup at its recorded path. Moving a
path-bound record does not admit a relocated/portable backup; that remains HOLD
for explicit verified import/registration. The Settings UI checks raw paths before
normalization so a parent alias cannot hide a redirected destination. Windows
8.3/long names then canonicalize to one owner record after raw reparse checks. An old
5.2.x or unclaimed DB-only backup must use verified copy preview/staging; the
Settings shortcut cannot activate it. CLI DB-only recovery remains an explicit
offline operator tool; it does not grant application ownership or provenance.
A same-path 5.3 recovery preserves its existing namespace record.

The existing 5.2.4/12/17 source-fixture preview/import path still migrates only
its fixed, nonce-checked `.komi-copy-stage-<nonce>/data/database.sqlite3` scratch
copy. The request now binds that file's SHA-256. No active-namespace record is
created in this worker or its published import. Both source and effective DB
remain untouched. Staged data remains inactive; there is no activate button.
The historical/current-schema separation and existing migrations are unchanged.
Tests restoring old-format synthetic snapshots into a freshly owned 5.3 fixture
are data-compatibility tests, not proof of an installed 5.2.x upgrade.

## Collector, registration, Roaming and updater HOLD

The production collection gate returns closed. Clean install, saved preferences,
registration success, imported credentials/IDs, an environment variable or a
synthetic cutover rehearsal cannot open it. Desktop manual/scheduled reads,
startup rollover, peer settings/network attachment and unattended Agent/boot
entry points do not start collection. Startup enable writes nothing; exported
boot XML is disabled. Neither recipe nor import registers a task/service or
starts the application. Existing legacy startup/task/service entries are neither
queried for migration nor changed. Do not run both collectors manually.

The new vault namespace does not retrieve/remove the old installation's device
key, registration token or printer password. Cryptographic reference and signed
license/issuer formats stay unchanged. A clean reinstallation of an owned 5.3
DB can produce an empty, separate owned DB through the existing schema-only
service, without inheriting its company or identity. A 5.2.x source is refused.
Real per-machine registration/reactivation must be explicitly completed under
the supported contract; no shared credential or identity rename is supplied.
Imported old IDs/peer rows do not establish new membership. Roaming and actual
collection remain held until an installed, trusted cutover mechanism proves old
writer drain, protected writer exclusion, device/epoch continuity and the new
registration. Current synthetic in-process authorities are tests only.

The updater admits only the 5.3 product and 5.3 -> newer 5.3 versions, an owned
5.3 DB, the existing receipt/policy/artifact verification and the separate
transaction journal. An adjacent old journal is held for review, never recovered
or deleted by the new channel. Missing policy remains closed with no local IO;
foreign approval is rejected before creating its journal. Existing signature,
publisher, expiry, receipt/provenance binding and rollback checks stay in force.
Production policy pin and installed native broker remain absent. No command,
launcher, service controller, UAC bypass or provider upload path is added.

## Read-only Windows recipe and installed acceptance

Automated source checks: `python tools/ci/verify_side_by_side_source.py --output
<new-evidence.json>`; full desktop/Web/non-build metadata checks run only on the
side-by-side test branch. On Cloud, pass `--base c34da56f63365f7e6338c1f7b54b3d1c7788ad73`
for its byte-equivalent local base. These checks read the recipe and compare DDL
and migration source; they do not execute Setup or a service. General synthetic
meter tests inject an in-process fake admission. The dedicated namespace suite
overrides that fixture and exercises the real default-closed boundary, including
fresh child entry points. No production test-enable flag exists.

Before any private pilot installer is built, review this source/CI result,
obtain explicit build authorization and the approved public issuer build input,
and agree that the resulting artifact is HOLD with collection/native apply
closed. Before a meter/roaming pilot, additionally implement and review trusted
cutover/registration and exclusion; a JSON/pref cannot substitute for them.

When installed-lab testing is separately authorized, record exact version,
program/data paths and hashes, AppIds/uninstall entries, shortcuts, task/service
names, vault behavior and original DB/imported/archive inventory before/after:

1. Existing 5.2.x running: install 5.3 in its new default folder. Expect no old
   process stop, data adoption, old shortcut rewrite or new Collector start.
   Verify new 5.3 opens a separate DB and refuses aliases/old configured paths.
2. Import only authorized copies with actual installed provenance. Preview,
   repeated import and failed/interrupted staging must leave both live DBs and
   Collector states unchanged. Source fixtures alone do not satisfy this step.
3. Attempt a repeat install or `/DIR` override. Expect refusal before file
   replacement, process/service changes or old uninstaller invocation.
4. Uninstall 5.3 through its own registration. Expect 5.2.x executable, own
   uninstall entry, shortcuts, startup/task/service and data/vault unchanged;
   retain all 5.3 data, backups and evidence. Verify with hashes and OS evidence.
5. Uninstall/reinstall 5.2.x separately only if authorized. Establish whether its
   historical recipe itself can touch the new directories; do not infer that
   from this new recipe. Capture any redirected profile/reparse/ACL behavior.

Rollback before cutover: close 5.3, retain its separate data/evidence and use the
unchanged old application/Collector. Do not restore a snapshot over either
installation to undo a read-only preview. After any future new Collector writes,
stop and retain those new records: rollback must reconcile/fence the handoff,
never replace them with the old snapshot. That physical cutover/rollback, genuine
Excel/Office rendering, boot before sign-in, 5-day Roaming and real MFP acceptance
are not established by these source or hosted Windows tests.
