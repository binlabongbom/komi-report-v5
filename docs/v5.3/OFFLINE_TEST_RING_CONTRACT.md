# Offline test-ring handoff contract — synthetic tooling only

This completes one bounded preparation segment before a private uploader exists.
Application baseline is `8bf8d776713e514112c1fca09371433435677d8a`, verified by
[CI47409278038](https://github.com/binlabongbom/komi-report-v5/actions/runs/47409278038)
(737 passed/1 skip). Acceptance-kit baseline is
`6a856c6d0be89c1f5315a4e31a8192cf786de3dc`, verified by
[CI47417924365](https://github.com/binlabongbom/komi-report-v5/actions/runs/47417924365)
(30 passed). These references pin the reviewed source, not a newly built binary.
Every artifact in this tooling is a small inert signed fixture, not an installer.

No app runtime, schema, version, license/signing configuration or update trust
policy changes are made. No endpoint is opened, downloaded from, probed or
deployed. No production key/credential is read. No release/customer publication,
real machine access or installer build is performed. Normal CI dependency
installation is separate from an application-update download.

## Existing implementation and why the boundary stays offline

`source/services/update_service.py` already owns:

- Strict v1 approved-manifest parsing and Ed25519 approval verification,
  product/platform, source commit, artifact digest/size, expiry and version checks.
- Publisher verification, immutable local preparation, WAL-aware preview backup,
  local withdrawal and rechecks before maintenance.
- An explicit external maintenance adapter, continuous admission, a final backup
  after Collector drain, old/unproven-backup refusal and rollback/recovery.

Settings' `UpdatePanel` and the automatic timer use that same `UpdateManager`.
`configured_policy()` currently returns no policy because the reviewed compile-
time `TRUSTED_POLICY_SHA256` is unset. The GUI supplies no native apply adapter.
There is no network downloader, test-ring consumer, upload API, signed channel
index or server promotion mechanism in this local path.

The application's signed release object has exactly eight fields. Adding ring,
receipt or URL fields would fail its existing verifier. Merely copying a signed
sidecar next to it would not make the app enforce a ring. This kit therefore
reuses the unchanged app verifier and filename, but keeps provenance/receipts in
an **outer tooling-only contract**. It does not configure an application source,
enable Auto Update or connect a second installation path.

## Operator entry point and expected results

Use the repository's locked test/runtime Python environment (cryptography and
PyQt6 are existing dependencies). Choose a new disposable local directory whose
parent already exists. No database or credential path is accepted:

```powershell
python tools/updates/offline_test_ring.py demo --workspace C:\KomiAcceptance\ring-001
python tools/updates/offline_test_ring.py prepare --workspace C:\KomiAcceptance\ring-001 --ring test
python tools/updates/offline_test_ring.py verify --workspace C:\KomiAcceptance\ring-001
```

`demo` creates only synthetic inputs and a workspace marker. The artifact body
starts with `KOMI INERT SYNTHETIC UPDATE FIXTURE v1`; its bytes after the mock
publisher signature must equal the exact fixture template. The legacy `.exe`
filename matches the app's existing lookup contract, but no executable or
installer is generated or run. Arbitrary/real binary contents are rejected even
if signed by the public test authority.

`prepare` verifies before creating a handoff, copies the approved bytes, writes a
signed receipt, verifies the frozen set again, journals the exact receipt hash,
then renames one same-filesystem directory. There is no active app/channel pointer.
It returns `offline_test_handoff_prepared`, `ring=test`, `deployable=false` and
`application_consumer_enabled=false`. The receipt hash and ID pin the handoff.
`verify` is read-only and returns `offline_test_handoff_verified` with the same
identity. Repeating preparation of the same valid evidence is idempotent.

Inputs expire after one hour; tool policy permits at most two hours of validity.
Expired inputs or receipts cannot be refreshed/re-signed by prepare/resume. Use
new independently approved evidence in a new disposable workspace; do not change
the clock or replace an existing prepared directory. `--ring stable` and other
ring names are rejected. Exit2 means blocked; existing evidence is preserved.
CLI errors are static codes without input paths or private exception text.

The generated layout is:

```text
workspace.json
candidate/
  consumer/approved.json
  consumer/KOMI_Report_V5_3_1_Windows_x64_Unified_Installer.exe  [inert bytes]
  provenance.json
handoff/
  state.json
  prepared/
    consumer/approved.json
    consumer/KOMI_Report_V5_3_1_Windows_x64_Unified_Installer.exe  [same bytes]
    provenance.json
    receipt.json
```

An interrupted handoff may retain `handoff/pending` instead. Inputs and handoff
directories must be ordinary local directories; symlinks/junctions/hard-linked files,
unexpected bundle members, oversized documents/artifacts and unsigned or invalid
envelopes are refused. The tool does not follow a path supplied by a manifest.

## Signed bytes and trust scope

All signing keys are publicly reproducible **insecure TEST keys**, derived only
in memory from explicit fixture labels. Private key bytes are not written or
printed. The CLI has no key-import, policy-provisioning, network or uploader
option. `test_policy()` and `check_test_publisher()` exist solely for explicit
test injection; the latter is not Authenticode. Never provision these public
test authorities into an installed application's trusted policy or a real ring.
These signatures exercise consistency and verification code, not real approval.

The canonical body encoding reuses `updates._canonical_release`: sorted ASCII
JSON with compact separators and no NaN. Duplicate fields are rejected by the
existing parser. Base64 signatures are strictly decoded. Roles/domains differ:

| Envelope | Role and signed message | Required binding |
| --- | --- | --- |
| `consumer/approved.json` | Existing app approval role: `KOMI Approved Update v1` + NUL + canonical release | Exact existing fields `product`, `platform`, `decision`, `version`, `source_commit`, `sha256`, `bytes`, `expires_at`; app `_approved` is the authority for parsing/verification |
| `provenance.json` | Test approval role: `KOMI Offline Test Ring Provenance v1` + NUL + canonical provenance | Schema, `ring=test`, `audience=synthetic_offline`, `build_kind=inert_fixture`, `approval=test_only`; exact app/kit source commits and CI run IDs; version, artifact digest/size, raw approval-envelope digest and expiry |
| `receipt.json` | Separate test receipt role: `KOMI Offline Test Ring Receipt v1` + NUL + canonical receipt | Raw approval/provenance digests, artifact digest/size, source/current/target version, receipt ID, UTC issue/expiry, `decision=prepared_for_review`, test audience and false promotion/deployment/consumer flags |

The app source is pinned to the baseline above, current version5.2.18 and the
synthetic target5.3.1. This does not rename or approve a real5.3 build. Source/CI
references are offline pinned fixture claims; no online provenance lookup occurs.
The raw approval envelope is preserved byte-for-byte, including whitespace.
Changing it after freezing invalidates the outer receipt even if the app's
canonical release still verifies. Role/domain substitution is rejected.

The workspace journal is local crash-consistency state, not a signed authority
or an independent witness. Its exact receipt hash must match the signed frozen
set, and source evidence is rechecked. Public test keys do not protect against a
malicious operator who can regenerate test signatures and rewrite the workspace.
A real mechanism needs protected identities, ACLs and independent provenance;
this tool does not claim that protection.

## Preparation recovery and existing app recovery are separate

For interruption after a complete staged receipt/journal or after the directory
rename but before the journal commit:

```powershell
python tools/updates/offline_test_ring.py resume --workspace C:\KomiAcceptance\ring-001
python tools/updates/offline_test_ring.py verify --workspace C:\KomiAcceptance\ring-001
```

Resume verifies the original receipt/expiry/source and either finishes the one
rename or finalizes its journal. It keeps the original receipt bytes/ID; it does
not reapprove, replace an existing different handoff or extend validity. Unknown,
ambiguous, missing, mismatched or expired state blocks and preserves evidence.
An incomplete pre-journal orphan is retained for review, not inferred approved.
Tests model process interruption; native power-loss durability is not asserted.
The app and database are never opened or restored by these commands.

App rollback/recovery continues exclusively through `UpdateManager.apply/recover`
and its existing maintenance protocol. Tests inject the test policy/publisher
into the actual Settings button, verify the existing preview includes a committed
WAL row, then exercise failure/crash with the existing inert maintenance adapter.
A value changed3 ->10 after preparation remains10 after recovery; the previous
program version is restored and schema unchanged. No native installer is run.
Existing unapproved/corrupt rejection and old/unproven-backup safety tests remain
in the selected Windows CI. A local handoff receipt cannot substitute for drain,
continuous admission or `backup_admission_id`.

## Remaining contract before any private upload mechanism

The following are unresolved integration decisions, not implicit permission to
deploy, contact a host, provision a key or enable a customer update channel:

1. Name the private destination owner, authenticated uploader identity, allowed
   repository/artifact scope, immutable object naming and retention. Grant only
   an explicit test-ring upload permission. Keep credentials outside Git/logs.
2. Establish a real approval authority, publisher certificate pin and a separate
   receipt authority, key IDs, protected signing process, rotation/revocation and
   time authority. Replace public test fixtures only under a separate reviewed
   trust-provisioning design; do not edit the existing trusted hash casually.
3. Agree an actual build-provenance format (exact source, approved build workflow,
   run/attempt, artifact digest/size and independent approval). The current
   source/CI fixture pins do not attest a built installer or native UAT.
4. Define private upload request/response and signed server receipt binding the
   immutable object ID, digest/length, ring/audience, approval/provenance, expiry
   and request identity. Retries need idempotency and recovery after lost ACK,
   partial upload, cancellation or server restart without replacing prior bytes.
5. Define a protected monotonic channel index, compare-and-swap promotion,
   withdrawal/revocation and anti-replay/rollback behavior. Upload is not promotion;
   customer/stable promotion must be a separate explicit authorization.
6. Agree the **application consume boundary**. The current v1 manifest does not
   enforce ring/provenance/server receipt. A verified local ingress adapter or a
   reviewed app contract change must validate the outer chain and atomically
   expose approved bytes. Never publish an unchecked sidecar into the current
   app's manifest folder and assume ring enforcement exists.
7. Define local ingress ownership, quotas, filesystem permissions and safe
   interruption ordering, plus supported native apply/rollback adapters. Preserve
   existing final-after-Collector backup/admission proof and latest data.
8. Obtain the separate candidate/version/build, Windows installed upgrade,
   pre-sign-in, deployed handoff and physical acceptance evidence described in
   `WINDOWS_ACCEPTANCE_KIT.md`. No mock publisher, hosted CI or synthetic receipt
   closes these gates.

## Test-only verification

```powershell
python tools/ci/run_desktop_tests.py --output-dir offline-ring-ci --batch-size 1 --files test_update_test_ring.py test_approved_updates.py test_update_upgrade_compatibility.py
```

The runner uses synthetic temporary data, disables discovery, restricts Python
networking to loopback and records exact collection/execution/outcome counts.
No external application endpoint is exercised. The dedicated workflow only
installs locked test dependencies, lints/tests and uploads synthetic test evidence;
it has read-only repository permissions and no build/deploy/release job.
