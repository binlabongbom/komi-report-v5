"""Synthetic registration responses only. No Host, device, or Windows vault required."""
import hashlib
import os
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from threading import Event, get_ident
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt6.QtWidgets import QApplication

import database
from services.registration_data_notice import REGISTRATION_NOTICE_VERSION
from services.registration_vault import SessionRegistrationSecretStore, installation_token_reference
from services.v5_2_client import V52ClientResult
from services.v5_2_runtime import V52RuntimeCoordinator
from services.v5_2_runtime_state import V52RuntimeStateRepository


@pytest.mark.parametrize("code,status", [
    ("connection_timeout", None), ("dns_error", None), ("offline", None),
    ("connection_refused", None), ("network_unreachable", None), ("connection_reset", None),
    ("tls_certificate_error", None), ("tls_error", None), ("host_unavailable", 503),
    ("offline", 503), ("rate_limited", 429), ("installation_revoked", 403),
])
def test_only_unreachable_registration_offers_local_mode(registration, code, status):
    _send(registration, replace(_reply(code, retry=True), http_status=status), "register")
    assert registration.can_use_outage() == (status is None and not code.startswith("tls"))
    expected = (False, "revoked") if status == 403 else (True, "registration_pending")
    assert registration.usage_eligibility() == expected


def test_outage_popup(registration, company_phone):
    from ui.setup.wizard import SetupWizardV5

    app = QApplication.instance() or QApplication([])
    runtime = registration
    wizard = SetupWizardV5(legacy_source_paths=[], registration_runtime=runtime)
    dialog = wizard._registration_dialog_ui()
    dialog.open()
    _send(runtime, replace(_reply("connection_timeout", retry=True), http_status=None), "register")
    wizard._registration_in_progress = True
    wizard._poll_registration_result()
    app.processEvents()
    assert wizard.outage_phone.isVisible()
    wizard.outage_phone.setText("000")
    wizard.outage_enter.click()
    assert dialog.isVisible() and not runtime.outage_active()
    wizard.outage_phone.setText(company_phone)
    wizard.outage_enter.click()
    assert not dialog.isVisible()
    assert runtime.usage_eligibility() == (True, "outage_offline")
    assert runtime.snapshot()["mode"] == "offline"
    assert not runtime.processor.run_once()
    runtime.processor.client.send.assert_called_once()
    wizard.close()


@pytest.mark.parametrize("http_status", [503, 403])
def test_setup_continue_for_transient_failure_only(registration, http_status):
    from ui.setup.wizard import SetupWizardV5

    runtime = registration
    wizard = SetupWizardV5(legacy_source_paths=[], registration_runtime=runtime)
    dialog = wizard._registration_dialog_ui()
    dialog.open()
    try:
        failed = _reply("host_unavailable", retry=True) if http_status == 503 else _reply("installation_revoked")
        _send(runtime, failed, "register")
        wizard._registration_in_progress = True
        wizard._poll_registration_result()
        QApplication.processEvents()
        assert wizard.outage_phone.isHidden()
        assert wizard.continue_pending.isVisible() == (http_status == 503)
        if http_status == 503:
            wizard.continue_pending.click()
            assert wizard.result() == wizard.DialogCode.Accepted
            assert runtime.usage_eligibility() == (True, "registration_pending")
            runtime.start()
            _drain(runtime)
            runtime.processor.client.send.assert_called_once()
        else:
            assert dialog.isVisible()
            assert not runtime.usage_eligibility()[0]
    finally:
        dialog.close()
        wizard.close()


def test_phone_offline_settings_retry_without_reset(registration, company_phone):
    from ui.background_read import LatestRead
    from ui.settings.fleet import PageFleetSettings

    initial = _attempt_registration(registration, company_phone, True)
    registration.start()
    registration.processor.client.send.return_value = _reply(token="approved")
    page = PageFleetSettings(registration_runtime=registration)
    try:
        page._display_registration(registration.snapshot())
        assert not page.registration_retry_button.isHidden()
        assert page.registration_retry_button.isEnabled()
        assert page.registration_section.emergency_button.isHidden()
        assert not page.registration_privacy_button.isHidden()
        page.registration_retry_button.click()
        _drain(registration)
        assert registration.processor.client.send.call_count == 2
        assert registration.processor.client.send.call_args.args[0].idempotency_key == initial.idempotency_key
        assert registration.usage_eligibility() == (True, "registered")
        page._display_registration(registration.snapshot())
        assert page.registration_retry_button.isHidden()
    finally:
        for reader in page.findChildren(LatestRead):
            reader.shutdown()
        page.close()
        page.deleteLater()
        QApplication.processEvents()


