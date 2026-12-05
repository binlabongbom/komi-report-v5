# Historical reconciliation draft — review only

This slice exports a private review package from the same checked-copy model used
by Reports > Review historical usage / ตรวจและอ่านยอดย้อนหลัง. The existing dialog
now offers a background **Export review draft** action; see the
[native workflow](HISTORICAL_DRAFT_EXPORT_UI.md). The operator CLI remains supported,
and live report/Excel exporters are unchanged. There is no apply, approval,
signature or billing adapter. No source/effective DB, Collector, schema/version or
report is changed.

Only the existing preview's admitted disposable, sanitized exact-source fixtures
for 5.2.4/5.2.12/5.2.17 are supported. Installed-origin evidence remains unverified.
The installed-evidence inventory format is not accepted as preview provenance.
This is executable rehearsal tooling, not installed/customer or physical pilot UAT.

## Operator workflow

1. Check the copy and relevant machine/account/date range in the existing Reports
   historical preview. Read any insufficient-evidence reason before proceeding.
2. Prepare a selection JSON with the exact retained slot, serial, subject kind and
   padded ID. Use Gregorian ISO dates/Arabic digits; timestamps are interpreted
   by the existing preview in Asia/Bangkok. Do not infer an old serial/epoch or
   account from the current device/name. The selection contains data, not paths
   or commands. Unknown scopes and noncanonical dates are refused.
3. Export into a new private folder outside the copy, active DB directory and
   checkout. Read `draft.xlsx` and its evidence alongside the original preview.
4. Run `check` against the same selected copy before relying on the draft for
   review. Changed/missing source, manifest, code, location or output requires a
   fresh review/export. A current draft is never permission to apply it.

Example selection for the synthetic two-printer Track fixture:

```json
[
  {"slot": 0, "serial": "FIXTURE-0", "kind": "track", "subject_id": "007", "start": "2026-08-31", "end": "2026-09-01"},
  {"slot": 1, "serial": "FIXTURE-1", "kind": "track", "subject_id": "007", "start": "2026-08-31", "end": "2026-09-01"}
]
```

```powershell
python -I tools/acceptance/historical_reconciliation.py export --source-root C:\KomiLab\checked-copy --database data/baseline.sqlite3 --provenance baseline.json --selection-file C:\KomiLab\selection.json --sanitized-copy --output C:\KomiLab\draft-new
python -I tools/acceptance/historical_reconciliation.py check --source-root C:\KomiLab\checked-copy --database data/baseline.sqlite3 --provenance baseline.json --sanitized-copy --output C:\KomiLab\draft-new
```

Use the reviewed repository and locked operator Python/dependencies. This command
is not an installed app/old executable entry point. It never launches selected
executables or the Collector, reads an HTML preview as input, or follows evidence
paths from the draft. `check` accepts only the operator-selected copy/package
locations and rebuilds the original selection through the native preview model.
It never opens/parses the supplied XLSX; its bytes are compared with a freshly
generated workbook. Argument/data errors return static codes with exit 2.

Successful export exits 0 with `exported_for_review_only`; successful check exits
0 with `current_for_review_only`. Both keep `apply_allowed` and
`approval_evidence` false. No approval/production provenance record is created.

## Draft semantics

Each item retains exact machine slot + captured serial + kind + string ID,
canonical total field, Gregorian day and original observed interval. User, Track,
Account and Public do not merge; neither do `007` and `7`, two serials sharing a
slot, or the same ID on two machines. Names come only from evidence and never
form an identity key. Unavailable names remain unavailable.

The unchanged historical preview supplies canonical old report/ledger values,
retained opening/closing evidence and reason codes. The draft does not reread a
current meter, calculate an initial cumulative total as usage, replay old HTML,
invent endpoints, resolve epochs, or recalculate money. Every row is explicitly
`retained_observed_interval_only` and `full_calendar_day_proven=false`.

- `Changes`: verified integer old/new values differ; signed delta = new minus old.
  Endpoint difference and original references must agree with the preview.
- `Matched`: old/new agree, including a verified zero; delta is zero and no change
  is proposed. These rows are outside changes-only subtotals.
- `Excluded`: insufficient/ambiguous/reset/epoch evidence, absent old values,
  unavailable/noninteger counters, missing references or unverified intervals.
  Public is always excluded from this draft, even if its preview has endpoints.
  The original preview's Public/business rules are unchanged. Excluded rows retain
  old/new context and reasons, with no proposed delta and no subtotal contribution.

