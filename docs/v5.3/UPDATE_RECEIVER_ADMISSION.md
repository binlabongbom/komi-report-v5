# Local package admission for the pilot receiver

This slice connects the offline handoff to the existing Settings **Check and
prepare an approved release** button, automatic ReleaseChecks and UpdateManager.
There is no new download/import route, endpoint or installer runner. It prepares
verified local bytes and a preview backup; the desktop still supplies no native
apply adapter. Application version and database schema are unchanged.

The current side-by-side 5.3 receiver accepts only the 5.3 product/release line;
5.2.x uses separate-install/copy staging, not this native update channel. See
[SIDE_BY_SIDE_CONTRACT.md](SIDE_BY_SIDE_CONTRACT.md).

## Authority and default state

`TRUSTED_POLICY_SHA256` remains `None`. No policy, receipt key, publisher or source
is provisioned by this change. Settings remains disabled without a reviewed
policy. A policy file is accepted only on Windows x64 when its **raw bytes** match
the hash compiled into a reviewed application build. Preferences, environment
variables, package files and the demo command cannot change this trust pin.

The existing exact three-field policy (`approval_key`, `publisher_sha256`,
`manifest`) retains its approved local-manifest channel. A receipt-mode policy
adds exactly one `receipt` object with these fields:

| Field | Required value |
| --- | --- |
| `key` | 64 lower-case hex characters: Ed25519 admission public key, distinct from the approval key |
| `ring` | Exactly `test` or `pilot`; one fixed ring per policy |
| `max_validity_seconds` | Integer from 1 through 7200; booleans are rejected |
| `path` | Absolute path to the local admission envelope on a fixed drive |

The manifest path remains a fixed local `consumer/approved.json`. Its parent
bundle contains `provenance.json` and the original `receipt.json`. The admission
envelope can be alongside that bundle, so the original frozen handoff is not
changed. All package inputs must be ordinary local files without symlink,
junction or hard-link redirection. Small documents are limited to 16 KiB.
Policy and prepared-data directories still require OS access controls; hashing
and signature checks do not replace administrator/maintenance trust boundaries.

A malformed receipt policy fails closed. Removing it from a policy changes the
compiled digest and disables admission, rather than choosing a legacy fallback.
Prepared receipt-mode transactions retain their effective authority/ring/TTL pin
and signed evidence. An old prepared transaction without this evidence is not
accepted by a mandatory receipt policy. A receipt-mode transaction cannot be
consumed through a subsequently supplied legacy policy. Cancellation remains
available for a configured policy and retains evidence/backups.

## Admission envelope v1

The original Offline Test Ring receipt is `prepared_for_review`, with
`deployable=false` and `application_consumer_enabled=false`. It is **never** an
admission credential. This slice requires an additional explicit authorization
from the separately pinned admission authority. No old flags are rewritten and
no existing review receipt is silently promoted.

The envelope has exactly `admission` (object) and `signature` (strict Base64).
The Ed25519 signature covers the literal bytes `KOMI Update Admission v1` plus a
NUL byte, then the ASCII canonical JSON body: sorted keys, compact separators,
`ensure_ascii=True`, `allow_nan=False`. Duplicate JSON fields are rejected.
The body has exactly the following fields:

| Field | Binding/check |
| --- | --- |
| `schema` | `komi.update-admission.v1` |
| `product`, `platform` | `KOMI Report V5.3`, `windows-x64` |
| `ring` | Exact trusted policy ring |
| `decision` | `approved_for_preparation` |
| `receipt_id` | 32 lower-case hex characters |
| `issued_at`, `expires_at` | Canonical UTC `YYYY-MM-DDTHH:MM:SSZ` |
| `current_version`, `target_version` | Exact installed app version and signed manifest version |
| `source_commit` | Exact signed manifest source commit |
| `manifest_sha256` | SHA-256 of the **raw signed manifest envelope**, not reserialized JSON |
| `provenance_sha256` | SHA-256 of raw provenance bytes |
| `handoff_receipt_sha256` | SHA-256 of raw original handoff receipt bytes |
| `artifact_sha256`, `artifact_bytes` | Exact signed manifest digest and integer byte count |

