# Integrated source candidate and acceptance gates

This document records the earlier coordinator integration and its then-open
pre-build findings. For the current 5.3.0 revision based on `663ddf75`, use
[Integrated readiness review](INTEGRATED_READINESS_REVIEW.md). In particular,
the metadata/profile findings below were subsequently addressed by the bounded
closed-pilot contract; they are not a current build or release approval.

This is a source candidate for regression and acceptance preparation. It is not
an installer or release approval. Native apply stays disabled. No customer data,
real machine/VM/printer, endpoint, upload, installer build, signing change, schema
change or main merge is part of this integration.

## Component integration

Start from verified remote coordinator `115fdf3af7b6b17a9737831bf44676fb39e78e1f`
(local equivalent `1f9893a1a090e3a06ff3a23463aca9e1ce6ecc27`). Its ancestry already
contains the following independently verified components:

| Component | Verified GitHub equivalent | Local ancestor |
| --- | --- | --- |
| Meter audit and second meter/UX review | `8bf8d776713e514112c1fca09371433435677d8a` | `cf4c455932053f2e6ca91b6fe0c96bdb077fc8c9` |
| Windows acceptance kit | `6a856c6d0be89c1f5315a4e31a8192cf786de3dc` | `269f1123c3e6bb2111723ffaa38f060639349b50` |
| Offline Test Ring | `f25c62eb1f135f8f502a59eb466d4445ae333f73` | `90fe20806087fb9a36f32193f5ddf828b6dbcd2a` |
| Settings receiver | `30bc434a09c1d63b925256ebec5c71000bbe8eb8` | `eb5ccbbb985aadec9c8a82e3f43e98511f85c610` |
| Apply coordinator contract | `115fdf3af7b6b17a9737831bf44676fb39e78e1f` | `1f9893a1a090e3a06ff3a23463aca9e1ce6ecc27` |

Historical 5.2.12/5.2.17 source baselines were on the separate branch
`codex/komi-v5.3-upgrade-baselines` (remote `3b7f36241239726ec621da08f51f61f703903f73`,
local `6b2648f734429f1c4d47619db561d6cd3f8b3b0d`). Integrate its three commits in
order: `2c91d81`, `61f66d7`, `6b2648f`. All five resulting files match that baseline
byte for byte. No runtime schema or application behavior changes are needed to
combine the components. Ancestry and Git blob proof are retained in the handoff.

## Regression scope and workflow safety

The full desktop selection contains every `test_*.py` accepted by the existing
isolated desktop runner, including nested profiler tests. The 30 root-level `tests/acceptance` cases
run in a separate Windows job; they are outside the desktop runner tree. That
job also verifies production source/packaging/Web bytes against coordinator
`115fdf3a`, permitting the intentional test-only integration changes. The eight
partitions cover every file exactly once; each case uses a fresh Qt process.
The committed plan pins expected collected counts. The completeness job requires
all exact-head partitions, exact file coverage, matching collected/executed cases,
no duplicates, no failures and successful Web and acceptance-kit jobs. It reports actual top-level
pass/skip and subtest counts separately.

The existing five release/builder test files remain excluded by the desktop
runner: `test_phase4_release_candidate.py`, `test_phase5_pilot_release.py`,
`test_phase6_customer_release.py`, `test_release_builder.py`,
`test_prepare_web_runtime.py`. They belong to later authorized packaging/release
validation. No installer/build suite is invoked. Read-only builder metadata and
mock download tests in the desktop suite do not fetch or execute a real payload.
Web security/numeric/report-users tests and TypeScript run on the pinned Node/npm
versions with lifecycle scripts disabled. Web production build and installed
boot-task/account lab are not run in this task.

Before pushing, inspect every workflow's trigger: only
`v53-integration-candidate.yml` matches the new branch. Old installer/release,
source publishing, signing and self-hosted build workflows remain untriggered.
The candidate workflow uses GitHub-hosted runners, read-only contents permission,
locked dependencies and the existing synthetic DB/discovery-disabled/loopback
Python test guard. No PR to main is opened, avoiding its broader workflow.

