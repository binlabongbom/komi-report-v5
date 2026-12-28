"""Cross-check two independent accounts, a duplicate and a late reading in Thai Excel."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from threading import Event

import test_shared_report_history as fixture
from fastapi.testclient import TestClient
from openpyxl import load_workbook

import database
import web_api
from services.device_config import DeviceConfigRepository
from services.report_export_job import export_report_selection


def test_two_accounts_across_weekend(monkeypatch, tmp_path):
    base = fixture.reading

    def reading(value, at):
        meter = base(value, at)
        counters = [c for c in meter.counters if not c.subject_type]
        for sid, total in enumerate(
            {2600: (1600, 1000), 2640: (1630, 1010), 2701: (1661, 1040), 2711: (1664, 1047)}[value], 1
        ):
            for c in base(total, at).counters:
                if c.subject_type:
                    counters.append(
                        replace(
                            c,
                            subject_type="account",
                            subject_id=str(sid),
                            subject_name=f"AT{sid}",
                            source_path=f"account[{sid}].{c.source_path}",
                            canonical_field=c.canonical_field.replace(".user.", ".account."),
                        )
                    )
        return replace(meter, counters=tuple(counters))

    monkeypatch.setattr(fixture, "reading", reading)
    fri = datetime(2027, 1, 29, 22, tzinfo=timezone(timedelta(hours=7)))
    mon = fri + timedelta(hours=58)
    first, epoch = fixture.setup(fri, value=2600)
    event = fixture.event_at(first, epoch, 2701, mon)
    for item in (event, event, fixture.event_at(first, epoch, 2711, mon + timedelta(hours=2))):
        fixture.receive(item, epoch)
    with TestClient(web_api.app) as client:
        for late, expected, gaps in [
            (False, {"AT1": 3, "AT2": 7}, {"AT1": 61, "AT2": 40}),
            (True, {"AT1": 33, "AT2": 17}, {"AT1": 31, "AT2": 30}),
        ]:
            if late:
                item = fixture.event_at(first, epoch, 2640, fri + timedelta(hours=14))
                fixture.receive(item, epoch)
                fixture.receive(item, epoch)
            rows = client.get(
                "/api/v1/reports/users", params={"period_start": fri.date(), "period_end": mon.date()}
            ).json()["items"]
            assert len(rows) == 2
            assert {r["subject_name"]: r["usage"] for r in rows} == expected
            assert all(len(r["gap_intervals"]) == 1 for r in rows)
            assert {r["subject_name"]: r["gap_intervals"][0][2] for r in rows} == gaps
            assert sum(expected.values()) + sum(gaps.values()) == 111
            for offset in (1, 2, 3):
                day = fri.date() + timedelta(days=offset)
                response = client.get("/api/v1/reports/users", params={"period_start": day, "period_end": day})
                assert response.status_code == 200
                by_name = {row["subject_name"]: row["usage"] for row in response.json()["items"]}
                if offset == 3:
                    assert by_name == {"AT1": 3, "AT2": 7}
                elif offset == 2 or not late:
                    assert by_name == {"AT1": 0, "AT2": 0}
            path = tmp_path / f"thai-{late}.xlsx"
            export_report_selection(
                path,
                fri.date(),
                mon.date(),
                database_path=database.get_db_path(),
                devices=tuple(DeviceConfigRepository().list()),
                cancelled=Event(),
                progress=lambda *a: None,
                language="th",
            )
            book = load_workbook(path, data_only=True)
            try:
                gap_rows = list(book["ยอดช่วงขาดการอ่าน"].values)[1:]
                assert len(gap_rows) == 2
                assert {r[4]: r[-1] for r in gap_rows} == gaps
                users = list(book["มุมมองผู้ใช้"].values)[4:6]
                assert {r[0]: r[-2] for r in users} == expected
                assert all(r[-1] == "ข้อมูลไม่ครบ" for r in users)
            finally:
                book.close()
