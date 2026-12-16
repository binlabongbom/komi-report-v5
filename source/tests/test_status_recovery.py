"""ทดสอบการตรวจสิทธิ์ซ้ำผ่านตัวรับส่งจำลอง โดยไม่แตะ Host หรือคลังบัญชีจริง"""

import json
from datetime import timedelta
from secrets import token_urlsafe

import pytest
from PyQt6.QtWidgets import QApplication
from test_registration_lifecycle import NOW, _configure, _drain

from services.device_config import DeviceConfig, DeviceConfigRepository
from services.registration_vault import SessionRegistrationSecretStore
from services.v5_2_client import V52ContractClient, V52RuntimeConfig, V52TransportResponse
from services.v5_2_contract import SCHEMA_VERSION
from services.v5_2_runtime import V52RuntimeCoordinator
from services.v5_2_runtime_state import V52RuntimeStateRepository


class Host:
    def __init__(self):
        self.calls = []
        self.request_keys = []
        self.reply = None

    def request(self, *, url, headers, body, timeout):
        request = json.loads(body)
        kind = url.rsplit("/", 1)[1]
        self.calls.append(kind)
        self.request_keys.append(headers["Idempotency-Key"])
        if kind == "register":
            assert "Authorization" not in headers
        else:
            assert headers["Authorization"].startswith("Bearer ")
        if self.reply is not None:
            status, payload = self.reply
        else:
            status = 200
            payload = dict(
                schema_version=SCHEMA_VERSION,
                installation_id=request["installation_id"],
                next_status_after_seconds=21600,
            )
            if kind == "register":
                payload.update(
                    registration_status="registered",
                    registered_at=NOW.isoformat(),
                    installation_token=token_urlsafe(),
                    token_type="Bearer",
                    expires_in=86400,
                    next_meter_after_seconds=21600,
                )
            else:
                assert kind == "status"
                payload.update(received_at=NOW.isoformat())
        return V52TransportResponse(status, {}, json.dumps(payload).encode())


@pytest.fixture
def configured():
    host = Host()
    devices = DeviceConfigRepository()
    devices.replace_all([DeviceConfig(0, "Demo", "192.0.2.1", model="Demo", serial="A", last_total=5)])
    state = V52RuntimeStateRepository()
    _configure(state)
    runtime = V52RuntimeCoordinator(
        V52ContractClient(V52RuntimeConfig("http://127.0.0.1", "local"), transport=host),
        state_repository=state,
        device_repository=devices,
        vault=SessionRegistrationSecretStore(),
        clock=lambda: NOW,
        random_unit=lambda: 0.5,
    )
    try:
        yield runtime, host
    finally:
        runtime.stop(wait=True)
        QApplication.processEvents()


@pytest.fixture
def active(configured):
    runtime, host = configured
    runtime.start()
    _drain(runtime)
    assert host.calls == ["register"]
    assert runtime.usage_eligibility() == (True, "registered")
    return runtime, host


def test_first_setup_retries_same_registration_from_wizard(configured):
    from PyQt6.QtTest import QTest

    from ui.setup.wizard import SetupWizardV5

    runtime, host = configured
    wizard = SetupWizardV5(legacy_source_paths=[], registration_runtime=runtime)
    try:
        # เริ่มหลังบันทึกรายการเครื่องพิมพ์จำลองและยอมรับประกาศข้อมูลแล้ว
        host.reply = 503, {}
        wizard._start_online_registration()
        _drain(runtime)
        for _ in range(100):
            if wizard.registration_retry_button.isVisible():
                break
            QTest.qWait(20)
        assert wizard.registration_retry_button.isVisible()
        assert host.calls == ["register"]
        host.reply = None
        wizard.registration_retry_button.click()
        _drain(runtime)
        for _ in range(100):
            if not wizard._registration_dialog.isVisible():
                break
            QTest.qWait(20)
        assert wizard.result() == wizard.DialogCode.Accepted
        assert host.calls == ["register", "register"]
        assert host.request_keys[0] == host.request_keys[1]
        assert runtime.usage_eligibility() == (True, "registered")
    finally:
        wizard.close()
        wizard.deleteLater()
        QApplication.processEvents()


