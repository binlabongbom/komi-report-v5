"""แยกเครื่องที่ไม่มีข้อมูลในช่วงที่เลือกออกจากเครื่องที่อ่านได้ศูนย์หน้าในไฟล์ Excel"""

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest
from openpyxl import load_workbook

from services.device_config import DeviceConfig
from services.monthly_history import MonthlyUsage
from services.report_excel_export import CloudReportsExportData, export_cloud_reports_xlsx
from services.subject_history import SubjectPeriodUsage


DAY = date(2026, 8, 6)


def _usage(slot, serial, pages, *, pending=False):
    return MonthlyUsage(
        device_slot=slot, device_identity=f"serial:{serial}",
        device_name_snapshot=f"Printer {serial}", device_serial_snapshot=serial,
        period_start=DAY, period_end=DAY,
        total=pages, a3_color=0, a3_bw=0, a4_color=0, a4_bw=pages,
        scan=0, gross_cost=pages * 0.5, net_cost=pages * 0.4,
        print_available=True, print_bw=pages, print_a4_bw=pages,
        copy_available=True, incomplete_days=0,
        day_count=int(not pending), provisional_days=int(pending),
    )


def _account_only():
    return SubjectPeriodUsage(
        device_slot=0, device_identity="serial:B", device_name_snapshot="Printer B",
        device_serial_snapshot="B", period_start=DAY, period_end=DAY,
        subject_type="account", subject_id="7", subject_name="Dept",
        latest_total=None, period_usage=0, reset_count=0, missing_baseline_days=1,
        incomplete_days=1, sample_count=0, latest_at=None, warnings=(),
    )


def _export(tmp_path, *, records=(), serials=(), subjects=(), language="th", net=True):
    report = CloudReportsExportData(
        selected_records=records, selected_daily_records=records, usage_daily_records=records,
        monthly_records=(), subjects=subjects,
        devices=tuple(
            DeviceConfig(slot, f"Printer {s}", f"192.0.2.{slot + 10}", serial=s)
            for slot, s in enumerate(serials)
        ),
        period=(DAY.isoformat(), DAY.isoformat()), last_sync_at=None,
        generated_at=datetime(2026, 8, 6, 8, 55, tzinfo=UTC),
        include_waste_adjustment=net, sections=("printers", "daily"),
    )
    path = export_cloud_reports_xlsx(tmp_path / "summary.xlsx", report, language=language)
    book = load_workbook(path, read_only=True, data_only=False)
    try:
        machine, daily = book.worksheets[:2]
        return (
            list(machine.iter_rows(min_row=5, values_only=True)),
            list(daily.iter_rows(min_row=5, values_only=True)),
        )
    finally:
        book.close()


@pytest.mark.parametrize("language, status", [("th", "ไม่มีข้อมูล"), ("en", "No data")])
@pytest.mark.parametrize("source", ["configured", "account_only", "both"])
def test_printer_without_usage_evidence_has_no_numeric_fields(tmp_path, language, status, source):
    machines, daily = _export(
        tmp_path, serials=() if source == "account_only" else ("B",),
        subjects=() if source == "configured" else (_account_only(),), language=language,
    )
    assert len(machines) == 1
    assert machines[0][0] == "Printer B"
    assert machines[0][-1] == status
    assert all(value is None for value in machines[0][1:-1])
    assert not any(isinstance(row[0], datetime) for row in daily)


@pytest.mark.parametrize("net, cost", [(True, 2.0), (False, 2.5)])
def test_unknown_confirmed_and_observed_zero_keep_separate_results(tmp_path, net, cost):
    machines, daily = _export(
        tmp_path, records=(_usage(0, "A", 5), _usage(2, "C", 0, pending=True)),
        serials=("A", "B", "C"), language="en", net=net,
    )
    assert [row[0] for row in machines] == ["Printer A", "Printer B", "Printer C"]
    assert machines[0][-3:] == (5, cost, "Ready")
    assert all(v is None for v in machines[1][1:-1]) and machines[1][-1] == "No data"
    assert machines[2][-3:] == (0, 0, "Provisional")
    assert len(daily) == 1 and daily[0][-2:] == (5, cost)
    assert sum(row[-3] for row in machines if row[-3] is not None) == 5


def test_new_serial_in_same_slot_never_inherits_charge(tmp_path):
    machines, daily = _export(
        tmp_path, records=(_usage(0, "A", 5),), subjects=(_account_only(),), serials=("B",),
    )
    assert len(machines) == 2 and machines[0][-3:] == (5, 2, "พร้อมใช้")
    assert machines[1][0] == "Printer B" and machines[1][-1] == "ไม่มีข้อมูล"
    assert all(v is None for v in machines[1][1:-1])
    assert daily[0][-2:] == (5, 2)


def test_registered_zero_and_unpriced_observation_are_not_missing_printers(tmp_path):
    record = replace(_usage(1, "B", 0, pending=True), provisional_cost_available=False)
    machines, _ = _export(tmp_path, records=(_usage(0, "A", 0), record), language="en")
    assert machines[0][-3:] == (0, 0, "Ready")
    assert machines[1][-3:] == (0, None, "Incomplete")
