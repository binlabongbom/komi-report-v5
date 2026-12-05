# Actual localhost TLS at the composite policy/commit boundary

Parent `e87eb19063819a6cb8bce364d9cda08a6cca9bbe`.
This work adds a loopback-only **lab** transport, with real socket/mTLS/JSON and
signature checks. No production app source, default, schema 35, version, trust
store, enrollment, task/service or installer changes. The actual protected
receipt/context/broker providers and collection remain disabled.

## Reuse and specific gap

The company Registration client uses verified public-Host HTTPS, no redirects,
and a separate token/bootstrap purpose; Windows public-Host trust uses CryptoAPI.
It is not an installed Roaming native broker and provides no approved authority
CA, mTLS client identity or authority pin. No company endpoint was contacted.

Existing `roaming_mtls.py` already uses real TLS for the durable authority poll
lab, but carries neither the signed enrollment/status contract nor fresh signed
commit proofs through the composite transactional hook. The previous composite
broker's proof callback was an in-memory test object. Its signed policy TLS SPKI
pin was not a real network/certificate check. That missing join is exercised here.

Reuse the supported production `PeerHTTPSClient`, `PeerHTTPSServer` and
`tls_context`: mandatory certificate verification, TLS >=1.2, hostname checking,
client-certificate authorization, bounded framing/deadlines, no proxy, redirect,
HTTP downgrade or transport write retry. No production transport code is patched.
The lab module is `tools/lab/roaming_policy_tls.py`; no app imports or starts it.

## Mock enrollment and actual connection verification

`MockTransportEnrollment` is supplied only by the isolated test harness. It is
not a trusted production policy object or a JSON/env/file-selectable loader.
It must name:

- Exact origin/expected hostname (only literal `127.0.0.1` or `127.0.0.2`, no DNS),
  logical policy issuer, authority and registered receiver installation.
- Approved CA **complete PEM file bytes** SHA-256, not just its first certificate.
  Appending another root fails the pin. No OS trust anchor is enrolled.
- A known approved public server certificate DER and its SHA-256, and the SHA-256
  of its DER SubjectPublicKeyInfo. These values never come from learning the peer.

The client corroborates issuer/authority/receiver with the existing synthetic
registration context before any RPC. A fresh mandatory-mTLS context uses the
approved synthetic CA; OpenSSL performs actual chain, validity and hostname/IP-SAN
verification. The existing live peer callback pins the actual TLS leaf fingerprint
before sending the proof RPC. That fingerprint binds to the enrolled known DER,
whose SPKI hash is checked. Thus a different same-CA certificate cannot substitute.
The client rechecks enrollment/context after the response and refuses rotations.

It then verifies the signed policy/status against the same issuer/context and
new policy challenge, and requires its authority TLS SPKI to equal the verified
transport enrollment SPKI. TLS success alone cannot bless a differently pinned
signed policy. No verification-disable flag or alternate transport is available.

The existing composite broker independently verifies policy plus fresh signed
commit attestation against its new receipt challenge, then rechecks membership,
registration context and scope. It still uses the real pre-insert/pre-commit hooks.
This is transitive certificate-to-SPKI binding through a pinned known leaf, not
a new production TLS callback API or native certificate-store integration.

## Read-only wire endpoint

The lab endpoint binds an ephemeral port on one of the two literal loopback IPs.
It uses the existing mTLS server and maps an approved client fingerprint to the
receiver B; CA-valid but unenrolled certificates are refused before dispatch.
Only `roaming.policyCommitProof` is exposed. Its exact request fields are sender
member, event ID, receiver installation ID and the two canonical challenges.
A payload cannot override certificate identity, request another receiver,
poll/acquire/publish a collector lease, provision trust, run commands or access
an administrative route. Existing real member authorization runs for the sender.

The synthetic service reuses actual witnessed durable authority receipt lookup
before fixture signing. Policies/status/proofs are bounded base64-encoded JSON
bytes over the existing RPC framing; events use the existing validated format.
The private signer keys remain inside test fixtures, never in transport code.
The endpoint does not write or schedule authority work; the fixture collector
creates its two accepted observations before proof queries begin.

## Executable evidence

24 new cases cover actual TLS success through both peer ingress routes to
Report/Excel `001=3`, `007=7`, daily `3+7`, total `10`. Replays do not change
accounting hashes. Cases also prove:

- Bad expected issuer/hostname/context pins/non-loopback route refuse before RPC.
- Actual hostname/IP-SAN mismatch with correct CA/leaf pin raises certificate
  verification failure; a foreign CA trust store also fails actual handshake.
- A different CA-valid live leaf refuses by the socket fingerprint before RPC.
- CA-file expansion, unenrolled mTLS identity, extra identity fields, another
  receiver and an unknown collector operation cannot reach the proof signer.
- Valid TLS cannot bypass wrong receipt nonce, expired attestation or revocation
  on the second lookup before commit; observation/accounting/cursor roll back.
- Actual TLS + valid issuer signature still refuse a mismatched policy SPKI.
- A previously accepted signed status cannot satisfy a new policy challenge;
  enrollment change mid-response and a short real socket deadline both refuse.

TLS/IP-name and CA failures are actual SSL exceptions, not mock flags. Only the
issuer, enrollment registry, certificates, clocks and identity inputs are synthetic.
Certificates/private keys/DBs/workbooks live only in disposable fixtures; Actions
artifacts retain synthetic text results only. No real company host, machine,
customer data, signing for release, build, VM or printer was accessed.

```sh
source/.venv/bin/python -B tools/ci/run_desktop_tests.py --batch-size 1 --output-dir /tmp/komi-tls-evidence --files test_policy_tls_loopback.py test_policy_commit_composite.py test_roaming_policy.py test_peer_https.py test_roaming_mtls_lab.py test_protected_peer_ingress.py
```

Expected 145 tests, plus separate root acceptance contracts. Cloud reruns may use
an isolated workspace-backed `TMPDIR` if the Cloud `/tmp` tmpfs is full; that is
a runner-storage measure, not a product or TLS setting change.

## Not proved by hosted Windows TLS tests

The Windows validation run uses Python/OpenSSL peer TLS with synthetic PEM
identities, not the public-Host CryptoAPI flow or an installed broker identity.
It does not prove Windows Password batch-logon/SID binding, DPAPI/CNG/WinCred key
access, non-exportable client keys, credential prompts, private-key ACLs or startup
before interactive sign-in. Those must be exercised under the actual approved
installed account/runtime with the chosen native identity storage; no key export
or LocalSystem fallback is proposed here.

Real provisioning must supply an authenticated registry binding receiver
registration/installation identity to its client certificate, dedicated issuer
keys, current scope/epoch/policy digest and the actual authority DNS hostname,
approved CA set, certificate/SPKI pins and rotation/revocation policy. The native
broker must load that from a protected approved source, never these mock objects
or user preferences, and enforce bounded total transaction/proof work. A real
company authority must protect signing keys, durable commit/restore witnesses and
registration/status authorization. Real DNS/SNI/company chains and provisioning
were not exercised by these literal-IP localhost tests.

Native wiring/cutover stays closed pending that evidence. As in the parent
composite contract, two signed-state checks do not make remote revocation after
the final response and local SQL commit one distributed transaction. The real
broker/service must define that authorization point and revocation semantics.
No deployment readiness or installed pre-sign-in proof is inferred from this lab.
