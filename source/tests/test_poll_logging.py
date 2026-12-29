"""ตรวจ log รอบตามเวลาและปุ่มอ่านทันทีด้วยฐานทดสอบและเครื่องพิมพ์จำลอง"""
import json
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

from test_background_polling import FakeReader
from test_manual_polling_coordination import coordinator, wait_until
from test_shared_web_read import network

import database
from observability import JsonLogFormatter
from services.background_polling import BackgroundPollingCoordinator
from services.polling import PollingStateMachine
from services.runtime_snapshots import RuntimeSnapshotStore


def poll_result(worker, caplog, *, manual=False):
    caplog.clear()
    caplog.set_level(logging.INFO, logger="services.background_polling")
    if manual:
        worker.poll_now(0)
    else:
        worker.tick()

    # callback ปล่อยช่องก่อนเขียน log จึงรอจนมี poll_finished ด้วย
    def results():
        return [r for r in caplog.records if getattr(r, "event", "") == "poll_finished"]

    wait_until(lambda: not worker.active_slots() and results())
    record, = results()
    payload = JsonLogFormatter().format(record)
    assert "192.0.2." not in payload and "fixture-detail" not in payload
    row = json.loads(payload)
    assert row["device_slot"] == 0 and row["duration_ms"] >= 0
    return row["operation"]


def test_unchanged_meter_failure_and_manual_recovery_have_distinct_logs(monkeypatch, caplog):
    # นาฬิกาจำลองอาจอยู่ก่อนรอบของเทสต์อื่นที่ใช้ช่องและเลขเครื่องเดียวกัน
    # แยกข้อมูลใน RAM ตามฐานทดสอบ เพื่อให้ตัวตรวจข้อมูลเก่าทำงานตามปกติ
    snapshots = RuntimeSnapshotStore()
    monkeypatch.setattr("services.background_polling.runtime_snapshots", snapshots)
    worker, _, now = coordinator(monkeypatch)
    worker.machine = PollingStateMachine()
    try:
        assert poll_result(worker, caplog) == "poll_skipped_meter_unchanged"
        assert worker.reader.calls == 0
        assert worker.repository.get(0).last_total == 101
        with monkeypatch.context() as patch:
            patch.setattr(worker.reader, "read", Mock(side_effect=TimeoutError("fixture-detail")))
            assert poll_result(worker, caplog, manual=True) == "poll_failed"
        assert worker.repository.get(0).last_error
        now[0] += timedelta(seconds=15)
        assert poll_result(worker, caplog, manual=True) == "device_read"
        assert worker.reader.calls == 1
        assert datetime.fromisoformat(snapshots.get(0).collected_at) == now[0]
        assert not worker.repository.get(0).last_error
        assert len(worker.observations.page()["events"]) == 1
    finally:
        worker.stop(wait=True)


def test_policy_delay_and_failed_probe_are_not_unchanged_meter(monkeypatch, caplog):
    worker, _, now = coordinator(monkeypatch)
    # A printer without the C450i registration API keeps the legacy Web throttle.
    original = worker.probe.read
    monkeypatch.setattr(worker.probe, "read", lambda host: replace(original(host), model="bizhub 950i"))
    state = worker.states[0]
    state.last_snmp_total = 100
    state.last_web_at = now[0]
    try:
        assert poll_result(worker, caplog) == "poll_skipped_web_throttle"
        now[0] += timedelta(minutes=5)
        state.next_web_retry_at = now[0] + timedelta(minutes=10)
        assert poll_result(worker, caplog) == "poll_skipped_web_retry"
        now[0] += timedelta(minutes=5)
        monkeypatch.setattr(worker.probe, "read", Mock(side_effect=TimeoutError("fixture-detail")))
        assert poll_result(worker, caplog) == "poll_failed"
        assert worker.reader.calls == 0
    finally:
        worker.stop(wait=True)


def test_scheduled_receiver_skips_but_can_join_a_manual_read(tmp_path, monkeypatch, caplog):
    runtimes, stores, *_ = network(tmp_path)
    now = datetime(2026, 9, 18, 10, 10, tzinfo=UTC)
    original = database.get_db_path()
    database.set_db_path(stores["B"].path)
    worker = BackgroundPollingCoordinator(
        probe=Mock(), reader=Mock(), observations=stores["B"], shared_reads=runtimes["B"],
        clock=lambda: now,
    )
    try:
        assert poll_result(worker, caplog) == "poll_skipped_role"
        assert len(stores["B"].page()["events"]) == 1

        # A ได้สิทธิ์ก่อน แล้วส่งผลเมื่อตัวรับ B เข้าร่วมงานเดียวกัน
        grant = runtimes["A"].prepare(0, manual=True, request_id="first")
        prepare = runtimes["B"].prepare

        def join(*args, **kwargs):
            routed = prepare(*args, **kwargs)
            assert routed.job["joined"]
            runtimes["A"].collect(
                0, manual=True, request_id="first", prepared=grant, printer_name="Fixture",
                read=lambda: replace(FakeReader().read("192.0.2.10"), collected_at=now.isoformat()),
            )
            return routed

        monkeypatch.setattr(runtimes["B"], "prepare", join)
        assert poll_result(worker, caplog, manual=True) == "peer_read_received"
        worker.probe.read.assert_not_called()
        worker.reader.read.assert_not_called()
        assert len(stores["B"].page()["events"]) == 2
    finally:
        worker.stop(wait=True)
        database.set_db_path(original)