Require `issued_at <= now < expires_at <= manifest expiry`, and lifetime no
longer than the policy limit. The manifest independently requires an approved
product/platform, approval-authority signature and a strictly newer numeric
version. Artifact size/digest and the existing native Authenticode publisher
check must also succeed. URLs, commands, policy changes and promotion fields are
not accepted in this envelope.

The admission signer is responsible for reviewing the pinned provenance and
original handoff before issuing authorization. The receiver binds their raw
bytes through the trusted admission signature; it does not independently query
CI, interpret arbitrary build provenance formats or treat their embedded keys as
trusted. A real private producer must agree to this contract and verify its own
build/provenance evidence. Public fixture keys cannot be used for that purpose.

## Transaction boundary and recovery

Settings and the automatic timer use the same UpdateManager policy. Mandatory
receipt, manifest and original artifact verification occur **before creating an
update directory or opening/backing up the application database**. Copied artifact
bytes and admission are checked again before preview backup. A changed source
cannot silently replace an existing prepared receipt. Exact repeated preparation
is idempotent; the existing automatic-withdrawal rule is retained.

A prepared transaction stores the manifest, artifact, signed admission, original
provenance/handoff receipt and effective policy digest. Apply verifies this frozen
evidence before maintenance/backup and again after continuous writer admission,
before the final database snapshot or installer adapter. Missing evidence,
changed authority/ring, expiry and substituted bytes block apply.

Recovery deliberately does not require a still-current release receipt: an
expired approval must not strand a database after interrupted maintenance. It
continues using the existing verified previous version, continuously held
admission generation and final post-drain snapshot proof. The tests prepare at
3 pages, commit 10 pages before maintenance, then fail/crash the inert adapter:
rollback/recovery must retain 10 pages, including recovery after receipt expiry.
Unproven old snapshots remain blocked by the existing recovery gates.

## Reproducible synthetic entry point

Use a **new disposable path**; the command refuses an existing workspace:

```text
python tools/updates/offline_test_ring.py receiver-demo --workspace <new-local-fixture-folder>
python tools/updates/offline_test_ring.py verify --workspace <same-local-fixture-folder>
python tools/ci/run_desktop_tests.py --output-dir <new-evidence-folder> --batch-size 1 --files test_update_receipt_admission.py test_update_test_ring.py test_approved_updates.py test_update_upgrade_compatibility.py
```

`receiver-demo` reuses the original tool's inert handoff and writes one additional
TEST admission outside the frozen bundle. It accepts no real keys/configuration,
saves no private keys and does not provision or enable the app. It still reports
`deployable=false`. `receiver_policy()` is an explicit fixture injection, never
the runtime policy loader. The application contains no fixture public keys or
fixture publisher adapter. Tests exercise the actual config parser/hash pin,
Settings button/worker, automatic timer and UpdateManager using only synthetic
provisioning and an inert publisher/maintenance stand-in. Thai and English UI success paths and receiver refusal paths are covered. No executable is launched.

## Remaining before a real pilot

- Review/provision real approval, admission and Authenticode publisher authorities;
  agree on offline receipt issuance, protected policy bytes and rotation/withdrawal.
- Establish private upload/delivery permissions, immutable storage and channel
  ordering/revocation. This slice implements neither server nor transport.
- Supply a separately reviewed native maintenance/apply adapter. The normal
  desktop continues to reject apply as `native_apply_unavailable`.
- Run installed Windows clean/upgrade/rollback acceptance with verified actual
  historical binaries and bundled SQLite evidence, plus the acceptance kit's
  real Collector/roaming/printing gates. CI with inert files is not installed UAT.
