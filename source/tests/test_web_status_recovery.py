"""ป้องกันรอบ SNMP ลบคำเตือน Web และการลองเข้าระบบซ้ำเกินจำเป็น"""

from dataclasses import replace
from datetime import time, timedelta
from threading import Event
from unittest.mock import DEFAULT, Mock

import pytest
from test_manual_polling_coordination import coordinator, wait_until
from test_poll_logging import poll_result

from komi_snmp_profiler.connectors import WebConnectionAuthenticationError, WebConnectionSessionBusyError
from komi_snmp_profiler.models import WebAuthState
from services.background_polling import BackgroundPollingCoordinator
from services.device_config import DeviceConfig
from services.polling import PollingPolicy, PollingStateMachine, ScheduleWindow
from services.runtime_snapshots import runtime_snapshots
from services.support_diagnostics import Diagnostic, diagnose, diagnostic_report


@pytest.fixture
def polling(monkeypatch):
    worker, _, now = coordinator(monkeypatch)
    worker.machine = PollingStateMachine()
    worker.snmp_interval = timedelta(minutes=1)
    try:
        yield worker, now
    finally:
        worker.stop(wait=True)
        for slot in (0, 1):
            runtime_snapshots.clear(slot)


def fail_after_success(worker, now, monkeypatch, caplog, exc):
    assert poll_result(worker, caplog, manual=True) == "device_read"
    before = worker.repository.get(0)
    assert before.last_success_at and not before.last_error
    now[0] += timedelta(minutes=1)

    read = Mock(wraps=worker.reader.read, side_effect=exc)
    monkeypatch.setattr(worker.reader, "read", read)
    assert poll_result(worker, caplog, manual=True) == "poll_failed"
    failed = worker.repository.get(0)
    assert failed.last_success_at == before.last_success_at
    assert diagnose(failed.last_error).code == diagnose(exc).code
    return failed, read


def test_healthy_unchanged_meter_keeps_normal_schedule(polling, caplog):
    worker, now = polling
    assert poll_result(worker, caplog, manual=True) == "device_read"
    before = worker.repository.get(0)
    now[0] += timedelta(minutes=20)
    assert poll_result(worker, caplog) == "poll_skipped_meter_unchanged"
    current = worker.repository.get(0)
    assert current.last_success_at == before.last_success_at and not current.last_error
    assert worker.reader.calls == 1 and len(worker.observations.page()["events"]) == 1


@pytest.mark.parametrize("failure", [WebConnectionAuthenticationError, TimeoutError])
def test_snmp_online_keeps_web_warning_and_previous_success(polling, monkeypatch, caplog, failure):
    worker, now = polling
    failed, read = fail_after_success(worker, now, monkeypatch, caplog, failure("fixture-detail"))

    # มิเตอร์เดิมและ SNMP ตอบได้ ยืนยันเฉพาะการติดต่อเครื่อง
    now[0] += timedelta(minutes=1)
    poll_result(worker, caplog)
    current = worker.repository.get(0)
    assert current.connection_status == "online"
    assert current.last_checked_at != failed.last_checked_at
    assert current.last_total == failed.last_total
    assert current.last_success_at == failed.last_success_at
    assert len(worker.observations.page()["events"]) == 1
    read.assert_called_once()
    assert current.last_error == failed.last_error


@pytest.mark.parametrize("reason", ["auth_rejected", "password_rejected"])
def test_rejected_login_requires_manual_recovery_even_after_meter_change(
    polling, monkeypatch, caplog, reason
):
    worker, now = polling
    exc = WebConnectionAuthenticationError("fixture-detail", diagnostic_code=reason)
    failed, read = fail_after_success(worker, now, monkeypatch, caplog, exc)
    # แม้หมดช่วงพักหรือมิเตอร์ขยับ ก็ไม่ส่งบัญชีที่ถูกปฏิเสธซ้ำเอง
    now[0] += timedelta(minutes=5)
    poll_result(worker, caplog)
    read.assert_called_once()
    probe = worker.probe.read
    monkeypatch.setattr(worker.probe, "read", lambda host: replace(probe(host), total=102))
    now[0] += timedelta(minutes=15)
    poll_result(worker, caplog)
    read.assert_called_once()
    current = worker.repository.get(0)
    assert current.last_total == 102 and current.connection_status == "online"
    assert current.last_success_at == failed.last_success_at
    assert current.last_error == failed.last_error
    assert len(worker.observations.page()["events"]) == 1