NOW = datetime(2026, 12, 12, tzinfo=UTC)
INSTALLATION = "dddddddd-1111-4555-8888-123456789abc"


@pytest.fixture
def company_phone(monkeypatch):
    import services.v5_2_runtime as service

    number = os.environ.get("KOMI_TEST_PHONE", "012345678")
    if "KOMI_TEST_PHONE" not in os.environ:
        monkeypatch.setattr(service, "_PHONE_DIGEST", hashlib.sha256(number.encode()).hexdigest())
    return number


def _inventory(serial):
    return [{"serial_number": serial, "model": "Demo", "device_slot": 1, "selected": True}]


def _configure(state, serial="A", installation=INSTALLATION):
    state.configure(
        "online", "Demo", installation, "2026-12-12", REGISTRATION_NOTICE_VERSION,
        NOW.isoformat(), registration_devices=_inventory(serial), now=NOW,
    )


def _reply(code="", *, token="", retry=False):
    return V52ClientResult(
        success=not code, http_status=200 if not code else 503 if retry else 403,
        error_code=code, retryable=retry, retry_after_seconds=None, installation_token=token,
        next_status_after_seconds=21600, next_meter_after_seconds=21600,
    )


@pytest.fixture
def registration(tmp_path):
    app = QApplication.instance() or QApplication([])
    original = database.get_db_path()
    database.set_db_path(tmp_path / "isolated.db")
    try:
        database.init_db()
        state = V52RuntimeStateRepository()
        _configure(state)
        devices = Mock()
        devices.list.return_value = [SimpleNamespace(slot=0, serial="A", model="Demo", last_total=5)]
        runtime = V52RuntimeCoordinator(
            Mock(), state_repository=state, device_repository=devices,
            vault=SessionRegistrationSecretStore(), clock=lambda: NOW, random_unit=lambda: 0.5,
        )
        try:
            yield runtime
        finally:
            runtime.stop(wait=True)
            app.processEvents()
    finally:
        database.set_db_path(original)


def _send(runtime, reply, kind):
    send = runtime.processor.client.send
    send.return_value = reply
    assert runtime.processor.run_once()
    assert send.call_args.args[0].event_type == kind


@contextmanager
def _restart(previous, reply):
    """Reopen the same database and local vault with an independent worker."""
    client = Mock()
    client.send.return_value = reply
    runtime = V52RuntimeCoordinator(
        client, vault=previous.vault, device_repository=previous.device_repository,
        clock=lambda: NOW, random_unit=lambda: 0.5,
    )
    try:
        yield runtime
    finally:
        runtime.stop(wait=True)
        QApplication.processEvents()


def _drain(runtime):
    # Wait for the worker and its completion callback, then deliver the Qt signal.
    runtime.executor.submit(lambda: None).result(timeout=10)
    QApplication.processEvents()
    if runtime._future is not None:
        runtime._future.result(timeout=10)


def _attempt_registration(registration, company_phone, phone_mode):
    _send(registration, replace(_reply("connection_timeout", retry=True), http_status=None), "register")
    initial = registration.processor.client.send.call_args.args[0]
    if phone_mode:
        assert registration.activate_outage(company_phone) == "outage_offline"
    return initial


@pytest.mark.parametrize("phone_mode", [False, True], ids=["online-pending", "phone-outage"])
def test_setup_then_one_background_retry_per_launch(registration, company_phone, phone_mode):
    original = _attempt_registration(registration, company_phone, phone_mode)
    pending = (True, "outage_offline" if phone_mode else "registration_pending")
    assert registration.usage_eligibility() == pending
    registration.start()  # first launch already attempted in the wizard
    _drain(registration)
    registration.processor.client.send.assert_called_once()
    registration.stop(wait=True)

    # Keep time fixed so the queued backoff has not expired on either launch.
    ui_thread = get_ident()
    entered, release = Event(), Event()

    def slow_host(*_args, **_kwargs):
        assert get_ident() != ui_thread
        entered.set()
        assert release.wait(timeout=10)
        return _reply("host_unavailable", retry=True)

    with _restart(registration, None) as failed:
        failed.processor.client.send.side_effect = slow_host
        signals = []
        failed.status_changed.connect(signals.append)
        try:
            failed.start()
            assert signals  # local reads need not wait for the Host
            assert entered.wait(timeout=10)
            assert failed.usage_eligibility() == pending
            failed.start()
        finally:
            release.set()
        _drain(failed)
        failed.start()
        _drain(failed)
        failed.processor.client.send.assert_called_once()
        assert failed.processor.client.send.call_args.args[0].idempotency_key == original.idempotency_key
        assert failed.usage_eligibility() == pending
        assert failed.outbox.active_count("meter") == 0
        assert failed.outbox.active_count("status") == 0

    with _restart(registration, _reply(token="approved")) as recovered:
        recovered.start()
        _drain(recovered)
        recovered.processor.client.send.assert_called_once()
        sent = recovered.processor.client.send.call_args.args[0]
        assert sent.event_type == "register"
        assert sent.idempotency_key == original.idempotency_key
        assert sent.payload == original.payload
        assert sent.payload["installation_id"] == INSTALLATION
        assert recovered.outbox.active_count("register") == 0
        assert recovered.snapshot()["mode"] == "online"
        assert recovered.usage_eligibility() == (True, "registered")
        assert recovered.timer.isActive()

    with _restart(registration, _reply()) as approved:
        approved.start()
        _drain(approved)
        approved.processor.client.send.assert_called_once()
        assert approved.processor.client.send.call_args.args[0].event_type == "status"
        assert approved.processor.client.send.call_args.kwargs["installation_token"] == "approved"


