"""รายงานกลุ่มต้องเห็นยอดช่วงเดียวกัน แม้รับประวัติคนละลำดับ"""

import json
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from threading import Event

from fastapi.testclient import TestClient
from openpyxl import load_workbook

import pytest

import database
import web_api
from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.raw_counter_history import RawCounterHistoryStore
from services.report_export_job import export_report_selection
from services.report_snapshot import load_report_snapshot
from services.slot_epoch_exchange import SlotEpochExchange
from services.slot_epoch_store import SlotEpochStore
from services.subject_history import SubjectDailyCacheStore
from services.web_observations import WebObservationStore
from ui.cloud_reports import CloudReportsWidget


START = datetime(2026, 9, 16, 5, tzinfo=UTC)
HOST, SERIAL = "192.0.2.42", "SYNTHETIC-42"


def _observe(store, hour, account, epoch=None, *, meter=None, name="Blue Team", cache_zone=None):
    at = START + timedelta(hours=hour)
    total = meter if meter is not None else 100 + (account if account is not None else 1)
    fields = {"total.total": total, "print.total": total, "copy.total": 0,
              "print.full_color_total": total, "print.bw_total": 0, "print.full_color.a4": total}
    counters = [WebCounterValue("counter." + k, k, n, "Meter", "fixture") for k, n in fields.items()]
    if account is not None:
        counters.extend(WebCounterValue("counter.account." + k, k, account, "Account", k,
                        subject_type="account", subject_id="42", subject_name=name)
                        for k in ("total.total", "print.full_color"))
    reading = MeterReading(HOST, at.isoformat(), tuple(counters), "fixture", WebAuthState.ADMIN)
    event = store.record(0, reading, at=at, serial=SERIAL, printer_name="Office", epoch_id=epoch)
    if cache_zone is not None:
        RawCounterHistoryStore().update_reading(0, reading, at=at.astimezone(cache_zone))
    return event


def _check_reports(path, usage=2, latest=3):
    day = START.date()
    with closing(TestClient(web_api.app)) as client:
        response = client.get(f"/api/v1/reports/users?period_start={day}&period_end={day}")
        response.raise_for_status()
        user, = response.json()["items"]
        assert (user["subject_type"], user["subject_id"], user["subject_name"]) == ("account", "42", "Blue Team")
        assert (user["usage"], user["latest_total"], user["needs_review"]) == (usage, latest, True)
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
            assert [table.item(row, table.columnCount() - i).text() for i in (2, 1)] == [str(usage), "—"]
    finally:
        view.close()

    outfile = path.with_suffix(".xlsx")
    export_report_selection(outfile, day, day, database_path=path, devices=data["devices"],
                            cancelled=Event(), progress=lambda *args: None)
    with closing(load_workbook(outfile, data_only=True)) as book:
        row, = [r for r in book["มุมมองผู้ใช้"].values if r[0] == "Blue Team"]
        assert row[-4:] == (usage, None, usage, "ข้อมูลไม่ครบ")
        assert list(book["การใช้งานรายเครื่อง"].values)[4][24] == usage
    return user


def _paired_stores(tmp_path, *, initial=1, name="Blue Team", baseline_hour=-24):
    # แต่ละเครื่องสร้างฐานและต้นทางของตนเอง ใช้จุดเริ่มรอบเดียวกันผ่านการรับส่งของโปรแกรม
    paths = {peer: tmp_path / f"{peer}.sqlite3" for peer in "AB"}
    for path in paths.values():
        database.set_db_path(path)
        database.init_db()
        DeviceConfigRepository().replace_all([DeviceConfig(0, "Office", HOST, serial=SERIAL)])
    a, b = (WebObservationStore(path=p) for p in paths.values())
    first = _observe(a, baseline_hour, initial, meter=101, name=name)
    epochs = SlotEpochStore(paths["A"])
    epoch = epochs.confirm(epochs.preview(0, first["id"], operation="initial", actor="setup_wizard", reason="Fixture"))
    exchanges = [SlotEpochExchange(path=p, authorize=lambda member, e: member in ("A", "B") and e["id"] == epoch)
                 for p in paths.values()]
    exchanges[1].receive("A", exchanges[0].export("B", epoch))
    exchanges[1].adopt("A", epoch, expected_head=None)
    return paths, a, b, epoch, first


def test_missing_opening_preserves_observed_usage_after_reader_handoff(tmp_path):
    paths, a, b, epoch, first = _paired_stores(tmp_path)
    # รอบแรกมีเฉพาะยอดเครื่อง ต่อมาบัญชีเดิมเพิ่มสองครั้งขณะสลับผู้อ่าน A → B → A
    events = [_observe(a, 0, None, epoch), _observe(a, 1, 1, epoch), _observe(b, 2, 1, epoch),
              _observe(b, 3, 2, epoch), _observe(a, 4, 3, epoch)]
    reports = [_check_reports(path) for path in _receive_on_both(paths, a, b, epoch, first, events)]
    assert reports[0] == reports[1]


