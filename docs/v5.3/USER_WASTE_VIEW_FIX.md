# Users gross/net view consistency

The report-wide paper-waste checkbox refreshed printer/usage money but left
Users on the prepared net allocation. Export already honored the chosen view.
With ordinary synthetic posted rows, turning adjustment off left the native
Users total at THB 503.43 instead of the matching gross THB 510.57.

Authoritative policy is unchanged: `quantity_first_amounts` and ledger formula
`komi.billing.quantity-first.v2` reduce pages per paper category/device/day,
round pages half up, then multiply the frozen integer-cent rate. This is not
a percentage discount applied to the final amount. The existing default 2%,
explicit zero, raw observed pages and immutable ledger rows are preserved.

The report worker now prepares both net and gross user models before releasing
the intermediate raw counters. The checkbox selects the matching model without
database access/repricing on the GUI thread. The supported synchronous report
path supplies both category allocations too. Older prepared payloads lacking
gross proof retain their observed identities/pages and show unavailable money
instead of relabeling net amounts as gross. Public attribution rules are unchanged.

Regression uses two synthetic devices with the same named account `007`:

| Per-device evidence | Gross THB | Net THB at 2% |
| --- | ---: | ---: |
| 101 BW at 1.23; 25 color at 2.55 | 187.98 | 185.52 |
| 101 BW at 2.34; 25 color at 3.45 | 322.59 | 317.91 |
| Both devices, 252 observed pages | 510.57 | 503.43 |

101 × .98 = 98.98 -> 99 billable BW pages; 25 × .98 = 24.5 -> 25 color pages
on each device. Expected figures are explicit independent arithmetic.

`test_user_waste_view.py` exercises actual database/ledger reads, staged Qt
checkboxes, worker-prepared model and Excel exporter in Thai/English, with and
without one historical device denominator. Known-device amounts remain exact;
missing evidence keeps aggregate UI money unavailable and the affected Excel
device amount blank. Toggle net/gross/net and repeated export do not mutate the
ledger. A legacy prepared-payload case preserves pages without inventing money.
The four cases failed before the runtime fix with the stale net values.

Focused Cloud regression selects 148 tests in 16 existing/new files. The isolated
Windows workflow checks exact source, unchanged pricing/ledger/schema/defaults,
and all 148 outcomes; final CI result belongs in the handoff evidence.
Only synthetic text evidence is uploaded. This is not installed Excel/UAT,
hardware validation, performance proof or permission to build an installer.
