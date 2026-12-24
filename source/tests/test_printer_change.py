"""เปลี่ยนเครื่องพิมพ์ที่จุดเดิมโดยใช้ประวัติจริงของบริการกับเครื่องจำลองเท่านั้น"""
import json
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Event
from types import SimpleNamespace

import pytest
import test_group_calendar_peers as report
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from test_peer_delivery import endpoint, session
from test_peer_https import certificates, client, server  # noqa: F401
from test_setup_baseline_continuity import TOTAL, Probe, Reader, meter
from test_setup_meter_baselines import device, preview, setup_service, total
from test_web_catchup import peers  # noqa: F401

import database
import web_api
from services import setup_meter_baselines
from services.background_polling import BackgroundPollingCoordinator
from services.device_config import DeviceConfigRepository
from services.peer_settings_inbox import PeerSettingsInbox
from services.report_export_job import export_report_selection
from services.setup_meter_baselines import SetupMeterBaselines
from services.slot_cache_bridge import approved_baseline
from services.slot_epoch_store import SlotEpochStore
from services.web_observations import WebObservationStore
from ui.cloud_reports import CloudReportsWidget
from ui.setup.steps.meter import MeterStep
from ui.setup.wizard import SetupWizardV5

START = datetime(2026, 12, 21, 4, 0, tzinfo=UTC)
DAY = START.date()


