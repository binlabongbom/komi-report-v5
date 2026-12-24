import json
import logging
from unittest.mock import Mock

import pytest
from PyQt6.QtWidgets import QApplication, QWidget

from observability import JsonLogFormatter
from services.rolling_update import Schedule
from services.update_service import UpdateBlocked
from ui.update_panel import ReleaseChecks, UpdatePanel, _Work, start_automatic_checks


@pytest.mark.parametrize("error,operation", [
    (UpdateBlocked("waiting_for_reader"), "waiting_for_reader"),
    (UpdateBlocked("update_not_idle"), "update_not_idle"),
    (UpdateBlocked("fixture-private-text"), "update_blocked"),
    (RuntimeError("fixture-private-text"), "check_failed"),
])
def test_update_log_records_only_bounded_operation(caplog, error, operation):
    with caplog.at_level(logging.INFO, logger="ui.update_panel"):
        _Work(Mock(side_effect=error)).run()
    raw = [JsonLogFormatter().format(r) for r in caplog.records if r.name == "ui.update_panel"]
    assert len(raw) == 1 and "fixture-private-text" not in raw[0]
    record = json.loads(raw[0])
    assert record["event"] == ("update_wait" if operation in {"waiting_for_reader", "update_not_idle"}
                                else "update_check_error")
    assert record["operation"] == operation and "exception" not in record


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


@pytest.mark.parametrize("channel,minutes", [("qa", 5), ("stable", 30)])
def test_switch_stops_timer_and_survives_restart(tmp_path, monkeypatch, channel, minutes):
    from services import signed_channel
    monkeypatch.setattr(signed_channel, "BUILD_CHANNEL", channel)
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
    assert checks.schedule.period == minutes * 60
    assert f"{minutes} นาที" in panel.note.text() and "เปิดโปรแกรม" in panel.note.text()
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
