"""Synthetic codes only; no customer code/verifier enters source or logs."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import json
import secrets
from threading import Event
from time import monotonic

import pytest
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QLineEdit

import database
from komi_snmp_profiler.credential_store import CredentialStoreError
from services import emergency_activation as emergency
from services.registration_vault import SessionRegistrationSecretStore
from services.v5_2_runtime import V52RuntimeCoordinator
from test_v5_2_runtime import _configured, FakeClient, _failure, INSTALLATION_ID


@pytest.fixture(scope='module')
def private_fixture():
    code = secrets.token_urlsafe(24)
    return code, emergency.create_policy(code)


@pytest.fixture
def runtime(private_fixture, monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    code, policy = private_fixture
    policy_file = tmp_path / 'emergency-policy.json'
    policy_file.write_text(json.dumps(policy))
    monkeypatch.setattr(emergency, 'policy_path', lambda: policy_file)
    state = _configured()
    vault = SessionRegistrationSecretStore()
    client = FakeClient([])
    coordinator = V52RuntimeCoordinator(client, state_repository=state, vault=vault)
    try:
        yield coordinator, vault, client, code
    finally:
        coordinator.stop(wait=True)
        app.processEvents()


def test_wrong_code_and_missing_policy_do_not_create_entitlement(private_fixture):
    code, policy = private_fixture
    vault = SessionRegistrationSecretStore()
    activation = emergency.EmergencyActivation(vault, policy_loader=lambda: policy)
    with pytest.raises(emergency.EmergencyActivationError, match='activation_rejected'):
        activation.activate('synthetic-installation', code + '-wrong')
    assert not vault._values
    def unavailable():
        raise emergency.EmergencyActivationError('activation_unavailable')
    with pytest.raises(emergency.EmergencyActivationError):
        emergency.EmergencyActivation(vault, policy_loader=unavailable).activate('synthetic-installation', code)
    assert not vault._values


def test_permanent_receipt_is_installation_bound_and_contains_no_entered_code(private_fixture):
    code, policy = private_fixture
    vault = SessionRegistrationSecretStore()
    activation = emergency.EmergencyActivation(vault, policy_loader=lambda: policy)
    activation.activate('synthetic-A', code)
    assert activation.active('synthetic-A')
    assert not activation.active('synthetic-B')
    assert code not in json.dumps(vault._values) + json.dumps(policy)
    first = dict(vault._values)
    for suffix in (':key', ':receipt'):
        vault.save('komi-report-v5:emergency:synthetic-B' + suffix,
                   vault.load('komi-report-v5:emergency:synthetic-A' + suffix))
    assert not activation.active('synthetic-B')
    # A future build can change/remove its verifier without revoking an already
    # valid, permanent local receipt. No expiry date is part of the proof.
    def forbidden():
        pytest.fail('active installation must not ask for verification again')
    reopened = emergency.EmergencyActivation(vault, policy_loader=forbidden)
    reopened.activate('synthetic-A', '')
    assert reopened.active('synthetic-A')
    assert all(vault.load(key) == value for key, value in first.items())


def test_partial_vault_write_is_rolled_back(private_fixture):
    code, policy = private_fixture
    class FailingVault(SessionRegistrationSecretStore):
        def save(self, reference, value):
            if reference.endswith(':receipt'):
                raise CredentialStoreError('synthetic unavailable')
            super().save(reference, value)
    vault = FailingVault()
    with pytest.raises(emergency.EmergencyActivationError):
        emergency.EmergencyActivation(vault, policy_loader=lambda: policy).activate('synthetic-A', code)
    assert not vault._values


def test_settings_flag_and_mode_do_not_bypass_verification(runtime):
    coordinator, _, _, _ = runtime
    database.set_cfg('emergency_active', '1')
    coordinator.state_repository.set_mode('offline')
    assert coordinator.usage_eligibility()[0] is False
    assert not coordinator.emergency_active()


def test_runtime_remains_offline_after_restart_clock_change_and_state_drift(runtime):
    coordinator, vault, client, code = runtime
    coordinator.activate_emergency(code)
    assert coordinator.usage_eligibility() == (True, 'emergency_offline')
    assert coordinator.snapshot()['emergency_active'] is True
    assert coordinator.snapshot()['status'] == 'emergency_offline'
    coordinator.stop(wait=True)
    restarted = V52RuntimeCoordinator(client, vault=vault, clock=lambda: datetime(2055, 1, 1, tzinfo=UTC))
    try:
        restarted.start()
        assert restarted.usage_eligibility() == (True, 'emergency_offline')
        assert not restarted.timer.isActive()
        with pytest.raises(ValueError):
            restarted.set_mode('online')
        # A stale settings writer cannot cause queued Host traffic to escape.
        restarted.state_repository.set_mode('online')
        assert restarted.processor.prepare_due(force_recovery=True) == 0
        assert restarted.processor.run_once(force_recovery=True) is False
        assert restarted.state_repository.internal()['mode'] == 'offline'
        assert not client.operations
    finally:
        restarted.stop(wait=True)


def test_activation_waits_for_inflight_send_then_cancels_future_host_work(runtime):
    coordinator, _, _, code = runtime
    started, release = Event(), Event()
    class BlockingClient:
        def __init__(self):
            self.calls = 0
        def send(self, operation, **kwargs):
            self.calls += 1
            started.set()
            assert release.wait(5)
            return _failure(retryable=True, code='offline')
    client = BlockingClient()
    coordinator.processor.client = client
    with ThreadPoolExecutor(max_workers=2) as pool:
        sending = pool.submit(coordinator.processor.run_once)
        assert started.wait(3)
        activating = pool.submit(coordinator.activate_emergency, code)
        QTest.qWait(50)
        assert not activating.done()
        release.set()
        sending.result(timeout=5)
        activating.result(timeout=5)
    assert coordinator.usage_eligibility() == (True, 'emergency_offline')
    coordinator.processor.run_once(force_recovery=True)
    assert client.calls == 1


def wait_for(condition, timeout=8):
    end = monotonic() + timeout
    while not condition() and monotonic() < end:
        QTest.qWait(20)
    assert condition()


def test_real_masked_dialog_activates_and_clears_input_on_worker(runtime):
    from ui.emergency_dialog import EmergencyDialog
    coordinator, _, client, code = runtime
    dialog = EmergencyDialog(coordinator)
    dialog.open()
    assert dialog.code.echoMode() == QLineEdit.EchoMode.Password
    dialog.code.setText(code)
    dialog.activate_button.click()
    assert dialog.code.text() == ''
    wait_for(lambda: dialog.thread is None)
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert coordinator.usage_eligibility() == (True, 'emergency_offline')
    assert code not in dialog.status.text() and not client.operations
    dialog.close()


def test_online_failure_button_completes_setup_with_verified_emergency_code(runtime):
    from ui.setup.wizard import SetupWizardV5
    coordinator, _, client, code = runtime
    wizard = SetupWizardV5(registration_runtime=coordinator)
    wizard._registration_dialog_ui().open()
    wizard._show_registration_failure('offline')
    assert wizard.registration_offline_button.isVisible()
    assert wizard.registration_offline_button.text() == 'โหมดฉุกเฉิน'
    wizard.registration_offline_button.click()
    dialog = wizard._emergency_dialog
    dialog.code.setText(code)
    dialog.activate_button.click()
    wait_for(lambda: dialog.thread is None)
    assert wizard.result() == QDialog.DialogCode.Accepted
    assert database.get_cfg('v52_registration_mode') == 'offline'
    assert coordinator.usage_eligibility() == (True, 'emergency_offline')
    assert not client.operations
    wizard.close()


def test_packager_stages_only_private_verifier_and_names_one_unified_installer(private_fixture, tmp_path, monkeypatch):
    from tools import build_windows_rc as builder
    code, policy = private_fixture
    private_file = tmp_path / 'emergency-policy.json'
    private_file.write_text(json.dumps(policy))
    payload = tmp_path / 'payload'
    staged = builder.copy_emergency_policy(private_file, payload)
    assert json.loads(staged.read_text()) == policy
    assert code not in staged.read_text()
    private_file.write_text(json.dumps({'code': code}))
    with pytest.raises(builder.ReleaseContractError):
        builder.copy_emergency_policy(private_file, payload)
    output = tmp_path / 'out'
    output.mkdir()
    calls = []
    def compile_fake(arguments, **kwargs):
        calls.append(arguments)
        (output / builder.CUSTOMER_INSTALLER_NAME.replace('_Online_', '_Unified_')).write_bytes(b'synthetic')
    monkeypatch.setattr(builder.subprocess, 'run', compile_fake)
    result = builder.compile_installer(payload_root=payload, output_root=output,
        source_commit='a' * 40, iscc=tmp_path / 'ISCC.exe', customer_release=True, unified=True)
    assert result.name.endswith('_Unified_Installer.exe')
    assert len(calls) == 1 and any('Online + Emergency mode' in arg for arg in calls[0])
    assert not list(output.glob('*Offline*')) and not list(output.glob('*Online*'))


def test_wrong_code_dialog_stays_closed_and_leaks_no_entered_text(runtime):
    from ui.emergency_dialog import EmergencyDialog
    coordinator, _, _, code = runtime
    dialog = EmergencyDialog(coordinator)
    dialog.open()
    entered = code + '-wrong'
    dialog.code.setText(entered)
    dialog.activate_button.click()
    wait_for(lambda: dialog.thread is None)
    assert dialog.result() == QDialog.DialogCode.Rejected and dialog.isVisible()
    assert not coordinator.emergency_active()
    assert dialog.code.text() == '' and entered not in dialog.status.text()
    dialog.reject()


def test_settings_has_emergency_button_and_keeps_it_visible_after_activation(runtime, monkeypatch, tmp_path):
    from ui.settings import fleet
    from test_settings_v5 import _WebServiceDouble
    coordinator, _, _, code = runtime
    monkeypatch.setattr(fleet, 'web_service_manager', lambda: _WebServiceDouble(tmp_path))
    page = fleet.PageFleetSettings(registration_runtime=coordinator)
    page.show()
    QApplication.processEvents()
    button = page.registration_section.emergency_button
    try:
        assert button.isVisible() and button.isEnabled()
        button.click()
        dialog = page._emergency_dialog
        dialog.code.setText(code)
        dialog.activate_button.click()
        wait_for(lambda: dialog.thread is None)
        page._refresh_registration_status()
        assert button.isVisible() and not button.isEnabled()
        assert 'โหมดฉุกเฉิน' in page.registration_summary.text()
    finally:
        page._web_status_timer.stop()
        page.close()


def test_activation_changes_no_schema_and_stores_no_code_in_database(runtime):
    from contextlib import closing
    import sqlite3
    coordinator, _, _, code = runtime
    def schema():
        with closing(sqlite3.connect(database.get_db_path())) as connection:
            return (connection.execute('PRAGMA user_version').fetchone(),
                    connection.execute('SELECT type,name,sql FROM sqlite_master ORDER BY type,name').fetchall())
    before = schema()
    coordinator.activate_emergency(code)
    assert schema() == before
    with closing(sqlite3.connect(database.get_db_path())) as connection:
        assert code not in '\n'.join(connection.iterdump())