@pytest.mark.parametrize(
    ("http", "payload", "code"),
    [
        (401, {"error": {"code": "private_host_text"}}, "status_auth_required"),
        (403, {}, "status_forbidden"),
        (422, {"error": {"code": "private_host_text"}}, "status_validation_error"),
        (400, {}, "status_bad_request"),
        (409, {}, "status_http_error"),
        (200, {}, "status_response_invalid"),
        (
            200,
            {
                "schema_version": SCHEMA_VERSION,
                "installation_id": "other",
                "next_status_after_seconds": 21600,
                "received_at": NOW.isoformat(),
            },
            "status_response_invalid",
        ),
    ],
)
def test_new_install_rejected_status_stops_meter_and_holds_until_confirmed(active, http, payload, code):
    runtime, host = active
    host.reply = http, payload
    runtime.tick()
    _drain(runtime)
    assert host.calls == ["register", "status"]
    assert runtime.snapshot()["support_code"] == code
    assert "private_host_text" not in json.dumps(runtime.snapshot())
    assert not runtime.usage_eligibility()[0]
    assert runtime.outbox.active_count("meter") == 0
    runtime.tick()
    _drain(runtime)
    assert host.calls == ["register", "status"]
    # การขาดการติดต่อระหว่างตรวจซ้ำ ต้องไม่ทำให้สิทธิ์ที่ถูกพักกลับมาเอง
    host.reply = 503, {}
    runtime.retry_now()
    _drain(runtime)
    assert host.calls[-1] == "status" and len(host.calls) == 3
    assert not runtime.usage_eligibility()[0]
    host.reply = None
    runtime.retry_now()
    _drain(runtime)
    assert host.calls == ["register", "status", "status", "status"]
    assert runtime.usage_eligibility() == (True, "registered")


def test_old_terminal_status_with_future_schedule_can_retry_from_settings(active):
    from PyQt6.QtTest import QTest

    from ui.background_read import LatestRead
    from ui.settings.page import PageSettingsV5

    runtime, host = active
    state = runtime.state_repository
    for kind in ("status", "meter"):
        state.set_schedule(kind, (NOW + timedelta(hours=6)).isoformat(), now=NOW)
    state.mark_status("needs_review", error_code="contract_invalid", now=NOW)
    assert not runtime.usage_eligibility()[0]
    settings = PageSettingsV5(None, registration_runtime=runtime)
    page = settings.fleet_content

    def wait_for_summary(text):
        # ใช้ตัวอ่านเบื้องหลังและรอบอัปเดตจริงของหน้าตั้งค่า
        for _ in range(250):
            if text in page.registration_summary.text():
                return
            QTest.qWait(20)
        assert text in page.registration_summary.text()

    try:
        settings.resize(1100, 800)
        settings.show()
        assert settings.section_tabs.currentIndex() == 0
        wait_for_summary("ต้องตรวจสอบ")
        assert page.registration_retry_button.isVisible()
        assert page.registration_retry_button.isEnabled()
        host.reply = 401, {"error": {"code": "private_host_text"}}
        page.registration_retry_button.click()
        _drain(runtime)
        assert host.calls == ["register", "status"]
        wait_for_summary("401")
        assert "private_host_text" not in page.registration_summary.text()
        assert "ส่งครั้งล่าสุด" in page.registration_summary.text()
        assert not runtime.usage_eligibility()[0]
        host.reply = None
        page.registration_retry_button.click()
        _drain(runtime)
        wait_for_summary("ลงทะเบียนแล้ว")
        assert host.calls == ["register", "status", "status"]
        assert runtime.usage_eligibility() == (True, "registered")
        assert page.registration_retry_button.isHidden()
    finally:
        settings.close()
        for reader in settings.findChildren(LatestRead):
            reader.shutdown()
        settings.deleteLater()
        QApplication.processEvents()


