# Fixed-seed candidate report/export comparison

App before this change: `93a63ffd9c76843a9a215a96af972fb9b26fdd18`.
Known earlier measured candidate: `8bf8d776713e514112c1fca09371433435677d8a`.
Synthetic Cloud Linux only. No real printer/data/VM, deployment, signing,
installer/application build, provisioning, update or schema change.

## Source and workload controls

The old measured module-swap harness does not compare complete candidates. The
new `tools/benchmark_candidate_reports.py` reuses its exact existing seed function
without running its top-level CLI. It materializes each pinned runtime source
into a separate temporary tree, verifies every Git blob and runs each sample in
a fresh process/profile with a fresh copy of one immutable synthetic DB. Current
Python/test dependencies are shared by both; these are not bundled-runtime tests.
The four module hashes of the earlier candidate match the recorded earlier
measurement; both source subtree hashes were independently checked with GitHub.
The inherited local-only readiness doc is outside both source subtrees.

Deterministic seed **5316**, **90 accounts x 3 devices x 90 days**, accounting
period **2026-07-01 through 2026-09-28**, **196560 raw rows**; SQLite fixture
**121425920 bytes**. Rates are 50/10/25 satang per page by device (same rate for
its eight print/copy size/color counters), zero waste. Zero-padded IDs include
text `007`. The rate permutation is seeded; other fixture enumeration is fixed.
These rates/IDs differ from the earlier published benchmark's unit-price inputs,
so old absolute timings are not reused as current measurements.

Independent oracles outside timing require:

- Per account: 720 pages/device, 2160 overall, print/copy 1080 each.
- Per device: 64800 pages over exactly 90 daily records; each date has 720 pages.
- Combined: **194400 pages**, **5508000 satang / THB 55080.00**. Money checks use
  integer ledger-derived expectations and Decimal at the two-decimal currency
  boundary; full typed hashes also preserve exact internal float representations.
- Snapshot and actual workbook quantities, per-device/account amounts, text IDs,
  all daily dates and number formats agree. Workbook hashes cover cells, types,
  style IDs, merges, widths, freeze panes and filter metadata, not ZIP timestamps
  or installed Office rendering. Unknown is retained as None, not normalized zero.
- The existing small per-day allocation oracle still yields known 20 versus
  missing None. A separate before/after small probe gives known zero **0** versus
  missing **None**, with the same 16 pages; neither case invents missing money.
- All typed snapshot/workbook hashes match across all **28** timed sample workers
  in the two comparisons, as well as across repetitions of each candidate.

Each comparison has its own new seed DB; all fourteen workers within it read
copies with one identical recorded SHA-256. Fixture SQLite bookkeeping timestamps
may differ between the two comparisons; their functional input/output semantics
are identical. The source template is unchanged. Untimed clone initialization can
set its SQLite journal-mode header; measured read-only stability is checked after
that setup/warmup. No effective app DB is used or opened.

Seven alternating earlier/current pairs. Each worker warms the real readers and
export once before timing. Fresh request caches are used. "Cold" means cleared
derived day projections, not cold OS disk/import caches. Users snapshot timing is
synchronous library preparation, excluding dispatch/Qt render. Excel timing uses
the real selected-period `export_report_selection` entry used by the UI worker,
including selected-data reads, all six sections and file writing. Assertions,
workbook reopening/hashing, data creation and process startup are outside timing.
Python network/process launches are refused inside each worker.

## A. Current candidate versus earlier measured candidate

Seconds; seven samples each, all retained.

| Phase | Earlier 8bf8 median | 93a median | Earlier min-max | 93a min-max |
| --- | ---: | ---: | ---: | ---: |
| Users cold projections | 3.273938 | 3.164130 | 3.058027-3.440212 | 3.056870-3.451336 |
| Users warm projections | 1.814185 | 1.774025 | 1.724321-2.165605 | 1.709945-1.921845 |
| Selected-period Excel | 6.779219 | 6.679686 | 6.652573-7.030053 | 6.445054-6.911104 |

The observed Excel median is 1.47% lower, but ranges overlap. An exploratory
paired median-difference bootstrap includes zero (-0.374 to +0.127 seconds).
This is not evidence of a general speedup/regression. Core name/model/snapshot/
Excel paths are source-identical between these candidates; later app changes
should not be advertised as a new report optimization based on these figures.

## B. Profile, bounded change and accepted measurement

