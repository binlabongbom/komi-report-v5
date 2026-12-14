"""The sidebar and the deferred Settings page must see the same check."""
import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta
from functools import partial

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication

import database
import i18n
from services import update_service as releases
from ui import update_panel


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    import app
    qt = QApplication.instance() or QApplication([])
    original_path, language = database.get_db_path(), i18n.get_language()
    database.set_db_path(tmp_path / "sidebar.db")
    monkeypatch.setattr(app, "configure_windows_window_identity", lambda window: None)
    monkeypatch.setattr(app.MainWindow, "_build_tray", lambda window: None)
    monkeypatch.setattr(app.MainWindow, "_install_network_recovery_monitor", lambda window: None)
    monkeypatch.setattr(update_panel, "is_offline_edition", lambda: False)
    monkeypatch.setattr(update_panel, "configured_policy", lambda: None)
    window = app.MainWindow()
    window.resize(1070, 600)
    window.show()
    qt.processEvents()
    try:
        yield qt, window
    finally:
        window.hide()
        window._stop_ui_work()
        window.registration.stop()
        window.deleteLater()
        qt.processEvents()
        database.set_db_path(original_path)
        i18n.set_language(language)


def signed_package(path, version):
    key = Ed25519PrivateKey.generate()
    raw = b"test fixture only"
    expires = datetime.now(UTC) + timedelta(days=1)
    release = dict(product=releases.PRODUCT, platform=releases.TARGET, decision="approved",
                   version=version, source_commit="a" * 40, sha256=hashlib.sha256(raw).hexdigest(),
                   bytes=len(raw), expires_at=expires.strftime("%Y-%m-%dT%H:%M:%SZ"))
    signature = key.sign(b"KOMI Approved Update v1\0" + releases._canonical_release(release))
    manifest = path / "approved.json"
    manifest.write_text(json.dumps({"release": release, "signature": base64.b64encode(signature).decode()}))
    (path / releases._filename(release)).write_bytes(raw)
    return releases.UpdatePolicy(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw), "a" * 64, manifest)


def test_automatic_notice_opens_verified_release_then_manual_withdraw_hides_it(desktop, tmp_path, monkeypatch):
    qt, window = desktop
    checks, notice = window.release_checks, window.update_notice
    assert notice.isHidden()
    before = window.language_combo.geometry()
    policy = signed_package(tmp_path, "5.3.9999")
    checks.load_policy = lambda: policy
    # Only the OS publisher check is simulated for this inert test payload.
    monkeypatch.setattr(update_panel, "UpdateManager",
                        partial(releases.UpdateManager, publisher_check=lambda *_: None))
    results = QSignalSpy(checks.completed)
    update_panel.start_automatic_checks(window)
    update_panel.start_automatic_checks(window)
    assert results.wait(10000) and list(results) == [["5.3.9999", True]]
    qt.processEvents()
    assert window._settings_index in window._deferred_pages
    assert notice.isVisible() and not notice.icon().isNull()
    assert notice.geometry().bottom() < window.language_combo.geometry().top()
    assert before == window.language_combo.geometry()
    assert "5.3.9999" in notice.accessibleName()
    i18n.set_language(i18n.ENGLISH)
    i18n.apply_language(window)
    assert notice.text() == "Update 5.3.9999"
    QTest.mouseClick(notice, Qt.MouseButton.LeftButton)
    qt.processEvents()
    page = window.pg_settings
    assert window.stack.currentIndex() == window._settings_index
    assert page.section_tabs.currentIndex() == 4
    assert page.updates.isVisible() and "5.3.9999" in page.updates.status.text()
    assert len(results) == 1
    QTest.mouseClick(page.updates.cancel, Qt.MouseButton.LeftButton)
    assert results.wait(10000) and results[-1] == ["", True]
    assert notice.isHidden()
    checks.submit(automatic=True)
    assert results.wait(10000) and results[-1] == ["release_withdrawn", False]
    assert notice.isHidden()
    QTest.mouseClick(page.updates.check, Qt.MouseButton.LeftButton)
    assert results.wait(10000) and results[-1] == ["5.3.9999", True]
    assert notice.isVisible()


def test_no_notice_for_missing_pinned_policy_current_or_invalid_release(desktop, tmp_path, monkeypatch):
    qt, window = desktop
    checks = window.release_checks
    monkeypatch.setattr(releases, "TRUSTED_POLICY_SHA256", "c" * 64)
    update_panel.start_automatic_checks(window)
    assert not hasattr(window, "_approved_release_timer")
    assert window.update_notice.isHidden()
    policy = signed_package(tmp_path, releases.APP_VERSION)
    checks.load_policy = lambda: policy
    results = QSignalSpy(checks.completed)
    checks.submit()
    assert results.wait(10000) and results[-1] == ["expired_or_not_newer", False]
    assert window.update_notice.isHidden()
    policy.manifest.write_text("{}")
    checks.submit()
    assert results.wait(10000) and results[-1] == ["invalid_manifest", False]
    qt.processEvents()
    assert window.update_notice.isHidden()
