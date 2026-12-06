"""Real setup widgets with inert runtime responses; no identity/network calls."""
from datetime import datetime, timedelta
import os
from pathlib import Path
import socket

import pytest
from PyQt6.QtWidgets import QApplication, QDialog, QFileDialog

import database
from services import collector_activation
from ui.setup.wizard import SetupWizardV5


class InertRuntime:
    def __init__(self):
        self.state = {"mode": "online", "status": "retrying", "support_code": "host_unavailable",
                      "request_in_progress": False}
        self.requests = 0

    def snapshot(self):
        return dict(self.state)

    def configuration_changed(self):
        pass

    def set_mode(self, _mode):
        pytest.fail("Already-online setup must not switch registration mode")

    def create_emergency_request(self, destination):
        self.requests += 1
        destination.write_text("inert synthetic request; no identity or key", encoding="utf-8")

    def activate_emergency(self, *_args):
        pytest.fail("Presentation review must not activate anything")


@pytest.fixture
def wizard(monkeypatch, request):
    def no_network(*_args, **_kwargs):
        pytest.fail("Setup presentation must not contact any network")
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", no_network)
    monkeypatch.setattr(collector_activation, "collection_permitted", lambda: False)
    database.set_cfg("ui_language", request.param)
    database.set_cfg("v52_registration_mode", "online")
    view = SetupWizardV5(legacy_source_paths=[], registration_runtime=InertRuntime())
    yield view
    view.close()


def saved_settings():
    with database._open(commit=False) as connection:
        return connection.execute("SELECT * FROM settings ORDER BY key").fetchall()


def capture(widget, name):
    target = os.environ.get("V53_SETUP_SCREENSHOTS")
    if target:
        from qt_render_environment import configure_offscreen_fonts
        configure_offscreen_fonts(QApplication.instance())
        QApplication.processEvents()
        root = Path(target); root.mkdir(parents=True, exist_ok=True)
        assert widget.grab().save(str(root / (name + ".png")))


@pytest.mark.parametrize("wizard", ["th", "en"], indirect=True)
def test_registration_heading_follows_failed_retry_pending_and_confirmed_result(wizard):
    language = database.get_cfg("ui_language")
    th = language == "th"
    before = saved_settings()
    runtime = wizard.registration_runtime
    wizard._start_online_registration()  # Ordinary entry, immediately unavailable fake result.
    dialog = wizard._registration_dialog
    heading = dialog.layout().itemAt(0).widget()
    QApplication.processEvents()
    capture(dialog, "registration-failure-" + language)
    assert heading.text() == ("ยังลงทะเบียนไม่สำเร็จ" if th else "Registration not completed")
    assert not wizard.registration_progress.isVisible()
    assert wizard.registration_retry_button.isVisible()
    assert wizard.registration_offline_button.isVisible()
    assert wizard.registration_status_label.text() == ("ต้องลงทะเบียน" if th else "Registration required")
    assert wizard.result() == QDialog.DialogCode.Rejected
    runtime.state.update(status="retrying", request_in_progress=True)
    wizard.registration_retry_button.click()
    assert heading.text() == ("กำลังลงทะเบียนออนไลน์" if th else "Registering online")
    assert wizard.registration_progress.isVisible() and not wizard.next_button.isEnabled()
    wizard._registration_deadline = datetime.now().astimezone() - timedelta(seconds=1)
    wizard._poll_registration_result()
    assert wizard._registration_in_progress and wizard._registration_poll_timer.isActive()
    assert wizard.result() == QDialog.DialogCode.Rejected
    assert ("ยังไม่ได้รับผล" if th else "still pending") in wizard.registration_result_copy.text()
    runtime.state.update(status="registered", support_code="", request_in_progress=False)
    wizard._poll_registration_result()
    assert heading.text() == ("ลงทะเบียนแล้ว" if th else "Registered")
    assert wizard.result() == QDialog.DialogCode.Accepted  # Inert response, not an activation proof.
    assert not wizard._registration_poll_timer.isActive()
    assert saved_settings() == before and collector_activation.collection_permitted() is False


@pytest.mark.parametrize("wizard", ["th", "en"], indirect=True)
def test_first_setup_request_created_is_not_offline_activation(wizard, monkeypatch, tmp_path):
    language = database.get_cfg("ui_language")
    before = saved_settings()
    wizard._start_online_registration()
    wizard.registration_offline_button.click()
    dialog = wizard._emergency_dialog
    request = tmp_path / "synthetic.komirequest"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(request), ""))
    dialog.export_button.click()
    assert request.is_file() and wizard.registration_runtime.requests == 1
    assert ("ยังไม่เปิดใช้โหมดฉุกเฉิน" if language == "th" else "Emergency mode is not activated") in dialog.status.text()
    capture(dialog, "setup-request-created-" + language)
    assert dialog.result() == wizard.result() == QDialog.DialogCode.Rejected
    assert saved_settings() == before and database.get_cfg("v52_registration_mode") == "online"
    assert collector_activation.collection_permitted() is False
    dialog.cancel_button.click()
    assert not dialog.isVisible() and wizard.result() == QDialog.DialogCode.Rejected
    assert saved_settings() == before
