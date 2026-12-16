"""Exercise Setup with local test doubles only."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QCheckBox, QDialog, QLabel, QLineEdit, QPlainTextEdit

import database
from komi_snmp_profiler.connectors import WebConnectionAuthenticationError, WebCounterCollection
from komi_snmp_profiler.credential_store import AdminCredential, SessionCredentialStore
from komi_snmp_profiler.models import WebAuthState, WebCounterValue
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.support_diagnostics import diagnostic_report, safe_text
from ui.setup import workers
from ui.setup.wizard import SetupWizardV5


def test_setup_access_guidance_survives_redaction():
    for code in ("admin_required", "credentials_missing", "password_rejected", "auth_rejected"):
        error = WebConnectionAuthenticationError("password=example-secret", diagnostic_code=code)
        report = safe_text(diagnostic_report(error, stage="WEB / Setup"))
        assert "example-secret" not in report
        action = report.splitlines()[-1]
        assert "ใส่รหัส" in action and "ตรวจสอบเครื่องที่เลือก" in action
        assert "[REDACTED]" not in action
        assert "ใส่รหัส" not in diagnostic_report(error, stage="WEB / Poll").splitlines()[-1]


def test_c450i_public_denied_then_explicit_setup_account(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    original = database.get_db_path()
    host = "192.0.2.107"
    model = "bizhub C450i"
    snmp = Mock(return_value=SimpleNamespace(oid_values=(), model=model, serial="TEST01", total=42))
    public = Mock(side_effect=WebConnectionAuthenticationError("Public denied", diagnostic_code="admin_required"))
    admin = Mock(return_value=WebCounterCollection(
        (WebCounterValue("counter.total.total", "Total", 42, "Total", "fixture"),),
        "fixture", WebAuthState.ADMIN,
    ))
    monkeypatch.setattr(workers.SnmpTotalProbe, "read", snmp)
    monkeypatch.setattr(workers.pipeline_log, "append", Mock())
    monkeypatch.setattr("komi_snmp_profiler.meter.WebConnectionCounterConnector.collect_result", public)
    monkeypatch.setattr("komi_snmp_profiler.meter.AuthenticatedWebConnectionCounterConnector.collect_with_credential", admin)
    try:
        database.set_db_path(tmp_path / "setup.db")
        database.init_db()
        wizard = SetupWizardV5(legacy_source_paths=[])
        vault = SessionCredentialStore()
        wizard.repository = DeviceConfigRepository(vault)
        worker = workers.DeviceTestWorker([])
        payload = worker._test(DeviceConfig(0, model, host, model=model))
        assert payload["total"] == 42 and not payload["web_ok"] and payload["credential_required"]
        admin.assert_not_called()
        public.assert_called_once()
        assert "KOMI-AUTH-004" in payload["error"]
        # A second diagnostic must not hide the action for the Web failure.
        payload["error"] = diagnostic_report(TimeoutError(), stage="SNMP / Setup") + "\n\n" + payload["error"]
        wizard._upsert_discovered({"host": host, "model": model, "result": payload}, select=True)
        assert "KOMI-AUTH-004" in wizard.device_table.item(0, 4).text()
        assert wizard.device_table.item(0, 5).text() in ("ใส่รหัส", "Enter credentials")
        dialogs = []
        monkeypatch.setattr(wizard, "_open_wizard_child", lambda d, callback=None: dialogs.append((d, callback)))
        wizard._device_table_action(0, 4)
        alert, _ = dialogs.pop()
        assert "ใส่รหัส" in alert.findChild(QLabel, "wizard_alert_message").text()
        details = alert.findChild(QPlainTextEdit, "wizard_diagnostic_details").toPlainText()
        assert "SNMP / Setup" in details and "WEB / Setup" in details
        wizard._device_table_action(0, 5)
        dialog, save = dialogs.pop()
        password = next(f for f in dialog.findChildren(QLineEdit) if f.echoMode() == QLineEdit.EchoMode.Password)
        password.setText("synthetic")
        remember = dialog.findChild(QCheckBox, "remember_printer_account")
        assert not remember.isChecked()
        remember.setChecked(True)
        save(int(QDialog.DialogCode.Accepted))
        admin.assert_not_called()
        device = wizard._configs()[0]
        payload = worker._test(device)
        assert payload["web_ok"] and not payload["credential_required"]
        admin.assert_called_once()
        public.assert_called_once()
        ref = workers.setup_account_ref(host, "TEST01", workers.TlsPolicy())
        assert vault.load(ref) is None
        wizard._test_result(device.slot, payload)
        assert vault.load(ref) == AdminCredential(password="synthetic")
        wizard.close()
        wizard.deleteLater()
        app.processEvents()

        database.set_db_path(tmp_path / "fresh.db")
        database.init_db()
        wizard = SetupWizardV5(legacy_source_paths=[])
        wizard.repository = DeviceConfigRepository(vault)
        wizard._upsert_discovered({"host": host, "model": model, "serial": "TEST01"}, select=True)
        assert not wizard._configs()[0].password
        wizard.test_button.click()
        # This exact printer already has a verified account in the OS vault.
        # Verify immediately, without a second blank password dialog.
        assert wizard._access_prompt is None
        assert wizard._thread is not None
        for _ in range(300):
            if wizard._thread is None:
                break
            QTest.qWait(10)
        assert wizard._thread is None
        assert wizard.discovered_devices[0]["result"]["web_ok"]
        assert "synthetic" not in repr(wizard.results)
        assert wizard._configs()[0].password == "synthetic"
        assert admin.call_count == 2
        monkeypatch.setattr(wizard, "_open_wizard_child", lambda d, callback=None: dialogs.append((d, callback)))
        wizard._device_table_action(0, 5)
        dialog, save = dialogs.pop()
        remember = dialog.findChild(QCheckBox, "remember_printer_account")
        assert remember.isChecked()
        remember.setChecked(False)
        save(int(QDialog.DialogCode.Accepted))
        assert vault.load(ref) is None
        wizard.close()
        wizard.deleteLater()
        app.processEvents()
    finally:
        database.set_db_path(original)


def test_recovery_is_scoped_to_verified_printer_and_certificate(monkeypatch):
    host = "192.0.2.5"
    device = DeviceConfig(0, "Test", host, model="bizhub C450i", serial="S1")
    vault = SessionCredentialStore()
    policy = workers.TlsPolicy(mode="fingerprint", fingerprint_sha256="a" * 64)
    account = AdminCredential(password="synthetic")
    vault.save(workers.setup_account_ref(host, "S1", policy), account)
    worker = workers.DeviceTestWorker([device], restore_account=lambda: vault, restore_hosts=frozenset([host]))
    profile = workers.resolve_device_meter_profile(device.model)
    probe = SimpleNamespace(serial="S1")
    lookup = Mock(return_value="a" * 64)
    monkeypatch.setattr(workers, "server_certificate_fingerprint", lookup)
    assert worker._remembered_account(device, probe, policy, profile) == account
    assert worker._remembered_account(device, None, policy, profile) is None
    assert worker._remembered_account(device, SimpleNamespace(serial="S2"), policy, profile) is None
    assert worker._remembered_account(device, probe, workers.TlsPolicy(), profile) is None
    assert not workers.setup_account_ref(host, "S1", workers.TlsPolicy(mode="insecure"))
    assert not workers.setup_account_ref(host, "—", policy)
    assert vault.load(workers.setup_account_ref("192.0.2.6", "S1", policy)) is None
    assert workers.DeviceTestWorker([device], restore_account=lambda: vault)._remembered_account(
        device, probe, policy, profile
    ) is None
    lookup.assert_called_once()
    lookup.return_value = "b" * 64
    with pytest.raises(workers.WebConnectionCertificateError):
        worker._remembered_account(device, probe, policy, profile)


def test_saved_setup_account_is_not_retried_after_rejection(monkeypatch):
    host = "192.0.2.22"
    device = DeviceConfig(0, "Test", host, model="bizhub C450i", serial="S1")
    vault = SessionCredentialStore()
    vault.save(workers.setup_account_ref(host, "S1", workers.TlsPolicy()), AdminCredential(password="synthetic"))
    worker = workers.DeviceTestWorker([device], restore_account=lambda: vault, restore_hosts=frozenset([host]))
    probe = SimpleNamespace(oid_values=(), model=device.model, serial="S1", total=15)
    monkeypatch.setattr(workers.SnmpTotalProbe, "read", Mock(return_value=probe))
    monkeypatch.setattr(workers.pipeline_log, "append", Mock())
    admin = Mock(side_effect=WebConnectionAuthenticationError("denied", diagnostic_code="password_rejected"))
    public = Mock(side_effect=WebConnectionAuthenticationError("public denied", diagnostic_code="admin_required"))
    monkeypatch.setattr("komi_snmp_profiler.meter.WebConnectionCounterConnector.collect_result", public)
    monkeypatch.setattr("komi_snmp_profiler.meter.AuthenticatedWebConnectionCounterConnector.collect_with_credential", admin)
    reports = []
    worker.result.connect(reports.append)
    worker.run()
    assert len(reports) == 1 and reports[0].restored_account is None
    assert "password_rejected" in reports[0].payload["error"]
    assert "synthetic" not in repr(reports[0])
    admin.assert_called_once()
