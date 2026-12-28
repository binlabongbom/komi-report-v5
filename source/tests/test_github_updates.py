import hashlib
import io
import json
import sys
from http.client import IncompleteRead
from threading import Event

import pytest
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtTest import QSignalSpy

import database
from services import github_updates as gh
from services.update_service import UpdateBlocked
from ui import update_panel

NEXT_RELEASE = f"{gh.RELEASE_LINE}.{int(gh.APP_VERSION.split('.')[-1]) + 1}"
LATER_RELEASE = f"{gh.RELEASE_LINE}.{int(gh.APP_VERSION.split('.')[-1]) + 2}"


def published(version, payload=b"test only"):
    return {"tag_name": "v" + version, "draft": False, "prerelease": False, "assets": [{
        "name": gh._filename({"version": version}), "state": "uploaded", "size": len(payload),
        "digest": "sha256:" + hashlib.sha256(payload).hexdigest(),
    }]}


def test_selects_highest_stable_compatible_release():
    rows = [published("5.3.3"), published(NEXT_RELEASE), published("5.2.99"), published("5.4.1"),
            dict(published(LATER_RELEASE), draft=True), dict(published(LATER_RELEASE), prerelease=True)]
    assert gh.latest_installer(rows).version == NEXT_RELEASE
    assert gh.latest_installer(rows, NEXT_RELEASE) is None
    assert gh.latest_installer([published(gh.APP_VERSION)]) is None
    with pytest.raises(UpdateBlocked, match="github_installer_missing"):
        gh.latest_installer([*rows, dict(published(LATER_RELEASE), assets=[])])
    broken = published(LATER_RELEASE)
    broken["assets"][0]["digest"] = None
    with pytest.raises(UpdateBlocked, match="github_invalid_release"):
        gh.latest_installer([broken])


def test_all_pages_and_untrusted_redirect(monkeypatch):
    first, second = (io.BytesIO(json.dumps([published(v)]).encode()) for v in ("5.3.1", "5.3.2"))
    first.headers = {"Link": '<https://api.github.com/...>; rel="next"'}
    second.headers = {}
    requests = []
    def respond(url):
        requests.append(url)
        return second if len(requests) == 2 else first
    monkeypatch.setattr(gh, "_open", respond)
    assert gh.latest_installer(gh._releases(), "5.3.0").version == "5.3.2"
    assert requests[-1] == gh.API + "?per_page=100&page=2"
    for target in ("http://github.com/file", "https://github.com.example.invalid/file", "https://example.org/file"):
        with pytest.raises(UpdateBlocked, match="github_untrusted_redirect"):
            gh.GitHubRedirect().redirect_request(None, None, 302, "", {}, target)


def test_release_signature_is_read_only_from_a_complete_release_line():
    signature = "abcd" * 128
    entry = published(NEXT_RELEASE)
    entry["body"] = f"Release notes\r\nKOMI-SHA256-RSA: {signature}\r\n"
    assert gh.latest_installer([entry]).signature == signature
    entry["body"] = f"KOMI-SHA256-RSA: {signature}x"
    assert gh.latest_installer([entry]).signature == ""
    entry["body"] = None
    assert gh.latest_installer([entry]).signature == ""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows installer file locking")
def test_verified_handoff_once_with_backup_then_manual_retry(tmp_path, monkeypatch):
    db = tmp_path / "meter.db"
    old = database.get_db_path()
    try:
        database.set_db_path(db)
        database.init_db()
    finally:
        database.set_db_path(old)
    payload = b"test only"
    monkeypatch.setattr(gh, "_releases", lambda: [published("5.3.9999", payload)])
    downloads = []
    def download(url):
        downloads.append(url)
        return io.BytesIO(payload)
    monkeypatch.setattr(gh, "_open", download)
    events = []
    def verify(path, *, github_version, release_signature):
        assert path.read_bytes() == payload and github_version == "5.3.9999"
        with pytest.raises(PermissionError):
            path.open("wb").close()
        events.append("verify")
    def launch(path, operation, **kwargs):
        assert operation == "open" and path.endswith("Installer.exe")
        assert list(tmp_path.rglob("backups/*/database.sqlite3"))
        events.append("launch")
    monkeypatch.setattr(gh, "_windows_signature", verify)
    monkeypatch.setattr(gh.os, "startfile", launch)
    assert gh.check(db, automatic=True).status == "opened"
    assert gh.check(db, automatic=True).status == "already_opened"
    assert gh.check(db, automatic=False).status == "opened"
    assert events == ["verify", "launch", "verify", "launch"]
    assert len(downloads) == 1
    next(tmp_path.rglob("*.exe")).write_bytes(b"tampered!")
    assert gh.check(db, automatic=False).status == "opened"
    assert len(downloads) == 2

    def launch_failed(*args, **kwargs):
        raise OSError("Setup unavailable")
    monkeypatch.setattr(gh.os, "startfile", launch_failed)
    with pytest.raises(UpdateBlocked, match="github_launch_failed"):
        gh.check(db, automatic=False)
    assert gh.check(db, automatic=True).status == "already_opened"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows installer file locking")
