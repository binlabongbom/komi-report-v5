"""Only test-generated Ed25519 issuer keys are used in this suite."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
from threading import Event
from time import monotonic

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest
from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QFileDialog

import database
from services import build_edition, emergency_activation as emergency
from services.installation_identity import installation_private_key_reference
from services.registration_vault import SessionRegistrationSecretStore
from services.v5_2_runtime import V52RuntimeCoordinator
from test_v5_2_runtime import FakeClient, FakeDevices, INSTALLATION_ID, _configured, _failure


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "tools/lab"))
    from emergency_grant_fixture import public_bundle, signed_grant

    app = QApplication.instance() or QApplication([])
    private = Ed25519PrivateKey.generate()
    keys = tmp_path / "public-verification-keys.json"
    keys.write_bytes(public_bundle(private))
    monkeypatch.setattr(emergency, "bundle_path", lambda: keys)
    monkeypatch.setattr(build_edition, "EMERGENCY_TRUST_BUNDLE_SHA256", hashlib.sha256(keys.read_bytes()).hexdigest())
    vault = SessionRegistrationSecretStore()
    runtime = V52RuntimeCoordinator(
        FakeClient([]), state_repository=_configured(), vault=vault, device_repository=FakeDevices()
    )
    request_file = tmp_path / "installation.komirequest"
    grant_file = tmp_path / "authorization.komilicense"

    def issue(*, signer=private, request=None):
        if request is None:
            request = json.loads(request_file.read_text(encoding="utf8"))
        grant = signed_grant(request, signer)
        grant_file.write_text(json.dumps(grant), encoding="utf8")
        return grant

    runtime.create_emergency_request(request_file)
    issue()
    try:
        yield runtime, vault, request_file, grant_file, issue, keys
    finally:
        runtime.stop(wait=True)
        runtime.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


def until(condition):
    end = monotonic() + 8
    while not condition() and monotonic() < end:
        QTest.qWait(10)
    assert condition()


def test_windows_vault_uses_distinct_machine_local_service_for_device_authorization(monkeypatch):
    # Exercise our routing on Cloud. The disposable Windows lab reads back the
    # actual WinCred Persist value after saving, without exporting a secret.
    import sys
    from types import ModuleType, SimpleNamespace
    from services import registration_vault as rv

    class FakeWindowsBackend:
        priority = 1
        persist = "enterprise"

        def __init__(self):
            self.values = {}

        def set_password(self, service, ref, value):
            self.values[(service, ref)] = (self.persist, value)

        def get_password(self, service, ref):
            return self.values.get((service, ref), (None, None))[1]

        def delete_password(self, service, ref):
            del self.values[(service, ref)]

    module = ModuleType("keyring.backends.Windows")
    module.WinVaultKeyring = FakeWindowsBackend
    monkeypatch.setitem(sys.modules, "keyring.backends.Windows", module)
    monkeypatch.setattr(rv, "sys", SimpleNamespace(platform="win32"))
    store = rv.KeyringRegistrationSecretStore()
    old = installation_private_key_reference(INSTALLATION_ID)
    device = emergency.device_key_reference(INSTALLATION_ID)
    store.save(old, "synthetic-online")
    store.save(device, "synthetic-device")
    assert store._keyring.values == {(store.SERVICE_NAME, old): ("enterprise", "synthetic-online")}
    assert store._device_keyring.values == {
        ("KOMI Report V5.3 Device Authorizations", device): ("local machine", "synthetic-device")
    }
    assert store.load(device) == "synthetic-device"
    store.delete(device)
    assert store.load(device) is None and store.load(old) == "synthetic-online"


def test_trusted_device_grant_survives_restart_and_large_clock_change(lab):
    runtime, vault, _, grant, _, _ = lab
    runtime.activate_emergency(grant)
    runtime.stop(wait=True)
    client = FakeClient([])
    restarted = V52RuntimeCoordinator(client, vault=vault, clock=lambda: datetime(2099, 1, 1, tzinfo=UTC))
    try:
        restarted.start()
        assert restarted.usage_eligibility() == (True, "emergency_offline")
        assert restarted.snapshot()["emergency_active"] and not restarted.timer.isActive()
        restarted.state_repository.set_mode("online")
        assert not restarted.processor.run_once(force_recovery=True)
        assert restarted.snapshot()["mode"] == "offline" and not client.operations
        with pytest.raises(ValueError):
            restarted.set_mode("online")
    finally:
        restarted.stop(wait=True)


@pytest.mark.parametrize(
    "field,value",
    [
        pytest.param("installation_id", "00000000-0000-4000-8000-000000000002", id="different-installation"),
        pytest.param("request_sha256", "0" * 64, id="changed-request-digest"),
        pytest.param("purpose", "online", id="wrong-purpose"),
        pytest.param("kid", "unknown", id="unknown-issuer"),
        pytest.param("grant_version", True, id="boolean-version"),
    ],
)
def test_changed_grant_claims_are_rejected(lab, field, value):
    runtime, _, _, path, _, _ = lab
    payload = json.loads(path.read_text())
    payload[field] = value
    path.write_text(json.dumps(payload))
    with pytest.raises(emergency.EmergencyActivationError):
        runtime.activate_emergency(path)
    assert not runtime.emergency_active()


def test_valid_signature_from_unknown_issuer_or_for_replaced_request_is_rejected(lab):
    runtime, _, request, grant, issue, _ = lab
    issue(signer=Ed25519PrivateKey.generate())
    with pytest.raises(emergency.EmergencyActivationError):
        runtime.activate_emergency(grant)
    issue()
    runtime.create_emergency_request(request)
    with pytest.raises(emergency.EmergencyActivationError):
        runtime.activate_emergency(grant)


def test_legacy_online_request_cannot_authorize_this_device(lab, tmp_path):
    runtime, vault, _, path, issue, _ = lab
    device_key = vault.load(emergency.device_key_reference(INSTALLATION_ID))
    request = runtime.create_offline_request(tmp_path / "legacy.komirequest")
    online_key = vault.load(installation_private_key_reference(INSTALLATION_ID))
    assert online_key and device_key and online_key != device_key
    with pytest.raises(ValueError):
        issue(request=json.loads(request.read_text(encoding="utf8")))
    from services.offline_license import validate_offline_request

    runtime.create_emergency_request(request)
    with pytest.raises(ValueError):
        validate_offline_request(json.loads(request.read_text(encoding="utf8")))
    assert vault.load(installation_private_key_reference(INSTALLATION_ID)) == online_key


def test_fresh_setup_with_no_printers_can_export_and_activate(lab):
    runtime, _, request, grant, issue, _ = lab

    class NoDevices:
        def list(self, **kwargs):
            raise AssertionError("Device discovery is not needed for a local grant")

    runtime.processor.devices = NoDevices()
    assert not runtime.state_repository.registration_devices()
    runtime.create_emergency_request(request)
    payload = json.loads(request.read_text(encoding="utf8"))
    assert "selected_devices" not in payload and "company_name" not in payload
    assert runtime.state_repository.offline_request() is None
    issue()
    runtime.activate_emergency(grant)
    assert runtime.usage_eligibility() == (True, "emergency_offline")


def test_copied_or_tampered_vault_and_missing_installation_key_fail_closed(lab):
    runtime, vault, _, path, _, _ = lab
    runtime.activate_emergency(path)
    ref = emergency.grant_reference(INSTALLATION_ID)
    signed = vault.load(ref)
    copied = SessionRegistrationSecretStore()
    copied.save(ref, signed)
    assert not emergency.EmergencyActivation(copied).active(INSTALLATION_ID)
    other_ref = emergency.device_key_reference(INSTALLATION_ID)
    untouched_key = vault.load(other_ref)
    vault.delete(other_ref)
    assert not runtime.emergency_active() and vault.load(other_ref) is None
    from services.installation_identity import load_or_create_installation_identity

    online_ref = installation_private_key_reference(INSTALLATION_ID)
    load_or_create_installation_identity(vault, INSTALLATION_ID)
    copied.save(online_ref, vault.load(online_ref))
    assert not emergency.EmergencyActivation(copied).active(INSTALLATION_ID)
    emergency.device_identity(vault, INSTALLATION_ID, create_if_missing=True)
    assert not runtime.emergency_active()
    with pytest.raises(emergency.EmergencyActivationError):
        runtime.activate_emergency(path)
    vault.save(other_ref, untouched_key)
    value = json.loads(signed)
    value["kid"] = "untrusted"
    vault.save(ref, json.dumps(value))
    assert not runtime.emergency_active()


def test_ignores_legacy_receipt_flags_forged_finite_license_and_environment_key(lab, monkeypatch):
    runtime, vault, _, path, _, keys = lab
    runtime.state_repository.set_mode("offline")
    vault.save(f"komi-report-v5:emergency:{INSTALLATION_ID}:receipt", "legacy")
    vault.save(f"komi-report-v5:emergency:{INSTALLATION_ID}:key", "legacy")
    database.set_cfg("emergency_active", "1")
    runtime.state_repository.save_offline_license(
        license_id="faked",
        expires_at="2080-01-01T00:00:00Z",
        kid="untrusted",
        bound_devices=[{"serial_number": "SYNTH-RUNTIME-1", "model": "Synthetic Printer", "device_slot": 1}],
    )
    assert not runtime.usage_eligibility()[0]
    monkeypatch.setenv("KOMI_OFFLINE_LICENSE_PUBLIC_KEYS_FILE", str(keys))
    monkeypatch.setenv("KOMI_PROJECT_ROOT", str(keys.parent))
    monkeypatch.setattr(build_edition, "EMERGENCY_TRUST_BUNDLE_SHA256", "")
    with pytest.raises(emergency.EmergencyActivationError):
        runtime.activate_emergency(path)
    assert not runtime.emergency_active()


def test_pinned_bundle_rechecked_after_activation(lab):
    runtime, _, _, path, _, keys = lab
    runtime.activate_emergency(path)
    assert runtime.emergency_active()
    keys.write_bytes(keys.read_bytes() + b" ")
    assert not runtime.emergency_active()
    assert not runtime.usage_eligibility()[0]


def test_failure_button_exports_bound_request_and_imports_signed_grant(lab, monkeypatch):
    from ui.setup.wizard import SetupWizardV5

    runtime, _, request, grant, issue, _ = lab
    wizard = SetupWizardV5(registration_runtime=runtime, legacy_source_paths=[])
    wizard._registration_dialog_ui().open()
    wizard._show_registration_failure("offline")
    assert wizard.registration_offline_button.isVisible()
    wizard.registration_offline_button.click()
    dialog = wizard._emergency_dialog
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(request), ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(grant), ""))
    dialog.export_button.click()
    dialog.import_button.click()  # Prior request has just been superseded.
    until(lambda: dialog.thread is None)
    assert dialog.isVisible() and not runtime.emergency_active()
    issue()
    dialog.import_button.click()
    until(lambda: dialog.thread is None)
    assert wizard.result() == QDialog.DialogCode.Accepted
    assert database.get_cfg("v52_registration_mode") == "offline"
    assert runtime.usage_eligibility() == (True, "emergency_offline")
    wizard.close()
    wizard.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_signed_import_waits_for_inflight_online_request_then_stops_host_work(lab):
    runtime, _, _, grant, _, _ = lab
    entered, release = Event(), Event()

    class Blocked:
        calls = 0

        def send(self, operation, **kwargs):
            self.calls += 1
            entered.set()
            assert release.wait(5)
            return _failure(retryable=True, code="offline")

    runtime.processor.client = client = Blocked()
    with ThreadPoolExecutor(max_workers=2) as pool:
        sending = pool.submit(runtime.processor.run_once)
        assert entered.wait(3)
        activating = pool.submit(runtime.activate_emergency, grant)
        with pytest.raises(TimeoutError):
            activating.result(0.05)
        release.set()
        sending.result(5)
        activating.result(5)
    runtime.processor.run_once(force_recovery=True)
    assert client.calls == 1


def test_settings_entry_and_no_database_schema_change(lab, monkeypatch, tmp_path):
    import sqlite3
    from contextlib import closing
    from ui.settings import fleet
    from test_settings_v5 import _WebServiceDouble

    runtime, _, _, grant, _, _ = lab

    def schema():
        with closing(sqlite3.connect(database.get_db_path())) as connection:
            return (
                connection.execute("PRAGMA user_version").fetchone(),
                connection.execute("SELECT type,name,sql FROM sqlite_master ORDER BY type,name").fetchall(),
            )

    before = schema()
    monkeypatch.setattr(fleet, "web_service_manager", lambda: _WebServiceDouble(tmp_path))
    page = fleet.PageFleetSettings(registration_runtime=runtime)
    page.show()
    try:
        button = page.registration_section.emergency_button
        assert button.isVisible() and button.isEnabled()
        button.click()
        dialog = page._emergency_dialog
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(grant), ""))
        dialog.import_button.click()
        until(lambda: dialog.thread is None)
        page._refresh_registration_status()
        assert button.isVisible() and not button.isEnabled()
        assert schema() == before
    finally:
        page._web_status_timer.stop()
        page.close()