@pytest.fixture(autouse=True)
def _test_clock(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (START + timedelta(minutes=20)).astimezone(tz)

    monkeypatch.setattr(setup_meter_baselines, "datetime", Clock)


def configure(devices, checkpoints):
    baseline = SetupMeterBaselines()
    readings = {item.slot: baseline.capture(item, meter(item, *checkpoints[item.slot]))
                for item in devices if item.slot in checkpoints}
    plan = baseline.prepare(devices, readings, set(readings))
    service = setup_service()
    return service.commit(preview(service, devices, plan=plan))


def observe(printer, value, minute):
    at = START + timedelta(minutes=minute)
    head = SlotEpochStore().head(printer.slot)["id"]
    return WebObservationStore().record(printer.slot, meter(printer, value, at), at=at,
        serial=printer.serial, printer_name=printer.name, epoch_id=head)


def test_same_serial_new_ip_before_first_poll_retains_starting_value():
    old = device()
    configure([old], {0: (2475, START)})
    original = SlotEpochStore().head(0)
    moved = replace(old, host="192.0.2.90")
    configure([moved], {})
    assert SlotEpochStore().head(0) == original
    state = {"total": 2478, "at": START + timedelta(minutes=5)}
    with database._open(commit=False) as conn:
        # การตั้งชื่อและ IP ให้ตรงยังใช้ข้ามที่อยู่ไม่ได้ ต้องมีผลอ่านที่ผูกกับ Serial เดิม
        unbound = meter(moved, 2478, state["at"])
        assert approved_baseline(conn, 0, unbound, state["at"]) is None
    worker = BackgroundPollingCoordinator(probe=Probe(moved, state), reader=Reader(moved, state),
                                          clock=lambda: state["at"])
    try:
        assert worker._poll_device(worker.repository.get(0), force_web=True)
        assert total(SlotEpochStore().current(0)).epoch_usage == 3
        cache = worker.cache.load(0, DAY)
        assert cache["opening"][TOTAL] == 2475
        assert cache["delta"][TOTAL] == 3
        account = worker.subject_cache.load(0, DAY)["subjects"]["user:123"]
        assert (account["opening_total"], account["delta_total"]) == (120, 3)
        with database._open(commit=False) as conn:
            assert approved_baseline(conn, 0, meter(moved, 9999, state["at"]), state["at"]) is None
    finally:
        worker.stop(wait=True)


def test_moving_active_printer_keeps_current_usage_and_account_at_new_address(tmp_path):
    old = device(serial="SAME")
    configure([old], {0: (2475, START)})
    original = SlotEpochStore().head(0)
    moved = replace(old, host="192.0.2.90")
    worker = BackgroundPollingCoordinator()
    try:
        for printer, count, minute in ((old, 2480, 2), (moved, 2483, 5)):
            if printer == moved:
                configure([moved], {})
            state = {"total": count, "at": START + timedelta(minutes=minute)}
            worker.clock = lambda at=state["at"]: at
            worker.probe, worker.reader = Probe(printer, state), Reader(printer, state)
            assert worker._poll_device(worker.repository.get(0), force_web=True)
        assert SlotEpochStore().head(0) == original
        cache = worker.cache.load(0, DAY)
        assert (cache["opening"][TOTAL], cache["delta"][TOTAL]) == (2475, 8)
        account = worker.subject_cache.load(0, DAY)["subjects"]["user:123"]
        assert (account["opening_total"], account["delta_total"]) == (120, 8)
        summary, users = report._http(DAY)
        assert summary["totals"]["usage"] == 8 and len(summary["devices"]) == 1
        assert [row["usage"] for row in users] == [8]
        assert [row["usage"] for row in report._desktop_users(DAY)] == [8]
        path = tmp_path / "moved.xlsx"
        report._export(path, DAY, DAY)
        with closing(load_workbook(path, read_only=True, data_only=True)) as workbook:
            assert [row[-3] for row in workbook.worksheets[0].iter_rows(min_row=5, values_only=True)] == [8]
    finally:
        worker.stop(wait=True)


def test_older_runtime_serial_cannot_override_reviewed_head():
    old = device(serial="OLD")
    configure([old], {0: (2475, START)})
    repo = DeviceConfigRepository()
    # จำลองรุ่นที่เคยเก็บ Serial จาก SNMP ในสถานะล่าสุดโดยไม่มีการยืนยันเปลี่ยนเครื่อง
    repo.update_runtime(0, status="online", serial="OTHER", total=50000, checked_at=START.isoformat())
    worker = BackgroundPollingCoordinator(clock=lambda: START)
    try:
        before = WebObservationStore().page()["events"]
        worker.probe = worker.reader = SimpleNamespace(read=lambda *_: pytest.fail("unexpected read"))
        assert not worker._poll_device(repo.get(0), force_web=True)
        assert "KOMI-SNMP-003" in repo.get(0).last_error
        assert WebObservationStore().page()["events"] == before
        assert total(SlotEpochStore().current(0)).slot_total == 2475
    finally:
        worker.stop(wait=True)


@pytest.mark.parametrize("grouped", [False, True])
@pytest.mark.parametrize("changed_roster", [False, True])
def test_reader_cache_preserves_both_physical_printers_on_the_change_day(grouped, changed_roster, tmp_path):
    old = device(serial="OLD", model="Model A")
    new = replace(old, serial="USED", model="Model B")
    configure([old], {0: (2475, START)})
    base = 2410 if changed_roster else 50000

    def replacement_meter(printer, value, at):
        reading = meter(printer, value, at)
        if printer != new or not changed_roster:
            return reading
        subject = replace(reading.counters[-1], subject_id="007", subject_name="001", count=value - base,
                          source_path="User[007]/Total", label="001")
        return replace(reading, counters=(*reading.counters[:-1], subject))
    if grouped:
        origin = WebObservationStore().page()["events"][0]["payload"]["origin"]
        with database._open() as conn:
            conn.execute("INSERT INTO lan_peer_group VALUES(1,?)", (json.dumps({"local_installation_id": "A"}),))
            conn.execute("INSERT INTO lan_peer_members VALUES('A',?,'a','{}',0)", (origin,))
    worker = BackgroundPollingCoordinator()

    def poll(printer, value, minute):
        state = {"total": value, "at": START + timedelta(minutes=minute)}
        worker.clock = lambda: state["at"]
        worker.probe = Probe(printer, state)
        worker.reader = SimpleNamespace(read=lambda host: replacement_meter(printer, value, state["at"]))
        return worker._poll_device(worker.repository.get(0), force_web=True)

    try:
        assert poll(old, 2480, 2)
        assert worker.cache.load(0, DAY)["delta"][TOTAL] == 5
        assert not poll(new, base, 4)
        assert worker.repository.get(0).serial == old.serial
        assert worker.cache.load(0, DAY)["delta"][TOTAL] == 5
        baseline = SetupMeterBaselines()
        reading = replacement_meter(new, base, START + timedelta(minutes=5))
        plan = baseline.prepare([new], {0: baseline.capture(new, reading)}, {0})
        service = setup_service()
        service.commit(preview(service, [new], plan=plan))
        assert poll(new, base + 3, 6)
        assert poll(new, base + 4, 8)
        assert total(SlotEpochStore().current(0)).slot_total == 2484
        summary, users = report._http(DAY)
        assert summary["totals"]["usage"] == 9
        assert sum(row["usage"] for row in users) == 9
        assert sum(row["usage"] for row in report._desktop_users(DAY)) == 9
        if changed_roster:
            assert sorted(row["usage"] for row in users) == [4, 5]
        path = tmp_path / "replacement.xlsx"
        report._export(path, DAY, DAY)
        with closing(load_workbook(path, read_only=True, data_only=True)) as workbook:
            machines = list(workbook.worksheets[0].iter_rows(min_row=5, values_only=True))
            assert sorted(r[-3] for r in machines) == [4, 5]
            rows = list(workbook.worksheets[1].iter_rows(min_row=5, values_only=True))
            assert sum(r[-2] for r in rows) == 9
    finally:
        worker.stop(wait=True)


def test_wizard_shows_prior_meter_and_both_serials_before_replacing_only_one_printer():
    old = device(serial="OLD", model="Model A")
    unchanged = device(1, model="Model B")
    configure([old, unchanged], {0: (2475, START), 1: (3300, START)})
    observe(old, 2480, 3)
    observe(unchanged, 3307, 4)
    before = [SlotEpochStore().head(i) for i in range(2)]
    new = replace(old, serial="USED", model="Model C")
    # เครื่องเดิมถูกถอดแล้ว หน้าต่างต้องอ้างอิงประวัติที่เก็บไว้
    reading = meter(new, 50000, START + timedelta(minutes=5))
    wizard = SimpleNamespace(_configs=lambda: [new, unchanged], meter_step=MeterStep(),
        _meter_evidence={0: SetupMeterBaselines.capture(new, reading)},
        _selected_entries=lambda: [{"host": new.host, "result": {"meter_reading": reading}},
                                   {"host": unchanged.host, "result": {}}],
        _initial_meter_consent=None)
    wizard._refresh_meter_step = lambda: SetupWizardV5._refresh_meter_step(wizard)
    wizard._fresh_meter_flow = lambda: False
    wizard._refresh_meter_step()
    step = wizard.meter_step
    assert not step.ready and step.confirmed_slots == ()
    assert "OLD" in step.baseline_label.text() and "2,480" in step.baseline_label.text()
    assert "USED" in step.identity_label.text() and "50,000" in step.identity_label.text()
    assert "เปลี่ยนเครื่อง" in step.confirmation.text()
    assert [SlotEpochStore().head(i) for i in range(2)] == before
    with pytest.raises(ValueError, match="ยืนยัน"):
        SetupWizardV5._prepare_meter_plan(wizard)
    step.confirmation.click()
    assert step.ready and step.confirmed_slots == (0,)
    assert "OLD" in step.summary_lines()[0] and "USED" in step.summary_lines()[0]
    # เครื่องอื่นส่งหลักฐานเก่าที่เพิ่งมาถึงหลังติ๊กแล้ว ต้องเห็นยอดล่าสุดก่อนกดบันทึก
    observe(old, 2481, 4)
    with pytest.raises(ValueError, match="ยืนยัน"):
        SetupWizardV5._prepare_meter_plan(wizard)
    assert not step.ready and "2,481" in step.baseline_label.text()
    step.confirmation.click()
    plan = SetupWizardV5._prepare_meter_plan(wizard)
    service = setup_service()
    service.commit(preview(service, [new, unchanged], plan=plan))
    assert SlotEpochStore().head(0)["document"]["parent"] == before[0]["id"]
    assert SlotEpochStore().head(1) == before[1]
    assert total(SlotEpochStore().current(0)).slot_total == 2481
    observe(new, 50003, 8)
    assert total(SlotEpochStore().current(0)).slot_total == 2484
    assert total(SlotEpochStore().current(1)).slot_total == 3307


def _check_printer_page(side, labels):
    app = QApplication.instance() or QApplication([])
    assert app.platformName() == "offscreen"
    snapshot = report._desktop_snapshot(DAY, 2)
    widget = CloudReportsWidget(staged=True)
    try:
        widget.ensure_tab(2)
        widget.tabs.setCurrentIndex(2)
        widget.set_data(**snapshot.data, tab_index=2, snapshot_token=("replacement", side))
        table = widget.printers_table
        for _ in range(300):
            if table.rowCount() == 2 and not widget._context_rendering:
                break
            QTest.qWait(10)
        assert table.rowCount() == 2 and not widget._total_unverified
        states = {table.item(i, 0).text(): table.item(i, 1).text() for i in range(2)}
        assert set(states) == {f"Slot 1 · {name}" for name in labels}
        assert "เครื่องเดิม" in states["Slot 1 · Fixture 1 · ••••OLD"]
    finally:
        widget.close()
        app.processEvents()


def test_replacement_same_day_peer_handover_and_handback(peers, certificates, tmp_path):  # noqa: F811
    paths, _ = peers

    def sync():
        # ต้องส่งการตั้งค่าและฐานใหม่ด้วย ในจังหวะที่ยังไม่มีงานพิมพ์ของเครื่องใหม่
        with server(certificates, endpoint(paths["B"])) as url:
            transfer = session(paths["A"], client(certificates, url))
            result = transfer.run()
            assert result.status == "complete", result

            def event_ids(side):
                return sorted(e["id"] for e in WebObservationStore(paths[side]).page()["events"])

            expected = event_ids("A")
            assert expected == event_ids("B") and len(expected) == len(set(expected))
            # อีกฝั่งอาจส่งหลักฐานที่เพิ่งรับกลับมาในหน้าถัดไป แต่ต้องไม่เพิ่มแถว
            replay = transfer.run()
            assert replay.status == "complete" and replay.sent == 0
            assert event_ids("A") == event_ids("B") == expected

    old = device(serial="OLD", model="Model A")
    new = replace(old, serial="USED", model="Model B")
    inbox = PeerSettingsInbox(
        authorize=lambda member, rev, payload:
            member == "A" and payload["organization"]["company_name"] == "Synthetic Company",
        authorize_epoch=lambda member, epoch:
            member == "A" and epoch["document"]["baseline_event"]["payload"]["slot"] == 0)
    first = configure([old], {0: (2475, START)})
    observe(old, 2480, 2)
    sync()
    database.set_db_path(paths["B"])
    inbox.application.commit(inbox.prepare("A", first))
    assert total(SlotEpochStore().current(0)).slot_total == 2480
    database.set_db_path(paths["A"])
    second = configure([new], {0: (50000, START + timedelta(minutes=5))})
    sync()
    database.set_db_path(paths["B"])
    assert inbox.apply_descendant("A", second)["applied"]
    assert DeviceConfigRepository().get(0).serial == "USED"
    assert total(SlotEpochStore().current(0)).slot_total == 2480
    observe(new, 50003, 6)
    sync()
    database.set_db_path(paths["A"])
    observe(new, 50004, 8)
    sync()
    for side in ("A", "B"):
        database.set_db_path(paths[side])
        current = total(SlotEpochStore().current(0))
        assert (current.physical_maximum, current.slot_total) == (50004, 2484)
        assert len({e["id"] for e in WebObservationStore().page()["events"]}) == 5
        summary, users = report._http(DAY)
        assert summary["totals"]["usage"] == 9
        assert {(r["serial"], r["is_current_identity"]) for r in summary["devices"]} == {
            ("OLD", False), ("USED", True)}
        assert sum(row["usage"] for row in users) == 9
        assert sum(row["usage"] for row in report._desktop_users(DAY)) == 9
        labels = {"Fixture 1 · ••••OLD", "Fixture 1 · ••••USED"}
        _check_printer_page(side, labels)
        for mode in ("name", "device"):
            with closing(TestClient(web_api.app)) as http:
                response = http.get("/api/v1/reports/users", params={
                    "period_start": str(DAY), "period_end": str(DAY), "group_by": mode})
                assert response.status_code == 200
                accounts = response.json()["items"]
                assert sorted(row["usage"] for row in accounts) == ([9] if mode == "name" else [4, 5])
                sources = accounts[0]["sources"] if mode == "name" else accounts
                assert {(row["device_serial_snapshot"], row["usage"]) for row in sources} == {
                    ("OLD", 5), ("USED", 4)}
            filename = tmp_path / f"{side}-{mode}.xlsx"
            export_report_selection(filename, DAY, DAY, database_path=paths[side], user_grouping=mode,
                devices=tuple(DeviceConfigRepository().list()), cancelled=Event(), progress=lambda *_: None)
            with closing(load_workbook(filename, read_only=True, data_only=True)) as workbook:
                machines = list(workbook.worksheets[0].iter_rows(min_row=5, values_only=True))
                assert {r[0] for r in machines} == labels
                assert sorted(r[-3] for r in machines) == [4, 5]
                assert workbook.worksheets[2].cell(5, workbook.worksheets[2].max_column - 1).value == 9
                rows = list(workbook.worksheets[1].iter_rows(min_row=5, values_only=True))
                assert sorted(r[-2] for r in rows) == ([9] if mode == "name" else [4, 5])
                if mode == "device":
                    assert {r[3] for r in rows} == labels
