# Read-only Roaming interval visibility

Base: 3537cba70a80d632392052d3a72d22258fc6d45c (local equivalent
cbef8bd02e927e46aa2380aa1f03c6a6cefebf05). This isolated successor adds
presentation only. Schema/version 35, historical reports, registration,
collector/admission defaults and all meter-writing code remain unchanged.

## Evidence available now

`web_observations.observed_at` is a sample timestamp. A
`web_observation_receipts.acknowledged_at` value proves a peer acknowledgement.
Device checked/success/error fields retain recent device status, while shared
reader jobs and peer-history runtime state are in-memory latest status. None
establishes a persistent, scope-bound authority-outage episode with a verified
first failure and attribution recovery. Imported/manual/old record dates and
an empty peer delivery queue do not establish those bounds either.

No trusted persistent attribution witness currently exists. The new production
`verified_interval_witnesses(conn)` returns an empty tuple and reads no local
config, environment, incoming object or file. No actual witness is generated or
trusted by this change. A dataclass is a presentation value, not a signed proof.

## Operator entry and actual behavior

Open the existing collaboration/network activity page. Its existing asynchronous
read-only worker now supplies a separate **Roaming attribution coverage** block.
By default it says evidence/time bounds are incomplete and displays Unknown for
last verified, first detected failure, reconnection, completed review, coverage
watermark and pending attribution count. It does not turn missing data into 0,
infer an outage from an old record, claim that collection is active or imply a
new currently detected failure.

When a future trusted provider is present, the validated model displays only its
known values. Reconnection remains distinct from completed attribution. Known
pending=0 is permitted, but cannot itself close a gap. A completed-review claim
requires an explicit coverage attestation, all relevant established bounds,
pending=0 and a contiguous watermark covering the reconnection point. Partial
or inconsistent completion remains incomplete; a review attempt is not labelled
completed attribution. First detected failure is explicitly not an exact physical
outage onset.

The block uses native PlainText, Thai/English and Gregorian dates with Arabic
digits in explicit UTC+07:00 (the current Bangkok offset). Translation rerenders
the same validated model through the existing application i18n hook; it neither
translates evidence nor makes another network/file request. A failed status load
or stale result from a different selected DB clears the attribution claim to
Unknown, while the existing queue/error display retains its prior behavior.
This block does not allocate pages, recalculate costs, close invoices or apply
pending evidence. Existing historical report/Excel content is not rewritten.

## Exact persistent witness interface still required

The current UI provider is intentionally dormant. A future reviewed protected
reader must return at most one current typed `IntervalWitness` per active Slot
(up to three), and must first establish all of the following:

| Required evidence | Required binding/meaning |
| --- | --- |
| Authorized producer and scope | Existing valid registration plus approved authority/policy, company, serial, Slot, settings revision, epoch and episode. No peer/local setting may select the trusted producer. |
| Persistent episode identity | Protected lineage, immutable episode ID, monotonic revision/high-water, integrity/authenticity and restore/clone exclusion. Positive revision alone is not freshness proof. |
| `last_verified_at` | Last authoritative verified point before this gap, or the healthy checkpoint when there is no gap; never a generic peer read/ack date. |
| `first_failure_at` | Persisted first observed inability to attribute/admit in this episode; detection time, not a guessed physical failure start. Unknown stays None. |
| `reconnected_at` | Persisted verified reconnection observation in this episode. This must not assert data catch-up or attribution review. |
| `reviewed_at` | Actual completion of attribution review/catch-up for the episode, not clicking refresh, reconnect success or a partial review attempt. |
| `covered_through_at` | Independently verified contiguous attributable coverage watermark, backed by accepted event IDs/checkpoints; never the current meter substituted for missing history. |
| `pending` | Verified unresolved attribution evidence count or None; different from per-peer delivery acknowledgements and never defaulted to zero. |
| `coverage_complete` and phase | Explicit trusted resolution of all episode evidence, including pending/ambiguous/reset cases; cannot be inferred from timestamps or queue size alone. |
| Clock provenance | Aware normalized timestamps with verifiable source clock/domain and relevant uncertainty. Compare only trustworthy comparable bounds. Unknown/naive/contradictory bounds cannot produce a completed status. |

The producer must durably record first-failure and recovery transitions across
restart/rejoin without losing original uncertainty or creating duplicate
episodes. It must distinguish lost ACK later found committed from missing/reset
or unattributable evidence. A recovered connection with unresolved evidence must
remain visibly incomplete. Prior closed episodes require retained audit access;
this compact current-scope panel is not an implemented historical outage browser.

Choose and review protected persistence/authority delivery without a KOMI schema
change; there is no such producer, storage loader, signed witness endpoint or
rollout here. The supplied read connection is query-only; a future provider must
also be bounded and must not block the UI or access customer files implicitly.
The existing authority append receipt alone does not prove a complete episode.

## Checked evidence and its limits

`test_attribution_status.py` adds 13 cases. Existing queue receipts and fake
local settings cannot manufacture authority timestamps. Raw dictionaries,
naive/reversed dates, boolean counts and duplicate scopes cannot produce trusted
times. Zero pending/reconnection do not complete a missing interval.

Native Qt tests use a disposable **synthetic JSON fixture** with explicit known
UTC times, and replace only the dormant provider in-process. They exercise
outage, closing/reopening the panel, rejoin with unresolved attribution,
then explicit reviewed coverage. Both locales preserve the same evidence, render
23:50/23:55 before midnight and 00:05/00:12 after midnight at UTC+07:00, and do
not change DB bytes. Failed reload or an asynchronous result from a previously selected DB removes
the prior verified claim. Separate reader subprocesses also reopen the same
synthetic episode fixture and preserve its first-failure/last-verified bounds. This file
reader is not shipped or selectable in production and does not prove a real
persistent authority witness or installed service restart.

Healthy/legacy network, names, peer-history, report locale/UI, import and existing
synthetic failover/admission regressions are run with the isolated runner.
Cloud offscreen TH/EN captures use a Thai-capable fallback font; production font
settings are inherited unchanged. Captures are fixture views, not installed UAT.
Windows CI is validation-only and uploads synthetic JSON/XML/logs, not DBs,
keys, customer data, screenshots containing real identifiers or product binaries.

Production acceptance remains HOLD for the real persistent witness/clock/lineage
contract, full protected runtime and independently authorized installed-lab tests.
No production activation, VM/printer/company-host access, schema change,
installer/build, signing, merge, deployment or release occurs in this slice.