Groups are per complete canonical selection/date range. `candidate_old_total`,
`candidate_new_total` and `candidate_delta_total` sum **Changes rows only**.
There is no grand total across devices/accounts or claim of a complete day/period.
Both `grand_total` and `full_period_total` remain null. A device and its accounts
can overlap physically, so their values must not be added together.

Exact duplicate selections collapse deterministically. Other overlapping ranges
for the same identity are refused rather than choosing a more convenient opening
anchor. Adjacent selections remain separate groups, not a reconstructed day.
Bounds are 32 selections, at most 365 days between start/end, 5000 rows, 8 MiB of
native evidence text and a 16 MiB draft JSON envelope; larger work needs scoped
review rather than an unbounded export.

In the independent synthetic example, old Track values 9/11 become retained
endpoint deltas 5/7 for the two machines: each proposed difference is -4. Second
day values 3/4 match and remain in `Matched`. IDs stay `007`; no repeated 12-page
or combined bill is produced. Original rows and effective reports remain intact.

## Package, reproducibility and safety

`draft.json` contains all items, original row references/digests, opening/closing,
observed timestamps, old-source basis, exclusions and group summaries.
`draft.xlsx` has Changes, Excluded, Matched, Scopes and Evidence sheets. It carries
a review-only disclaimer and the same draft digest. Missing values are blank,
not zero. Padded IDs/names/evidence are explicit text; formula-looking text never
becomes a formula/hyperlink. Large integers beyond Excel's 15-digit numeric range
are decimal text. Long evidence JSON is split into numbered parts without loss.
Unrepresentable XML/control text blocks with `draft_text_not_exportable`, without
echoing the recorded text or silently editing its name/identity.

`SHA256SUMS` covers the two fixed files. It is corruption detection, not a signature
or approval. The source binding covers selected location/file identity, inventory
and consistent snapshot hashes, provenance, source-state metadata and relevant
parser/preview/schema/engine/library contracts. Inputs are rechecked before and
after preview generation and immediately before no-replace publication. Exporting
again into an existing folder fails; an interrupted owned partial folder is cleaned
on normal errors. No source or existing package is overwritten.

The same exact checked copy/selection/runtime produces identical JSON and XLSX
bytes, independent of export time, input selection order and exact duplicates.
Generated workbook ZIP/core timestamps are fixed for reproducibility; filesystem
creation timestamps of separate exports can differ. Changed runtime/engine bytes
or a byte-identical copy at a different selected location require a fresh draft.

The package contains account/evidence details and must remain private. Tests use
synthetic names only. Do not publish a real package to Git, Page, CI or public
storage. Keep original draft files unchanged; annotate a separate working copy
for human discussion. Editing any file or adding content makes `check` refuse the
package. No human annotation is interpreted as an approval or command.

## Replay/evidence gaps for excluded rows

| Reason family | Required evidence before any future recomputation |
| --- | --- |
| Missing opening/closing or first cumulative only | Retained original export/events with a verified opening and later closing for that exact serial/kind/ID; never substitute the current meter or an absolute initial count. |
| Ambiguous/conflicting pairs or identity | Resolve original file/row digests, physical serial/slot history, padded ID and canonical counter; do not choose a name match or sum aliases. |
| Reset/decrease/epoch | Original reviewed epoch/reset/replacement event chain and supported adapter. This draft has only the legacy retained-pair path and never crosses an epoch implicitly. |
| Opening outside selected dates/midnight | Expand only to dates actually supported by retained observations, or obtain a proven opening. Do not distribute an observed interval into a complete calendar day. |
| Old value absent/reversed/unreadable | Canonical old report/ledger evidence and reversal intent. A new endpoint difference alone does not establish the old amount to change. |
| Public | Separate policy/manual review. No change or charge is proposed here. |
| Installed origin or incomplete archives | Approved installed/copy provenance and complete referenced originals/archives through the existing inspection path. Inventory-only evidence does not admit a fixture or production repair. |

Any original-parser replay must be a separately scoped rehearsal into a new
disposable copy through supported import/report paths, preserving the original
and its snapshot. No replay/apply mode or fake approval/signature was added here.
Real Windows installation, live/customer data, physical cutover, monetary approval
and pilot acceptance remain outside this slice.
