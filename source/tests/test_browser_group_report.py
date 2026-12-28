"""Use the ordinary report URLs, with a real second group journal in temp storage."""
import sqlite3
from collections import OrderedDict
from contextlib import closing
from datetime import datetime, timedelta
from threading import Event

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

import database
import web_api
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfigRepository
from services.report_export_job import export_report_selection
from services.report_snapshot import SnapshotDataCache, load_report_snapshot
from services.report_source_consistency import GroupReportChanged
from services.subject_history import SubjectDailyCacheStore
from services.web_observations import WebObservationStore
from test_group_calendar_peers import FEB, _http, _pair
from test_report_timezone_equivalence import SERIAL, THAI, _reading


@pytest.fixture
def peers(tmp_path, monkeypatch):
    monkeypatch.setattr(web_api, "_user_pages", OrderedDict())
    return _pair(tmp_path, group=THAI, readers="AAAABBBA")


RANGE = {"period_start": FEB.isoformat(), "period_end": FEB.isoformat()}
PAGE = "/api/reports/overview"


def receive_one(peers, step=1):
    local, peer = peers
    with closing(sqlite3.connect(peer)) as conn:
        epoch, = conn.execute("SELECT epoch_id FROM slot_meter_heads WHERE device_slot=0").fetchone()
    at = datetime.combine(FEB, datetime.min.time(), THAI) + timedelta(hours=9 + step)
    event = WebObservationStore(peer).record(
        0, _reading(at, total=108 + step, account=13 + step), at=at, serial=SERIAL, printer_name="Demo", epoch_id=epoch,
    )
    WebObservationStore(local).receive([event], expected_slot=0, expected_serial=SERIAL, expected_epoch=epoch)


def test_web_all_panels_match_original_views_on_both_readers(peers):
    with closing(TestClient(web_api.app)) as client:
        views = []
        for path in peers:
            database.set_db_path(path)
            expected, users = _http(FEB)
            ordinary = client.get(PAGE, params=RANGE).json()
            assert ordinary == expected
            page = client.get(PAGE, params={**RANGE, "include_details": True})
            assert page.status_code == 200
            body = page.json()
            assert body["overview"] == expected
            assert body["history"]["items"] == client.get(
                "/api/reports/history", params={**RANGE, "granularity": "daily"}
            ).json()["items"]
            assert body["devices"] == client.get("/api/devices").json()
            assert body["users"]["items"] == users
            views.append((body["overview"]["totals"]["usage"], body["history"]["items"][0]["usage"],
                          body["users"]["items"][0]["usage"]))
        assert views == [(8, 8, 8), (8, 8, 8)]


@pytest.mark.parametrize("step", ["_history_items", "_user_rows"])
def test_peer_arrival_cannot_publish_a_partial_web_snapshot(peers, monkeypatch, step):
    original = getattr(web_api, step)

    def receive_once(*args):
        monkeypatch.setattr(web_api, step, original)
        result = original(*args)
        receive_one(peers)
        return result

    monkeypatch.setattr(web_api, step, receive_once)
    with closing(TestClient(web_api.app)) as client:
        params = {**RANGE, "include_details": True}
        interrupted = client.get(PAGE, params=params)
        assert interrupted.status_code == 409
        assert interrupted.json() == {"detail": "report_group_changed"}
        assert not web_api._user_pages
        ready = client.get(PAGE, params=params)
        assert ready.status_code == 200
        body = ready.json()
        assert body["overview"]["totals"]["usage"] == 9
        assert body["history"]["items"][0]["usage"] == 9
        assert body["users"]["items"][0]["usage"] == 9


def test_ambiguous_data_remains_unavailable_on_a_stable_journal(peers, monkeypatch):
    def conflicting_rows(*args):
        raise web_api.ReportSourceAmbiguity()

    monkeypatch.setattr(web_api, "_user_rows", conflicting_rows)
    with closing(TestClient(web_api.app)) as client:
        response = client.get(PAGE, params={**RANGE, "include_details": True})
        assert response.status_code == 409
        assert response.json() == {"detail": "report_source_ambiguous"}
        assert not web_api._user_pages


def test_paging_keeps_chart_and_user_rows_from_one_revision(peers):
    with closing(TestClient(web_api.app)) as client:
        body = client.get(PAGE, params={**RANGE, "include_details": True}).json()
        token = body["users"]["snapshot_token"]
        receive_one(peers)
        selected = {**RANGE, "snapshot_token": token}
        history = "/api/reports/history"
        chart = client.get(history, params={**selected, "granularity": "daily"}).json()
        assert chart["items"][0]["usage"] == 8
        assert client.get("/api/reports/users", params=selected).json()["items"][0]["usage"] == 8
        assert client.get(history, params=selected).status_code == 400
        assert client.get(history, params={**selected, "period_end": "2027-02-02", "granularity": "daily"}).status_code == 400
        assert client.get(history, params={**selected, "granularity": "daily", "snapshot_token": "expired"}).status_code == 410
        ordinary = client.get("/api/reports/users", params=RANGE).json()
        assert ordinary["items"][0]["usage"] == 9
        assert client.get(history, params={
            **selected, "granularity": "daily", "snapshot_token": ordinary["snapshot_token"],
        }).status_code == 400


