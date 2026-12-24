"""ทดสอบจุดแสดงผลเมื่อ SNMP ยังตอบ แต่รอบ Web ล่าสุดไม่สำเร็จ"""

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from excel_export_fixture import report_for
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PyQt6.QtWidgets import QLabel
from test_import_v5_layout import _Cache, _LegacyImport, _Repository
from test_overview_v5_ui import _summary
from test_printer_report_roster import show_report

import web_api
from i18n import set_language
from services.pipeline_log import PipelineEvent
from services.reader_status import display_time
from services.report_excel_export import export_cloud_reports_xlsx
from services.support_diagnostics import Diagnostic
from ui.pages import devices
from ui.pages.activity import PagePipelineLog
from ui.pages.overview import PageOverviewV2
from ui.web_read_status import web_error_code
from v5_pages import PageImportV5

CHECKED = "2026-07-01T09:12:00+07:00"
SUCCESS = "2026-07-01T08:02:00+07:00"


def report_error(code="auth_rejected", stage="WEB / Meter"):
    return Diagnostic(code, ("fixture-private-text",)).report(
        stage=stage, at=CHECKED, computer="fixture-computer", target="fixture-printer"
    )


def affected(device):
    return replace(
        device, connection_status="online", last_error=report_error(), last_checked_at=CHECKED, last_success_at=SUCCESS
    )


@pytest.mark.parametrize("language", ["th", "en"])
def test_online_with_previous_web_read_keeps_warning_until_recovery(monkeypatch, language):
    set_language(language)
    repo = _Repository(2, ["online", "online"])
    device = repo.devices[0] = affected(repo.devices[0])
    monkeypatch.setattr(devices, "latest_counters", lambda slot: {})
    page = PageImportV5(_LegacyImport(), repository=repo, cache=_Cache())
    warning = page._device_cards[0].findChild(QLabel, "device_read_warning")
    assert "KOMI-AUTH-002" in warning.text()
    assert "fixture-" not in warning.toolTip() + page._device_cards[0]._connection_indicator.toolTip()
    assert page._device_cards[1].findChild(QLabel, "device_read_warning") is None
    overview = PageOverviewV2(lambda: None)
    summary = _summary()
    row = summary["devices"][0]
    row.update(last_error=device.last_error, last_success_at=SUCCESS, last_snmp_read_at=CHECKED)
    overview._apply_summary(summary)
    status = overview.printer_list_layout.itemAt(0).widget().status_label
    assert ("ออนไลน์" if language == "th" else "Online") in status.text()
    assert "Web" in status.text() and "KOMI-AUTH-002" in status.toolTip()
    assert display_time(SUCCESS) in status.toolTip() and display_time(CHECKED) not in status.toolTip()
    assert "fixture-" not in status.toolTip()
    repo.devices[0] = replace(device, last_error="")
    # เมื่ออ่านจบ หน้าต่างหลักเปิดปุ่มคืนและส่งสัญญาณให้โหลดข้อมูลใหม่
    page.sync_completed()
    page.refresh()
    assert page._device_cards[0].findChild(QLabel, "device_read_warning") is None
    row.update(last_error="")
    overview._apply_summary(summary)
    assert "Web" not in overview.printer_list_layout.itemAt(0).widget().status_label.text()


def test_web_timeout_and_snmp_timeout_are_distinct_in_activity():
    assert web_error_code("auth_rejected") == "KOMI-AUTH-002"
    assert not web_error_code(report_error("connection_timeout", "SNMP / Probe"))
    assert not web_error_code(report_error("auth_rejected", "HOST / Status"))
    web = report_error("connection_timeout")
    assert web_error_code(web + "\n\n" + report_error("snmp_failed", "SNMP / Probe")) == "KOMI-NET-003"
    device = replace(affected(_Repository(1).devices[0]), last_error=web)
    page = PagePipelineLog()
    status = page._status_for_device(device, {}, [], datetime.now(UTC), None)
    assert "Web" in status[0] and "KOMI-NET-003" in status[1] and status[-1] == SUCCESS


