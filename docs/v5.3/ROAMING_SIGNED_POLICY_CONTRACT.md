# Draft signed Roaming authority policy: dormant verifier only

Parent: `a5762623f6f4e4aae21fea1830e51687f4ef5897`. This is a proposed wire
contract with a pure read-only verifier, not enrolled trust or runtime admission.
Schema 35, app version and defaults do not change. No active runtime loader imports
it. Existing standalone collection/history semantics remain unchanged; a
registered installation is not automatically a Roaming installation.

## Existing foundations and the missing binding

Reuse `DraftV1SigningAdapter`: canonical UTF-8 JSON and raw-key Ed25519 verification,
plus the existing installation public-key hash and exact `ReadScope` fields.
Registration's success/inventory and token-based local entitlement do not supply
a signed authority enrollment. Peer membership authenticates a LAN group; its
`group_id` is not proof of the registration tenant. Existing
`protected_scopes() == ()`, `verified_receipt() is None`, and collection permission
false remain unchanged. No key bundle, environment, DB preference or local file
loader is added for this contract. No policy issuer or transport is implemented.

## Two domain-separated signed documents

`source/services/roaming_policy.py` verifies one installation and one scope per
policy; there are no wildcard/list/automatic legacy enrollment semantics.

| Policy envelope field | Required binding |
|---|---|
| `format`, `audience`, `algorithm` | `komi.roaming.authority-policy.v1`, `komi-report-v53/roaming-receipt-admission`, `Ed25519` |
| `issuer`, `kid` | Exact expected issuer and explicit protected `(issuer,kid)` public-key mapping; never a key supplied by the document |
| `policy_id`, `revision` | Known canonical UUID and exact current positive revision |
| `installation_id`, `installation_public_key_sha256` | Canonical installation UUID and SHA-256 of its existing raw public key |
| `tenant_id`, `registration_id`, `registration_revision` | Exact registered tenant/enrollment identity and current registration generation, not a company display name or inferred LAN ID |
| `scope` | Exact existing `company_id`, zero-based `slot`, `serial`, `settings_revision`, `epoch_id`; registered tenant/LAN mapping must be independently established |
| `authority` | Exact approved opaque `id`, canonical raw Ed25519 `receipt_public_key_base64url`, SHA-256 of approved TLS SubjectPublicKeyInfo DER |
| `issued_at`, `not_before`, `expires_at` | Strict aware UTC wire timestamps; issued <= valid-from <= now < expiry; bounded lifetime |
| `mode` | Only `fenced-only`; local/standalone fallback is not an option |
| `signature` | Canonical unpadded base64url of raw 64-byte Ed25519 signature over every other field |

The status envelope is `komi.roaming.policy-status.v1`, audience above plus
`/status`, with the same issuer/key verification domain and standard
`algorithm/issued_at/expires_at/signature` fields. It contains:

- `policy_sha256`: SHA-256 of the **canonical complete signed policy**, including
  its signature. Whitespace/order in transport JSON is not policy identity.
- `challenge`: canonical base64url of the caller's fresh unpredictable 32 bytes.
- `policy_state=active`, `registration_state=registered`,
  `enrollment_state=roaming-enrolled`. Revoked, unknown, suspended, standalone or
  legacy values are refused. A fresh signature alone does not override a hold.

The draft verifier caps policy life at 3600 seconds and challenge response life
at 60 seconds. These are conservative proposed protocol bounds, not enabled
runtime policy settings. The status must be issued after policy validity begins,
remain within its expiry, match the new challenge and pin the exact policy digest.
A revoked/unknown issuer key is absent from the protected trust snapshot and
cannot verify. No fresh authoritative status means refusal, no cached/local
fallback. These limits do not establish a real authoritative clock or network.

## Explicit protected context, never local assertions promoted to trust

`verify_authority_policy(policy_bytes, status_bytes, expected=..., trusted_keys=...,
now=..., challenge=...)` accepts bounded UTF-8 JSON bytes, strict exact fields,
no duplicate keys, canonical key/signature encodings and typed revisions.
`PolicyExpectation` pins the installation/key, tenant, registration generation,
current scope/authority, policy UUID/revision **and canonical approved policy
digest**. The key table, expected context, fresh challenge and aware current time
must all come from a future protected caller. Omission refuses. Neither signed
input may select its own expectation, key store, endpoint or enabled flag.

