# Emergency review at exact b18 app source

App revision: `b18f07990121c1271a1d6cb20b807bd480ba46ac`.
App tree: `888f4d0dcd9be64caa743e6274b007df19548dd7`.
This review changes only documentation and a validation workflow. No new app
behavior, grant verifier, issuer/vault configuration, fixture, schema, installer,
activation, update or production trust input is introduced.

## Existing proof reviewed before adding tests

| Requirement | Existing executable evidence | Boundary |
| --- | --- | --- |
| Legitimate permanent grant survives runtime restart | `test_trusted_device_grant_survives_restart_and_large_clock_change` in `test_emergency_activation.py` | Same synthetic vault, new coordinator; positive grant remains offline even at 2099, timer/online requests stay stopped |
| Identity mismatch must reject | `test_copied_or_tampered_vault_and_missing_installation_key_fail_closed` | Copied grant alone, missing/replaced local device key and legacy online key cannot establish Emergency rights |
| Separately signed valid grant cannot move to another device key | `test_issuer_command_validates_signed_requests_and_grants_one_installation` | Test-generated issuer, actual approved-request operator and same installation UUID with another device key rejects |
| Settings/Setup entry works asynchronously | `test_failure_button_exports_bound_request_and_imports_signed_grant`, `test_settings_entry_and_no_database_schema_change` | Actual native Qt buttons, verified request/grant, worker lifecycle, unchanged schema |
| Offline activation drains pending online work | `test_signed_import_waits_for_inflight_online_request_then_stops_host_work` | Existing send lock drains, signed activation becomes offline, no further fake Host operation |
| Windows vault routing isolates Emergency | `test_windows_vault_uses_distinct_machine_local_service_for_device_authorization` | Fake WinCred backend verifies 5.3 device service and machine-local persistence; online key remains intact |
| 5.2/5.3 coexistence | `test_runtime_vault_and_discovery_names_never_borrow_legacy_identity` plus side-by-side contract file | Distinct 5.3 credential/data/task/discovery/update ownership; existing 5.2 paths/journals cannot be adopted |
| Public trust bundle is required and rechecked | `test_pinned_bundle_rechecked_after_activation`, key-bundle and pre-build contracts | Synthetic pinned public bundle only in test; altered/absent bundle cannot authorize |

Review of `emergency_activation.py`, installation identity, registration vault
and `V52RuntimeCoordinator` found no new reproducible defect under the requested
ordinary legitimate flow. Existing verification checks the issuer signature,
exact installation ID/public-key digest and possession of its distinct local
device key; import also binds the pending signed request. The runtime handles
vault unavailability as ineligible. Permanent-grant behavior is intentionally
independent of wall-clock expiry. No rule is relaxed and no duplicate fixture/test
is added for already-covered behavior.

## Cloud verification and what it does not prove

At unchanged local bytes equivalent to b18, six existing files collected **92**:

- Emergency activation 16; issuer command 1; public keys 12; finite offline
  license 4; runtime 24; coexistence 35.
- **91 passed / 1 skipped**, no failures. The skip is
  `test_native_windows_short_and_long_paths_share_one_namespace`:
  Windows 8.3 path normalization requires NTFS.

```sh
TMPDIR=/workspace/scratch source/.venv/bin/python tools/ci/run_desktop_tests.py --batch-size 1 --output-dir /workspace/scratch/emergency-review --files test_emergency_activation.py test_emergency_grant_issuer.py test_offline_license_keys.py test_offline_license_v52.py test_v5_2_runtime.py test_side_by_side_contract.py
```

Only existing synthetic signed grants/test keys and disposable DB/profile/vault
doubles were used. No installed device/credential, customer database, private
issuer, authentication bypass, VM/printer or actual installer was accessed.

## Integrated regression, not another narrow Emergency shard

The new CI-only workflow runs from an isolated successor but **every job checks
out the exact b18 app SHA**, including completeness verification. The source tree,
schema 35, normal edition with absent real Emergency issuer, and closed collector/
update/managed-authority defaults are asserted. Thus root source-inventory checks
run against the original app, not a modified app/test selection.

The existing desktop plan includes all **305** non-release test files, **3552**
planned cases over eight partitions. Its canonical-LF SHA-256 is
`cedc4d9398987df2613b98b0be6abad716800711215551585b4dddd4aec22e1a`.
The existing union verifier requires exact source, exact file/node counts, no
missing/duplicate partitions and complete per-test outcomes. Every skip retains
its node ID and reason. Web runs only the three existing test scripts and
TypeScript; root acceptance and metadata/negative preflight are also included.
No executable/installer build, signing, install/apply, publication or deployment
job is run. Uploaded evidence is synthetic text JSON/XML/log/TXT only.

This integrates recent recovery/legacy/Public zero/export changes, update final
backup freshness, lab read-only Windows handles, Collector/readiness and Roaming
contracts with Emergency/coexistence. Consult the exact CI result for actual
counts, failures, skips and readiness; planned counts are not a pass claim.

## Real readiness remains separate

- Default `EMERGENCY_TRUST_BUNDLE_SHA256` is empty. Real approved public issuer
  bundle/build provenance and release-owner authorization remain required;
  synthetic public keys/test grants must never become installed trust.
- The source includes `windows_installed_emergency_flow.py`, which requires an
  installed bundled runtime on a disposable authorized runner and real WinCred
  persistence checks across a fresh process. Its presence is not execution proof.
  This turn does not build/install a package or substitute checkout results for it.
- Actual 5.2/5.3 coexistence install/uninstall, current-user/machine-local vault
  routing, user/service identity after reboot, and approved installation/device
  provenance must be evidenced in the later authorized installed lab. Source/mock
  routing tests do not prove DPAPI behavior or device binding across real machines.
- Real boot/Collector, Roaming writer authority, Excel rendering and physical print
  acceptance remain independent gates. Auto Update protected cache, native broker,
  trusted publisher/delivery and same-byte installer handoff remain unavailable.
  An integrated green result is not installed UAT or permission to activate/build,
  deploy, promote or ship to customers.