def test_latest_web_success_clears_only_resolved_activity():
    page = PagePipelineLog()
    device = affected(_Repository(1).devices[0])
    events = [PipelineEvent(1, CHECKED, 0, "", "", "WEB", "", "", device.last_error, "", "error")]
    newer = replace(device, last_success_at="2026-07-01T10:00:00+07:00")

    def shows_warning(current):
        return "KOMI-AUTH-002" in page._status_for_device(current, {}, events, datetime.now(UTC), None)[1]

    assert shows_warning(replace(device, last_error=""))
    assert shows_warning(newer)
    assert not shows_warning(replace(newer, last_error=""))
    assert len(events) == 1


@pytest.mark.parametrize("language", ["th", "en"])
@pytest.mark.parametrize("issue,code", [("snmp_serial_changed", "KOMI-SNMP-003"),
                                        ("snmp_serial_missing", "KOMI-SNMP-004")])
def test_printer_warning_is_visible_without_changing_the_last_valid_usage(monkeypatch, language, issue, code):
    set_language(language)
    private = report_error(issue, "SNMP / Probe")
    repo = _Repository(2, ["checking", "online"])
    device = repo.devices[0] = replace(repo.devices[0], last_error=private, last_success_at=SUCCESS)
    monkeypatch.setattr(devices, "latest_counters", lambda slot: {})
    page = PageImportV5(_LegacyImport(), repository=repo, cache=_Cache())
    warning = page._device_cards[0].findChild(QLabel, "device_read_warning")
    assert code in warning.text() and "fixture-" not in warning.toolTip()
    assert page._device_cards[1].findChild(QLabel, "device_read_warning") is None
    overview = PageOverviewV2(lambda: None)
    summary = _summary()
    summary["devices"][0].update(status="checking", last_error=private, last_success_at=SUCCESS)
    overview._apply_summary(summary)
    status = overview.printer_list_layout.itemAt(0).widget().status_label
    assert ("ตรวจ Serial" if language == "th" else "Check serial") in status.text()
    assert code in status.toolTip() and display_time(SUCCESS) in status.toolTip()
    monkeypatch.setattr(web_api, "_devices", lambda: [device])
    response = TestClient(web_api.app).get("/api/v1/devices")
    assert response.status_code == 200 and "fixture-" not in response.text
    assert response.json()["items"][0]["status_detail"] == f"SNMP / Serial [{code}]"
    report = report_for(users=2, days=1, printers=1)
    current = replace(report.devices[0], connection_status="checking", last_error=private)
    widget = show_report(report.selected_records, (current,), report.period, prepared=True)
    table = widget.printers_table
    assert code in table.item(0, 1).toolTip()
    assert "serial" in table.item(0, 1).text().casefold()
    assert table.item(0, 7).text() == "16"


@pytest.mark.parametrize("path, key", [("/api/devices", "items"), ("/api/v1/sync/status", "devices")])
def test_api_preserves_online_and_web_success_without_raw_error(monkeypatch, path, key):
    device = affected(_Repository(1).devices[0])
    monkeypatch.setattr(web_api, "_devices", lambda: [device])
    client = TestClient(web_api.app)
    response = client.get(path)
    assert response.status_code == 200
    row = response.json()[key][0]
    assert row["status"] == "online" and row["status_detail"] == "WEB / Meter [KOMI-AUTH-002]"
    assert row["last_success_at"] == SUCCESS and row["last_checked_at"] == CHECKED
    assert "fixture-" not in response.text
    device = replace(device, last_error="")
    assert client.get(path).json()[key][0]["status_detail"] == ""


def test_report_status_is_scoped_to_live_identity_and_never_changes_export(tmp_path):
    report = report_for(users=2, days=1, printers=1)
    current = affected(report.devices[0])
    warning = replace(report, devices=(current,))
    page = show_report(report.selected_records, warning.devices, report.period, prepared=True)
    table = page.printers_table
    assert "Web" in table.item(0, 1).text() and "KOMI-AUTH-002" in table.item(0, 1).toolTip()
    assert table.item(0, 7).text() == "16"
    replaced = show_report(report.selected_records, (replace(current, serial="OTHER"),), report.period)
    assert "KOMI-AUTH-002" not in replaced.printers_table.item(0, 1).toolTip()
    assert "KOMI-AUTH-002" in replaced.printers_table.item(1, 1).toolTip()

    def cells(payload, filename):
        book = load_workbook(export_cloud_reports_xlsx(tmp_path / filename, payload), read_only=True)
        try:
            return {sheet.title: tuple(sheet.values) for sheet in book}
        finally:
            book.close()

    assert cells(warning, "warning.xlsx") == cells(report, "original.xlsx")