def _receive_on_both(paths, a, b, epoch, first, events):
    origins = {"A": first["payload"]["origin"], "B": events[2]["payload"]["origin"]}
    assert origins["A"] != origins["B"]
    for peer, store, batch in (("A", a, events), ("B", b, events[::-1])):
        database.set_db_path(paths[peer])
        with database._open() as conn:
            conn.execute("INSERT INTO lan_peer_group VALUES(1,?)", (json.dumps({"local_installation_id": peer}),))
            conn.executemany("INSERT INTO lan_peer_members VALUES(?,?,?,'{}',0)",
                             [(name, origin, name.lower()) for name, origin in origins.items()])
        store.receive(batch + batch[::-1], expected_slot=0, expected_serial=SERIAL, expected_epoch=epoch)
        yield paths[peer]
        with database._open(commit=False) as conn:
            assert conn.execute("SELECT count(*) FROM web_observations").fetchone()[0] == 1 + len(events)
            assert conn.execute("SELECT count(*) FROM billing_ledger").fetchone()[0] == 0


@pytest.mark.parametrize("prior_use", [0, 1])
def test_group_hold_survives_reader_change_across_local_midnight(tmp_path, prior_use):
    paths, a, b, epoch, first = _paired_stores(tmp_path, initial=0, baseline_hour=-48)
    # เฉพาะ A เห็นยอดสูงก่อนรีเซ็ต ทั้งสองอ่านข้ามวันกลุ่มหลังเที่ยงคืนไทย
    # B เห็นยอดเพิ่มจริงในวันนี้ แต่การจัดสรรของบัญชียังต้องพักเหมือน A
    thai = timezone(timedelta(hours=7))
    events = []
    for peer, hour, count, total in (
        ("A", -47, 2, 103), ("A", -46, 0, 103), ("B", -45, 0, 103),
        ("A", -19, 0, 103), ("B", -18, 0, 103),
        ("A", -16, prior_use, 103 + prior_use), ("B", -15, prior_use, 103 + prior_use),
        ("B", -5.5, prior_use, 103 + prior_use), ("A", -5.25, prior_use, 103 + prior_use),
        ("B", -4.5, prior_use, 103 + prior_use), ("A", 0, 1 + prior_use, 104 + prior_use),
        ("B", 1, 1 + prior_use, 104 + prior_use), ("A", 2, 1 + prior_use, 104 + prior_use),
    ):
        database.set_db_path(paths[peer])
        events.append(_observe(a if peer == "A" else b, hour, count, epoch, meter=total, cache_zone=thai))
    reports = []
    for path in _receive_on_both(paths, a, b, epoch, first, events):
        with database._open(commit=False) as conn:
            delta, hold = conn.execute(
                """SELECT delta_value,counter_review_json FROM daily_raw_counter_records
                   WHERE record_date=? AND canonical_field='counter.account.total.total'""",
                (START.date().isoformat(),),
            ).fetchone()
            assert (delta, json.loads(hold) is not None) == ((0, True) if path == paths["A"] else (1, False))
        reports.append(_check_reports(path, usage=1, latest=1 + prior_use))
    assert reports[0] == reports[1]


@pytest.mark.parametrize("opening,latest,allocated", [(0, 1, 0), (0, 2, 1), (4, 5, 0)])
def test_prior_high_does_not_mask_new_adjacent_usage(tmp_path, opening, latest, allocated):
    from services.roaming_report import report_usage
    from services.subject_history import load_subject_history

    paths, a, b, epoch, first = _paired_stores(tmp_path, initial=opening + 1, name="BLUE TEAM")
    # เมื่อวานตัวนับลดลงและเปลี่ยนชื่อ วันนี้อ่านชื่อเดิมต่อเนื่องทั้งสองเครื่อง
    increase = latest - opening
    events = [_observe(a, -22, opening, epoch, meter=101), _observe(a, 0, opening, epoch, meter=101),
              _observe(b, 1, opening, epoch, meter=101), _observe(b, 2, latest, epoch, meter=101 + increase),
              _observe(a, 3, latest, epoch, meter=101 + increase)]
    reports = []
    day = START.date()
    for path in _receive_on_both(paths, a, b, epoch, first, events):
        reports.append(_check_reports(path, increase, latest))
        with database.report_read_database(path):
            for start in (day, day - timedelta(days=1)):
                record, = load_subject_history([0], today=day, period_start=start, period_end=day)
                assert record.needs_review and record.period_usage == allocated
                assert report_usage(record) == increase
                assert any(f"(+{increase})" in w for w in record.warnings)
    assert reports[0] == reports[1]


@pytest.mark.parametrize("opening,name", [(None, "Blue Team"), (0, "BLUE TEAM"), (2, "Blue Team")])
def test_prior_high_does_not_prove_a_missing_zero_or_changed_identity(tmp_path, opening, name):
    from services.roaming_report import report_usage
    from services.subject_history import load_subject_history

    paths, a, b, epoch, first = _paired_stores(tmp_path, initial=2)
    # ห้ามอ้างศูนย์ของเมื่อวานแทนจุดแรกที่หายไป หรือข้ามชื่อและตัวนับที่เปลี่ยนในวันเดียวกัน
    events = [_observe(a, -20, 0, epoch, meter=101), _observe(a, 0, opening, epoch, meter=101, name=name),
              _observe(b, 1, 1, epoch, meter=102), _observe(a, 2, 2, epoch, meter=103)]
    day = START.date()
    for path in _receive_on_both(paths, a, b, epoch, first, events):
        with database.report_read_database(path):
            record, = load_subject_history([0], today=day, period_start=day, period_end=day)
            assert record.needs_review and record.period_usage == 0
            assert report_usage(record) == (1 if opening is None else 0)
