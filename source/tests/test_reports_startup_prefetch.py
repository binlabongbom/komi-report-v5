"""Startup ordering tests using report doubles; no database or network reads."""

from types import SimpleNamespace

import pytest
from PyQt6.QtWidgets import QApplication

import app


@pytest.fixture(autouse=True)
def isolated_database():
    # Override the suite's database fixture: these orchestration tests need none.
    yield


def _prewarm_window(events):
    overview = object()
    report = SimpleNamespace(
        prepare_overview=lambda: events.append("overview request"),
        prewarm_tab=lambda index: events.append(("tab", index)),
    )
    return SimpleNamespace(
        _reports_index=2, pg_overview=overview, pg_history=report, _quitting=False,
        isVisible=lambda: True, stack=SimpleNamespace(currentWidget=lambda: overview),
        _load_deferred_page=lambda index: events.append(("load", index)) or report,
    )


def test_prewarm_starts_overview_without_opening_other_pages():
    # หน้าต่างต้องแสดงก่อนเริ่มเตรียมรายงานตามข้อกำหนดการเปิดโปรแกรม 5.2.6
    events = []
    window = _prewarm_window(events)
    app.MainWindow._prewarm_reports_tab(window, 0)
    assert events == [("load", 2), "overview request"]


def test_startup_refresh_marks_deferred_reports_dirty_without_loading_them():
    events = []
    window = _prewarm_window(events)
    window._background_started = False
    window._page_widgets = [window.pg_overview, object(), window.pg_history]
    window._dirty_pages = set()
    window._deferred_pages = {2: object()}
    window.status_lbl = SimpleNamespace(setText=lambda text: None)
    window.pg_history.invalidate_data = lambda: events.append("invalidate")
    window._refresh_visible_page = lambda: events.append("visible refresh")

    app.MainWindow._refresh_all(window)
    assert events == ["invalidate", "visible refresh"]
    assert 2 in window._dirty_pages
    app.MainWindow._prewarm_reports_tab(window, 0)
    assert events == ["invalidate", "visible refresh", ("load", 2), "overview request"]


def test_hidden_start_preserves_deferred_initial_refresh():
    events = []
    window = _prewarm_window(events)
    window._startup_refresh_pending = True
    window.isVisible = lambda: False
    for index in (0, 1, 2):
        app.MainWindow._prewarm_reports_tab(window, index)
    assert window._startup_refresh_pending is True
    assert not events