def test_periodic_web_due_cannot_retry_rejected_login(polling, monkeypatch, caplog):
    worker, now = polling
    window = ScheduleWindow(
        time(8), time(17), timedelta(minutes=15), snmp_interval=timedelta(minutes=5)
    )
    worker.machine = PollingStateMachine(PollingPolicy(schedule_windows=(window,)))
    exc = WebConnectionAuthenticationError("fixture-detail")
    failed, read = fail_after_success(worker, now, monkeypatch, caplog, exc)
    now[0] += timedelta(minutes=20)
    # ถึงรอบอ่านตามเวลาแน่นอน แม้มิเตอร์คงเดิมก็ต้องไม่ลองเข้าระบบซ้ำ
    assert worker.machine.scheduled_web_due(worker.states[0], now[0])
    poll_result(worker, caplog)
    read.assert_called_once()
    current = worker.repository.get(0)
    assert current.last_total == failed.last_total
    assert current.last_error == failed.last_error
    assert current.last_success_at == failed.last_success_at


def test_serial_change_keeps_web_rejection_across_restart_and_restoring_old_printer(
    polling, monkeypatch, caplog
):
    from services.slot_runtime import serial_issue
    from web_api import _device_payload

    worker, now = polling
    exc = WebConnectionAuthenticationError("fixture-detail", diagnostic_code="auth_rejected")
    failed, read = fail_after_success(worker, now, monkeypatch, caplog, exc)
    probe = worker.probe.read
    monkeypatch.setattr(worker.probe, "read", lambda host: replace(probe(host), serial="NEW", total=6000))
    for _ in range(2):
        now[0] += timedelta(minutes=10)
        assert poll_result(worker, caplog) == "snmp_serial_changed"
        current = worker.repository.get(0)
        assert current.serial == failed.serial and current.last_total == failed.last_total
        assert serial_issue(current.last_error) == "snmp_serial_changed"
        assert current.last_error.count("KOMI Diagnostic v1") == 2
        assert _device_payload(current)["status_detail"] == "SNMP / Serial [KOMI-SNMP-003]"
        assert worker._initial_state(current).web_recovery.code == "auth_rejected"
        worker.states.clear()
    monkeypatch.setattr(worker.probe, "read", probe)
    now[0] += timedelta(minutes=10)
    poll_result(worker, caplog)
    current = worker.repository.get(0)
    assert current.last_error == failed.last_error
    assert current.last_success_at == failed.last_success_at
    read.assert_called_once()


def test_manual_read_during_auth_cooldown_does_not_send_login(polling, monkeypatch, caplog):
    worker, now = polling
    exc = WebConnectionAuthenticationError("fixture-detail")
    failed, read = fail_after_success(worker, now, monkeypatch, caplog, exc)
    now[0] += timedelta(minutes=4, seconds=59)
    worker.poll_now(0)
    wait_until(lambda: not worker.active_slots())
    read.assert_called_once()
    assert worker.repository.get(0).last_error == failed.last_error
    assert len(worker.observations.page()["events"]) == 1


def test_manual_read_after_auth_cooldown_saves_once_and_clears_warning(polling, monkeypatch, caplog):
    worker, now = polling
    exc = WebConnectionAuthenticationError("fixture-detail")
    failed, read = fail_after_success(worker, now, monkeypatch, caplog, exc)

    # กดอ่านซ้ำขณะที่รอบแรกกำลังอ่าน Web ต้องได้หลักฐานใหม่เพียงจุดเดียว
    now[0] += timedelta(minutes=5)
    entered, release = Event(), Event()

    def delayed_read(_host):
        entered.set()
        assert release.wait(5)
        return DEFAULT

    read.side_effect = delayed_read
    try:
        worker.poll_now(0)
        assert entered.wait(5)
        worker.poll_now(0)
    finally:
        release.set()
    wait_until(lambda: not worker.active_slots())
    current = worker.repository.get(0)
    assert read.call_count == 2
    assert not current.last_error and current.last_success_at != failed.last_success_at
    assert len(worker.observations.page()["events"]) == 2


