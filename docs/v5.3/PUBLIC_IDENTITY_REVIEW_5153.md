# Public, unnamed accounts and multi-slot identity review

Exact app under review: `5153c925039aff8d75a688a125d0187ffcfa0af8`.
No new ordinary-input report/Excel discrepancy was reproduced. This successor
changes only documentation, a validation workflow and its completeness plan;
runtime/source/schema/defaults remain the exact app revision above.

## Existing compound evidence reused, not duplicated

- `test_legacy_public_intersection.py` has eight combinations of Thai/English,
  User/Account, and verified/missing prior-day baseline. Real stores commit to
  SQLite WAL, then actual native Users/Legacy tables and the selected export
  worker are compared. A real account called `Public User` has zero pages on
  an old printer; its replacement has 11 unattributed pages. Unnamed/ID-like
  `007` accounts on other physical printers have 5 and 7 pages. The replacement
  cannot inherit the account's name or charge; the two `007` rows stay separate.
  Baseline uncertainty keeps money unavailable. Source/WAL/cache hashes remain
  unchanged by viewing/export.
- `test_legacy_user_identity.py` compares native Legacy Users and actual Excel
  for two serials reusing a slot and ID `007`: 5/7 stays 5/7, never duplicated 12.
- `test_report_subject_names.py` compares model/export for blank and numeric
  placeholders, zero-padded IDs, same real name/different IDs and mixed legacy/
  serial evidence. Placeholder identity is physical-printer scoped; named
  presentation groups still keep independent source counter/price derivation.
- `test_report_wal_account_evidence.py` verifies committed-WAL names and IDs,
  zero subject usage versus positive printer counters, and non-attributing legacy
  imports. An inconsistent Public-named account gets no invented price.
- `test_public_user_checkbox.py`, `test_report_public_users.py` and
  `test_report_public_snapshot.py` cover optional unattributed display, zero vs
  held-only/unknown, physical identity overlap, replay-safe prepared rows and
  both gross/net views. Existing exact-source Windows run 47583666218 covers
  those Public tests together with the recent waste-view repair (148/148).

## What “Public” does and does not establish

| Evidence | Current supported interpretation |
| --- | --- |
| Matched User/Account/Track counter for an account named `Public User` | An observed account, subject to its own identity/baseline/price checks. Its name is not an authorization policy. |
| Printer daily meter with no matching subject evidence | Optional virtual `Public User` display group. No Public account charge is derived; Excel's authenticated Users export does not fabricate this account. |
| Explicitly disabled authentication/track modes | The connector can report its existing disabled-mode observation. This alone does not prove whether Public User Access or Print without Authentication was allowed for an earlier print interval. |
| Unknown/missing historical Public policy, or today's settings only | No historical Public authorization is inferred and no account is retroactively billed. |

The report model has no verified historical Public-access policy witness bound
to each device/epoch/account/interval. Consequently this review does **not**
claim that actual Public authorization, unknown policy and disabled Public access
have full historical report/Excel acceptance coverage. A valid account counter
and a session's `PUBLIC`/`PUBLIC_FALLBACK` state are not equivalent to that proof.
No simulated policy or new default was added to manufacture acceptance.

The independent installed gate requires an authorized WAL-safe snapshot plus
historical policy and attributable counter evidence for the same physical
device/epoch/interval. Separately prove allowed, unknown and denied Public cases
against account counters; current settings cannot repair missing history.
No customer snapshot, real VM/MFP or print job was used in this review.

## Fresh integrated validation

Run the existing full non-release desktop shards, Web/TypeScript and root-level
acceptance/metadata fixtures against the exact app above. The old completeness
plan predates `test_user_waste_view.py`; the CI-only successor adds its four cases
to shard 0: **3,556 collected across all 306 non-release desktop files**. Collection
and every shard count are checked locally before submission.

Each CI job checks out exact app `5153c925`; desktop/kit/union jobs overlay only
the reviewed completeness-plan bytes from the workflow revision. HEAD and app
tree remain pinned, source/runtime files must have no diff, and the plan hash is
verified. This explicit tooling overlay is not a runtime change or an omitted
test workaround. Existing missing/duplicate/release-inventory rejection tests
remain part of the full suite. Final run/count/skip evidence belongs in handoff.
The kit job restores the original plan after verifying the inventory and before
metadata/source preflight, then requires a completely clean app checkout. The
desktop and union jobs retain the complete CI inventory. No dirty-source guard
or build permission is relaxed for the overlay.
The first root acceptance run also exposed an old protected-file inventory pin
from before the authorized Users view repair: actual exact-5153 inventory
`79e36b8b1f61f4811f06fe62fed7d9c48e171febf1e5639ad500069504139bb6` versus
the old `f74aae44659c20e53825f5f3a9cf72206b4059d3f2610d6c5c7ec07f68619ab0`.
The CI-only test fixture updates that constant after checking the bounded
three-runtime-file Users diff, its tests and validation workflows. The test
body and protected-path clean-diff assertion remain intact. The kit checks the
fixture's hash, uses it only on exact 5153, then restores it before clean
metadata preflight. This is not an activation/signing/policy trust-pin change.

Validation uploads only synthetic text. No installer, installed UAT, publisher,
production authority, current customer policy or real-device acceptance claim.
