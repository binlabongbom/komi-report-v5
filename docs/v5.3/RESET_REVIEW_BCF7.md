# Reset/replacement review at exact bcf7c4eb app

App source: `bcf7c4eb144b7c36afca179d2d4326fe072dbddc`.
This review adds no application code, fixtures, reset policy or schema change.
Existing cases already model the requested ordinary sequential values for the
same account before/after a counter drop. No duplicate reset test was added.

| Boundary | Existing executable evidence | Independent expected result |
| --- | --- | --- |
| Same account, unreviewed lower counter | `test_subject_history.py::test_subject_counter_reset_preserves_usage_and_requires_review`; `test_subject_counter_review.py::pending` | 100->125->5->12 preserves known 25; lower/absolute values are not new usage; review stays pending |
| Explicit reviewed baseline and duplicate confirmation | `test_subject_counter_review.py::test_resume_preserves_usage_audit_and_review_warning` | Review baseline 12, then 17 adds only 5 (30 total); applying the same review twice is refused; next day 22 adds only 5 |
| Pending reset across restart/day boundary | `test_subject_counter_review.py::test_pending_review_survives_restart_and_day_rollover`; `test_raw_counter_review.py::test_pending_review_crosses_day_and_restart_without_counting_absolute_meter` | A later absolute 300 remains held (zero new attributed delta); after explicit baseline 300, 307 adds 7, not 307 or old usage again |
| Device daily reset | `test_daily_cache.py::test_counter_drop_requires_review_without_adding_absolute_meter`; `test_counter_review.py` | Existing known increments remain; 7/12 after a drop do not become invented deltas; a reviewed baseline releases future differences only |
| Replacement reuses slot/account | `test_subject_history.py::test_subject_history_keeps_reused_slot_identities_as_separate_rows`; `test_subject_cache_rejects_same_day_sample_after_device_identity_changes` | Old 100->125=25 and new 200->220=20 keep separate physical identities; a same-day identity conflict preserves the old 25 and holds the new sample |
| Physical epoch/reset carry and replay | `test_slot_meter_continuity.py`; `test_slot_epoch_store.py::test_partial_reset_preserves_unreset_counter_increase_in_boundary_reading` | Reviewed used-device 50000 is an anchor, not 50000 usage; carry remains once. Same-serial reset needs an explicit epoch; duplicate/replayed boundary is not counted twice |
| Historical comparison and reconciliation | `test_history_preview.py::test_missing_or_unsafe_counter_scope_is_not_confirmed`; `test_historical_reconciliation_draft.py::test_unsafe_or_unconfirmed_rows_cannot_enter_changes` (parametrized reset coverage) | Unsafe/reset/unknown epoch evidence keeps `new_value=None` and insufficient status; draft does not manufacture a correction |
| UI/Excel disclosure | `test_raw_counter_review.py::test_raw_review_labels_are_visible_in_screen_and_excel` | Preserved known 25 remains labelled pending review, not silently promoted into a confirmed reset-spanning charge |

The source audit confirms `history_preview._unsafe` runs on the selected raw and
saved evidence for Device and subject selections, checking reset/incomplete,
review metadata and identity/epoch provenance before subtraction. Explicit
baseline review is not retrospective proof of an unobserved interval. Reset
markers/audit remain visible under the existing conservative policy.

No evidence-backed app defect was found in these paths. The next check is a full
validation-only Windows/Web/acceptance run pinned to the unchanged app SHA,
including the eight newest Web-display cases (3572 cases, all 306 desktop files).
The CI successor carries only workflow, documentation and the reviewed static
acceptance-inventory test pin. No new test cases or production runtime overlays.

Next native gate: approved captured before/after reset or replacement evidence
must identify the same account type/ID, physical serial and epoch, observation
times and any unobserved interval. On authorized copies/installed lab, verify
pending status survives reopen and that review resumes only future differences;
retain Raw/Daily/Report/Excel and final writer-commit/drain evidence. Do not infer
the missing interval from today's cumulative total or a baseline choice. This
source/hosted-CI review does not establish physical reset, installed collection,
real authority handoff or customer snapshot provenance.

No real machine/printer/data/credential use, app install/build, deployment,
release, native activation, main merge, schema35 or default change.
