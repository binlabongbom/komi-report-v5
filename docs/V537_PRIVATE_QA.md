# V5.3 private Windows rehearsal

**HOLD**. This checkout contains code for a 5.3.7 seed. No public release,
automatic deployment or signing authority is supplied by this branch.
The 5.3.6-fix6 stable picker skips prereleases. Its GitHub
handoff opens Setup interactively. It cannot opt in to this test remotely.
The separate local-policy UpdateManager still needs its own reviewed policy
digest and an offline maintenance adapter to apply a prepared release.

## Build and admission

1. Run `python -B -m tools.private_windows_build` under source in a clean
   checkout. It checks the exact ancestry and unchanged reading-gap files.
   The legacy V5.2 RC tools reject this version.
2. Build the higher test candidate first in a separate reviewed commit
   (for example 5.3.8, with all version metadata and version tests aligned).
   Use the authorized Windows x64 build account with its original signer,
   pinned Python and Web dependencies and approved PowerShell policy. Run
   `python -B -m tools.private_windows_build --output C:\QA\fresh-candidate`.
   The directory must be new and outside the checkout. The command runs
   the existing Build-V53.ps1 normally. It checks the signed package, detached
   RSA signature, product version and pinned signer. Retain the manifest,
   program digest and release signature. Stop on any trust or policy error.
3. Review the candidate manifest. Add opt_in true and a hosts object containing
   exactly two entries keyed by strings 103 and 105. Values are the distinct
   lower-case SHA-256 hex digests of UTF-8 casefold(hostname + "|" + MachineGuid)
   computed privately on those machines. Keep this file off GitHub.
   Pin its exact SHA-256 in services/qa_channel.py in a reviewed 5.3.7 seed
   commit. The default empty pin fails closed. Sign the seed separately.
   Keep the candidate free of machine identities. The old tools.qa_prerelease
   command is only a fix6-to-5.3.7 download verifier.
4. Retain the prior installer and separate SQLite backups checked with
   quick_check. For a sequential lab run, create two reviewed records with
   integer lab_target 103 and 105 respectively. Pin their exact digests in
   that order as one tuple in the same seed. Each record only authorizes its
   own target. Bootstrap separately. Deliver qa-approval.json beside the seed
   on the first machine only. Release the second record only after verifying
   the first installed version, process hash and restart. Do not change Windows trust, enrollment, licenses or the stable feed.
5. Only after review of distribution permissions and payload, test with an
   isolated approved GitHub prerelease. Its exact tag must be
   v5.3.8-qa.cbc0b67 for the example above. Target the full commit SHA.
   Require a single matching asset with the GitHub digest and the detached
   signature line in the body. A prerelease in a public repository is still
   public. Do not upload this private build to a public repository.
   The existing GitHub client does not authenticate to a private repository.

## Checks and limits

The desktop instance guard, update transaction lock and opened marker guard
against duplication. Scheduled checks start enabled, use five minutes and
back off to one hour. With the switch enabled, a manual check advances the same
verified transaction. With the switch off it only reports availability. Disabling
cancels pending automatic work. Let a launched installer finish.

A pinned lab_target permits an idle single-machine install independently of
reader roles. Active work, dialogs, unsaved settings or an active foreground
window still defer launch. A missing approval or target mismatch fails closed.
The hosted QA stage compiles in runner temp and prints the payload digest.
It has no signing identity and does not upload or install the binary.

The ordinary rolling path requires an idle tray app and exactly two authenticated reader
participants on each monitored slot. Handoff supports one slot. Without a
recent verified observation from the upgraded peer, preserve the incumbent.
The new reader must commit a different observation after transfer before
the old reader can install. A standby that never gets its own direct reading
can remain waiting. Never count a cached display or a joined read as proof.
An existing group with extra reader participants also remains waiting.

Verify both app hashes and versions after launch. Compare serial, observation
IDs, timestamp, AT1 and AT2 against the Thai workbook and report after each
transition. Keep the last reader running during recovery. If Setup fails,
retain the opened marker, preserve current database files and inspect Setup
logs. Review any newer meter rows before restoring a verified prior database
offline. A launch marker is not proof of install success. Automatic database
rollback after a Windows failure has not been verified.

Run from source with the project's locked dev environment and a disposable
profile using `python -B -m pytest -q tests/test_private_channel.py
tests/test_update_schedule.py tests/test_two_account_weekend.py
tests/test_github_updates.py tests/test_report_reading_gaps.py`.
TLS peers and SQLite are local. GitHub release bytes, printer, roles during
restart and process launch are fixtures. Windows locking tests need Windows.

## Maintenance validation

Keep both the Windows trust check and the exact certificate pin. Require
a direct device observation from the current peer process. Hold the reader
reservation through backup and check the same slot, peer and boot again
before launch. Reject a change of membership, a partial election, an expired
reservation or an unsupported maintenance operation. The mixed peer tests
require a checkout with full history. No release is produced by these tests.
