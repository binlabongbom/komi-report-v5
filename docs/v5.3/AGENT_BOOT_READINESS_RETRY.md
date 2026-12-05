# Headless Agent: retry temporary local entitlement failure

Parent: remote `e34080e304a2b800170fc746996ddceac8d4a0cf`.
This change does not enable collection, install a task/service, or prove an
installed batch-logon session. App schema remains 35.

## Audit and reproduced defect

The existing unattended entry is `services/windows_boot_collector.py --run`:
a BootTrigger task exported disabled by default, Password logon under the same
ordinary account as Desktop, least privilege, fixed local owned database,
read-only schema/vault preflight, then `BackgroundAgent.main()` using
QCoreApplication. It is not a newly deployed SYSTEM service. The installer
recipe does not register or start a collector. No task registration was run.

Existing tests already execute the boot CLI in child processes and prove:
owner exclusion, no duplicate initialization, registration startup gating,
real scheduler/caches across Bangkok midnight and restart, Web retry when SNMP
is absent, exact daily/subject deltas and unique billing-ledger joins. Windows
SID/Credential Manager checks exercise the hosted runner's existing session;
they do not prove vault availability in batch logon before interactive sign-in.

A missing executable case was found after that preflight: transient loss of
the registration vault while the headless Agent starts with an already valid
installation-bound offline entitlement. The real registration coordinator
correctly emits an ineligible status and stops its Host timer in offline mode.
The Agent pauses polling. When the vault later becomes readable, the real
verifier succeeds but no later status/network signal exists to resume polling.
The new regression failed at `assert not agent.polling.is_paused` on the parent,
with the verifier independently returning a valid entitlement. No real reboot
or deployed incident root cause is claimed from this synthetic reproduction.

## Bounded change

Only `source/services/background_agent.py` changes production behavior:
a single-shot Qt timer repeats the existing local `usage_eligibility()` check
at 30-second intervals while collection is held after initial registration
completion. Exceptions remain held and retry. Initial status still must complete;
there is no timer-based substitute for that first result. Success stops this
retry and passes through the existing polling resume/cutover gate. Shutdown
stops the retry, including queued callbacks. Healthy polling cadence is unchanged.

This is local verification only: it sends no registration/Host request, changes
no trusted issuer/policy, imports no entitlement, invents no status and starts no
service. Missing/invalid evidence continues to hold; vault readability alone
is insufficient. The production collector admission function remains false.
No license, signing, schema, installer, Task Scheduler recipe or roaming provider
was modified. This timer is a paused-readiness retry, not a new entitlement
lifecycle/expiry monitor or a guarantee of actual OS-vault availability.

## Executable evidence

Five new synthetic cases use the real Agent.start(), registration coordinator,
existing test-key emergency entitlement fixture/verifier, polling coordinator,
Web observation store and daily/subject caches. No arbitrary fake eligibility
success is substituted. Only vault availability, clock, sensor reads and the
external transport/listener are fixture doubles. No test key is installed in a
product, uploaded, or committed. Existing startup-gate tests additionally prove
that a queued retry cannot bypass an unfinished initial registration probe.

- Vault initially unavailable, then readable without a status or network event:
  resume automatically after midnight; one real synthetic observation and one
  cache sample on the actual recovery day, no backdated previous-day sample.
- Repeated gate checks and scheduler ticks do not add a second observation.
- Vault still unavailable, or grant absent after recovery: repeated verification
  remains paused, no reads/events/Host sends.
- Valid entitlement cannot bypass the disabled production cutover gate.
- Agent.stop() cancels the timer; a queued callback cannot resume collection.

From the prepared repo root:

```sh
source/.venv/bin/python -B tools/ci/run_desktop_tests.py --batch-size 1 --output-dir /tmp/komi-agent-evidence --files test_agent_readiness_retry.py test_background_agent_startup_gate.py test_background_agent_lifecycle.py test_windows_boot_collector.py test_background_polling.py test_v5_2_runtime.py test_emergency_activation.py test_autostart.py test_daily_cache.py test_slot_meter_continuity.py
```

Expected: 126 collected, 125 passed and one platform-specific skip. On Cloud,
the Windows SID/vault case skips; on Windows, the unsupported-Linux CLI case
skips. Acceptance contracts run separately. Validation workflow has no build,
signing, task registration, installer, deployment, release or secret access;
it uploads only synthetic text JSON/XML/log evidence to the public repository.

## Installed testing still required

Use the existing Windows acceptance kit/runbook only after separately approved
pilot artifact, registration/cutover authority and isolated installed lab are
available. Retain the original data/backup and writer exclusion evidence.

1. With the approved collector disabled, verify exact binary revision/version,
   configured owned DB, owner SID, task definition and credential-reference
   availability without logging secrets. Explicitly record batch-logon ACL and
   Credential Manager results; an interactive-session check is insufficient.
2. Under the approved lab plan, boot without any interactive sign-in. Capture
   boot/task start, process/session and redacted gate/first-save timestamps.
   Delay network/Host and local vault independently; demonstrate safe hold and
   automatic recovery, with no fallback to another user/DB and no GUI action.
3. Cross Bangkok midnight and restart with pending reads. Compare sample times,
   preserved originals, daily/subject/report/Excel quantities, exact pending
   failures and unique billing rows. Repeat startup/recovery without duplication.
4. Demonstrate refusal for missing/revoked entitlement, unreadable vault,
   unclaimed/wrong database, simultaneous owner and unavailable cutover authority.
   Verify clean drain/shutdown and restore without overwriting newer evidence.

These are future installed lab steps, not actions performed in this work.
Roaming authority/private artifact delivery and physical printer evidence
remain independent gates; none is supplied by this local retry fix.