This API does not establish the provenance of those explicit Python arguments.
A dataclass constructed from untrusted local JSON is not a protected context.
No factory/provider currently supplies them in production. Test fixtures pass
only ephemeral generated keys and synthetic identities. There is no production
key generator, issuer tool, anchor enrollment, secret store or policy CLI here.

The returned `VerifiedAuthorityPolicy` is a cryptographic comparison result,
not `ManagedScope`, `AppendReceipt`, membership, writer lease or permission to
collect/commit. It does not open `protected_scopes`, load receipts, start the
collector, change a database, authorize old history or enroll a legacy user.
The original peer registration and in-transaction current scope checks remain
necessary for any future adapter. Authority receipt signatures and atomic
commit-time fencing are separate requirements; policy validity supplies neither.

The pure verifier consumes no nonce, writes no rollback floor and fetches no
revocation source. Rechecking the same valid inputs is deterministic, without
any meter/billable operation. A new challenge rejects the prior valid response.
A production caller must generate a fresh nonce per admission check, bind it to
one request and consume it safely, use trustworthy time and fresh server state,
and protect monotonic enrollment/policy high-water state across restart/restore.
No claim of replay protection across a deployed broker restart is made here.

## Required real inputs and deployment decisions

1. Registration owner defines a signed authoritative enrollment/current-status
   source and an authorized Roaming issuer distinct from emergency, update and
   Authenticode roles. Public trust pins/rotation/revocation and access policy
   must be approved. No existing registration endpoint or company host is assumed
   to provide this service; no URL/private host/address is published here.
2. A protected provider proves possession of the installed identity and obtains
   the actual active registration ID/generation, tenant and explicit Roaming
   enrollment. It must use the existing identity with `create_if_missing=False`;
   a missing/replaced key requires reviewed re-enrollment, never silent key creation.
   It corroborates the tenant-to-LAN-group and selected device/epoch/
   settings mapping. Local stored status or a legacy/offline license is not an
   enrollment attestation. Existing standalone installations stay unmanaged.
3. Protected provisioning supplies the approved canonical policy digest/revision,
   authority identity/public receipt key/TLS pin and an authenticated endpoint
   registry. The issuer signs no policy for an unapproved scope. Private signing
   keys and credentials remain outside repo/app data/ordinary user preferences.
4. Company-operated authority/status service and protected broker supply fresh
   challenge-bound status, authenticated registration/identity binding, trusted
   clock, consumed-nonce discipline and durable rollback/revocation high-water
   witnesses. Authority outages permit no new billable commits; retain pending
   evidence separately. No two-node local fail-open fallback.
5. A separately reviewed runtime adapter verifies signed per-event authoritative
   receipts, registration/member identity and exact current scope at every
   billable ingress transaction; the authority atomically rejects stale writers.
   Only then consider protected cutover/provisioning/installer integration, with
   explicit approval and writer exclusion. This change supplies no such adapter.
6. Windows installed boot/batch-vault, two-node failure/rejoin, unknown intervals,
   report/Excel and physical acceptance remain real lab gates after private
   artifact/trust/provisioning decisions. Synthetic verification is not pilot UAT.

Private policies contain installation and device identifiers. Keep actual
payloads, registration artifacts, host locations and private evidence out of the
public repository, Page and Actions artifacts. Only sanitized source, static
contract documentation and ephemeral-key synthetic tests are published here.
No real VM, printer, customer data, build, release signing, deployment or merge.

## Verification

54 new cases exercise valid read-only binding and wrong issuer/audience/key,
installation/tenant/registration/policy revision, every scope component, approved
policy digest/authority pins, expiry/unknown time, revoked/unknown/legacy status,
replayed challenge, missing inputs, strict parsing and local enable/fallback
attempts. Existing registration, peer admission and legacy receive paths run
alongside them. The independent reference digest uses canonical JSON directly,
not the verifier's own returned value. The DB file hash remains unchanged.

```sh
source/.venv/bin/python -B tools/ci/run_desktop_tests.py --batch-size 1 --output-dir /tmp/komi-roaming-policy-evidence --files test_roaming_policy.py test_protected_peer_ingress.py test_roaming_ingress_contract_lab.py test_registration_policy.py test_registration_envelope.py test_v5_2_runtime.py test_peer_delivery.py test_web_catchup.py
```

Expected: 167 cases. Windows validation uses locked dependencies and no
release/build/issuer/task/host actions; only synthetic text evidence is retained.