def test_cancel_and_backup_failure_never_open_setup(tmp_path, monkeypatch):
    db = tmp_path / "meter.db"
    old = database.get_db_path()
    try:
        database.set_db_path(db)
        database.init_db()
    finally:
        database.set_db_path(old)
    cancelled = Event()
    monkeypatch.setattr(gh, "_releases", lambda: [published("5.3.9999")])
    monkeypatch.setattr(gh, "_open", lambda _url: io.BytesIO(b"test only"))
    monkeypatch.setattr(gh.os, "startfile", lambda *a, **kw: pytest.fail("unexpected handoff"))
    monkeypatch.setattr(gh, "_windows_signature", lambda *a, **kw: cancelled.set())
    def bad_backup(*args):
        raise ValueError("source archive checksum mismatch")
    monkeypatch.setattr(gh, "backup_database", bad_backup)
    with pytest.raises(UpdateBlocked, match="github_deferred"):
        gh.check(db, automatic=True, cancelled=cancelled.is_set)
    monkeypatch.setattr(gh, "_windows_signature", lambda *a, **kw: None)
    with pytest.raises(UpdateBlocked, match="github_backup_failed"):
        gh.check(db, automatic=True)
    assert not list(tmp_path.rglob("opened.json"))

    # A cancellation coming in while the launch marker is written must not
    # suppress the next automatic retry.
    cancelled.clear()
    write_marker = gh._write_json

    def cancel_before_launch(path, value):
        write_marker(path, value)
        cancelled.set()

    monkeypatch.setattr(gh, "_write_json", cancel_before_launch)
    monkeypatch.setattr(gh, "backup_database", lambda *args: None)
    with pytest.raises(UpdateBlocked, match="github_deferred"):
        gh.check(db, automatic=True, cancelled=cancelled.is_set)
    assert not list(tmp_path.rglob("opened.json"))
    monkeypatch.setattr(gh, "_write_json", write_marker)
    monkeypatch.setattr(gh.os, "startfile", lambda *a, **kw: None)
    assert gh.check(db, automatic=True).status == "opened"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Authenticode")
def test_bad_files_do_not_launch_or_create_success_marker(tmp_path, monkeypatch):
    db = tmp_path / "meter.db"
    old = database.get_db_path()
    try:
        database.set_db_path(db)
        database.init_db()
    finally:
        database.set_db_path(old)
    monkeypatch.setattr(gh, "_releases", lambda: [published("5.3.9999", b"original")])
    monkeypatch.setattr(gh.os, "startfile", lambda *_args, **_kwargs: pytest.fail("unexpected handoff"))
    for payload, reason in ((b"123", "incomplete_artifact"), (b"modified", "artifact_digest_mismatch"),
                            (b"original", "untrusted_publisher")):
        monkeypatch.setattr(gh, "_open", lambda _url, data=payload: io.BytesIO(data))
        with pytest.raises(UpdateBlocked, match=reason):
            gh.check(db, automatic=True)
        assert not list(tmp_path.rglob("opened.json")) and not list(tmp_path.rglob("*.part"))


def test_normal_online_startup_and_manual_check_share_github_result(monkeypatch):
    from PyQt6.QtWidgets import QApplication, QWidget
    qt = QApplication.instance() or QApplication([])
    window = QWidget()
    checks = update_panel.ReleaseChecks(window)
    window.release_checks = checks
    monkeypatch.setattr(checks, "uses_github", lambda: True)
    monkeypatch.setattr(checks, "load_policy", lambda: None)
    calls = []
    def check(_database, *, automatic, cancelled):
        assert not cancelled()
        calls.append(automatic)
        return gh.CheckResult("opened", "5.3.10") if automatic else gh.CheckResult("current")
    monkeypatch.setattr(gh, "check", check)
    notice = update_panel.UpdateNotice(checks)
    results = QSignalSpy(checks.completed)
    update_panel.start_automatic_checks(window)
    update_panel.start_automatic_checks(window)
    assert results.wait(5000) and not notice.isHidden()
    panel = update_panel.UpdatePanel(checks=checks)
    assert "5.3.10" in panel.status.text() and panel.cancel.isHidden()
    panel.check.click()
    assert results.wait(5000) and notice.isHidden()
    assert calls == [True, False] and "GitHub" in panel.status.text()
    window._approved_release_timer.stop()
    panel.close()
    notice.close()
    window.close()
    qt.processEvents()


