# Meter/report correctness, performance and UX audit

Date: 2026-12-04. Synthetic fixtures only; no customer data, printer, VM,
installed upgrade, VPN modification, installer, signing or release operation.
DB schema/version and billing rules are unchanged.

## Source boundaries

- Prior work remains at `a3cb7f1681a910f3a2375e3a19682ee84bc01e64`.
- This round uses the separate local branch `codex/komi-v5.3-meter-audit`.
- Verified remote base: `908ae386b5dfcd93b4e1af9f2ef0620845530e53`, tree
  `87565a5a1e801b20a67853151998e862285e5329`. Reconstructing local `d3c50ce`
  without its unpushed readiness checklist yields that exact tree.
- `4169c1848468666d6feb8fd446663b7891b1ab87`: per-counter evidence and pipeline tests.
- `5d46368747e4624a0ce7843e404b080050351504`: snapshot-local Legacy lookups.
- `b0f4bd18ab6e6d09a688be255f731106d82a7c57`: report states and localization.
- `7f12855be6bc426d4b4028b944717c2bfb20c33e`: precise observations and legacy
  timestamp compatibility, found during the same audit.

The earlier update/upgrade patch stays separate:
`KOMI-V53-update-upgrade-d3c50ce-a3cb7f1.patch`, SHA-256
`a0906aa081c86f13be724aee6a084f85104596f5bf983ea605b9b24292a2f7e3`.

## Confirmed correctness defect

Same printer, parser and day: B&W meter `100 -> missing -> 110`. Raw history
retained a 10-page interval. Daily cache discarded the field's anchor during
the partial read, yielding B&W 0 and Other 10. The fix retains the last actual
value and timestamp separately for each counter. Missing fields remain absent
from `latest` and the current source observation; they are never measured zero.

Anchors are scoped to physical identity and parser schema and reset when a
reviewed epoch changes the baseline. Unknown cross-day allocation remains held.
An old cache that already lost its anchor is marked unsafe instead of rebuilding
an unproven charge from its opening. Finalization of old caches without the new
optional JSON metadata retains its source shape and leaves the ledger unchanged.
No historical ledger is repaired or rewritten.

Ten new fixture cases against the old `a3cb7f1` DailyCacheStore: 7 failed,
3 passed. After correction, the new fixture and related daily/raw/reset/subject/
shared-read selection passed 85 cases. The fixture checks Raw and reopened
selected Legacy Excel against independently computed 10/7-page intervals.

## Additional precision defect found during the audit

Supported manual entry `BackgroundPollingCoordinator.poll_now(0)` accepted two
distinct immutable Web observations at Bangkok `23:59:59.100000` and
`23:59:59.900000`, with total meter 100 -> 130. Daily and Subject caches truncated
both timestamps to one second and rejected the second reading. Raw retained 30
pages, while Daily/Track retained zero and moved the 30-page interval to the
following day on the next read. Raw could also accept a genuinely conflicting
same-time payload or mistake a late subsecond sample for a reset.

New observations now retain six fractional digits, including `.000000` for an
exact whole-second input, in the existing ISO timestamp fields. A shared
ordering helper compares those exact instants. Legacy second-only timestamps
cannot prove order within that second, so they keep conservative equal-time
handling until an unambiguous later second establishes a precise anchor. No
fractions are invented, no journal lookup is assumed, and no finalized source
or ledger is rewritten. Schema/version and genuine equal-time conflict rules
remain unchanged. Existing timestamp assertions compare parsed instants rather
than requiring the old lossy string format.

Seven new manual-entry cases against the previous code: 6 failed, 1 passed.
They cover zero/nonzero opening fractions, precise replay/sample counts, true
same-time conflicts, late samples without false resets, old-format anchors,
whole-second input and unchanged finalized legacy records. Independent expected
usage is 30 pages on the observed day and zero on the next day.
The final related selection passed 107 cases. The prior three production modules
from `1a8ae269` were substituted in memory before importing pytest for the
before comparison; no checkout or index was reverted.

## Collector to report and Excel

`test_meter_pipeline_audit.py` drives the real Collector worker with injected
SNMP/Web readers, then loads the report snapshot and invokes the selected-period
Excel export entry point, reopening the workbook. It does not contact a device.

Explicit opening/closing counter pairs independently imply:

- 30 printed pages = Print 20 + Copy 10; color 12 + B&W 18.
- Print A3 color/B&W and A4 color/B&W: 3, 2, 5, 10.
- Copy A3 color/B&W and A4 color/B&W: 1, 2, 3, 4.
- Scan 9 and duplex-sheet delta 7 do not add to printed pages.
- Explicit paper counters at rates 8/2/4/1 give
  `4*8 + 4*2 + 8*4 + 14*1 = 86 THB`, with waste adjustment set to zero.
- User, Account and Track ID `007` stays text in Excel, with no device/subject
  double counting. SNMP heartbeat total 9000 does not replace Web meter usage.
- Optional screen Public grouping has 30 pages and unavailable charge; it is
  not fabricated as an authenticated account in the existing export policy.
- Bangkok's +07 accounting day is retained when the transmitted UTC date is
  the preceding day. Crossing local midnight preserves the interval. Replaying
  the same observation and finalizing twice posts each daily source once.

All five endpoint scenarios passed. Clock fixtures use the +07 offset applicable
on their dates, named Asia/Bangkok, without adding a Windows tzdata dependency.

Existing regression selection additionally covers concurrent two-peer single
Web read (`test_shared_web_read`), observation replay and duplicate import
(`test_web_observations`), duplicate/reordered shared history
(`test_shared_report_history`), reviewed counter resets (`test_raw_counter_review`,
`test_subject_history`) and in-flight rollover sealing (`test_daily_cache`).
These are local mocks/loopback labs, not two deployed VM or hardware UAT.

