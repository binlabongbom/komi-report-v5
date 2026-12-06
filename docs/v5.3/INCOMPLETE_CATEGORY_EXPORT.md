# Unknown category allocation must not become a complete subtotal

Reviewed app baseline: `bcf7c4eb144b7c36afca179d2d4326fe072dbddc`;
validation-only parent: `6603b8988253febcd404422f3a2ff1a6acd04044`.

The existing quantity-first policy is unchanged: round discounted pages half up
per category/device/day, then multiply frozen integer-cent rates. The default
2% remains unchanged. A recorded zero rate is valid pricing evidence. A missing
price/evidence is not a zero, and a reviewed manual total does not prove its
B&W/color split. Current prices must not reconstruct that historical split.

Existing `test_user_waste_view.py` covers net/gross UI and Excel across mixed
rates, incomplete account denominator evidence and locales; `test_users_report_views.py`
already refuses partial user totals and retains verified zero. Missing price
and price-boundary cases are also covered. Those tests were not duplicated.
`test_frozen_report_prices.py::test_manual_amount_remains_unallocated_instead_of_inventing_price`
already proves the category allocator retains a reviewed manual amount in
`unallocated`. The missing intersection was the ordinary Printer/Daily Excel
writer consuming that result: `_operation_cost` ignored `available/unallocated`.

Reproduction uses actual schema35 synthetic rows, `post_daily_record`, ordinary
`replace_entry` and the report snapshot/export selection interfaces. No fabricated
pricing policy, customer records, current printer settings or network is used.

| Source evidence | Known total shown by native overview and Excel | Previous Excel B&W/color cost | Correct Excel B&W/color cost |
| --- | ---: | --- | --- |
| 10 BW + 5 color, reviewed total-only replacement | 10.00 | 0.00 / 0.00 | Blank / blank (unknown split) |
| First day 10 BW at 1.23 + 5 color at 2.55; second day same quantities, reviewed total-only 10 | 35.05 | 12.30 / 12.75 (partial period) | Blank / blank; first day's proven daily 12.30 / 12.75 preserved |
| Automatic first day with complete frozen prices | 25.05 | 12.30 / 12.75 | Same |
| Automatic first day with explicit color rate 0 | 12.30 | 12.30 / 0.00 | Same, including numeric zero |

The writer now refuses an operation/category cost if any contributing day lacks
complete category allocation. It retains recorded overall totals, observed page
counts and proven daily costs. Observed zero-page buckets remain numeric zero.
No ledger entry, rate, rounding, waste toggle, identity or historical attribution
is changed. No new amount is calculated or silently rebilled.

Eight new TH/EN cases in the existing frozen-price suite exercise native Qt
overview -> actual DB report selection -> Printer/Daily workbook, with repeated
export and unchanged ledger/source-row assertions. The corrected pre-fix run
has four genuine failures (manual and mixed, both locales) and nine passes;
after the runtime fix all thirteen frozen-price cases pass on Cloud. The first
test-authoring attempt used wrong sheet names and is not defect evidence.
The expanded focused regression selects 174 cases in 18 files, including the
existing waste, user evidence, export cancellation, price-boundary, staging and
UI suites. Exact final results belong to the separate handoff/CI logs.

The existing desktop inventory increases shard7 by eight (413 -> 421), totaling
3580 cases in the same 306 files. The new branch workflow is validation-only:
locked dependencies, exact revision/scope and unchanged schema/default gates,
focused tests and synthetic text artifacts. It cannot build, sign, install,
publish, activate collection or perform an update. No full new integrated run
is claimed from focused validation.

Still unproven: installed Windows/Excel viewing of an authorized copied ledger
with this partial allocation, native same-DB commit-before-first-Sign-in and
independent manual tray Exit. Their existing private evidence requirements
remain in `WINDOWS_ACCEPTANCE_KIT.md`, `BOOT_TASK_CONTRACT_REVIEW.md` and
`TRAY_EXIT_REVIEW.md`; hosted Qt/Excel parsing does not close these gates.

No schema35/default/activation change, real customer data, VM/printer operation,
installer/build/signing/deployment, release or main merge.
