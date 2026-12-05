# Closed-pilot Windows build-only proposal — HOLD

This is the workflow-structure handoff after
[79af9465](https://github.com/binlabongbom/komi-report-v5/commit/79af9465407203ff71c139c0d9ba39c448cbfcc9).
It is a **proposal, not an enabled build workflow or a build authorization**.
No compiler, installer, signing operation, dispatch, install, deployment, update,
VM, customer data or private input was used to prepare it. Existing application,
activation, signing, update and schema code is unchanged.

## Why this cannot safely be enabled here yet

Read-only GitHub API observations on **2026-12-05, 10:39 UTC**:

| Observation | Exact evidence | Consequence |
| --- | --- | --- |
| Source repository is public | [`GET /repos/binlabongbom/komi-report-v5`](https://api.github.com/repos/binlabongbom/komi-report-v5): `private=false`, `visibility=public` | Public source is usable; a public Actions run is not a private build/evidence control plane. |
| Main has no reported branch protection | [`GET .../branches/main`](https://api.github.com/repos/binlabongbom/komi-report-v5/branches/main): `protected=false`, protection disabled, required checks off; head `af5c1f77d77a3d92454a04c26340a963e3e05835` | Do not assume enforced review, status checks or non-bypassable approval. No protection settings were changed. User's no-main/no-publish boundary still applies. |
| No applicable rulesets returned | [`GET .../rulesets`](https://api.github.com/repos/binlabongbom/komi-report-v5/rulesets): `[]` | No repository ruleset was observed. This is a point-in-time observation, not a permanent policy guarantee. |
| Ordinary artifact downloads require sign-in and repository read access | [GitHub artifact access documentation](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/download-workflow-artifacts) | Repository read access does not limit public-repo artifacts to the pilot audience. Short retention, a hidden name, an environment name and a checksum do not make those artifacts private. |
| An unknown environment can be auto-created without protection | [GitHub environment documentation](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments) | `environment: closed-pilot-build` is only a proposed name. It is not proof of reviewers, permissions or owner approval. Private-repo protection feature availability must be checked for the owner's actual plan. |

No private orchestration repository, approved private destination/audience/access
review, or real approved public trust artifact was provided to this inspection.
This does **not** assert that the organization lacks them. Secret values, public
repository-variable values, signing containers and operator profiles were not read.

The existing `windows-installer-candidate.yml` has a customer flag, application
install-lab continuation and `upload-artifact`. Its caller's default is not a
closed-pilot admission policy. **Do not dispatch or reuse that workflow for this
pilot.** It is unchanged, so this work cannot prevent a separately authorized
administrator from invoking historical workflows. It adds no route to them.
The new branch does not match their installer push triggers; no workflow is added
to `.github/workflows`, and no Actions dispatch is performed in this task.

## Concrete, deliberately non-runnable definition

[`proposals/closed-pilot-build-only.yml.example`](proposals/closed-pilot-build-only.yml.example)
is JSON-syntax YAML so stdlib tests can parse the exact definition without fetching
dependencies. It is outside `.github/workflows` and has **both** a literal false
job condition and a permanent first-step exception. Missing admission and handoff
adapters also throw. Even moving/renaming the file does not enable a build.
Removing these barriers is a future reviewed implementation change, not a dispatch
input, repo variable or operator workaround. There is no positive approval fixture
or synthetic trust format that production can consume.

The definition specifies:

- Manual-only dispatch; one fresh hosted Windows x64 build job, no persistent
  production/self-hosted runner; serialized runs without cancellation mid-build.
- Exact 40-character source SHA, issuer raw-byte digest, approved public signer
  DER digest and references for private destination/access/issuer review. There
  are no defaults, credential, command, URL, path, arbitrary flag or `approved`
  boolean inputs. All dispatch fields are **untrusted request selectors**.
- Private orchestration required before checkout. Checkout selects that exact
  public source SHA, uses no persisted credentials, checks HEAD and cleanliness;
  checkout/setup actions are pinned to full commits observed from their official
  tags (`checkout` v7.0.1, `setup-python` v7.0.0). Dependency locks and toolchain
  belong to the approved source, not the orchestration repository's moving ref.
- Existing builder only: `--closed-update-pilot --unified --virtualized`, first
  `--preflight-only`, then later a separately authorized real build. No customer
  profile, dirty/ARM override, application launch, service command or install lab.
- **`RC_MANIFEST.json`**, not the customer workflow's `WINDOWS_MANIFEST.json`.
  Source SHA/profile/unified identity must match, `release_decision=HOLD` and
  `production_go=false`. The builder's CLI returning zero never authorizes delivery.
- No reusable workflow, downstream install job, `workflow_run`, production update
  policy, upload action, cache, release, Pages, public download link, or updater
  enablement. The final handoff is an explicit HOLD until a private adapter exists.

The proposal is incomplete by design at its named admission/signing/delivery
boundaries. It is not an executable workaround for missing organization controls.
The static tests enforce this particular held proposal; they are not a general
Actions security validator or an approval service.

## Work required before replacing any HOLD

The owner must first choose a private control plane and fixed destination. Keep
the public source repository unchanged in visibility unless separately authorized.
A private orchestration repository is one option, not an assertion that it exists
or an automatic approval for ordinary artifacts there. Build logs, failure output,
runner storage and evidence must have the same approved access boundary as binaries.

| Order / boundary | Required implementation and evidence | Refusal condition |
| --- | --- | --- |
| 1. Control-plane and source approval, **before candidate code/dependencies execute** | Protect the private workflow's exact revision; verify actual environment reviewers (no self-review), bypass policy, branch/tag selection and plan support; bind build-only approval to exact source **and workflow** SHA, successful source CI, purpose, expiry, reviewer, destination and audience. Reject moved refs, forks, stale approval and mismatches. Checkout public source using read-only access. Review pinned actions and source/dependency scripts before granting any authority. | Public/missing/unknown visibility or ACL; unprotected or unverified approval; a user-supplied digest/checkbox without trusted review. A named environment or approval record ID alone is insufficient. |
| 2. Approved public inputs and toolchain admission, **before compiler preparation/build** | From a separately reviewed protected channel, retrieve only exact owner-approved public issuer bytes; compare raw SHA-256 to the approved record, then reuse `parse_offline_license_public_keys` and existing staged build pinning. Bind key IDs/rotation/custody reference. Admit fixed hash-pinned compiler/runtime dependencies and authentic publisher/toolchain identities. Fail before executing a compiler on any failure. | Missing organizational provenance, dev/synthetic issuer, unknown fields/private material, substituted digest, arbitrary source-controlled input path or unapproved toolchain. No new key generation. |
| 3. Signing and final-byte verification, **before any export** | Approve signing policy and public publisher certificate DER SHA-256. Use a separately reviewed signing mechanism with no signing credential/token exposed to candidate dependency/build scripts. Verify actual final signature validity **and approved certificate identity**, hashes, sidecars and artifact/manifest/payload binding; rebind final signed bytes if signing changed the artifact. Record runtime pins/side-by-side identities and closed gates from actual output. | A builder `Valid` result without approved publisher identity, name/CN/SHA-1 thumbprint in place of DER SHA-256, historical unsigned HOLD or synthetic signer as approval. No unsigned exception is granted here; native update still requires its genuine signature gate. |
| 4. Private handoff, **before declaring a pilot candidate delivered** | Implement a fixed allowlisted destination/access adapter, scoped identity outside candidate execution, exact recipient groups, access audit, retention, revocation and failure cleanup. Record artifact/final manifest digests, exact source/workflow/run identity and private receipt. Test unauthenticated **and authenticated non-member** denial and permitted-reader download hash. Keep signed URLs/tokens/private metadata out of public logs and job summaries. | Missing/unknown audience, ACL, private storage or access test; arbitrary dispatch URL; copy-to-public fallback; broad wildcard output. Never use this public repo's Actions artifacts, caches, releases, Pages, issues, Git, comments or logs for binaries/private evidence. |
| 5. End-of-job containment | Fresh runner, fixed isolated directories, no customer profiles/DB/credentials, cleanup on success/failure/cancel; verify private evidence stays available only in approved storage and temporary payloads do not persist in caches or shared runners. Do not launch the output to claim smoke/install success. | Persistent unreviewed runner/storage or unverified cleanup. Build success remains separate from installed acceptance. |

An authorized transport adapter must not accept dispatch-supplied commands,
installer paths or upload URLs. A future signing/transport job must not execute
arbitrary code/metadata from the build with privileged authority. Approval and
input paths must be owned by the trusted private control plane, not the candidate
or a lower-privilege writer. This turn adds no such privileged adapter.

Emergency issuer, Windows publisher and update authorities remain independent:

- Emergency source pin is still empty. Only genuine approved public input may be
  pinned in an eventual temporary build payload; source is not provisioned here.
- Update policy pin stays `None`, native broker/delivery absent, Collector gate
  stays closed. An internal closed build does not require enabling these runtimes.
- Actual update enablement still requires approval/receipt public keys, full pinned
  policy, signing identity, trusted installed broker/ACL, writer admission and
  delivery. No build approval is permission for activation, cutover or promotion.

## Validation performed now and remaining parallel work

Run the static/fixture entry point, with no dispatch/build/real public bundle:

```text
python -B -m unittest discover -s tests/acceptance -p test_closed_pilot_workflow_proposal.py -v
```

Tests parse the real example; reject public-upload/cache/reusable-workflow,
automatic event, writable-token, unpinned checkout, symbolic-ref, customer-profile,
lost HOLD barrier and stale manifest mutations; verify existing workflow/runtime/
schema/build contracts are unchanged. Source-only checks do not claim Windows shell,
compiler, signing, private storage, access control or installed behavior passed.

Independent remaining work, in priority order to reduce time to real UAT:

1. **Owner: private control plane/destination/access review + exact revision build
   authorization.** This unlocks secure orchestration work; can proceed alongside
   real public issuer and public signer/rotation/custody review. No private key
   should be posted in chat, repo or evidence. Public API observations must be
   rechecked at admission time; they are not an enduring trust record.
2. **Code/infrastructure: implement and fixture-test the three missing trusted
   adapters** (admission/toolchain, signing/final bytes, private handoff/cleanup)
   in the approved private control plane. Test wrong SHA/digest/issuer/publisher,
   expired approval, missing ACL, non-member download, failure/cancel and attempted
   public fallback. Replace HOLD only after reviewed evidence, then obtain a
   separate explicit build authorization. No app installation may follow build.
3. **Lab preparation, independent of issuer work:** reserve disposable Windows
   x64 snapshots and 5.2.4/12/17 installed provenance/sanitized-copy evidence; use
   [the coexistence runbook](VM_COEXISTENCE_ACCEPTANCE_RUNBOOK.md) and historical
   baseline requirements. Published 5.2.12/17 checksum references are not installed
   proof; 5.2.4 must retain its own provenance gap. No lab action occurs here.
4. **After separate artifact and lab approval:** genuine install/uninstall,
   side-by-side old DB continuity, preview/staging import/reconciliation, real
   UI/Excel and rejected/corrupt-upgrade recovery. Record actual final artifact
   and installed identity; do not label fixture coverage as installed upgrade.
5. **Before positive five-day Collector/MFP/Roaming UAT:** real registration,
   trusted checked cutover/old-writer drain/exclusion, same identity/epoch meter
   continuity and safe rollback preserving new writes. Current Collector remains
   disabled; never enable it merely to obtain a green boot/restart/midnight or
   two-machine handoff result. Physical print/meter evidence and authorized
   account limits remain a separately approved lab step. Closed UI/import UAT
   and positive Collector UAT have different prerequisites.
6. **Before customer delivery / live Auto Update:** installed UAT, actual publisher
   signature/identity, real update policy/broker/private delivery, owner release
   decision. No release/publish continuation exists in this proposal.

No Windows CI is dispatched this turn. Prior source/readiness Windows evidence
remains [47509569576](https://github.com/binlabongbom/komi-report-v5/actions/runs/47509569576)
at `79af9465`: **47 passed / 0 skipped**, metadata/read-only fixtures only. It is
not a test result for this proposal, an installer or a private destination.

Follow-up: the executable [handoff fixture matrix](CLOSED_PILOT_HANDOFF_FIXTURE_MATRIX.md)
checks final-byte/manifest/source joins and simulated destination/recipient refusal
cases in tests only. It does not implement the missing trusted adapters or remove
any HOLD in this proposal.