## Measured performance

Command, after sourcing the Cloud test environment and unsetting inherited DB
overrides:

```sh
source/.venv/bin/python tools/benchmark_report_lookup.py --runs 5 --days 30 --compare-ref a3cb7f1681a910f3a2375e3a19682ee84bc01e64 --output /workspace/scratch/report-performance-interleaved.json
```

Same synthetic 90 users, 3 printers, 30 days, 65,520 raw rows; warm-up followed by
five samples per version with alternating order, on Linux Cloud. Only the three
changed report modules are loaded from the Git reference for the comparison.

| Workload | Baseline median seconds | Current median seconds | Result |
| --- | ---: | ---: | --- |
| Legacy models | 0.394955179 | 0.278776789 | 29.42% lower elapsed time |
| Six-sheet Excel | 1.475917868 | 1.381410066 | 6.40% lower elapsed time |
| Users model | 0.246986292 | 0.256350046 | No demonstrated improvement |

Output model hashes and all-cell workbook value/type/style/number-format,
merged-cell, freeze-pane, filter and width hashes match across every version and
sample. Independent arithmetic verifies 64,800 pages, 720 per user, 480 THB per
user/printer. The smaller 96-page regression fixture reduces fallback calls
200 -> 8 and physical-key calculations 288 -> 96. There is no global cache.
Physical device, subject type and exact ID remain part of each lookup key;
unknown fallback names remain uncached. Focused report regression: 62 passed.

Raw benchmark result SHA-256:
`bfd2eea9121d8657ea3132f16d5d1b776c762ff95488812c84611cedefc9cc80`.
These timings are not Windows performance claims; range-loading/query paths
were inspected but not changed without measured benefit.

## Report UX

Actual `CloudReportsWidget.set_data` and tab paths in direct/staged modes exposed
and now cover successful-empty after loading/error, then populated data:

- Empty Usage clears the previous numeric half of a frozen table.
- Legacy populated data clears an old spanning empty-state row.
- English empty states and authored Month/Total/Cost headers are translated.
- Full localized empty text is accessible through its tooltip.
- Observed zero is `0`; unavailable data is an em dash, matching reopened Excel.

Before: 8 state failures; a separate header selection exposed 2 additional
English-header failures. After: the broader UI/locale/layout selection passed
50, and the final dedicated cases passed 8. Linux offscreen screenshots were
inspected at `/workspace/scratch/komi-ux-before/usage-empty-en-staged1.png` and
`/workspace/scratch/komi-ux-after/usage-empty-en-staged1.png`. Native Windows
visual/installed acceptance is still separate.

## Combined validation and Windows gate

The initial workflow selected 49 files / 523 cases, including the prior
update/upgrade coverage. Local invocation uses `tools/ci/run_desktop_tests.py`
with `--batch-size 8`, output `/workspace/scratch/v53-meter-audit-combined` and
the exact `--files` list from `.github/workflows/v53-recovery-legacy-regression.yml`.
The runner isolates each batch, disables discovery and permits Python loopback
traffic only. Runtime F401/F811/F821/F822/F823/F841 lint and diff checks pass.

Local combined result at source `b0f4bd18ab6e6d09a688be255f731106d82a7c57`:
521 passed, 2 Windows-specific skips, 0 failures/errors; 66 fresh processes,
collection and all batches exited 0, no missing or unexpected node IDs. Subsequent
changes in this handoff commit are only the test workflow, this evidence and
the numeric benchmark result; the tested source/test bytes are unchanged.

After the precision correction, the main local selection at source
`7f12855be6bc426d4b4028b944717c2bfb20c33e` passed 528, skipped 2,
failed/errored 0: 530 cases / 50 files / 67 fresh processes. A separate seven-file
reader selection passed all 91 cases in 12 fresh processes. Both runners report
complete results and no missing/unexpected node IDs. The two file sets are
disjoint: total 619 passed, 2 Windows-specific skips across 621 cases / 57 files.

Reader selection command:

```sh
source/.venv/bin/python tools/ci/run_desktop_tests.py --output-dir /workspace/scratch/v53-reader-audit --batch-size 8 --files test_snmp_probe_v5.py profiler/test_snmp_client.py profiler/test_web_connection_connector.py profiler/test_meter_reader.py profiler/test_meter_reader_public_name_enrichment.py profiler/test_explicit_web_protocol.py profiler/test_device_meter_profiles.py
```

Windows keeps `--batch-size 1` for the main suite and runs the reader fixtures in
parallel using `--batch-size 8`, each on hosted `windows-latest`. The workflow has
two test-only jobs; YAML parsing, distinct file selection and read-only repository
permissions were checked. The new branch trigger does not match other
installer/release workflows. The tested production and test bytes are unchanged
by this final workflow/evidence update.
Results from prior remote `908ae386` are not results for this round. Attach the
new run's head SHA, conclusion and uploaded result JSON before claiming Windows
success. No installed 5.2.12/5.2.17 upgrade, production update application,
hardware print or remote meter deployment is verified by this audit.

First Windows audit run, before the additional timestamp correction:
[`47393969516`](https://github.com/binlabongbom/komi-report-v5/actions/runs/47393969516)
at `736241fba6d02ed3deead5a823d12a24ffce886d`: 522 passed, 1 skipped,
0 failures/errors across 523 cases; runtime lint, test job and artifact upload
succeeded. Artifact `15874615117`, SHA-256
`e35bfd358cc9f013100f13b80e392fc62fd1fec4d4cf6fd31920dcc8064a3459`.
That result is not proof for the later timestamp correction; require the next
run's exact head and results separately.
