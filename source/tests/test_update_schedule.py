from unittest.mock import Mock

from PyQt6.QtWidgets import QApplication, QWidget

from services.rolling_update import Schedule
from ui.update_panel import ReleaseChecks, UpdatePanel, start_automatic_checks


def test_five_minute_clock_and_bounded_backoff():
    t = [0]
    schedule = Schedule(lambda: t[0])
    assert schedule.start() and not schedule.start()
    t[0] = 299.99
    assert not schedule.start()
    t[0] = 300
    assert schedule.start()
    for delay in (600, 1200, 2400, 3600, 3600):
        schedule.finish("github_access_limited")
        assert schedule.delay() == delay * 1000
        t[0] += delay
        assert schedule.start()
    schedule.finish()
    assert schedule.delay() == 300000
    schedule.finish("github_unavailable")
    assert schedule.delay() == 600000


def test_switch_stops_timer_and_survives_restart(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    path = tmp_path / "local.db"
    checks = window.release_checks = ReleaseChecks(window, database_path=lambda: path)
    monkeypatch.setattr(checks, "uses_github", lambda: True)
    submit = Mock()
    monkeypatch.setattr(checks, "submit", submit)
    panel = UpdatePanel(checks=checks)
    assert panel.automatic.isChecked() and panel.automatic.text() == "อัปเดตอัตโนมัติ"
    start_automatic_checks(window)
    start_automatic_checks(window)
    app.processEvents()
    submit.assert_called_once_with(automatic=True)
    assert window._approved_release_timer.isActive()
    checks._automatic = True
    panel.automatic.click()
    assert checks.cancel_github.is_set()
    assert not window._approved_release_timer.isActive()
    assert not ReleaseChecks(database_path=lambda: path).enabled
    panel.check.click()
    submit.assert_called_with(withdraw=False)
    checks._installing = True
    checks.cancel_github.clear()
    checks.set_enabled(False)
    assert not checks.cancel_github.is_set()
    panel.close()
    window.close()
