# Composite policy + commit-proof ingress: real hook, lab broker only

Parent: `3debc143f832a2b7b872d5c499a98cb55fbf1fe1`.
Production collection, managed-scope/receipt providers and enrollment remain
closed. This adds a dormant pure verifier and a lab-only broker double, not an
installed broker, policy loader, authority endpoint or native activation path.
App/schema 35, version, registration and existing standalone semantics remain.

## Concrete path exercised

1. Reuse the existing real offline peer invitation/contact/member registration
   fixture and its current group/device/settings/epoch. An explicit *synthetic*
   registration context registry maps receiver member B to the test installation
   UUID/public-key hash and registered tenant. LAN membership is not treated as
   Host registration/enrollment; the latter is a test double, not deployed proof.
2. The actual fenced durable lab authority accepts two reads via the existing
   collector adapter. Its witnessed ledger has immutable work receipts and Web
   observations. A fixture signer uses `lookup_lab_receipt()`/authority inspection
   before signing, so no uncommitted candidate can acquire a commit proof.
3. `CompositePolicyBrokerLab.verified_receipt(member, managed, event_id)` implements
   the existing protected hook, installed by pytest in memory only. It requests
   new policy/receipt challenges per lookup, obtains the fixture proof bundle,
   reuses real peer authorization/current scope and the new composite verifier,
   then rechecks the receiver's registration context, trust snapshot and member.
4. Existing `require_peer_append` joins that result to the incoming event and
   current DB group/device/settings/epoch/member inside the real write transaction.
   `PeerWebDelivery.receive()` and `WebCatchup.receive_page()` call it before insert
   and before commit. The lab callback is not a replacement receive/report path.
5. Existing report snapshot/raw history and Excel export prove accounts `001=3`,
   `007=7`, daily `3+7`, total `10` from original absolute `500 -> 503 -> 510`.
   Repeated delivery leaves observation and accounting-table hashes unchanged,
   retains the zero-prefixed text IDs and creates no second billable delta.

The protected **managed inventory must remain assigned on revocation/outage**.
It must not be derived by filtering only currently valid policies: dropping the
scope would select the old unmanaged path. The fixture keeps the managed scope
fixed while proof fails. No production inventory provider was enabled or changed.

## Dormant signed commit-proof contract

`source/services/roaming_commit_proof.py:verify_policy_commit()` first calls the
existing signed policy/status verifier using explicit protected expected context,
issuer keys, time and policy challenge. A valid receipt cannot override revoked,
unknown, absent, stale, wrongly bound or non-Roaming policy.

Only then verify a second signed envelope, with exact fields:

| Field | Binding |
|---|---|
| `format` | `komi.roaming.commit-proof.v1` |
| `audience`, `algorithm` | Prior policy audience plus `/commit-proof`, Ed25519 only |
| `authority_id` | Exact authority approved by the policy |
| `policy_sha256` | Exact approved complete canonical signed policy digest |
| `installation_id`, `tenant_id` | Exact receiver registration expectation |
| `receipt` | Existing AppendReceipt fields: authority, canonical scope, event_id, origin, observed_at, work key, positive integer term/sequence |
| `challenge` | The broker's new independent unpredictable 32-byte receipt challenge |
| `issued_at`, `expires_at` | Attestation issued within policy validity and now; now strictly before expiry; maximum 30 seconds and no later than verified policy/status validity |
| `signature` | Canonical base64url Ed25519 signature under the policy-pinned authority receipt key, never a peer/issuer key supplied in the envelope |

Reuse existing canonical Ed25519, strict bounded document/time/key helpers and
`receipt_matches()`. Only after both signatures/context checks succeed return
the existing AppendReceipt type for the existing peer hook. No source reads,
DB mutation, policy provider, key generation, transport, local enable flag or
new report/billing formula exists in this verifier. The lab broker is only in
`tools/lab`; no production code imports, constructs or registers it.

**Freshness is the attestation's**, not the meter sample's age. An immutable
accepted historical commit can be freshly confirmed during catch-up, preserving
its original observation time and delta. A valid prior-term committed append is
not an uncommitted stale writer. A stale/expired attestation, replayed challenge,
wrong event/epoch/key/authority or missing receipt refuses. The authority must
reject stale writers atomically when appending; this client proof cannot create
that server-side fence or infer a commit from a local/pending meter reading.

