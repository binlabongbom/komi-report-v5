# Closed-pilot handoff acceptance matrix — fixture only

Successor to [f6bdf0e6](https://github.com/binlabongbom/komi-report-v5/commit/f6bdf0e6910328917c0f13524f4383fda2d85a35).
This closes a **test-contract gap**, not a production delivery implementation or
signing defect. No real installer, signature, key, credential, endpoint, upload,
dispatch, VM or customer data is used. Runtime/schema/workflow gates are unchanged.

## Existing checks reviewed and reused

| Existing implementation / direct coverage | Why this slice is still needed |
| --- | --- |
| `source/tools/release_evidence.py::sha256_file` and `write_release_evidence` hash artifact bytes and emit `artifact_sha256`, source identity, RC manifest and checksum sidecar. `source/tests/test_prebuild_pilot_contracts.py::test_metadata_evidence_cannot_self_promote_closed_pilot` covers the closed profile. | Reuse the actual streaming `sha256_file` in the new test oracle. An earlier manifest does not prove the file remained unchanged after a later signing/byte-change step. No builder is invoked here. |
| `source/tests/test_update_test_ring.py::test_signed_receipt_pins_raw_approval_provenance_and_artifact_bytes` and `test_changed_artifact_or_raw_manifest_cannot_be_reused`; `source/tests/test_update_receipt_admission.py::test_substituted_handoff_bytes_are_rejected`. | These cover the existing synthetic update/receiver contract, including raw-byte pins. They do not assert private destination/recipient ACL joins for a closed-pilot build handoff. They were reviewed, not rerun as a new signing operation in this task. |
| `source/tools/build_pilot_bundle.py::verify_candidate` / `source/tests/test_phase5_pilot_release.py` check the historical **5.1 unsigned** candidate. | Its version/profile and unsigned-policy contract cannot be reused as approval for 5.3 after signing. It is unchanged and not called by this matrix. |
| `tests/acceptance/test_closed_pilot_workflow_proposal.py` freezes the held workflow structure, correct RC filename/profile, and unchanged production/actual-workflow inventory. | Structural tests do not exercise a final file plus destination/recipient evidence. Keep those guards and add this narrowly scoped matrix. |

The post-sign/private-delivery adapter is absent. Therefore there is no honest
production entry point for these new access checks yet. The deliverable is an
executable **acceptance oracle in the test module only**; production must never
import it or accept its observations as authorization.

## Run the actual local test entry point

From the repository root, using Python 3.12+ or the project's prepared environment:

```text
python -B -m unittest discover -s tests/acceptance -p test_closed_pilot_handoff_matrix.py -v
```

The test creates its own disposable `.fixture` file and miniature
`RC_MANIFEST.json`. Final bytes are a fixed inert prefix plus a literal
`POST-SIGN BYTE CHANGE FIXTURE ONLY; NO SIGNATURE` suffix. They are not PE/executable
bytes and are never launched. The suffix models the fact that signing can change
bytes; no signing function or mock certificate is created/called.

Source revision is the exact reviewed base SHA. The final hash is independently
derived from known literal bytes with `hashlib` in the fixture; assessment rehashes
the actual file through the existing build-evidence hasher. The expected source,
raw manifest hash, final hash/length and private audience context are frozen
separately from mutable observations. No manifest-provided path is followed.

Destination/recipient observations are **in-memory Python test objects**, not a
receipt, schema, CLI input format, signed policy, approval service or production
ACL adapter. The command has no artifact, destination, recipient, key or evidence
file arguments. A 15-minute maximum observation lifetime is an explicit test
assumption; the real owner must approve the actual freshness/expiry policy.

## Executable cases and expected outcomes

| Scenario | Expected fixture result |
| --- | --- |
| Known final bytes + exact source/raw manifest/observation join + matching current private recipient evidence; repeated read | Consistent, source/evidence bytes unchanged; **decision HOLD, delivery_authorized=false, authenticode_verified=false, uploaded=false**. |
| Manifest retains pre-sign hash; final file/manifest missing; truncated or changed final bytes | Inconsistent; recorded pre-sign digest cannot replace hashing the final file. |
| Untrusted manifest, post-sign/access records and downloaded hash all rebound to changed bytes | Inconsistent against the separately frozen expected context. Matching attacker-controlled records do not establish trust. |
| File changes while hashing or after a successful earlier assessment | Inconsistent on the changed observation/recheck; previous success is not permission to send later bytes. |
| Branch, short SHA, wrong SHA, case-normalized SHA, other version, dirty source, other profile/file or promotion claim | Inconsistent; only exact approved identity and closed HOLD state match the fixture contract. |
| JSON reformatting with unchanged semantic fields; wrong raw manifest hash in any observation | Inconsistent; the review pins raw manifest bytes and every evidence join. |
| Missing post-sign/destination/recipient observation | Inconsistent; no assumed private destination or authorized audience. |
| Public, internal, unknown or missing destination **or recipient-evidence** visibility | Inconsistent. A name or "internal" label is not reviewed private access. |
| Missing/false/non-boolean unauthenticated or authenticated-nonmember denial observation | Inconsistent even when the label says private. These are simulated observations, not actual access tests. |
| Different destination, audience or ACL revision across observations | Inconsistent even when file hashes match. |
| Missing, partial, expanded, duplicated, malformed or unobserved recipient set | Inconsistent; fixture membership must exactly match expected recipients. |
| Authorized-download digest is absent, wrong or still pre-sign | Inconsistent; expected download bytes must be the same final file. |
| Evidence expired, future-dated, unbounded, missing timestamps or checked with a naive clock | Inconsistent; observation start is inclusive, expiry exclusive. Destination and recipient freshness are checked independently. |
| Fixture stage relabeled as actual Authenticode validity | Inconsistent. No fixture can establish a genuine signature. |

Assessment snapshots assert read-only behavior. The mutation-during-hash case
explicitly performs its own controlled write on inert test bytes and expects
refusal. Observations contain only generated fixture identifiers/error categories,
not customer identities, certificate contents or secrets. Normal unittest failures
may show source-code paths. All temporary fixture files are removed.

## Remaining dependencies before real UAT

1. Owner-approved private orchestration/destination/audience, enforced workflow
   approval and exact source/workflow authorization; real approved **public**
   issuer and publisher identity/signing decision. No private material belongs in
   repo/chat/test artifacts. Existing proposal HOLD barriers remain in place.
2. Trusted adapters must obtain authentic observations rather than these test
   objects; bind final bytes, raw final manifest, review identity, exact destination,
   audience/ACL revision and approved freshness. The fixture is an acceptance
   expectation, not implementation proof for those future adapters.
3. On an authorized private Windows build/signing path, verify the actual final
   file, Valid signature plus approved signer DER identity, updated manifest/
   sidecar hashes and final downloaded bytes. A filename or builder exit code does
   not prove signing. This task neither signs nor dispatches that work.
4. On the approved private destination, separately prove permitted-reader
   download hash and unauthenticated/authenticated-nonmember denial, membership,
   revocation, retention and cleanup. No real access endpoint is contacted here.
   A pre-upload pathname hash has a time-of-check gap: a future transport must bind
   the exact bytes it reads/sends and confirm final received bytes; this local
   oracle cannot grant authority or guarantee a later upload's file identity.
5. Installed coexistence/recovery, genuine UI/Excel, checked Collector cutover,
   boot/midnight/restart and five-day roaming/MFP UAT remain separately authorized
   lab gates. Synthetic handoff consistency establishes none of them. Native
   Update/Collector activation remains closed; there is no promotion to customer.