@pytest.mark.parametrize("failure,recovers", [(TimeoutError, True), (ConnectionRefusedError, False)])
def test_transient_connection_gets_just_one_retry_without_new_pages(
    polling, monkeypatch, caplog, failure, recovers
):
    worker, now = polling
    failed, read = fail_after_success(worker, now, monkeypatch, caplog, failure("fixture-detail"))
    now[0] += timedelta(minutes=4)
    poll_result(worker, caplog)
    read.assert_called_once()
    if recovers:
        read.side_effect = None
    now[0] += timedelta(minutes=1)
    poll_result(worker, caplog)
    assert read.call_count == 2
    now[0] += timedelta(minutes=15)
    poll_result(worker, caplog)
    assert read.call_count == 2
    saved = worker.repository.get(0)
    assert bool(saved.last_error) == (not recovers)
    assert (saved.last_success_at != failed.last_success_at) == recovers
    assert len(worker.observations.page()["events"]) == (2 if recovers else 1)


@pytest.mark.parametrize("entry", ["tick", "startup", "peer_verification"])
def test_restart_cannot_retry_rejected_login_automatically(polling, monkeypatch, caplog, entry):
    worker, now = polling
    exc = WebConnectionAuthenticationError("fixture-detail")
    failed, read = fail_after_success(worker, now, monkeypatch, caplog, exc)
    worker.stop(wait=True)
    now[0] += timedelta(minutes=20)
    resumed = BackgroundPollingCoordinator(
        worker.repository, reader=worker.reader, probe=worker.probe, clock=lambda: now[0]
    )
    monkeypatch.setattr(resumed, "_preferred_total_oid", worker._preferred_total_oid)
    try:
        if entry == "tick":
            poll_result(resumed, caplog)
        else:
            # แอปเปิดใหม่หรือขอหลักฐานจากสมาชิก ไม่ใช่คำสั่งลองเข้าสู่ระบบจากผู้ใช้
            resumed.poll_now(0, automatic=entry == "startup", for_update=entry == "peer_verification")
            wait_until(lambda: not resumed.active_slots())
        read.assert_called_once()
        assert resumed.repository.get(0).last_error == failed.last_error
        assert len(resumed.observations.page()["events"]) == 1
    finally:
        resumed.stop(wait=True)


@pytest.mark.parametrize("code", ["password_rejected", "factory_credentials_rejected"])
def test_persisted_explicit_rejection_never_retries_for_update(polling, monkeypatch, caplog, code):
    worker, now = polling
    assert poll_result(worker, caplog, manual=True) == "device_read"
    worker.stop(wait=True)
    at = now[0].isoformat()
    warning = Diagnostic(code).report(stage="WEB / Meter", at=at)
    worker.repository.update_runtime(0, status="checking", checked_at=at, error=warning)
    now[0] += timedelta(hours=2)
    resumed = BackgroundPollingCoordinator(
        worker.repository, reader=worker.reader, probe=worker.probe, clock=lambda: now[0]
    )
    monkeypatch.setattr(resumed, "_preferred_total_oid", worker._preferred_total_oid)
    try:
        resumed.poll_now(0, for_update=True)
        wait_until(lambda: not resumed.active_slots())
        assert worker.reader.calls == 1
        assert resumed.repository.get(0).last_error == warning
        assert len(resumed.observations.page()["events"]) == 1
    finally:
        resumed.stop(wait=True)


@pytest.mark.parametrize("new_slot", [0, 1])
def test_auth_hold_does_not_block_another_printer(polling, monkeypatch, caplog, new_slot):
    worker, now = polling
    exc = WebConnectionAuthenticationError("fixture-detail")
    failed, read = fail_after_success(worker, now, monkeypatch, caplog, exc)
    other = DeviceConfig(new_slot, "Other", "192.0.2.11", serial="SERIAL-2")
    worker.repository.replace_all([failed, other] if new_slot else [other])
    probe = worker.probe.read
    monkeypatch.setattr(worker.probe, "read", lambda host: replace(probe(host), serial=other.serial))
    read.side_effect = None
    now[0] += timedelta(minutes=1)
    assert worker._poll_device(other, force_web=False)
    read.assert_called_with(other.host)
    saved = worker.repository.get(new_slot)
    assert saved.last_success_at and not saved.last_error
    if new_slot:
        assert worker.repository.get(0).last_error == failed.last_error