def test_r9_cancelled_registration_reused_on_upgrade(registration, company_phone):
    original = _attempt_registration(registration, company_phone, True)
    state = registration.state_repository.internal()
    legacy_binding = (INSTALLATION, "Demo", state["registration_inventory_json"])
    registration.vault.save(
        f"komi-report-v5:emergency:outage:{INSTALLATION}",
        hashlib.sha256(repr(legacy_binding).encode()).hexdigest(),
    )
    registration.outbox.cancel_unsent(now=NOW)  # R9 closed the queue on entering offline mode.
    assert registration.outbox.active_count("register") == 0
    with _restart(registration, _reply(token="approved")) as upgraded:
        upgraded.start()
        _drain(upgraded)
        upgraded.processor.client.send.assert_called_once()
        sent = upgraded.processor.client.send.call_args.args[0]
        assert sent.idempotency_key == original.idempotency_key
        assert sent.payload == original.payload
        assert upgraded.usage_eligibility() == (True, "registered")


def test_interrupted_launch_recovers_only_the_existing_request(registration):
    # Simulate a process exit after sending, before acknowledging the response.
    assert registration.processor.prepare_due() == 1
    interrupted = registration.outbox.claim_due(now=NOW)
    assert interrupted.event_type == "register"
    with _restart(registration, _reply(token="approved")) as recovered:
        recovered.start()
        _drain(recovered)
        recovered.processor.client.send.assert_called_once()
        sent = recovered.processor.client.send.call_args.args[0]
        assert sent.operation_id == interrupted.operation_id
        assert sent.idempotency_key == interrupted.idempotency_key
        assert recovered.outbox.active_count("register") == 0
        assert recovered.usage_eligibility() == (True, "registered")


def test_outage_replacement_cannot_replay_previous_inventory(registration, company_phone):
    initial = _attempt_registration(registration, company_phone, True)
    registration.state_repository.update_registration_devices(_inventory("B"), now=NOW)
    assert not registration.usage_eligibility()[0]
    with _restart(registration, _reply(token="approved")) as updated:
        updated.start()
        _drain(updated)
        updated.processor.client.send.assert_called_once()
        sent = updated.processor.client.send.call_args.args[0]
        assert sent.payload["installation_id"] == INSTALLATION
        assert sent.payload["device_inventory"]["devices"] == _inventory("B")
        assert sent.idempotency_key != initial.idempotency_key
        assert updated.usage_eligibility() == (True, "registered")


@pytest.mark.parametrize("phone_mode", [False, True])
def test_launch_denial_stops_future_registration(registration, company_phone, phone_mode):
    _attempt_registration(registration, company_phone, phone_mode)
    with _restart(registration, _reply("installation_revoked")) as denied:
        denied.start()
        _drain(denied)
        denied.processor.client.send.assert_called_once()
        assert denied.usage_eligibility() == (False, "revoked")
        assert not denied.can_use_outage()
    with _restart(registration, _reply(token="unused")) as blocked:
        blocked.start()
        _drain(blocked)
        blocked.processor.client.send.assert_not_called()
        assert not blocked.usage_eligibility()[0]


@pytest.mark.parametrize("mode,version", [
    ("offline", REGISTRATION_NOTICE_VERSION), ("online", ""), ("online", "obsolete"),
])
def test_launch_respects_offline_and_current_notice(registration, mode, version):
    _send(registration, _reply("host_unavailable", retry=True), "register")
    registration.state_repository.configure(
        mode, "Demo", INSTALLATION, "2026-12-12", version,
        NOW.isoformat() if version else "", registration_devices=_inventory("A"), now=NOW,
    )
    with _restart(registration, _reply(token="unused")) as blocked:
        blocked.start()
        _drain(blocked)
        blocked.processor.client.send.assert_not_called()
        assert not blocked.usage_eligibility()[0]