## Actual negative and positive evidence

40 new cases exercise both real ingress routes. They refuse signed revoked/
unknown/standalone policies, missing policy, wrong installation/tenant/epoch,
missing/expired receipt, old challenge, wrong policy digest, receiver, epoch,
sequence type and authority/key. A previously valid proof with the same event,
policy and unexpired signature cannot be reused for a new broker challenge.

A signed revocation appearing at the second hook call (after insert, before
commit) rolls back observations, raw daily counters, subject/day records and
billing-ledger hashes. Catch-up cursor stays zero. Mixed accepted/uncommitted
batches roll back as a unit; a membership-valid local sample with a different
read ID has no central receipt and cannot be signed. A disappearing registration
context refuses rather than continuing with the first cached snapshot.

The checks observe signed state at each lookup; they do not make remote
revocation and local SQLite commit one distributed transaction. Revocation after
the final signed response is outside this synthetic proof. The native broker
and authority must define the authorization point and revocation/freshness
semantics; server-side writer fencing must still be atomic at the actual append.

Existing report/history stays visible after refusal, including the already
accepted first sample. Legacy standalone/member import tests remain unchanged.
No real trust/key/context is supplied: issuer and authority keys are ephemeral
fixture values, peer registration is synthetic and the per-receiver registration
registry is explicitly a fake. No test key or signed policy is deployed/exported.
The inherited pytest collector admission is an explicit test-only fake; the real
collector/provider defaults are checked closed in a clean child and CI.

```sh
source/.venv/bin/python -B tools/ci/run_desktop_tests.py --batch-size 1 --output-dir /tmp/komi-composite-evidence --files test_policy_commit_composite.py test_roaming_policy.py test_protected_peer_ingress.py test_roaming_ingress_contract_lab.py test_roaming_collector_adapter_lab.py test_peer_delivery.py test_web_catchup.py
```

Expected 142 cases, with separate root acceptance contracts. Windows validation
runs tests only and retains synthetic text JSON/XML/logs, not keys/DBs/Excel or
private evidence. No native install/build/signing/host/task/VM/printer operations.

## Exact components not provisioned or natively tested yet

- **Receiver registration context provider:** native protected broker must bind
  its actual peer member identity to its existing registered installation/key,
  tenant and explicit enrolled device/epoch/settings, current approved policy
  digest/revisions and dedicated issuer pins. Implement the lab `context(B)`
  equivalent from authenticated registration evidence, never ordinary DB/env or
  a peer-supplied document. Missing/revoked policy retains managed hold assignment.
- **Authority status/commit-proof service:** provision a company-controlled
  authenticated service whose receipt signing key stays at the authority. It
  must inspect the real witnessed durable commit under the correct device/epoch
  fence before issuing this envelope. Neither pending/local evidence nor an
  availability election may mint it. The lab `proof(...)` callable is not a host.
- **Protected transport and time/restore state:** native broker must authenticate
  the actual authority route against an approved protected endpoint registry and
  policy TLS SPKI pin before disclosing/requesting proofs. Add trustworthy time,
  fresh single-request challenges, revocation/enrollment revision high-water and
  durable restore witnesses. The lab has no TLS or protected storage and does
  not prove those properties across an installed broker/server restore.
- **Native hook wiring/cutover:** register the protected implementation of the
  existing verified_receipt hook only after protected managed inventory, installed
  identity/trust/ACL ownership and writer exclusion are proven. Default production
  getters still return empty/None and collection is false. This patch provides
  no loader, launcher, privileged execution, alternate activation or installer.
- **Specific installed tests:** under actual batch logon prove receiver identity/
  vault and broker/context binding; revoke policy between pre-insert/pre-commit
  proof checks; disconnect authority then rejoin without local billable fallback;
  stale writer return and authority/receiver restore must not duplicate or lose
  accepted history. Compare the same original observations through real UI/Excel
  and preserve pending unknown ranges. No real two-node or physical result is
  claimed from these synthetic transaction tests.
