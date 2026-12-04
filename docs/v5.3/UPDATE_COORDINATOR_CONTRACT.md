# Apply coordinator contract — native execution remains disabled

Baseline: receiver commit `30bc434a09c1d63b925256ebec5c71000bbe8eb8`, whose
Windows CI `47432238614` passed 153 cases. This change adds a coordinator and
synthetic broker contract tests. It does not modify that receiver, installer,
service lifecycle, trust pin, schema, Settings actions or native apply adapter.

## What the source actually provides

- `packaging/windows/KOMI_Report_V5.iss`: per-user installation by default,
  `PrivilegesRequired=lowest`, explicit dialog override, selected installation
  directory and `RestartApplications=no`. `PrepareToInstall` runs the bundled
  shutdown helper before copying program files. User data is outside `{app}`.
- `packaging/windows/installer_shutdown.ps1`: stops Python/Node processes whose
  executable path matches that installation, then waits for exit. It has no
  receipt authorization, recoverable-database preflight, one-shot transaction,
  prior-service-state restoration or durable writer-admission contract.
- `services/background_agent.py`: Collector/registration/Web shutdown and the
  existing per-database agent/desktop owner locks. `services/web_service.py`
  owns its worker/thread and can report that a stop did not finish.
  `services/autostart.py` maintains a user Startup entry on Windows. Boot-task
  lab tooling is not an installed update broker or a protected admission runtime.
- `services/update_service.py`: verifies/freeze-copies the receipt-bound payload;
  only an injected maintenance adapter can apply. It rechecks the exact receipt
  and bytes, obtains owner/SQLite exclusion, journals before installer entry,
  takes a final backup after continuous admission, and restores only with proof
  of that original admission generation and post-drain backup. Default adapter
  and compiled policy pin are absent. Existing recovery is reused unchanged.

The shutdown script is not connected as an update launcher. A safe native apply
requires an installed trusted broker, immutable authenticated artifact cache,
verified previous program, protected policy/journal and independently maintained
writer admission. None is provisioned here. No service/process stop/start,
installer, elevation, UAC operation or external endpoint is implemented or run.

## New coordinator boundary

`ApplyCoordinator(manager, broker=None)` is closed by default. There is no broker
loader from preferences, environment, policy JSON, command line, download or IPC.
Only the test suite supplies a fake broker. Settings continues to offer its
existing check/prepare/withdraw operations; no apply button or launcher is added.

The explicit apply request is a frozen `ApplyReview`, containing only the exact
receipt/manifest/artifact/policy digests, source commit and current/target
versions. It accepts no executable path, command, arguments or service name.
`review()` requires the mandatory receipt policy and reuses the receiver's real
prepared-manifest/receipt/bytes/publisher verification. Both the user's explicit
`confirmed is True` and the broker's independent authorization of the exact
review are required. The confirmation boolean is not privileged authorization.

A future privileged broker MUST independently authenticate its installed policy,
user authorization and original signed receipt, and resolve its OWN immutable
payload and installation/profile identities. It must not execute the path passed
to the existing `install(path, version)` callback, trust an app-provided database
path or use a user-writable JSON file as execution authority. That callback is
used only by an inert fake here; no native bridge is supplied. Tests and ordinary
app journals are not a substitute for ACLs, signer identity or this trust boundary.

## Ordering and failure rules

1. The broker atomically authorizes/reserves the review under its own serialized,
   durable one-shot transaction. Different identities and concurrent clients are
   rejected. A completed request returns a **cached transaction outcome**, not a
   fresh assertion about the currently installed version, and executes nothing.
2. Revalidate the frozen review and the trusted previous program. While services
   still run, use the existing online SQLite backup helper, including referenced
   archives, then the actual restore helper into a NEW disposable database.
   Verify integrity/schema/critical counts and a streaming logical hash of every
   table's schema and typed values. A same-count wrong-value restore fails.
   Recheck the package/receipt/expiry again before any service-stop intent.
3. Record stop intent before the broker may stop the first owned service. The
   broker captures the original running/stopped pattern before partial shutdown
   and keeps an independent outer admission hold through crashes. It supplies the
   existing UpdateManager maintenance contract, not a shell command.