@pytest.mark.parametrize("denial", ["deactivated", "revoked"])
def test_denial_survives_outage_restart_and_mode_changes_until_status_confirms(registration, denial):
    runtime = registration
    state = runtime.state_repository
    _send(runtime, _reply(token="demo"), "register")
    _send(runtime, _reply("installation_" + denial), "status")
    _send(runtime, _reply("offline", retry=True), "status")
    _configure(state)
    state.set_mode("offline", now=NOW)
    state.set_mode("online", now=NOW)
    assert not state.mark_registration_succeeded(_inventory("A"), now=NOW)
    assert V52RuntimeStateRepository().usage_eligibility(now=NOW) == (False, denial)
    assert runtime.snapshot()["status"] == denial
    assert runtime.outbox.active_count("meter") == 0
    runtime.outbox.make_due("status", now=NOW)
    assert runtime.outbox.claim_due(now=NOW).event_type == "status"
    runtime.processor.recover_after_restart()
    _send(runtime, _reply(), "status")
    assert runtime.usage_eligibility() == (True, "registered")
    _send(runtime, _reply(), "meter")


def test_approved_outage_allows_local_usage_but_missing_token_does_not(registration):
    runtime = registration
    _send(runtime, _reply(token="demo"), "register")
    _send(runtime, _reply("offline", retry=True), "status")
    assert runtime.usage_eligibility() == (True, "registered")
    assert runtime.snapshot()["status"] == "retrying"
    runtime.state_repository.mark_status("registered", now=NOW)
    runtime.vault.delete(installation_token_reference(INSTALLATION))
    assert runtime.snapshot()["status"] != "registered"
    assert runtime.usage_eligibility() == (False, "installation_token_unavailable")


def test_replacement_during_retry_requires_new_inventory_approval(registration):
    runtime = registration
    state = runtime.state_repository
    _send(runtime, _reply(token="demo"), "register")
    state.update_registration_devices(_inventory("B"), now=NOW)
    assert runtime.snapshot()["status"] != "registered"
    _send(runtime, _reply("offline", retry=True), "register")
    assert runtime.snapshot()["status"] == "retrying"
    assert not runtime.usage_eligibility()[0]
    state.update_registration_devices(_inventory("C"), now=NOW)
    _send(runtime, _reply(), "register")
    sent = runtime.processor.client.send.call_args.args[0]
    assert sent.payload["device_inventory"]["devices"] == _inventory("C")
    assert runtime.usage_eligibility()[0]


def test_inventory_changed_while_host_was_confirming_is_not_approved(registration):
    runtime = registration
    state = runtime.state_repository

    def change_inventory(operation, **_kwargs):
        assert operation.payload["device_inventory"]["devices"] == _inventory("A")
        state.update_registration_devices(_inventory("B"), now=NOW)
        return _reply(token="demo")

    runtime.processor.client.send.side_effect = change_inventory
    assert runtime.processor.run_once()
    assert runtime.snapshot()["status"] != "registered"
    assert not runtime.usage_eligibility()[0]
    runtime.processor.client.send.side_effect = None
    _send(runtime, _reply(), "register")
    assert runtime.usage_eligibility()[0]


def test_status_for_old_installation_cannot_restore_new_installation(registration):
    runtime = registration
    state = runtime.state_repository
    _send(runtime, _reply(token="demo"), "register")
    _send(runtime, _reply("installation_deactivated"), "status")
    new_id = "dddddddd-1111-4555-8888-123456789def"

    def change_installation(*_args, **_kwargs):
        _configure(state, installation=new_id)
        state.mark_status("revoked", now=NOW)
        return _reply(token="rotated")

    runtime.processor.client.send.side_effect = change_installation
    assert runtime.processor.run_once()
    assert runtime.snapshot()["status"] == "revoked"
    assert runtime.vault.load(installation_token_reference(new_id)) is None
    assert not runtime.usage_eligibility()[0]


def test_denial_on_registration_overrides_retry_and_stale_token(registration):
    runtime = registration
    _send(runtime, _reply(token="demo"), "register")
    runtime.state_repository.update_registration_devices(_inventory("B"), now=NOW)
    _send(runtime, _reply("installation_revoked", retry=True), "register")
    assert runtime.usage_eligibility() == (False, "revoked")
    _send(runtime, _reply(), "status")
    assert runtime.snapshot()["status"] != "registered"
    assert not runtime.usage_eligibility()[0]
    _send(runtime, _reply(), "register")
    assert runtime.usage_eligibility()[0]
