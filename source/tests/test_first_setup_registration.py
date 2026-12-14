"""First-run persistence, registration UI and packaging checks in isolated profiles."""

import base64
import hashlib
import json
import runpy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt6.QtWidgets import QApplication, QPushButton

import app
import database
from services import build_edition, emergency_activation
from services.offline_license_keys import PUBLIC_KEYS_FILENAME, OfflineLicensePublicKeyConfigurationError
from ui.policy import configure_emergency_button


@pytest.fixture
def setup_profile(monkeypatch, tmp_path):
    db = database.get_db_path()
    target = tmp_path / "setup.db"
    database.set_db_path(target)
    try:
        database.init_db()
        database.set_cfg("company_name", "Demo")
        database.set_cfg("first_setup_pending", "1")
        monkeypatch.setattr(app, "configure_autostart", Mock())
        monkeypatch.setattr(app, "create_desktop_shortcuts", Mock(return_value=SimpleNamespace(created_paths=())))
        yield target
    finally:
        database.set_db_path(db)


def test_saved_first_run_still_needs_registration_after_restart(setup_profile, monkeypatch):
    repo = Mock()
    repo.setup_complete.return_value = True
    monkeypatch.setattr(app, "DeviceConfigRepository", lambda: repo)
    runtime = Mock()
    runtime.usage_eligibility.return_value = (False, "registration_required")
    database.set_db_path(setup_profile)
    assert not app._check_v5_setup()
    assert not app._finish_v5_first_setup(repo, runtime)
    app.configure_autostart.assert_not_called()
    app.create_desktop_shortcuts.assert_not_called()
    assert database.get_cfg("first_setup_pending") == "1"

    runtime.usage_eligibility.return_value = (True, "registered")
    assert app._finish_v5_first_setup(repo, runtime)
    app.configure_autostart.assert_called_once_with(True, apply=True)
    app.create_desktop_shortcuts.assert_called_once_with()
    database.set_db_path(setup_profile)
    runtime.usage_eligibility.return_value = (False, "deactivated")
    assert app._check_v5_setup(SimpleNamespace(registration=runtime))
    app.configure_autostart.assert_called_once()


def test_incomplete_configuration_does_not_enable_first_run_services(setup_profile):
    repo = Mock()
    repo.setup_complete.return_value = False
    assert not app._finish_v5_first_setup(repo, None)
    app.configure_autostart.assert_not_called()
    assert database.get_cfg("first_setup_pending") == "1"


def _stage():
    script = Path(__file__).resolve().parents[2] / "packaging" / "windows" / "stage_issuer.py"
    return runpy.run_path(str(script))["stage"]


def test_issuer_public_build_and_missing_key_state(tmp_path, monkeypatch):
    qt = QApplication.instance() or QApplication([])
    button = QPushButton()
    stage = _stage()
    target = tmp_path / "stage"
    monkeypatch.setattr(build_edition, "EMERGENCY_TRUST_BUNDLE_SHA256", "")
    monkeypatch.setattr(emergency_activation, "bundle_path", lambda: target / PUBLIC_KEYS_FILENAME)
    assert stage(None, target) == ""
    configure_emergency_button(button)
    assert not button.isEnabled() and button.toolTip()
    public = base64.urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
    src = tmp_path / "keys.json"
    src.write_text(json.dumps({"schema_version": 1, "algorithm": "Ed25519",
                               "keys": [{"kid": "test-public", "public_key_base64url": public}]}))
    assert stage(src, target) == hashlib.sha256(src.read_bytes()).hexdigest()
    runpy.run_path(str(target / "komi_issuer_hook.py"))
    assert emergency_activation.issuer_keys() == {"test-public": public}
    configure_emergency_button(button)
    assert button.isEnabled() and not button.toolTip()
    (target / PUBLIC_KEYS_FILENAME).write_bytes(src.read_bytes() + b" ")
    configure_emergency_button(button)
    assert not button.isEnabled() and button.toolTip()
    button.deleteLater()
    qt.processEvents()


def test_invalid_issuer_bundle_aborts_build(tmp_path):
    src = tmp_path / "invalid.json"
    src.write_text('{"schema_version":1,"algorithm":"Ed25519","keys":[]}')
    with pytest.raises(OfflineLicensePublicKeyConfigurationError):
        _stage()(src, tmp_path / "invalid-output")
    assert not (tmp_path / "invalid-output" / PUBLIC_KEYS_FILENAME).exists()