def test_interrupted_status_can_be_retried_without_exposing_worker_exception(active, monkeypatch):
    runtime, host = active

    def fail(**kwargs):
        raise RuntimeError("private_fixture_error")

    with monkeypatch.context() as patch:
        patch.setattr(host, "request", fail)
        runtime.tick()
        with pytest.raises(RuntimeError, match="private_fixture_error"):
            _drain(runtime)
    assert runtime.snapshot()["support_code"] == "registration_worker_error"
    assert "private_fixture_error" not in json.dumps(runtime.snapshot())
    assert not runtime.usage_eligibility()[0]
    assert runtime.outbox.pending_count("status") == 1
    runtime.retry_now()
    _drain(runtime)
    assert host.calls == ["register", "status"]
    assert runtime.usage_eligibility() == (True, "registered")


def test_no_client_cannot_clear_review_by_queueing_a_probe(active, monkeypatch):
    runtime, host = active
    runtime.state_repository.mark_status("needs_review", error_code="contract_invalid", now=NOW)
    with monkeypatch.context() as patch:
        patch.setattr(runtime.processor, "client", None)
        runtime.retry_now()
        _drain(runtime)
        assert host.calls == ["register"]
        assert not runtime.usage_eligibility()[0]
        assert runtime.snapshot()["status"] == "needs_review"
        assert runtime.snapshot()["support_code"] == "client_not_configured"
    runtime.retry_now()
    _drain(runtime)
    assert host.calls == ["register", "status"]
    assert runtime.usage_eligibility() == (True, "registered")


def test_status_denial_is_not_a_request_to_register_again(active):
    runtime, host = active
    host.reply = 403, {"error": {"code": "installation_revoked"}}
    runtime.tick()
    _drain(runtime)
    assert runtime.usage_eligibility() == (False, "revoked")
    assert runtime.outbox.active_count("meter") == 0
    assert host.calls == ["register", "status"]


@pytest.mark.parametrize("reply", [None, (401, {"error": {"code": "unrecognized"}})])
def test_reopen_upgraded_database_rechecks_status_before_stale_meter(active, reply):
    previous, host = active
    # จำลองคิวรุ่นเดิมที่จบ status ไปแล้ว แต่ยังมี meter รอส่ง
    previous.processor.prepare_due()
    old = previous.outbox.claim_due(now=NOW)
    assert old.event_type == "status"
    previous.outbox.complete_terminal(old, error_code="contract_invalid", now=NOW)
    previous.state_repository.mark_status("needs_review", error_code="contract_invalid", now=NOW)
    assert previous.outbox.active_count("meter") == 1
    previous.stop(wait=True)
    host.reply = reply
    runtime = V52RuntimeCoordinator(
        previous.processor.client,
        vault=previous.vault,
        device_repository=previous.device_repository,
        clock=lambda: NOW,
        random_unit=lambda: 0.5,
    )
    try:
        assert not runtime.usage_eligibility()[0]
        runtime.start()
        _drain(runtime)
        assert host.calls == ["register", "status"]
        assert runtime.outbox.active_count("meter") == 0
        assert runtime.usage_eligibility()[0] is (reply is None)
        if reply is not None:
            assert runtime.snapshot()["support_code"] == "status_auth_required"
            runtime.tick()
            _drain(runtime)
            assert host.calls == ["register", "status"]
    finally:
        runtime.stop(wait=True)
        QApplication.processEvents()


def test_network_outage_after_rejection_observes_backoff_without_restoring_access(active):
    runtime, host = active
    host.reply = 403, {}
    runtime.tick()
    _drain(runtime)
    host.reply = 503, {}
    runtime.retry_now()
    _drain(runtime)
    runtime.tick()
    _drain(runtime)
    assert host.calls == ["register", "status", "status"]
    assert runtime.outbox.active_count("status") == 1
    assert not runtime.usage_eligibility()[0]
    host.reply = None
    runtime.processor.clock = lambda: NOW + timedelta(days=1)
    runtime.tick()
    _drain(runtime)
    assert host.calls == ["register", "status", "status", "status"]
    assert runtime.usage_eligibility() == (True, "registered")
