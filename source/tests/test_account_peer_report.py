"""รายงานกลุ่มต้องเห็นยอดช่วงเดียวกัน แม้รับประวัติคนละลำดับ"""

import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from threading import Event

from fastapi.testclient import TestClient
from openpyxl import load_workbook

import database
import web_api
from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.report_export_job import export_report_selection
from services.report_snapshot import load_report_snapshot
from services.slot_epoch_exchange import SlotEpochExchange
from services.slot_epoch_store import SlotEpochStore
from services.subject_history import SubjectDailyCacheStore
from services.web_observations import WebObservationStore
from ui.cloud_reports import CloudReportsWidget


START = datetime(2026, 9, 16, 5, tzinfo=UTC)
HOST, SERIAL = "192.0.2.42", "SYNTHETIC-42"


def _observe(store, hour, account, epoch=None):
    at = START + timedelta(hours=hour)
    total = 100 + (account if account is not None else 1)
    fields = {"total.total": total, "print.total": total, "copy.total": 0,
              "print.full_color_total": total, "print.bw_total": 0, "print.full_color.a4": total}
    counters = [WebCounterValue("counter." + k, k, n, "Meter", "fixture") for k, n in fields.items()]
    if account is not None:
        counters.extend(WebCounterValue("counter.account." + k, k, account, "Account", k,
                        subject_type="account", subject_id="42", subject_name="Blue Team")
                        for k in ("total.total", "print.full_color"))
    reading = MeterReading(HOST, at.isoformat(), tuple(counters), "fixture", WebAuthState.ADMIN)
    return store.record(0, reading, at=at, serial=SERIAL, printer_name="Office", epoch_id=epoch)


def _check_reports(path):
    day = START.date()
    with closing(TestClient(web_api.app)) as client:
        response = client.get(f"/api/v1/reports/users?period_start={day}&period_end={day}")
        response.raise_for_status()
        user, = response.json()["items"]
        assert (user["subject_type"], user["subject_id"], user["subject_name"]) == ("account", "42", "Blue Team")
        assert (user["usage"], user["latest_total"], user["needs_review"]) == (2, 3, True)
        assert user["warnings"]

    data = load_report_snapshot(1, (str(day), str(day)), cache=DailyCacheStore(),
                                subject_cache=SubjectDailyCacheStore(), repository=DeviceConfigRepository(),
                                cancelled=Event(), database_path=path).data
    view = CloudReportsWidget()
    try:
        view.tabs.setCurrentIndex(1)
        view.set_data(**data, tab_index=1)
        for button in (view.user_overview_button, view.user_printers_button):
            button.click()
            view._render_users_table()
            table = view.users_table
            row, = [i for i in range(table.rowCount()) if table.item(i, 0).text() == "Blue Team"]
            assert "ยังยืนยันยอดรวมทั้งช่วงไม่ได้" in table.item(row, 0).toolTip()
            assert [table.item(row, table.columnCount() - i).text() for i in (2, 1)] == ["2", "—"]
    finally:
        view.close()

    outfile = path.with_suffix(".xlsx")
    export_report_selection(outfile, day, day, database_path=path, devices=data["devices"],
                            cancelled=Event(), progress=lambda *args: None)
    with closing(load_workbook(outfile, data_only=True)) as book:
        row, = [r for r in book["มุมมองผู้ใช้"].values if r[0] == "Blue Team"]
        assert row[-4:] == (2, None, 2, "ตรวจสอบ")
        assert list(book["การใช้งานรายเครื่อง"].values)[4][24] == 2
    return user


def test_missing_opening_preserves_observed_usage_after_reader_handoff(tmp_path):
    # แต่ละเครื่องสร้างฐานและต้นทางของตนเอง ใช้จุดเริ่มรอบเดียวกันผ่านการรับส่งของโปรแกรม
    paths = {peer: tmp_path / f"{peer}.sqlite3" for peer in "AB"}
    for path in paths.values():
        database.set_db_path(path)
        database.init_db()
        DeviceConfigRepository().replace_all([DeviceConfig(0, "Office", HOST, serial=SERIAL)])
    a, b = (WebObservationStore(path=p) for p in paths.values())
    first = _observe(a, -24, 1)
    epochs = SlotEpochStore(paths["A"])
    epoch = epochs.confirm(epochs.preview(0, first["id"], operation="initial", actor="setup_wizard", reason="Fixture"))
    exchanges = [SlotEpochExchange(path=p, authorize=lambda member, e: member in ("A", "B") and e["id"] == epoch)
                 for p in paths.values()]
    exchanges[1].receive("A", exchanges[0].export("B", epoch))
    exchanges[1].adopt("A", epoch, expected_head=None)

    # รอบแรกมีเฉพาะยอดเครื่อง ต่อมาบัญชีเดิมเพิ่มสองครั้งขณะสลับผู้อ่าน A → B → A
    events = [_observe(a, 0, None, epoch), _observe(a, 1, 1, epoch), _observe(b, 2, 1, epoch),
              _observe(b, 3, 2, epoch), _observe(a, 4, 3, epoch)]
    origins = {"A": first["payload"]["origin"], "B": events[2]["payload"]["origin"]}
    assert origins["A"] != origins["B"]
    reports = []
    for peer, store, batch in (("A", a, events), ("B", b, events[::-1])):
        database.set_db_path(paths[peer])
        with database._open() as conn:
            conn.execute("INSERT INTO lan_peer_group VALUES(1,?)", (json.dumps({"local_installation_id": peer}),))
            conn.executemany("INSERT INTO lan_peer_members VALUES(?,?,?,'{}',0)",
                             [(name, origin, name.lower()) for name, origin in origins.items()])
        store.receive(batch + batch[::-1], expected_slot=0, expected_serial=SERIAL, expected_epoch=epoch)
        reports.append(_check_reports(paths[peer]))
        with database._open(commit=False) as conn:
            assert conn.execute("SELECT count(*) FROM web_observations").fetchone()[0] == 1 + len(events)
            assert conn.execute("SELECT count(*) FROM billing_ledger").fetchone()[0] == 0
    assert reports[0] == reports[1]
