from dataclasses import replace
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

from excel_export_fixture import report_for
from services import report_subject_names
from services.report_excel_export import export_cloud_reports_xlsx
from services.report_models import build_legacy_raw_tables
from test_report_subject_names import raw


@pytest.mark.parametrize("entry_point", ["screen_model", "excel"])
def test_repeated_daily_counters_resolve_each_snapshot_name_once(tmp_path, monkeypatch, entry_point):
    # Two people each have eight independent counters on two printers for three
    # days: 2 * 8 * 2 * 3 = 96 pages. Name resolution should scale with the four
    # physical subject identities, rather than the 96 daily counter rows.
    report = report_for(users=2, printers=2, days=3)
    calls = []
    original = report_subject_names.prefer_subject_name

    def counted(*args):
        calls.append(args)
        return original(*args)

    monkeypatch.setattr(report_subject_names, "prefer_subject_name", counted)
    if entry_point == "screen_model":
        _machine, table, _daily = build_legacy_raw_tables(report.raw_counter_records, report.devices)
        values = tuple((row[0], *(cell.total for cell in row[1:])) for row in table.rows)
    else:
        target = export_cloud_reports_xlsx(tmp_path / "names.xlsx", replace(report, sections=("legacy_users",)))
        book = load_workbook(target, data_only=True)
        try:
            values = tuple(book["Legacy-ผู้ใช้"].iter_rows(min_row=5, values_only=True))
        finally:
            book.close()
    assert values == tuple((f"User {number:03d} (user)", *(3 for _ in range(16))) for number in range(2))
    assert sum(value for row in values for value in row[1:]) == 96
    # Each exact identity is named while scanning the snapshot and once while
    # resolving its legacy device alias. Indexed lookups need no fallback.
    assert len(calls) <= 2 * 2 * 2


def test_legacy_lookup_cache_keeps_kind_physical_identity_and_leading_zeroes(tmp_path):
    records = (
        raw(subject_id="007", name="", usage=2),
        raw(2, subject_id="007", name="7", usage=3),
        raw(subject_id="007", name="007", serial="B", usage=7),
        replace(raw(subject_id="007", name="007", usage=11), subject_type="account"),
    )
    _machine, model, _daily = build_legacy_raw_tables(records, ())
    expected = {("007 (user)", 5, None), ("007 (user)", None, 7), ("007 (account)", 11, None)}
    assert {(row[0], *(cell.total if cell is not None else None for cell in row[1:]))
            for row in model.rows} == expected
    report = replace(report_for(users=1, days=1, printers=1),
                     raw_counter_records=records, sections=("legacy_users",))
    book = load_workbook(export_cloud_reports_xlsx(tmp_path / "physical.xlsx", report), data_only=True)
    try:
        excel_expected = {("007 (user)", 5, "—"), ("007 (user)", "—", 7), ("007 (account)", 11, "—")}
        assert set(book["Legacy-ผู้ใช้"].iter_rows(min_row=5, values_only=True)) == excel_expected
    finally:
        book.close()


def test_unindexed_records_keep_their_own_fallback_names_with_a_shared_lookup():
    # Unknown records can use the same key with different display evidence;
    # they must not inherit a previous fallback from the optional local cache.
    index = report_subject_names.build_subject_name_index((), ())
    cache = {}
    first = SimpleNamespace(device_slot=0, subject_type="user", subject_id="007", subject_name="Alice")
    second = SimpleNamespace(device_slot=0, subject_type="user", subject_id="007", subject_name="Bob")
    assert index.presentation(first, cache=cache) == ("user:name:alice", "Alice")
    assert index.presentation(second, cache=cache) == ("user:name:bob", "Bob")
