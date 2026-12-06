# Web meter header must match its displayed evidence

Baseline app: `d1133aee9026e39e7536e1ec9849b7c63254fc9b` (integrated validation
workflow `012ca044b5202f4a3cb84ff6d7ebde44f6989260`).

Existing coverage already proves late Web observations cannot rewind live scope
or successful timestamps, partial-read warnings are surfaced without secrets,
and printer-only counters do not become named User/Account proof in reports or
Excel. See `test_collector_live_observation_order.py`, `test_background_polling.py`,
`test_meter_pipeline_audit.py`, `test_legacy_public_intersection.py` and
`test_report_excel_export.py`.

A concrete presentation defect remained in the device/Import card. Its Web
"Meter total" header used `latest_counters(...).get(total, device.last_total)`.
After an ordinary failed Web response, or a valid partial Web response without
the total field, the fallback displayed a successful SNMP heartbeat (130 in the
fixture) as a Web total. The table itself had no matching Web Total row. This
could make unavailable evidence appear freshly read. Four native Qt cases in
Thai/English fail before the fix with 130 where the Web header must be a dash.

Only the header lookup changes: derive the value from the same device-only Web
rows already selected for the table, or None when absent. The existing table's
RAM/cache selection is unchanged. There is no new collector source priority,
transport fallback, auth policy, billing rule, timestamp or reconstruction.
SNMP stays available in the separate device meter row. A real observed Web zero
still displays zero. Missing Total is never obtained by adding Print/Copy or
subject counters. Existing cached historical evidence is not rewritten or
promoted into a new live observation.

Eight cases reuse the existing Read now Collector entry, actual per-test SQLite
DB, daily cache, runtime snapshot, native device card, report snapshot and Excel
worker. Empty session stores, inert public readings and an injected SNMP probe
avoid credentials and network access. The four modes, each Thai/English, are:

- SNMP 130 with a failed Web response: Web header unavailable, no User rows;
  existing EmptyReportError refuses Excel and creates no file.
- Anonymous Web Total 100 then 130: device-wide header 130, no subject proof.
- Anonymous Web Total 0 with SNMP 130: Web header 0, not unavailable.
- Total 100 followed by only Print total 5: Web header unavailable. The retained
  100 anchor remains untouched for the existing accounting continuity logic.

For successful Web modes, existing report/Excel paths retain empty User identity
and usage/cost cells. Neither anonymous transport nor device totals establish a
Public User login. Existing explicit Public handling is left unchanged. Reads
and export preserve the cache exactly. No real data/fixture identity is inferred.

Focused validation covers 62 cases in the five UI/pipeline/live-order/Public/Excel
files. The completeness plan adds eight cases (3572 expected, still 306 files)
without rerunning an already green unrelated full suite. Final exact source and
Cloud/Windows results are in the handoff evidence, not an installed UAT claim.

No schema35, default, policy, registration, native apply or credential change.
Real firmware payload completeness, actual transport/clock behavior and approved
installed collection still require authorized native evidence. This patch does
not assert freshness from SNMP status or invent missing per-field timestamps.
