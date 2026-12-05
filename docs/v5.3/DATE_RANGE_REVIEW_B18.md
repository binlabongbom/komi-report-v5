# Report/Excel calendar-range review

Scope: synthetic code review and portable/offscreen execution only. No runtime,
test fixture, schema (35), trust, collection or update defaults were changed.
No discrepancy in the reviewed date-selection behavior was reproduced.

## Exact source and existing Windows evidence

- App: `b18f07990121c1271a1d6cb20b807bd480ba46ac`.
- Existing validation-only CI: `961d48dfe95b0e5b6d62e7326b98cf8b58adf983`.
- [Windows integrated run 47561502149](https://github.com/binlabongbom/komi-report-v5/actions/runs/47561502149)
  checked out the exact app revision in every job: desktop 3,551 passed,
  one intentional Linux-only skip, 29 subtests passed; Web 22 passed;
  acceptance 91 passed; metadata contracts 16 passed.
- Local review starts from `23b33b3816a80da83af6e998864006b737ce7fd3`:
  its app source matches the tested app via local equivalent `01528804`.
  The local history includes an inherited local-only readiness document;
  local and remote CI commit IDs must not be treated as interchangeable.
- Isolated branch: `codex/komi-v5.3-date-range-review`.

This review does not claim a new Windows run for the exploratory boundary probe.

## Existing executable coverage reused

| File under `source/tests/` | Relevant evidence |
| --- | --- |
| `test_report_custom_period.py` | Native date selectors retain the active custom range across tabs/refresh; users and daily rows exclude other days; canonical posted totals stay frozen. |
| `test_report_period_limits.py` | Inclusive calendar-year/leap-day limits, reversed ranges, partial months, exact active-range export handoff in both languages, cancellation and late results. |
| `test_report_export_job.py` | Actual database-to-XLSX worker: one selected day excludes neighboring positive rows, including archived evidence, Thai/English output; controller cancellation and failures. |
| `test_report_locale.py` | Gregorian/Arabic numeric dates, actual Excel date cells and fixed date formats, both languages and preserved source names. |
| `test_meter_pipeline_audit.py` | Real Collector/cache/ledger/report/export arithmetic; Bangkok observation at 00:15 has a different UTC date; midnight rollover and replay post each interval once. |
| `test_monthly_history.py` | Configured/frozen billing-period behavior, safe versus held quantities and identity separation. |
| `test_shared_report_history.py` | Epoch calendar survives sender-offset changes; bounded month context matches full projection, without duplicate financial writes. |
| `test_report_chart_models.py` | Selected-period inclusion precedes chronological chart grouping. |
| `test_report_snapshot.py` | Background/native report semantics agree for canonical and custom ranges. |
| `test_report_projection_range_extension.py` | Extending a range preserves totals while loading only missing evidence. |

Fresh Cloud execution of these ten existing files: **111 collected / 111 passed /
0 skipped**, exit 0. No duplicated tracked regression fixture was added.

```sh
TMPDIR=/workspace/scratch/tls-test-tmp source/.venv/bin/python tools/ci/run_desktop_tests.py --batch-size 1 --output-dir /workspace/scratch/date-range-review-cloud --files test_report_custom_period.py test_report_period_limits.py test_report_export_job.py test_report_locale.py test_meter_pipeline_audit.py test_monthly_history.py test_shared_report_history.py test_report_chart_models.py test_report_snapshot.py test_report_projection_range_extension.py
```

## Additional one-off boundary audit

An untracked audit script reused `test_meter_pipeline_audit` inert reader/probe
and counter fixtures. It exercised the actual Collector rollover, native Users
table/model, Usage D/M/Y selection and `export_report_selection` workbook reader.
Synthetic clock: UTC+07 (`Asia/Bangkok` fixture offset); billing cutoff: 31.

Boundaries: 31 January/1 February 2026, 29 February/1 March 2024 and
31 December 2026/1 January 2027. Each boundary ran Thai and English with
three ranges: first day only, second day only, both days.

Independent expected arithmetic: cumulative 100 -> 130 on the first day and
130 -> 160 on the second. A third day with 30 positive pages proves exclusion.
Expected selected totals: **30 / 30 / 60**. All **18 cases passed**, including
UI text, workbook Users totals, exact Daily usage dates, `007` text identity,
D/M/Y usage quantities, duplicate polling and repeated finalization.

This probe uses complete daily evidence including a read after configured work
end. An earlier exploratory input ended the middle day at 00:15, before work end;
the real rollover correctly held that day as incomplete. That is a safety policy,
not evidence of a date-filter bug; this review did not relax or repair the hold.
No absent evidence or held quantity was promoted to billable usage.

## Implementation assessment and next installed UAT gate

Report data paths filter persisted accounting `record_date` with inclusive
`>= start` / `<= end`. Native selectors hand the selected dates unchanged to the
worker. Monthly/yearly Usage uses complete frozen cycles and selected daily rows
at partial edges. Language changes presentation, not the accounting range.

This proves the supplied Bangkok-clock scenarios; it does not prove timezone
independence. Standalone collection/default calendar dates use the host's local
calendar, while shared observations carry their epoch calendar. The next
actionable installed check is to record the Windows timezone and effective
clock under the actual boot/service identity, then observe an authorized
month-end/restart and compare the same exact dates in native UI and real Excel
under Thai and English regional settings. Preserve unknown/incomplete status
and use only attributable cumulative readings. Installed service, real Excel
rendering and hardware evidence remain unverified here.