A separate cProfile export is diagnostic only, never mixed into timings. Its
instrumented 17.25 seconds includes profiling overhead. In that profile,
`_raw_device_columns` ran three times and spent 2.12 cumulative seconds. It used
`dict.setdefault(key, _DeviceColumn(...))`, eagerly formatting a label and
constructing a new object even when the same physical key already existed.

The runtime diff is **two lines**: compute the same raw device key for every
record, then continue when that key already has a column. The original first raw
witness remains the label. Source records are not removed, and all later total,
subject, date, price, Public and review logic is untouched. No global/shared cache
is added; configured-device handling and cancellation boundaries stay unchanged.
Do not reuse the Users name index for Legacy: their evidence inputs differ.

A direct regression with 120 repeated raw rows, replacement serials, two slots
sharing a serial, two distinct no-serial names and configured fallback witnesses
keeps six physical columns/first labels. Old code constructed **122** column
objects; new code constructs **7** (five distinct raw keys plus two configs).
The new performance-bound assertion failed on old code (7 existing tests pass,
1 new test fails) and the eight-case file passed after the two-line change.

The accepted comparison interleaves unmodified 93a source against the prototype
source recorded in the provenance JSON, again seven full-source workers per
version with the same workload/oracles:

| Phase | 93a before median | After median | Before min-max | After min-max |
| --- | ---: | ---: | ---: | ---: |
| Users cold projections | 3.281136 | 3.224191 | 3.109525-3.866345 | 3.090941-4.147547 |
| Users warm projections | 1.825363 | 1.854041 | 1.777309-1.991484 | 1.743959-2.323705 |
| Selected-period Excel | 6.932659 | 6.296562 | 6.789961-8.743542 | 5.989499-6.564886 |

Excel median elapsed time falls **9.18%**, with all seven paired samples faster.
Median paired difference is -0.692782 seconds; exploratory paired-bootstrap
percentile interval is -0.860585 to -0.490347 seconds. Seven pairs are not a
population-level guarantee. Before/after Excel standard deviation is 0.705848 /
0.200551 seconds; median absolute deviation is 0.082575 / 0.134637 seconds. The
8.74-second old-code sample is retained, not filtered. All raw samples and exact
variance statistics remain in the JSON evidence.

Users is a control path unaffected by the change; do not attribute its mixed
small differences to this optimization. Benefit is demonstrated only on this
large repeated-raw-key Linux workload, not small reports, installed UI latency,
Windows performance or every client environment. No billing/data correctness
change was needed.

## Reproduce and validate

From a full GitHub checkout, use the remote refs (local measured equivalents and
matching source trees are retained in the provenance JSON):

```sh
TMPDIR=/workspace/scratch source/.venv/bin/python -B tools/benchmark_candidate_reports.py --baseline-ref 8bf8d776713e514112c1fca09371433435677d8a --current-ref 93a63ffd9c76843a9a215a96af972fb9b26fdd18 --runs 7 --seed 5316 --output /workspace/scratch/perf-new-before
```

For the accepted fix, compare baseline `93a63ffd...` against the exact final
source commit shown by its validation CI, with the same arguments/new output.
Output must not exist. Source copies, SQLite DBs and workbooks are disposable;
only text results are committed. All required public Git objects must already
be available; the benchmark makes no remote requests.

The validation-only Windows workflow selects 97 report/export/name/identity/
locale/cancellation/Collector-fixture cases and root acceptance. Its source guard
requires exactly the two runtime lines in this one module, unchanged schema 35,
and closed collection/update/authority defaults. It runs no performance benchmark,
build, installation or native apply. Consult exact CI results for pass counts.
The full integration inventory increases by one test; a full-suite rerun is not
claimed for this bounded change. Installed acceptance/private build gates remain.

## Users request-local name evidence at fc9f410b

This separate follow-up starts from app
`fc9f410b3a25e7e0e4c645f89c92da9f72a593d5` and evidence notes `60e47129`.
It does not reuse the earlier Legacy Excel improvement as a Users speed claim.
The actual current worker prepares both net and gross models. In an untimed
cProfile of its 90 users x 3 devices x 30 days, the same name index was built
twice: 0.736 cumulative instrumented seconds of a 3.166-second warm request.
Those durations include profiler overhead and are not benchmark samples.

