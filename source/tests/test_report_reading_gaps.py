"""Account gap evidence must stay visible without becoming daily usage."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from threading import Event

from fastapi.testclient import TestClient
from openpyxl import load_workbook

import database
import test_shared_report_history as fixture
import web_api
from services.device_config import DeviceConfigRepository
from services.report_export_job import export_report_selection

ZONE = timezone(timedelta(hours=7))


def test_cross_month_gap_is_context_not_usage_or_a_charge(monkeypatch, tmp_path):
    original = fixture.reading
    def reading(value, at):
        snapshot = original(value, at)
        return replace(snapshot, counters=tuple(
            replace(c, canonical_field=c.canonical_field.replace("counter.user.", "counter.account."),
                    subject_type="account", subject_id="1", subject_name="AT1")
            if c.subject_type else c for c in snapshot.counters
        ))
    monkeypatch.setattr(fixture, "reading", reading)
    fri, sat, sun, mon = (date(2027, 1, 29), date(2027, 1, 30),
                           date(2027, 1, 31), date(2027, 2, 1))
    def at(day, hour):
        return datetime(day.year, day.month, day.day, hour, tzinfo=ZONE)
    first, epoch = fixture.setup(at(fri, 22), value=2600)
    resumed = fixture.event_at(first, epoch, 2701, at(mon, 8))
    for event in (resumed, resumed, fixture.event_at(first, epoch, 2711, at(mon, 10))):
        fixture.receive(event, epoch)
    gap = [at(fri, 22).isoformat(), at(mon, 8).isoformat(), 101.0, "REPORT-A"]

    with TestClient(web_api.app) as client:
        for start, end, expected in (
            (fri, mon, 10), (sat, sat, 0), (sun, sun, 0),
            (date(2027, 1, 1), sun, 0), (mon, date(2027, 2, 28), 10),
        ):
            response = client.get("/api/v1/reports/users", params={"period_start": start, "period_end": end})
            assert response.status_code == 200, response.text
            row, = response.json()["items"]
            assert row["usage"] == expected, (start, end, row)
            assert row["gap_intervals"] == [gap], (start, end, row)
            assert row["needs_review"] is True
            if start == end == sun:
                assert row["latest_total"] is None

    from PyQt6.QtWidgets import QApplication
    from services.daily_cache import DailyCacheStore
    from services.report_snapshot import load_report_snapshot
    from services.subject_history import SubjectDailyCacheStore
    from ui.cloud_reports import CloudReportsWidget

    app = QApplication.instance() or QApplication([])
    snapshot = load_report_snapshot(1, (str(fri), str(mon)), cache=DailyCacheStore(),
        subject_cache=SubjectDailyCacheStore(), repository=DeviceConfigRepository(),
        cancelled=Event(), database_path=database.get_db_path())
    widget = CloudReportsWidget()
    try:
        widget.tabs.setCurrentIndex(1)
        widget.set_data(**snapshot.data, tab_index=1)
        widget.user_overview_button.click()
        widget._render_users_table()
        table = widget.users_table
        assert table.item(0, table.columnCount()-2).text() == "10"
        assert "101" in table.item(0, 0).toolTip()
        assert "29/01/2027" in table.item(0, 0).toolTip()
    finally:
        widget.close()
        app.processEvents()

    path = tmp_path / "reading-gap.xlsx"
    export_report_selection(path, fri, mon, database_path=database.get_db_path(),
        devices=tuple(DeviceConfigRepository().list()), cancelled=Event(), progress=lambda *args: None,
        language="en")
    workbook = load_workbook(path, data_only=True)
    try:
        gap_rows = list(workbook["Reading gaps"].values)
        assert len(gap_rows) == 2 and gap_rows[1][-1] == 101
        users = next(sheet for sheet in workbook if sheet.title == "Users" or "user" in sheet.title.lower())
        assert list(users.values)[4][-2] == 10
    finally:
        workbook.close()
    # A real Saturday reading received later supersedes part of the gap.
    fixture.receive(fixture.event_at(first, epoch, 2640, at(sat, 12)), epoch)
    with TestClient(web_api.app) as client:
        result = client.get("/api/v1/reports/users", params={"period_start": fri, "period_end": mon})
        assert result.status_code == 200, result.text
        row, = result.json()["items"]
        assert row["usage"] == 50
        assert row["gap_intervals"] == [[at(sat, 12).isoformat(), at(mon, 8).isoformat(), 61.0, "REPORT-A"]]
        assert row["usage"] + row["gap_intervals"][0][2] == 111
    with database._open(commit=False) as conn:
        assert conn.execute("SELECT COUNT(*) FROM billing_ledger").fetchone()[0] == 0