4. UpdateManager applies or recovers using its existing final post-drain snapshot
   and continuous-generation proof. The rehearsal/preview snapshot is NEVER a
   rollback source. A final Collector commit from 3 to 10 after rehearsal must
   survive a failed apply. Missing/corrupt final backup or lost continuity leaves
   recovery pending and does not restore program/database or resume services.
5. The broker attests database/program completion independently before the app
   journal may be archived. Candidate health verification belongs inside held
   maintenance admission, so failure can use the existing rollback safely.
   A trusted broker must be able to check health without admitting live writes;
   the tests simulate this boundary rather than start any real service.
6. Restore only the original service pattern after a verified database outcome
   and writer-admission check. Partial stop aborts do not restore the live DB.
   If service restoration fails after commit, persist `restart_pending`.
   `resume_services()` verifies completion/version/admission and retries service
   restoration only. It never applies, restores or rolls back a database. New
   rows committed after a restart attempt are preserved.

The broker's `claim(review, create=...)` context owns these contract operations:
`phase`, `result_status`, `record`, `finish`, `verify_rollback_source`,
`maintenance`, `verified_database_outcome`, `verify_no_install`,
`pending_service_outcome`, and `restore_services`. Its journal is authoritative
only when held by that trusted broker. `record` changes the coordinator phase;
internal diagnostic events must not replace it. Missing completion fields cannot
produce a green result. Static phase codes/digests are sufficient; exceptions,
SQL contents, credentials and machine-specific paths are not audit payloads.

Coordinator phases are `reserved`, `preflight_started`, `preflight_verified`,
`stopping`, `recovery_required`, `restart_pending`, then terminal `rejected`,
`aborted`, `rolled_back` or `applied`. Unexpected interruption never retries an
installer automatically. `recover()` reconnects to the original broker claim;
it delegates only existing DB recovery, or resumes a proven completed operation.
Expired receipt blocks a new apply but does not strand recovery. A fresh quiet
runtime with a copied journal cannot prove continuity or authorize old rollback.

Preflight snapshot and restore-trial evidence stays with the existing prepared
transaction and is archived with it. It contains synthetic data in CI. A real
broker must define quotas, retention and protected ownership before provisioning.

## Executable evidence and remaining gates

```text
python -m ruff check source/services/update_coordinator.py source/tests/test_update_coordinator.py --select F401,F811,F821,F822,F823,F841
python tools/ci/run_desktop_tests.py --output-dir <new-evidence-folder> --batch-size 1 --files test_update_coordinator.py
```

The dedicated Windows workflow runs only these new coordinator cases. It does not
rebuild installers, start real services, install tasks or repeat the completed
receiver matrix. Tests exercise Settings' actual preparation button/worker, then
explicit coordinator confirmation, actual SQLite backup/restore and UpdateManager
apply/recover with inert program/publisher/service stand-ins. They cover policy
and confirmation denial, substituted review/bytes/expiry, failed restore with
unchanged row counts, partial stop, failed install/health, interruption before
stop/admission/after DB completion, loss of the live admission owner, old/corrupt
backup, service-only retry with newer data, exact one-shot/concurrency checks,
and final Collector meter commits through the original reading path.

Per-case `*.coordinator.json` files are saved beside the runner outcomes and
uploaded with CI evidence. They include synthetic journal phases/digests, fake
service pattern/admission state, inert install count and real evidence-collection
time, explicitly labeled `native_operations_performed=false`. They contain no
SQL row values, machine paths or key material.

The fake broker persists only synthetic transaction evidence. Reconnecting a new
fake client to the SAME still-live FakeRuntime simulates a broker-client restart;
JSON alone never recreates continuity. No real broker restart, reboot, SCM/task
lifecycle, installed upgrade, service health, ACL/signature provisioning or UAC
behavior has been verified. Those remain Windows installed acceptance gates,
together with a reviewed broker/cache/IPC contract and admission runtime. Native
production apply remains disabled until those prerequisites are implemented and
verified separately. No installer build, schema change, real key or deployment
is included.
