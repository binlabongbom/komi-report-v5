"""ทดสอบจากช่วงรายงานเดียวกันตลอดการสลับมุมมอง ไม่เปลี่ยนฐานระหว่างดู"""
import os
from contextlib import closing
from threading import Event

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

import database
import test_group_calendar_peers as peers
import web_api
from services.device_config import DeviceConfigRepository
from services.report_export_job import export_report_selection
from services.report_models import build_user_rows
from services.report_subject_names import build_subject_name_index
from test_report_subject_names import subject
from test_roster_fleet import DAY, _fleet
from ui.cloud_reports import CloudReportsWidget

EXAMPLE = (("001", 10), ("007", 20), ("015", 5))


def _data(tmp_path):
    schedules = [[(0, 0, [(sid, "AT1", 0)]), (10, amount, [(sid, "AT1", amount)]),
                  (20, amount, [(sid, "AT1", amount)])] for sid, amount in EXAMPLE]
    return _fleet(tmp_path, schedules)


def test_exact_name_only_and_distinct_subject_type_and_unnamed_ids():
    from dataclasses import replace

    items = [subject(slot=0, serial="A", subject_id="001", name="AT1", usage=10),
             subject(slot=1, serial="B", subject_id="007", name="AT1", usage=20),
             subject(slot=2, serial="C", subject_id="015", name="at1", usage=5),
             subject(slot=0, serial="A", subject_id="009", name="", usage=6),
             subject(slot=1, serial="B", subject_id="009", name="", usage=7)]
    items.append(replace(items[0], subject_type="account", period_usage=4))
    names = build_subject_name_index(items, ())
    rows = build_user_rows(items, (), name_index=names)
    assert sorted(r["usage"] for r in rows) == [4, 5, 6, 7, 30]
    separate = build_user_rows(items, (), name_index=names.by_printer())
    assert sorted(r["usage"] for r in separate) == [4, 5, 6, 7, 10, 20]


def test_grouping_api_reuses_snapshot_and_preserves_drilldown(tmp_path):
    for path in _data(tmp_path):
        database.set_db_path(path)
        with closing(TestClient(web_api.app)) as client:
            url = "/api/v1/reports/users"
            period = dict(period_start=str(DAY), period_end=str(DAY))
            merged = client.get(url, params={**period, "group_by": "name"}).json()
            assert merged["total"] == 1
            group, = merged["items"]
            assert (group["subject_name"], group["usage"], group["usage_available"]) == ("AT1", 35, True)
            assert sorted((r["subject_id"], r["usage"]) for r in group["sources"]) == list(EXAMPLE)
            snap = dict(period, snapshot_token=merged["snapshot_token"])
            pages = [client.get(url, params={**snap, "group_by": "device", "limit": 1, "offset": i}).json()
                     for i in range(3)]
            assert all(p["total"] == 3 for p in pages)
            rows = [p["items"][0] for p in pages]
            assert len({r["report_user_key"] for r in rows}) == 3
            assert sorted((r["subject_id"], r["usage"]) for r in rows) == list(EXAMPLE)
            assert client.get(url, params={**snap, "group_by": "name"}).json() == merged
            assert client.get(url, params=snap).json()["total"] == 3
            assert client.get(url, params={**snap, "group_by": "other"}).status_code == 422


def test_user_view_switch_and_excel_same_source(tmp_path):
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    app = QApplication.instance() or QApplication([])
    assert app.platformName() == "offscreen"
    for path in _data(tmp_path):
        database.set_db_path(path)
        snap = peers._desktop_snapshot(DAY, 1)
        widget = CloudReportsWidget(staged=True)
        try:
            widget.resize(1100, 700)
            widget.ensure_tab(1)
            widget.tabs.setCurrentIndex(1)
            widget.set_data(**snap.data, tab_index=1, snapshot_token=("grouping", path.stem))
            for attempt in range(300):
                QTest.qWait(10)
                if not widget._context_rendering and attempt >= 4:
                    break
            assert not widget._context_rendering and not widget._total_unverified
            options = widget.user_grouping
            assert [options.itemData(i) for i in range(options.count())] == ["name", "device"]
            for i, grouping in enumerate(("name", "device", "name")):
                options.setCurrentIndex(options.findData(grouping))
                app.processEvents()
                assert widget.user_grouping_mode() == grouping
                assert sum(r["usage"] for r in widget._user_rows) == 35
                table = widget.users_table
                if grouping == "name":
                    user, = widget._user_rows
                    assert user["name"] == "AT1" and user["usage"] == 35
                    assert table.item(0, 1).text() == "001 / 007 / 015"
                    assert [user["by_slot"][s]["total"] for s in range(3)] == [10, 20, 5]
                    widget.user_printers_button.click()
                    assert len(table.printer_columns) == 3
                    # อ่านจากช่องรวมที่แสดงบนตารางรายเครื่องจริงด้วย
                    assert [table.item(0, start + count - 2).text()
                            for start, count in table.printer_columns.values()] == ["10", "20", "5"]
                    widget.user_overview_button.click()
                else:
                    assert sorted(r["usage"] for r in widget._user_rows) == [5, 10, 20]
                    assert sorted(table.item(i, 1).text() for i in range(3)) == ["001", "007", "015"]
                    assert len({table.item(i, 2).text() for i in range(3)}) == 3
                if i == 2:
                    continue
                book = tmp_path / f"{path.stem}-{grouping}.xlsx"
                export_report_selection(book, DAY, DAY, database_path=path,
                                        devices=tuple(DeviceConfigRepository().list()), user_grouping=grouping,
                                        cancelled=Event(), progress=lambda *_: None)
                with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
                    rows = list(wb.worksheets[1].iter_rows(min_row=5, values_only=True))
                    if grouping == "name":
                        assert len(rows) == 1 and rows[0][2:5] == ("001", "007", "015")
                        assert rows[0][-2] == 35
                    else:
                        assert sorted((r[2], r[-2]) for r in rows) == list(EXAMPLE)
                        assert len({r[3] for r in rows}) == 3 and all(r[3] for r in rows)
        finally:
            widget.close()
            app.processEvents()
