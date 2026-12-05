# 5.3 internal pilot: public release inputs and read-only readiness

Base: [359d30fe](https://github.com/binlabongbom/komi-report-v5/commit/359d30fe849b8a50e24e7acea78cb48c6972efb5),
[Windows CI 47506200948](https://github.com/binlabongbom/komi-report-v5/actions/runs/47506200948):
3,244 desktop passed / one Linux-only case skipped, 29 subtests, Web 22 plus
TypeScript, acceptance fixtures 32 and metadata 16. Those are source/fixture
results, not permission to build, install, activate or distribute a release.

This follow-up changes validation/tests/docs only. No real key, repository-variable
value, secret, private configuration, customer database, VM, compiler, installer,
Host endpoint, native apply or delivery service is accessed. No key is generated.
No production schema, issuer, signing or trust policy is changed.

## Three independent authorities

| Role | Exact existing checks | Current evidence / missing owner input |
| --- | --- | --- |
| Emergency / offline issuer | `offline_license_keys.parse_offline_license_public_keys`: bounded UTF-8 JSON, duplicate/unknown/private fields rejected; exact `schema_version=1`, `algorithm=Ed25519`, nonempty unique `kid` and canonical unpadded 32-byte public keys. `emergency_activation.issuer_keys`: SHA-256 of **raw bundle bytes** must equal the staged build pin before parsing. Grants bind signed request, installation/device public key and purpose. | Source `build_edition.EMERGENCY_TRUST_BUNDLE_SHA256=""`; no owner-approved public artifact/digest was supplied to this inspection. Builder `stage_issuer_keys` can insert a digest into a temporary payload, but syntax and staging do not prove organizational authorization. Owner supplies public bundle, exact raw SHA-256, publication/review reference, permitted key IDs/rotation retention and private-custody attestation. **Never send the private key.** |
| Update release and admission authorization | `update_service.configured_policy`: Windows x64, fixed `runtime-config/approved-updates.json`, raw file SHA-256 equals compiled `TRUSTED_POLICY_SHA256`. Strict approval Ed25519 signature; distinct receipt/admission Ed25519 key; fixed `test`/`pilot` ring and 1–7,200-second validity; manifest/provenance/receipt/artifact bytes, product/platform/version/expiry rechecked before data. Native coordinator separately requires trusted installed broker and recovery/writer admission. | `TRUSTED_POLICY_SHA256=None`, no production policy loader/broker/delivery provisioned. This is correct for a **closed** internal build. If update is later enabled, owner must approve public approval/admission keys, complete policy bytes/pin, ring/time policy, provenance contract, publisher certificate identity, trusted broker/ACL and private delivery mechanism. Current product is `KOMI Report V5.3`, `windows-x64`, only 5.3 -> newer 5.3. Old 5.2 data goes through separate-copy staging, not native update. |
| Windows Authenticode publisher | Builder `authenticode_status` checks native signature `Status=Valid`; this alone does **not** establish the approved KOMI publisher. Receiver `_authenticode` additionally compares SHA-256 of `SignerCertificate.RawData` (entire DER certificate) to `publisher_sha256`. | No new installer exists and no publisher certificate has been inspected/approved here. Owner provides approved **public** signer certificate / DER SHA-256 and signing/distribution decision. Not the SHA-1 UI thumbprint, Subject/CN, AppPublisher label, Inno compiler signature, an Emergency key or a synthetic test signer. No PFX/password/private signing material is requested. Customer delivery and live update stay HOLD. |

Missing update authorities do not require enabling Update to make a closed build
pass. Emergency key pinning and OS code signing do not replace each other.
A closed internal artifact may only follow an explicitly approved signing policy;
the historical label "unsigned HOLD" is not that approval. This tool cannot
approve an unsigned exception or alter the receiver's signature requirement.

The current three-field update policy retains its existing disabled compatibility
channel. A future receipt-required channel must use its complete reviewed policy;
removing `receipt` is not an allowed shortcut to native apply.

## Organizational references already in the repository

These establish traceable context only, **not** public-key ownership or release
permission:

- `source/services/v5_2_contract_metadata.py`: Host contract
  `v5.2-shared-2026-08-25-r2`, SHA-256
  `4884a4a6fb798ef0c36c88daca09cf2ae5df66ff609139f812880ab7322413bd`.
- `source/services/registration_policy.py` contains the legacy public site
  `https://www.dmskm.com`, privacy approval owner "KOMI Report Product Owner" and
  a master-agreement privacy reference. Its shared/bootstrap transport remains
  blocked for the current release. No endpoint was contacted. A privacy approval
  record is not an Emergency/update/publisher trust anchor.
- `docs/V5_2_12_HOST_SOURCE_INTAKE.md` records the earlier read-only Host source
  boundary and missing backend evidence; frontend names/comments do not authorize
  issuer trust, membership or deployment.
- `packaging/windows/KOMI_Report_V5.iss` contains publisher/product labels. A
  label or GitHub account is not a verified certificate or issuer public key.
- `tools/issuer/issue_emergency_grant.py` and
  `docs/v5.3/BOOT_COLLECTOR_AND_FENCING.md` describe the operator-only issuance
  boundary. Do not run the issuer, request its private material or create a new
  authority just to complete this checklist.

The workflow names the public repository variable
`KOMI_OFFLINE_LICENSE_PUBLIC_KEYS_JSON`, then a local public-file path named
`KOMI_OFFLINE_LICENSE_PUBLIC_KEYS_BUILD_FILE`. Only these **names and code** were
read. The actual variable/environment values were not queried. Absence from this
inspection does not prove that the organization has no issuer or variable.
The release owner must supply a reviewable public artifact/reference, not a secret.

## Actual read-only entry point

Use the existing locked Python environment. Output must be a **new** ordinary
local file outside the checkout; existing outputs and aliases are refused.

```text
python -B tools/acceptance/release_input_readiness.py --output <new-evidence-file.json>
```

Optional format inspection of an owner-provided **public-only** bundle:

```text
python -B tools/acceptance/release_input_readiness.py --public-issuer-bundle <public-only.json> --output <new-evidence-file.json>
```

Both return **exit 2 / decision HOLD / accepted=false / build_authorized=false**.
The public parser reports only digest/count/status, never key bytes, private
fields or local input paths. A syntactically valid public/synthetic bundle remains
`authorization=not_established`. There is no approve/pin/install flag.

The checker reuses the fixed builder's existing
`--closed-update-pilot --unified --preflight-only --virtualized` entry point with
an empty disposable profile. It passes no optional issuer input to that child,
never enumerates environment values, and reads only OS launch-path names. It does
not stage an unapproved key as trusted. Temporary copies contain authored Python
source only and are removed. The source preflight checks metadata/profile without
downloading dependencies/compiler or creating/executing an installer. A clean
Windows x64 run still reports `authorized_public_issuer_bundle_required`; Linux
also reports `windows_x64_build_host_required`. Dirty source is reported honestly.
Source drift/missing verification becomes unknown/HOLD, not an assumed closed gate.

Test success means these refusals and source checks worked. It cannot authorize
builds. This report is not a signed production approval or new runtime trust policy.

## Existing build-workflow blocker

Do **not** dispatch `windows-installer-candidate.yml` as a preflight:

1. It downloads and executes an Inno compiler before validating issuer input.
2. It calls `--customer-release --unified`, omitting `--closed-update-pilot`.
   Current source retains Update modules: the default/customer absence gate
   rejects them. The approved closed profile cannot be combined with customer
   mode. Supplying keys alone does not resolve this profile mismatch.
3. It then calls `windows_unified_install_lab.ps1`, performing installed-lab work.
4. Its caller is `desktop-regression.yml` with an explicit `build_installer`
   workflow-dispatch input (default false); current test-branch push does not
   authorize that input or its build/install side effects.

No change here enables that workflow. Before a later approved internal build,
release owner must review a bounded build-only closed-pilot path with explicit
public input and separate installed-lab authorization. No customer flag or trust
bypass should be used to get green. This branch's readiness CI runs tests and the
read-only entry point only; it never calls the installer workflow.

The follow-up [closed-pilot build-only proposal](CLOSED_PILOT_BUILD_ONLY_PROPOSAL.md)
records the public-repository artifact exposure, observed protection limits and a
deliberately disabled private-orchestration definition. It supplies no build
authorization, public binary upload or installation continuation.

## Published legacy checksums: references only

[Machine-readable references](evidence/published-installer-checksum-references.json)
were checked against GitHub Release API metadata on 5 December 2026 and match the
existing historical source catalog. These are GitHub-published asset digests;
installer bytes were neither downloaded nor executed, and bundled SQLite,
Authenticode and installed identity remain unverified.

| Release / edition | Asset ID | Bytes | Published asset SHA-256 |
| --- | ---: | ---: | --- |
| [5.2.12 Offline](https://github.com/binlabongbom/komi-report-v5/releases/download/v5.2.12/KOMI_Report_V5_2_12_Windows_x64_Offline_Installer.exe) | 587885219 | 111577265 | `c8ce15c8503ac2f4a95293ae56003980f16ea08ad32052a2ef530b83d1129543` |
| [5.2.12 Online](https://github.com/binlabongbom/komi-report-v5/releases/download/v5.2.12/KOMI_Report_V5_2_12_Windows_x64_Online_Installer.exe) | 587884787 | 111581886 | `fb017e422432914043ac3ed9ca03edb529f285cec0757cf47e32757b0a9f7fc4` |
| [5.2.17 Offline](https://github.com/binlabongbom/komi-report-v5/releases/download/v5.2.17/KOMI_Report_V5_2_17_Windows_x64_Offline_Installer.exe) | 762617622 | 111807926 | `e1340af900eec8aecd39d956a27cf6bd39c13346e92ed3044f1256b31c5f280e` |
| [5.2.17 Online](https://github.com/binlabongbom/komi-report-v5/releases/download/v5.2.17/KOMI_Report_V5_2_17_Windows_x64_Online_Installer.exe) | 762629529 | 111797031 | `3de78288613e458dadeec6c7cbb8e6ced2d6c0e791d3b3fc29ab580d7ccaa278` |

Release 396430261 / `v5.2.12` is immutable and not prerelease; its historical
technical HOLD/signing limitations remain. Release 449714451 / `v5.2.17` is an
immutable **Unsigned UAT prerelease**. Neither publication certifies customer GO.
Published checksum documents are [SHA256SUMS.txt](https://github.com/binlabongbom/komi-report-v5/releases/download/v5.2.12/SHA256SUMS.txt)
(asset 588011517) and [CHECKSUMS.sha256](https://github.com/binlabongbom/komi-report-v5/releases/download/v5.2.17/CHECKSUMS.sha256)
(asset 762629537). The connector did not return their text bodies; document
metadata/digests are retained separately. Their contents and installer bytes have
not been independently compared here. No downloaded file is represented as verified.

5.2.4 remains a separate installed-provenance gap, not a substitute using 5.2.12
layout/schema. See `UPGRADE_5_2_4_BASELINE.md`.

## Who supplies what, and when work can advance

| Gate | Needed from release owner | Work already possible / condition to advance |
| --- | --- | --- |
| Public-input review now | Approved public issuer bytes + raw digest/publication/rotation/custody reference; approved public publisher identity/signing decision | Inspect public syntax/hash and missing-input report. No private material or Host change needed. |
| Closed internal pilot installer build | Explicit authorization for exact clean SHA/CI, approved issuer input, reviewed Windows x64 build-only closed profile and artifact/distribution policy | Current dry-run remains HOLD. Only after those inputs/profile are approved may a separate build be authorized; no automatic installer-lab step. |
| Install/uninstall coexistence lab | Approved exact artifact/hash and dedicated disposable fixture VM/snapshot/account/evidence plan | Execute the separate [VM runbook](VM_COEXISTENCE_ACCEPTANCE_RUNBOOK.md) only with lab authorization. No VM is accessed by this slice. |
| Positive Collector/boot/rollover/Roaming pilot | Trusted old-writer drain/exclusion, same scope/epoch continuity, new per-machine registration/vault readiness and checked cutover | Current production Collector stays closed. Disabled tasks are expected; do not enable them to obtain positive evidence. |
| Native update / customer delivery | Real update authorities/policy pin, trusted installed broker/ACL/private delivery; Valid signature plus approved publisher; installed/native acceptance and release decision | Existing signing, policy, broker and delivery gates stay intact. Green source CI and public asset references never close these gates. |