The narrow runtime change builds that complete selected-evidence name index
once in `prepare_users`, then passes the same request-local index to both model
builders. Money/category allocation is still computed independently for net
and gross. Direct/legacy model callers still build their own index by default.
Nothing is retained across requests, dates, databases or data revisions. The
existing checkpoint/cooperation function remains on the name scan and both raw
model passes. No name resolution, identity/grouping, pricing, rounding, waste,
Public attribution, schema35 or default is changed. A separate candidate profile
confirms one index build, while both user models are still built.

The existing full-source paired harness reuses its seed function with **5316**,
**90 x 3 x 30**, 2026-07-01 through 2026-07-30, **65520 raw rows** and a 40669184-byte
disposable SQLite fixture. It contains text ID `007`. Device rates are 50/10/25
satang and fixture waste is zero, solely for deterministic measurement. Independent
oracles give 240 pages/account/device, 720/account, **64800 pages / THB 18360.00**
overall. The normal 2% default is separately retained by the functional tests.

Each of seven alternating baseline/candidate pairs uses fresh full-source
materialization, process/profile and a private copy of one hash-checked fixture.
Untimed warmup precedes measurement. Cold means cleared derived day projections,
not cold OS/file/import caches. Fresh request caches are used. Verification,
Qt construction/rendering, cProfile, DB creation/copy and workbook hashes are
outside elapsed timings. No other test suite ran during these samples.

| Cloud Linux seconds, seven samples each | fc9f baseline median | Candidate median | Baseline min-max | Candidate min-max |
| --- | ---: | ---: | ---: | ---: |
| Users cold projections | 1.365200 | 1.205013 | 1.318397-1.389181 | 1.186927-1.265464 |
| Users warm projections | 0.936763 | 0.822138 | 0.908654-1.041591 | 0.783931-0.911434 |
| Selected-period six-section Excel control | 2.229575 | 2.267332 | 2.162678-2.445970 | 2.183943-2.413141 |

Observed Users median reductions are **11.73% cold** (7/7 pairs faster) and
**12.24% warm** (6/7 faster). The slower warm pair is retained. Median paired
differences are -0.136147 / -0.132428 seconds; exploratory paired-bootstrap
95% intervals are [-0.170395, -0.113384] / [-0.203115, -0.089804]. Standard
deviation, MAD and every original sample remain in the JSON evidence. Seven
pairs on one host do not establish a universal or Windows performance benefit.
Excel is an unchanged control: its median is 1.69% higher, ranges overlap, and
the paired interval includes zero [-0.083199, +0.183567]; no Excel improvement or
established regression is claimed from these measurements.

All 14 workers preserve identical type-aware full snapshot and workbook hashes
(cells/types/number formats/styles/merges/widths/freeze/filter). Untimed native Qt
Users overview and per-printer grouping hashes match in Thai and English. Known
zero vs missing-cost models and the existing Excel known-20-vs-unknown oracle
also match. The DB template and measured copies remain unchanged after untimed
initialization; network/process attempts inside workers are refused. The optional
`--verify-ui` checks run only after timing and do not time native UI latency.

The new small regression proves one index per real snapshot and fresh names
after a later DB read, while preserving independently expected net 503.43 and
gross 510.57 for the existing 2% mixed-rate fixture. The existing fake-payload
test receives a matching mock for the new name-index dependency. Focused Cloud
and Windows validation select 193 cases across 17 existing files, including
identity/slot collisions, leading zeros, review/zero/unknown, locales, net/gross,
Excel, background reading and cancellation. Actual outcomes belong to CI/handoff
evidence; Windows is functional validation, not a timing comparison. No redundant
new full-suite run is claimed. The full inventory gains one case (3581 / 306 files).

Reproduce in a full checkout using the final published source SHA as candidate:

```sh
TMPDIR=/workspace/scratch source/.venv/bin/python -B tools/benchmark_candidate_reports.py --baseline-ref fc9f410b3a25e7e0e4c645f89c92da9f72a593d5 --current-ref CANDIDATE_SHA --users 90 --printers 3 --days 30 --runs 7 --seed 5316 --verify-ui --output /workspace/scratch/users-new-paired
```

The measured local baseline's source tree equals remote fc9f; the unreferenced
prototype and final candidate's runtime blobs are pinned in
`evidence/users-request-name-index-provenance.json`. Added tests do not change
the materialized runtime. Raw timings, semantic/native hashes, analysis and
diagnostic profiles are in the adjacent `users-request-name-index-*.json` files.
No customer data, installed Office/Windows UAT, VM/printer, credentials, runtime
activation, package build, deployment, signing, release or main merge is involved.