@pytest.mark.parametrize("quitting", [False, True])
def test_report_jobs_shutdown_only_on_actual_exit(monkeypatch, quitting):
    events = []
    monkeypatch.setattr(app, "get_cfg", lambda *_args: "1")
    monkeypatch.setattr(app.QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    window = SimpleNamespace(
        _quitting=quitting,
        _background_started=False,
        pg_history=SimpleNamespace(shutdown_report_loading=lambda: events.append("report shutdown")),
        tray=SimpleNamespace(showMessage=lambda *_args: None),
        polling=SimpleNamespace(stop=lambda: events.append("polling stop")),
        registration=SimpleNamespace(stop=lambda: None),
        web_service=SimpleNamespace(stop=lambda: None),
        hide=lambda: events.append("hidden"),
        findChildren=lambda _: [SimpleNamespace(shutdown=lambda: events.append("read shutdown"))],
    )
    window._stop_ui_work = lambda: app.MainWindow._stop_ui_work(window)
    event = SimpleNamespace(
        accept=lambda: events.append("accepted"),
        ignore=lambda: events.append("ignored"),
    )

    app.MainWindow.closeEvent(window, event)

    assert events == (["report shutdown", "read shutdown", "polling stop", "accepted"] if quitting else ["hidden", "ignored"])


def test_prewarm_yields_between_users_and_printers_and_only_schedules_once(monkeypatch):
    timers = []
    events = []

    class Timer:
        def __init__(self, parent):
            self.parent = parent
            self.timeout = SimpleNamespace(connect=lambda callback: setattr(self, "callback", callback))
            timers.append(self)

        def setSingleShot(self, value):
            assert value is True

        def start(self, delay):
            self.delay = delay

    monkeypatch.setattr(app, "QTimer", Timer)
    window = SimpleNamespace(_prewarm_reports_tab=lambda index: events.append(index))

    app.MainWindow._schedule_reports_prewarm(window)
    app.MainWindow._schedule_reports_prewarm(window)

    assert events == []  # scheduling must leave the UI event loop available
    assert len(timers) == 3
    assert 0 < timers[0].delay < timers[1].delay < timers[2].delay
    assert all(timer.parent is window for timer in timers)
    for index, timer in enumerate(timers):
        timer.callback()
        assert events == list(range(index + 1))


def test_prewarm_uses_loaded_report_and_stops_when_quitting():
    events = []
    window = _prewarm_window(events)
    app.MainWindow._prewarm_reports_tab(window, 1)
    window._quitting = True
    app.MainWindow._prewarm_reports_tab(window, 2)
    assert events == [("load", 2), ("tab", 1)]


def test_show_schedules_after_window_is_visible():
    events = []
    window = SimpleNamespace(
        showMaximized=lambda: events.append("shown"),
        raise_=lambda: events.append("raised"),
        activateWindow=lambda: events.append("activated"),
        _schedule_reports_prewarm=lambda: events.append("scheduled"),
    )

    app.MainWindow._show_main_window(window)

    assert events == ["shown", "raised", "activated", "scheduled"]


@pytest.mark.parametrize("deferred", [False, True])
def test_reports_open_hook_runs_once_after_navigation_without_double_refresh(monkeypatch, deferred):
    events, queued = [], []
    buttons = [SimpleNamespace(index=i, set_active=lambda _active: None) for i in range(5)]
    stack = SimpleNamespace(index=0)
    stack.currentIndex = lambda: stack.index

    def select(index):
        stack.index = index
        events.append(("selected", index))

    stack.setCurrentIndex = select
    window = SimpleNamespace(
        nav_btns=buttons, stack=stack, _settings_index=3, _reports_index=2,
        _deferred_pages={2: object()} if deferred else {}, _dirty_pages={2},
        _ui_ready=True, _quitting=False,
        _load_deferred_page=lambda index: events.append(("load", index)),
        _refresh_visible_page=lambda: events.append("extra refresh"),
        polling=SimpleNamespace(peer_history=SimpleNamespace(
            request_report_sync=lambda: events.append("sync"),
        )),
        pg_history=SimpleNamespace(on_reports_opened=lambda: events.append("opened")),
    )
    window._finish_deferred_navigation = lambda index: app.MainWindow._finish_deferred_navigation(window, index)
    monkeypatch.setattr(app.QTimer, "singleShot", lambda _delay, callback: queued.append(callback))
    app.MainWindow._nav(window, buttons[2])
    if deferred:
        assert events == [("selected", 2)] and len(queued) == 1
        queued.pop()()
    assert not queued
    assert events == [("selected", 2), ("load", 2), "sync", "opened"]
    assert not window._dirty_pages


def test_stale_report_timer_does_not_load_reports_after_navigation():
    events = []
    window = _prewarm_window(events)
    window.stack.currentWidget = lambda: object()
    window.stack.currentIndex = lambda: 1
    window._ui_ready = True
    for index in (0, 1, 2):
        app.MainWindow._prewarm_reports_tab(window, index)
    app.MainWindow._finish_deferred_navigation(window, 2)
    assert not events


def test_visible_reports_reuses_prefetched_generation(monkeypatch):
    events = []
    report = SimpleNamespace(
        refresh_visible_cached=lambda: events.append("cached"),
        refresh_visible=lambda: events.append("forced"),
        refresh=lambda: events.append("legacy"),
    )
    window = SimpleNamespace(
        stack=SimpleNamespace(currentIndex=lambda: 0),
        _dirty_pages={0},
        _deferred_pages={},
        _page_widgets=[report],
        _quitting=False,
    )
    monkeypatch.setattr(app, "apply_language", lambda _page: None)
    monkeypatch.setattr(app.QTimer, "singleShot", lambda _delay, callback: callback())

    app.MainWindow._refresh_visible_page(window)
    app.MainWindow._refresh_visible_page(window)

    assert events == ["cached"]
    assert not window._dirty_pages


def test_data_updates_invalidate_reports_before_visible_refresh(monkeypatch):
    events = []
    window = SimpleNamespace(
        _data=[None, None, None],
        _quitting=False,
        _background_started=False,
        _page_widgets=[object(), object(), object()],
        _dirty_pages=set(),
        pg_history=SimpleNamespace(invalidate_data=lambda: events.append("invalidate")),
        _refresh_visible_page=lambda: events.append("refresh"),
        status_lbl=SimpleNamespace(setText=lambda _text: None),
    )

    app.MainWindow._refresh_all(window)

    assert events == ["invalidate", "refresh"]
    assert window._dirty_pages == {0, 1, 2}


def test_splash_uses_indeterminate_activity_without_percentage():
    qt_app = QApplication.instance() or QApplication([])
    splash = app.SplashScreen()
    try:
        splash.show()
        qt_app.processEvents()
        assert splash._activity.isVisible()
        assert splash._activity.minimum() == splash._activity.maximum() == 0
        assert splash._activity.isTextVisible() is False
        splash.set_message("กำลังเตรียม Reports Overview...")
        assert "Reports Overview" in splash._msg_lbl.text()
    finally:
        splash.close()
