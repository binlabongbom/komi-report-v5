# V5.3 pre-build contract

This review aligns the new candidate with `5.3.0` (release line `5.3.x`).
It creates no installer, executable, release or deployment. Schema remains 35;
stable installation/data identities and the published host API contract remain
unchanged. Existing release-note history and the published 5.2.12 manual keep
their original versions. A new 5.3 manual has not been generated or accepted.

## Closed Update pilot boundary

The default and customer build profiles still require absent Update runtime.
Only `--closed-update-pilot` admits the five canonical-LF source byte pins in
`tools.release_evidence.CLOSED_PILOT_RUNTIME_SHA256`: the reviewed service,
coordinator, panel, app entry point and Settings wiring from candidate e5ef1f88.
Changing any pinned source, adding an Update policy, broker, transport or
unreviewed activation wiring fails the build contract. Pins are reviewed build
authority, never payload/user preferences or environment-based admission.
This source check is not privileged execution authorization.

The runtime policy pin remains `None`, native apply adapter/broker remains
unprovisioned, and the Settings receiver refuses packages without trusted
policy. Runtime receipt/signature/expiry/version/digest checks and rollback
contracts are unchanged. There is no publisher, live delivery or installed
trusted broker. Enabling these requires a new reviewed contract and evidence;
this exception provides no production enablement mode.

Closed pilot evidence records `closed-pilot-no-policy-no-native-apply`,
`release_profile=closed-update-pilot`, `release_decision=HOLD` and
`production_go=false`. Combining the flag with `--customer-release` rejects
before staging/output. Customer delivery also rejects closed, missing or
unapproved Update state before reading an artifact, even when a manifest
claims successful signing or Production GO. Signing, external approval,
Registration safety and all existing release prerequisites remain required.

## Metadata-only checks

From `source/`, using the locked test environment:

```powershell
python -m tools.version_gate
python -m tools.build_windows_rc --closed-update-pilot --unified --preflight-only --virtualized
```

The preflight copies authored runtime source into a temporary directory and
checks source identity, metadata, release safety and profile. It does not
download dependencies, run a compiler or generate/launch an executable. Exit 2
means a build prerequisite is missing; exceptions reject invalid source/profile.
Unified builds require an authorized public issuer bundle via the existing
build input. Do not invent one or substitute synthetic test keys for a pilot.
No secret or new signing/license mechanism is introduced here.

The report's host architecture check is not native installed UAT. GitHub hosted
Windows is virtualized; report it as CI only. `pilot_build_ready` concerns only
the checked build inputs, never pilot acceptance or customer approval.

From the repository root:

```powershell
python tools/ci/run_prebuild_contracts.py --output <fresh-evidence-directory>
python tools/ci/run_desktop_tests.py --batch-size 1 --output-dir <another-fresh-directory> --files test_prebuild_pilot_contracts.py test_v5_2_version_authority.py test_application_identity.py test_packaged_manual_assets.py test_report_models.py test_report_locale.py test_report_language_switch.py test_integration_candidate.py
```

The first command fixes the exact metadata-only nodes from legacy packaging
suites. It excludes artifact/executable/archive creation and download fixtures.
The dedicated pre-build CI runs only these checks and the scoped regressions;
it does not call any installer/release workflow. The existing customer installer
workflow and legacy `build_pilot_bundle.py` are not this closed-pilot path.

## Decision gates

| Stage | Evidence still required |
| --- | --- |
| Begin an authorized Unified pilot build | Clean approved candidate, Windows x64 build host, approved public issuer bundle, explicit build authorization; metadata/profile checks pass. No bundle or authorization is inferred from test keys or green CI. |
| Begin pilot acceptance | Built bytes/checksums/inventory/SBOM, recorded unsigned/signed state, approved isolated machines and rollback; execute Windows acceptance kit against the actual package. |
| Customer delivery | Real clean/upgrade/restore, Collector before Sign in, Roaming handoff, meter/billing/Excel and physical print acceptance, signing and external approval. Current closed Update pilot cannot promote to customer output. |
| Enable Auto Update | Separately approved trusted policy, delivery/provenance, signing, installed trusted native broker and complete recovery evidence; current native apply stays disabled. |

Source fixtures for 5.2.12/5.2.17 prove source-format compatibility only, not an
installed upgrade. The separate [5.2.4 source investigation](UPGRADE_5_2_4_BASELINE.md)
pins its own schema 19 and imported-file fixture; installed-build matching remains
open and must not inherit either baseline by schema assumption. Follow the Windows acceptance
kit for missing real evidence; no automated check here grants Production GO.