@pytest.mark.parametrize("interrupted", [True, False])
def test_download_abort_removes_partial_file_and_allows_retry(tmp_path, monkeypatch, interrupted):
    db = tmp_path / "meter.db"
    old = database.get_db_path()
    try:
        database.set_db_path(db)
        database.init_db()
    finally:
        database.set_db_path(old)
    entry = published("5.3.9999")
    monkeypatch.setattr(gh, "_releases", lambda: [entry])
    cancel = Event()

    class BrokenResponse(io.BytesIO):
        def read(self, n):
            if interrupted:
                raise IncompleteRead(b"partial", n)
            cancel.set()
            return super().read(n)

    monkeypatch.setattr(gh, "_open", lambda url: BrokenResponse(b"test only"))
    error = "github_unavailable" if interrupted else "github_deferred"
    with pytest.raises(UpdateBlocked, match=error):
        gh.check(db, automatic=True, cancelled=cancel.is_set)
    for pattern in ("*.part", "*.exe", "opened.json"):
        assert not list(tmp_path.rglob(pattern))
    cancel.clear()
    monkeypatch.setattr(gh, "_open", lambda url: io.BytesIO(b"test only"))
    setup = tmp_path / "setup.exe"
    gh._download(gh.latest_installer([entry]), setup, cancel.is_set)
    assert setup.read_bytes() == b"test only"


def test_cancel_button_while_preparing_then_retry(monkeypatch):
    from PyQt6.QtWidgets import QApplication
    qt = QApplication.instance() or QApplication([])
    checks = update_panel.ReleaseChecks(load_policy=lambda: None)
    monkeypatch.setattr(checks, "uses_github", lambda: True)
    release = Event()

    def check(_database, *, automatic, cancelled):
        assert release.wait(5)
        if cancelled():
            raise UpdateBlocked("github_deferred")
        return gh.CheckResult("current")

    monkeypatch.setattr(gh, "check", check)
    panel = update_panel.UpdatePanel(checks=checks)
    results = QSignalSpy(checks.completed)
    panel.check.click()
    assert not panel.cancel.isHidden() and panel.cancel.isEnabled()
    panel.cancel.click()
    assert not panel.cancel.isEnabled() and not panel.check.isEnabled()
    release.set()
    assert results.wait(5000) and checks.last_result == ("github_deferred", False)
    assert panel.cancel.isHidden() and panel.check.isEnabled()
    panel.check.click()
    assert results.wait(5000) and checks.last_result == ("", True)
    panel.close()
    qt.processEvents()


def test_offline_during_download_then_resume_and_surface_backup_failure(monkeypatch):
    from PyQt6.QtWidgets import QApplication, QWidget

    class Registration(QObject):
        status_changed = pyqtSignal(str)
        mode = "online"

        def snapshot(self):
            return {"mode": self.mode}

        def change(self, mode):
            self.mode = mode
            self.status_changed.emit(mode)

    qt = QApplication.instance() or QApplication([])
    window = QWidget()
    registration = Registration()
    checks = update_panel.ReleaseChecks(window, registration=registration)
    window.release_checks = checks
    monkeypatch.setattr(checks, "uses_github", lambda: True)
    monkeypatch.setattr(checks, "load_policy", lambda: None)
    attempts = []
    release_worker = Event()
    def check(_database, *, automatic, cancelled):
        attempts.append(automatic)
        if len(attempts) == 1:
            assert release_worker.wait(5) and cancelled()
            raise UpdateBlocked("github_deferred")
        assert not cancelled()
        raise UpdateBlocked("github_backup_failed")
    monkeypatch.setattr(gh, "check", check)
    panel = update_panel.UpdatePanel(checks=checks)
    notice = update_panel.UpdateNotice(checks)
    started = QSignalSpy(checks.started)
    results = QSignalSpy(checks.completed)
    update_panel.start_automatic_checks(window)
    assert started.wait(5000)
    registration.change("offline")
    offline = panel.status.text()
    assert not panel.check.isEnabled() and not window._approved_release_timer.isActive()
    registration.change("online")
    release_worker.set()
    while len(results) < 2:
        assert results.wait(5000)
    assert attempts == [True, True] and panel.check.isEnabled() and not notice.isHidden()
    assert panel.status.text() == update_panel.failure_message("github_backup_failed")
    registration.change("offline")
    assert panel.status.text() == offline and notice.isHidden()
    notice.close()
    panel.close()
    window.close()
    qt.processEvents()
