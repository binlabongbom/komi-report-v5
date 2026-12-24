"""Regression coverage for replacing a printer and retrying deferred Web reads."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from PyQt6.QtWidgets import QApplication

import database
from komi_snmp_profiler.connectors import WebConnectionSessionBusyError
from komi_snmp_profiler.credential_store import SessionCredentialStore
from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
from services.background_polling import BackgroundPollingCoordinator
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.runtime_snapshots import runtime_snapshots
from services.snmp_probe import SnmpProbeResult, SnmpTotalProbe

NOW = datetime(2026, 12, 11, 16, 58, tzinfo=timezone(timedelta(hours=7)))
OID = SnmpTotalProbe.PRIMARY_TOTAL_OID


@pytest.fixture
def poller(tmp_path):
    app = QApplication.instance() or QApplication([])
    original = database.get_db_path()
    database.set_db_path(tmp_path / "polling.db")
    database.init_db()
    device = DeviceConfig(0, "A", "192.0.2.1", serial="FIRST")
    repository = DeviceConfigRepository(SessionCredentialStore())
    repository.replace_all([device])
    reader, probe = Mock(), Mock(spec=["read"])
    probe.read.return_value = SnmpProbeResult(123, "C450i", device.serial, total_candidates=((OID, 123),))
    reader.read.return_value = MeterReading(device.host, NOW.isoformat(), (
        WebCounterValue("counter.total.total", "Total", 123, "Total", "Web/Total"),
    ), "web_connection_admin_read_only", WebAuthState.ADMIN)
    coordinator = BackgroundPollingCoordinator(repository, reader=reader, probe=probe, clock=Mock(return_value=NOW))
    try:
        yield coordinator
    finally:
        coordinator.stop(wait=True)
        runtime_snapshots.clear(0)
        database.set_db_path(original)
        app.processEvents()


@pytest.mark.parametrize("stage", ["snmp", "web", "web_error"])
def test_in_flight_poll_cannot_overwrite_replacement(poller, stage):
    old = poller.repository.get(0)
    new = DeviceConfig(0, "B", "192.0.2.2", serial="SECOND")
    method = poller.probe.read if stage == "snmp" else poller.reader.read

    def replace_during_read(_host):
        poller.repository.replace_all([new])
        if stage == "web_error":
            raise WebConnectionSessionBusyError("busy")
        return method.return_value

    method.side_effect = replace_during_read
    assert not poller._poll_device(old, force_web=True)
    assert poller.repository.get(0) == new
    if stage == "snmp":
        poller.reader.read.assert_not_called()
    with database._open(commit=False) as conn:
        assert conn.execute("SELECT COUNT(*) FROM web_observations").fetchone()[0] == 0


def test_new_device_gets_one_immediate_round_and_keeps_its_cadence(poller, monkeypatch):
    old = poller.repository.get(0)
    poller._align_poll_scope(old, manual=False)
    poller.last_poll[0] = NOW - timedelta(seconds=30)
    new = DeviceConfig(0, "B", "192.0.2.2", serial="SECOND")
    poller.repository.replace_all([new])
    submitted = Mock()
    monkeypatch.setattr(poller, "_submit", submitted)
    poller.tick()
    submitted.assert_called_once_with(new, force_web=False)
    poller.last_poll[0] = NOW
    poller._align_poll_scope(new, manual=False)
    poller.clock.return_value = NOW + timedelta(seconds=30)
    poller.tick()
    assert submitted.call_count == 1


@pytest.mark.parametrize("mapped", [True, False])
def test_busy_web_service_waits_for_retry_and_allows_manual_read(poller, mapped):
    if mapped:
        database.set_cfg("snmp_total_oid_0", OID)
    poller.reader.read.side_effect = WebConnectionSessionBusyError("busy")
    for minutes in (0, 1, 4, 5):
        poller.clock.return_value = NOW + timedelta(minutes=minutes)
        assert not poller._poll_device(poller.repository.get(0), force_web=False)
    assert poller.reader.read.call_count == 2
    assert poller.probe.read.call_count == 4
    assert not poller._poll_device(poller.repository.get(0), force_web=True)
    assert poller.reader.read.call_count == 3


@pytest.mark.parametrize("serial", ["", "FIRST"])
def test_restart_after_snmp_only_recovers_web_and_first_discovered_serial(poller, serial):
    device = replace(poller.repository.get(0), serial=serial, last_total=123)
    poller.repository.replace_all([device])
    database.set_cfg("snmp_total_oid_0", OID)
    assert poller._poll_device(device, force_web=False)
    saved = poller.repository.get(0)
    assert saved.serial == "FIRST" and saved.last_success_at
    assert not poller._poll_device(saved, force_web=False)
    poller.reader.read.assert_called_once()


def test_web_read_crossing_midnight_keeps_capture_day_and_schedule_anchor(poller):
    start = NOW.replace(hour=23, minute=59, second=55)
    captured = start + timedelta(seconds=10)
    poller.clock.return_value = start
    reading = poller.reader.read.return_value
    poller.reader.read.return_value = replace(reading, collected_at=captured.isoformat())
    assert poller._poll_device(poller.repository.get(0), force_web=False)
    cache = poller.cache.load(0, captured.date())
    assert cache["sample_count"] == 1 and cache["latest"]["counter.total.total"] == 123
    assert poller.states[0].last_scheduled_web_at == start
    assert poller.states[0].last_web_at == captured


@pytest.mark.parametrize("reported", ["SECOND", "", "—", " UNKNOWN ", "N/A"])
def test_unconfirmed_printer_at_same_ip_does_not_change_last_meter_or_other_slots(poller, reported):
    from ui.web_read_status import read_tooltip

    old = replace(poller.repository.get(0), last_total=123, model="OLD",
                  last_success_at=(NOW - timedelta(minutes=10)).isoformat())
    other = DeviceConfig(1, "B", "192.0.2.2", serial="OTHER")
    poller.repository.replace_all([old, other])
    poller.probe.read.return_value = SnmpProbeResult(50000, "NEW", reported)
    assert not poller._poll_device(old, force_web=True)
    saved = poller.repository.get(0)
    assert (saved.serial, saved.model, saved.last_total, saved.last_success_at) == (
        old.serial, old.model, old.last_total, old.last_success_at)
    assert "Serial" in read_tooltip(saved.last_error)
    from web_api import _device_payload
    code = "003" if reported == "SECOND" else "004"
    assert _device_payload(saved)["status_detail"] == f"SNMP / Serial [KOMI-SNMP-{code}]"
    assert not poller.cache.load(0, NOW.date())
    poller.reader.read.assert_not_called()

    # เมื่อรู้ว่าเครื่องไม่ตรงแล้ว การไม่ได้คำตอบ SNMP ครั้งถัดไปไม่ใช่การยืนยันเครื่องเดิม
    poller.probe.read.side_effect = TimeoutError("SNMP timeout")
    poller.states.clear()
    # งานในคิวอาจถือค่าตั้งเดิมก่อนพบปัญหา ต้องยึดคำเตือนล่าสุดของ Slot เดียวกัน
    assert not poller._poll_device(old, force_web=True)
    poller.reader.read.assert_not_called()
    assert "Serial" in read_tooltip(poller.repository.get(0).last_error)
    poller.probe.read.side_effect = None
    poller.probe.read.return_value = SnmpProbeResult(123, "OTHERMODEL", other.serial)
    poller.reader.read.return_value = replace(poller.reader.read.return_value, host=other.host)
    assert poller._poll_device(other, force_web=True)
    poller.reader.read.assert_called_once_with(other.host)
    with database._open(commit=False) as conn:
        assert conn.execute("SELECT device_slot,device_serial FROM web_observations").fetchall() == [(1, other.serial)]

    # ต่อเครื่องเดิมกลับที่เดิม ยอมรับตัวอักษรคนละขนาดและเก็บ Serial เดิม
    poller.probe.read.return_value = SnmpProbeResult(123, "OLD", "first")
    poller.reader.read.return_value = replace(poller.reader.read.return_value, host=old.host)
    assert poller._poll_device(poller.repository.get(0), force_web=True)
    assert poller.repository.get(0).serial == old.serial and not poller.repository.get(0).last_error


@pytest.mark.parametrize("manual", [True, False])
def test_different_serial_releases_only_the_granted_shared_job(tmp_path, poller, manual):
    from test_shared_web_read import network

    reads, stores, _, _, _ = network(tmp_path)
    database.set_db_path(stores["A"].path)
    worker = BackgroundPollingCoordinator(probe=poller.probe, reader=poller.reader,
        observations=stores["A"], shared_reads=reads["A"], clock=lambda: NOW)
    try:
        old = worker.repository.get(0)
        before = stores["A"].page()["events"]
        worker.probe.read.return_value = SnmpProbeResult(50000, "USED", "DIFFERENT")
        assert not worker._poll_device(old, force_web=manual)
        assert worker.repository.get(0).serial == old.serial
        assert stores["A"].page()["events"] == before
        worker.reader.read.assert_not_called()
        status = reads["A"].snapshot()[0]
        assert status["phase"] == "failed"
        following = reads["A"].prepare(0, manual=True, request_id="next-check")
        assert following.job["granted"] and following.job["job_id"] != status["job_id"]
    finally:
        worker.stop(wait=True)