Coverage directly relevant to handoff includes historical DB init/import and
unchanged rows, actual Settings/Report/Excel UI entry points, leading-zero `007`
identity isolation, Public/zero/missing counters, final Collector commits, boot
readiness refusals, Roaming/deduplication, emergency activation bound to a signed
installation/device request, and the closed Auto Update/native adapter boundary.
Emergency tests use generated fixture keys and vault stand-ins; there is no
central/shared activation password and no production issuer is provisioned.
A native current-logon Windows vault check is not a pre-sign-in/batch-logon UAT.

## Blockers and decision points

| Gate | Required evidence or decision | Current boundary |
| --- | --- | --- |
| **Before starting any installer build** | Approve V5.3 feature/package scope and resolve its existing release-scanner contract | The current `assert_no_update_runtime_paths` deliberately rejects the receiver's Update runtime marker even though apply is disabled. A read-only copied runtime subset reproduces this blocker. The guard is unchanged; tests asserting this refusal are not build approval. |
| **Before starting any installer build** | Approve and align release/version metadata | Current application, installer recipe and Web metadata still say `5.2.18`. This source candidate is not a V5.3-versioned installer. No version/schema bump is made here. |
| **Before starting any installer build** | Review the exact candidate regression, source/lock integrity and packaging-only validation; authorize the build separately | Desktop/Web testing does not replace release suite, bundled Web build or source safety scans. No installer has been built. |
| **Before starting any installer build with emergency activation enabled** | Review/provision the permitted public issuer bundle and its build trust pin; protect the actual issuer process | Synthetic signing keys/public bundles from tests must never be shipped as real trust. There is no shared activation code or real key in this candidate. |
| **Before pilot** | Installed Windows clean/upgrade/rollback from verified actual 5.2.12/5.2.17 binaries, with retained source/artifact/bundled-SQLite identities and recovery proof | Source fixtures prove source-created data compatibility only. Existing old artifacts include unsigned/HOLD/UAT metadata; equal schema/version does not prove the shipped SQLite build or an installed upgrade. |
| **Before pilot** | Actual Collector before Sign in, account/SID/vault access, restart/midnight/network recovery and task/service readiness | CI simulates scheduler/readers and tests the current logon vault; it does not prove the installed batch-logon/reboot path. Use the Windows acceptance kit. |
| **Before pilot** | Real approved two-machine handoff/roaming and UI/Excel counter agreement without duplicate jobs/billing | Synthetic loopback clusters are regression evidence, not actual pilot-machine acceptance. |
| **Before pilot** | Device-bound emergency request/grant behavior on actual installed machines, restart and copied/roamed profile rejection | Fixture signatures, synthetic machine identities and vaults do not establish real-machine binding. No central code may substitute for the approved issuer workflow. |
| **Before a pilot that claims usable Auto Update** | Real receipt/approval/publisher policy, private delivery/issuance/revocation, trusted installed broker/immutable cache/authenticated IPC/protected journal and external writer-admission continuity | Receiver trust pin is None, coordinator broker is None and desktop maintenance adapter is None. Native apply is unavailable. Explicitly defer this feature or supply and verify the prerequisites; do not advertise automatic installation from fake-adapter CI. |
| **Before customer delivery** | Complete pilot acceptance, genuine print/counter evidence, successful installed backup/rollback preserving latest rows, agreed support/recovery procedure and exact build provenance | No physical print or customer UAT has been performed by this integration. Follow the existing physical Account Track-first acceptance limits; User Authentication is later. |
| **Before customer delivery** | Approved authentic publisher/signing and issuer provisioning, Joint Desktop-Staging contract/dashboard/deactivation evidence for the exact artifact, release approval and protected distribution | None is inferred from source tests or an unsigned HOLD artifact. Signing/license policy, delivery endpoints and release workflows are unchanged. |

Use `WINDOWS_ACCEPTANCE_KIT.md`, `HISTORICAL_UPGRADE_BASELINES.md`,
`UPDATE_RECEIVER_ADMISSION.md` and `UPDATE_COORDINATOR_CONTRACT.md` for expected
values, dry-run/real acceptance separation and recovery prerequisites. Missing
fields/evidence remain blocked. Actual run/commit IDs, counts, artifacts, skipped
case reasons, full source diff/patch SHA-256 and local/Windows limitations are
recorded in the handoff after regression completes.
