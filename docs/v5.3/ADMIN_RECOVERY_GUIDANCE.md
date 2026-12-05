# Administrator recovery/import/history guidance — presentation only

Base: `e04b98f12899cc09fba474032042446351dfa0bd`. The previous recovery refusal
and all service/model/admission rules are unchanged. SQLite schema/migration 35,
activation, Collector, native apply, Update, signing and packaging are unchanged.
Only native UI text/presentation, existing-fixture tests and validation CI change.

## Findings and what the administrator sees

The existing history UI already distinguishes missing evidence from zero: a
saved old quantity **3** remains visible, recalculated quantity is **—**, and the
row is **ข้อมูลไม่พอ / Insufficient evidence**. No arithmetic defect was found.
The gap was actionable explanation: the selected-row panel showed only JSON;
long reasons could be clipped in the table, and the newly introduced recovered-
copy error fell back to a generic message containing its raw code.

| Condition | Native Thai guidance | Native English guidance / safe next step |
| --- | --- | --- |
| `staging_destination_overlaps_protected_data` | ปลายทางทับขอบเขตข้อมูลที่ป้องกันไว้ เลือกโฟลเดอร์ใหม่ที่อยู่นอกต้นฉบับ สำเนาที่ตรวจแล้ว ฐานใช้งาน และโฟลเดอร์โปรแกรม | Destination overlaps protected data. Choose a new folder outside the original source, checked copy, active database and program folders. The message covers the protected set; it does not guess which boundary caused a particular refusal. |
| `recovery_original_source_boundary_unverified` | ชุดกู้คืนนี้ไม่มีหลักฐานขอบเขตต้นฉบับ จึงกู้คืนต่อไม่ได้ ยังเปิดตรวจข้อมูลได้ ให้ใช้ชุดนำเข้าเดิมที่ตรวจแล้วและปลายทางใหม่ อย่าแก้ metadata เพื่อให้ผ่าน | This recovered copy lacks original-source boundary evidence; further recovery is blocked. Diagnostic viewing remains available. Use the original checked staging package and a new destination; do not edit metadata to bypass the check. No installed version or missing path is inferred. |
| `no_verified_endpoint_pair` | ไม่มีคู่ค่าต้น–ปลายที่ตรวจได้ พร้อมคำแนะนำในแผงหลักฐาน: ตรวจสำเนาหรือ archive เดิมของช่วงนี้ จะไม่ใช้มิเตอร์ปัจจุบันแทนหรือเดายอดที่ขาด | No verified endpoint pair. The evidence panel asks the administrator to check the original copy/archive for this period and explains that a current meter cannot replace it. Old **3**, new **—**, insufficient status and original evidence remain visible. |
| `raw_counter_history_missing_no_reconstruction` (import review warning) | ประวัติตัวนับดิบขาด ไม่สร้างหรือเดาค่าทดแทน พร้อมแนะนำให้ตรวจสำเนา/archive และเปิด “ตรวจและอ่านยอดย้อนหลัง” | Raw counter history is missing; no values are reconstructed. Check the original copy/archive and open **Review historical usage** to inspect retained evidence. This remains a warning with the same import rules, not a new fatal check or a claim of business completeness. |

The overlap message is shared by import/history through the existing native
reason formatter, removing the duplicate import wording. History keeps compact
table reasons and puts full next steps at the top of the selected row's existing
read-only `QPlainTextEdit`. The original `evidence_text` follows unchanged; the
immutable model, fingerprints and Excel draft input are not rewritten. Locale
switching re-renders authored guidance without rereading/recalculating the copy.
No HTML parsing, rich-content execution, new path loader or new action is added.

## Important scope distinction: recovery is still CLI-only

The current administrator UI provides **import-copy** and **history preview**, not
a recover-of-recovery action. This task does not invent one. The legacy recovered-
package case therefore exercises the real service refusal on disposable files,
then tests that exact code through the existing native error renderer. Its
screenshot is a **presentation-contract demonstration**, not evidence that a new
recovery button or installed recovery workflow exists. Both dialogs share the
formatter; the actual CLI still reports its unchanged structured refusal code.

The real UI interaction tests cover source selection, review, refused destination,
preserved inventory/diagnostics, choosing a safe new destination, selecting a
missing-evidence history row and switching languages. A blocked import cannot
create or overwrite a package. Diagnostic viewing remains available, and no
refusal is converted to success.

## Evidence and validation

Six newly added collected cases failed before the UI changes and pass afterward:
two languages each for real destination overlap, actual legacy service refusal +
native rendering, and missing-original-record history selection. The existing
raw-history warning test now runs in both languages (one additional collected
case). Net increase is **7 cases**, with **8 focused cases** including the existing
warning case. All reuse the current exact-source fixture generator; no new
historical/source-version fixture or customer data is introduced.

The first broad UI run exposed a stale pre-`e04b98f1` backend-AST baseline in an
existing test. Its reference is updated to the exact reviewed backend blob
`ee6eae30236ac4e414bb45643ea35b1a48e6f745`. The former worker-field normalization
is removed, so the critical function bodies now compare without exceptions;
the retained original-boundary/pending helpers are included too. This changes
the test reference, not backend behavior or refusal rules.

```text
QT_QPA_PLATFORM=offscreen source/.venv/bin/python -B -m pytest source/tests/test_copy_import_ui.py source/tests/test_history_preview_ui.py -k 'original_overlap_explains or real_legacy_recovery_refusal or missing_original_records_show or creation_keeps_service_optional' -q --tb=short
```

Tests assert refusal codes, disabled creation, inventory/detail visibility, intact
source/recovered fingerprints, preserved original evidence/model values, plain
text rendering, readable diagnostic access and locale switching without another
source read. Native Qt offscreen screenshots capture TH/EN overlap and guidance;
they are synthetic/source evidence, not installed/manual UAT. Existing hostile-
markup, zero/missing, layout, locale, history draft export and backend recovery
tests remain in the relevant validation selection.

The existing validation-only `v53-copy-import-ui.yml` adds this isolated branch:
79 native UI, 107 service and 95 report/export cases, **281 total**. It pins the
preservation baseline to the task base, freezes the backend/model/schema/update/
packaging paths, allows only the two changed UI files, and retains synthetic
JSON/XML/log/PNG evidence with explicit file patterns. It calls no installer,
signing, deployment or release workflow. The full-desktop plan gains the same
seven cases in its existing shards; none is excluded. The proposal's frozen
source inventory is refreshed for the reviewed UI/test/validation changes while
its permanent HOLD barriers and genuine trust gates remain intact.

Actual Cloud/Windows counts, source SHA and evidence hashes belong to the handoff
results; collection or a screenshot alone is not a passing regression result.
Remaining installed/lab dependencies are unchanged: verified installed-source
provenance and authorized sanitized snapshots, Windows filesystem/power-loss and
installed compatibility, genuine Excel/MFP evidence and checked Collector cutover/
boot/midnight/roaming. No build, customer read, VM or device operation occurs here.