@pytest.mark.parametrize("phase", [20, 35])
def test_excel_never_combines_different_group_receipts(peers, tmp_path, phase):
    output = tmp_path / "group.xlsx"
    arrivals = []
    percents = []

    def progress(pct, message):
        percents.append(pct)
        if pct == phase and not arrivals:
            arrivals.append(phase)
            receive_one(peers)

    export_report_selection(output, FEB, FEB, database_path=peers[0], cancelled=Event(),
                            progress=progress, sections=("printers", "users", "daily"))
    assert arrivals == [phase]
    assert percents == sorted(percents)
    with closing(load_workbook(output, read_only=True, data_only=True)) as wb:
        device, = wb.worksheets[0].iter_rows(min_row=5, values_only=True)
        user, = wb.worksheets[1].iter_rows(min_row=5, values_only=True)
        daily, = wb.worksheets[2].iter_rows(min_row=5, values_only=True)
        assert (device[-3], user[-2], daily[-2]) == (9, 9, 9)


def test_repeated_arrivals_stop_before_writing_the_existing_workbook(peers, tmp_path):
    output = tmp_path / "existing.xlsx"
    output.write_bytes(b"original")
    arrivals = []

    def progress(pct, message):
        if pct == 40 and "Excel" in message:
            arrivals.append(pct)
            receive_one(peers, len(arrivals))

    with pytest.raises(GroupReportChanged):
        export_report_selection(output, FEB, FEB, database_path=peers[0], cancelled=Event(), progress=progress)
    assert arrivals == [40, 40]
    assert output.read_bytes() == b"original"


def test_desktop_cache_is_scoped_to_the_group_journal_between_tabs(peers):
    options = dict(cache=DailyCacheStore(), subject_cache=SubjectDailyCacheStore(),
                   repository=DeviceConfigRepository(), cancelled=Event(), database_path=peers[0],
                   shared=SnapshotDataCache())

    def current():
        data = load_report_snapshot(1, (str(FEB), str(FEB)), **options).data
        row, = data["prepared_models"]["users"]
        return row["latest"], data["last_sync_at"]

    previous, earlier = current()
    receive_one(peers)
    latest, now = current()
    assert (previous, latest) == (13, 14)
    assert datetime.fromisoformat(now) > datetime.fromisoformat(earlier)


@pytest.mark.parametrize("different_printer", [False, True])
def test_desktop_export_dialog_accepts_only_same_scope_receipts(peers, tmp_path, monkeypatch, different_printer):
    from dataclasses import replace
    from PyQt6.QtWidgets import QApplication
    from services.report_export_options import ReportExportSelection
    from test_group_calendar_peers import _desktop_snapshot
    from test_report_export_job import wait_until
    from ui.reports import page as report_page

    app = QApplication.instance() or QApplication([])
    page = report_page.PageHistoryV5(staged=True)
    output = tmp_path / "chosen.xlsx"
    output.write_bytes(b"original")
    notices = []

    def choose_file(*args):
        receive_one(peers)
        page.invalidate_data()
        current = _desktop_snapshot(FEB, 0)
        if different_printer:
            new_device = replace(current.data["devices"][0], serial="REPLACEMENT")
            current = replace(current, data={**current.data, "devices": (new_device,)})
        page._apply_report_snapshot(0, current)
        return str(output), ""

    monkeypatch.setattr(report_page.ReportExportPeriodDialog, "get_selection",
                        lambda *a, **kw: ReportExportSelection(FEB, FEB))
    monkeypatch.setattr(report_page.QFileDialog, "getSaveFileName", choose_file)
    monkeypatch.setattr(report_page.QMessageBox, "warning", lambda *args: notices.append(args[-1]))
    monkeypatch.setattr(report_page.QMessageBox, "critical", lambda *args: notices.append(args[-1]))
    monkeypatch.setattr(page, "_report_export_succeeded", lambda saved: None)
    try:
        page._apply_report_snapshot(0, _desktop_snapshot(FEB, 0))
        page.report_center.export_button.click()
        if different_printer:
            assert notices and output.read_bytes() == b"original"
            assert getattr(page, "_export_controller", None) is None
        else:
            assert not notices
            wait_until(lambda: not page._export_controller.busy)
            assert not notices
            with closing(load_workbook(output, read_only=True, data_only=True)) as wb:
                row, = wb.worksheets[0].iter_rows(min_row=5, values_only=True)
                assert row[-3] == 9
    finally:
        page.shutdown_report_loading()
        page.close()
        app.processEvents()