def check_auth_hold_until_admin_success(worker, now, read, caplog):
    prior = worker.repository.get(0)
    attempts = read.call_count
    events = len(worker.observations.page()["events"])
    read.side_effect = None
    # ถึงรอบตามเวลาและพ้นเวลาพักแล้วก็ยังต้องรอให้ผู้ใช้สั่งอ่านอีกครั้ง
    window = ScheduleWindow(
        time(8), time(17), timedelta(minutes=15), snmp_interval=timedelta(minutes=5)
    )
    worker.machine = PollingStateMachine(PollingPolicy(schedule_windows=(window,)))
    now[0] += timedelta(minutes=20)
    poll_result(worker, caplog)
    worker.poll_now(0, automatic=True)
    wait_until(lambda: not worker.active_slots())
    assert read.call_count == attempts
    assert len(worker.observations.page()["events"]) == events
    assert diagnose(worker.repository.get(0).last_error).code == "auth_rejected"
    now[0] += timedelta(minutes=1)
    assert poll_result(worker, caplog, manual=True) == "device_read"
    saved = worker.repository.get(0)
    assert read.call_count == attempts + 1
    assert not saved.last_error and saved.last_success_at != prior.last_success_at
    assert len(worker.observations.page()["events"]) == events + 1


@pytest.mark.parametrize("problem", [TimeoutError, WebConnectionSessionBusyError])
def test_manual_transport_failure_cannot_release_auth_hold(polling, monkeypatch, caplog, problem):
    worker, now = polling
    exc = WebConnectionAuthenticationError("fixture-detail")
    failed, read = fail_after_success(worker, now, monkeypatch, caplog, exc)
    now[0] += timedelta(minutes=5)
    read.side_effect = problem("fixture-detail")
    assert poll_result(worker, caplog, manual=True) == "poll_failed"
    assert read.call_count == 2
    assert worker.repository.get(0).last_success_at == failed.last_success_at
    assert len(worker.observations.page()["events"]) == 1
    check_auth_hold_until_admin_success(worker, now, read, caplog)


def test_public_fallback_preserves_admin_auth_warning(polling, monkeypatch, caplog):
    worker, now = polling
    admin_read = worker.reader.read

    def public_after_rejection(host):
        # จำลองผลจาก meter.py เมื่อ Admin ถูกปฏิเสธและยังอ่านมิเตอร์รวมแบบสาธารณะได้
        exc = WebConnectionAuthenticationError("fixture-detail")
        diagnostic = diagnostic_report(exc, stage="WEB / Administrator fallback", target=host)
        warning = (
            "Administrator session ใช้งานไม่ได้หลังลองเพียงหนึ่งครั้ง; "
            "ใช้ public fallback เพื่อหลีกเลี่ยง lockout\n" + diagnostic
        )
        result = admin_read(host)
        return replace(
            result, counters=result.counters[:1], source="web_connection_public",
            auth_state=WebAuthState.PUBLIC_FALLBACK, warnings=(warning,),
        )

    read = Mock(wraps=admin_read, side_effect=public_after_rejection)
    monkeypatch.setattr(worker.reader, "read", read)
    poll_result(worker, caplog, manual=True)
    read.assert_called_once()
    partial = worker.repository.get(0)
    assert partial.last_total == 101
    assert diagnose(partial.last_error).code == "auth_rejected"
    check_auth_hold_until_admin_success(worker, now, read, caplog)


def test_standby_proof_request_respects_transient_retry_budget(polling, monkeypatch, caplog):
    worker, now = polling
    failed, read = fail_after_success(worker, now, monkeypatch, caplog, TimeoutError("fixture-detail"))
    submit = worker._submit
    def standby(device, *, force_web):
        # บทบาทผู้รับไม่มีสิทธิ์ใช้รอบตามตาราง ต้องเริ่มผ่านคำขอหลักฐานเท่านั้น
        if force_web:
            submit(device, force_web=force_web)
    monkeypatch.setattr(worker, "_submit", standby)

    def request(delay, attempts):
        now[0] += timedelta(minutes=delay)
        worker.poll_now(0, for_update=True)
        wait_until(lambda: not worker.active_slots())
        assert read.call_count == attempts

    request(4, 1)
    request(1, 2)
    request(5, 2)
    request(54, 2)
    assert worker.repository.get(0).last_success_at == failed.last_success_at
    assert len(worker.observations.page()["events"]) == 1
    read.side_effect = None
    request(1, 3)
    assert not worker.repository.get(0).last_error
    assert len(worker.observations.page()["events"]) == 2
