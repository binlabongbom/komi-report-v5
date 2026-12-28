"""ตรวจจังหวะเปิดรายงานกับ Qt จริง โดยจำลองงานอ่านและผลลัพธ์ของรายงาน"""
from concurrent.futures import Future
from datetime import datetime
from threading import Event
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtTest import QTest

import app
from services.device_config import DeviceConfig
from test_reports_background_loading import snapshot, wait_until
from test_startup_sync import _Registration
from ui.reports import page as report_page


@pytest.fixture
def shell(monkeypatch):
    # แยกการทดสอบจากบริการภายนอกและถาดระบบ ใช้ฐานชั่วคราวของ conftest
    monkeypatch.setattr(app, "V52RuntimeCoordinator", _Registration)
    monkeypatch.setattr(_Registration, "meter_observed", lambda *_: None)
    monkeypatch.setattr(app, "web_service_manager", lambda: SimpleNamespace(stop=lambda: None))
    monkeypatch.setattr(app.MainWindow, "_install_network_recovery_monitor", lambda self: None)
    monkeypatch.setattr(app.MainWindow, "_build_tray", lambda self: setattr(self, "tray", None))
    window = app.MainWindow()
    try:
        polling = window.polling
        polling.repository.replace_all([DeviceConfig(0, "Printer", "192.0.2.10", serial="TEST")])
        monkeypatch.setattr(polling, "_post_verified_meter_gaps", lambda: None)
        page = window._load_deferred_page(window._reports_index)
        window._background_started = window._registration_collection_ready = True
        window._startup_poll_pending = False
        window.pg_overview._refresh_read_action()
        yield window, page
    finally:
        window._quitting = True
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("entry", ["overview", "devices"])
def test_open_report_at_read_completion_never_uses_old_snapshot(shell, monkeypatch, entry):
    window, page = shell
    future = Future()
    requests, reads = [], []

    def submit(operation, device, force_web):
        requests.append((device.slot, force_web))
        return future

    def load(*args, **kwargs):
        reads.append("13:00" if future.done() else "12:00")
        return snapshot("2026-09-08T" + reads[-1] + ":00")

    monkeypatch.setattr(window.polling.executor, "submit", submit)
    monkeypatch.setattr(report_page, "load_report_snapshot", load)
    page.prepare_overview()
    wait_until(lambda: bool(page._snapshot_cache))
    if entry == "devices":
        window.nav_btns[window._page_widgets.index(window.pg_import)].click()
        window.pg_import.sync_button.click()
    else:
        window.pg_overview.btn_sync_now.click()
    assert requests == [(0, True)]
    stamp = datetime.now().astimezone().isoformat()
    window.polling.repository.update_runtime(0, status="online", checked_at=stamp, success_at=stamp)
    future.set_result(True)
    # เปิดรายงานทันทีที่เห็นข้อความสำเร็จ ก่อน Qt ประมวลผล timer รอบถัดไป
    assert "1/1" in window.pg_overview.read_feedback.text()
    assert not page._snapshot_cache
    window.nav_btns[window._reports_index].click()
    wait_until(lambda: "13:00" in page.report_center.updated_label.text())
    QTest.qWait(200)
    assert reads == ["12:00", "13:00"]


def test_report_automatically_recovers_on_peer_commit_without_user_review(shell, monkeypatch):
    from services.report_source_consistency import ReportSourceAmbiguity

    window, page = shell
    cloud = page.report_center
    sync, alerts = [], []
    ready = Event()

    def load(*args, **kwargs):
        if not ready.is_set():
            raise ReportSourceAmbiguity()
        return snapshot("2026-09-08T13:00:00")

    monkeypatch.setattr(report_page, "load_report_snapshot", load)
    monkeypatch.setattr(window.polling.peer_history, "request_report_sync", lambda: sync.append(True))
    monkeypatch.setattr(report_page.QMessageBox, "warning", lambda *a: alerts.append(a))
    window.nav_btns[window._reports_index].click()
    wait_until(lambda: cloud._total_unverified)
    assert sync == [True]
    assert not cloud.export_button.isEnabled() and cloud.retry_button.isHidden()
    page._report_export_failed(ReportSourceAmbiguity())
    page._export_report_center_excel()
    assert not alerts and not cloud.export_button.isEnabled()
    for language in ("en", "th"):
        message = ReportSourceAmbiguity.message(language)
        assert "administrator" not in message and "ผู้ดูแล" not in message
    ready.set()
    window.polling.device_updated.emit(0)
    wait_until(lambda: not cloud._total_unverified and "13:00" in cloud.updated_label.text())
    assert cloud.error_label.isHidden() and not alerts and sync == [True]


def test_peer_update_replaces_running_load_even_if_it_finishes_late(shell, monkeypatch):
    window, page = shell
    started, release = Event(), Event()
    reads = []

    def load(*args, **kwargs):
        hour = 12 + len(reads)
        reads.append(hour)
        if hour == 12:
            started.set()
            release.wait(5)
        return snapshot(f"2026-09-08T{hour}:00:00")

    monkeypatch.setattr(report_page, "load_report_snapshot", load)
    window.nav_btns[window._reports_index].click()
    try:
        wait_until(started.is_set)
        _, cancelled = next(iter(page._snapshot_jobs.values()))
        # ฝั่งผู้รับไม่มี reading_saved หลังรับข้อมูลจาก peer จะได้ device_updated
        window.polling.device_updated.emit(0)
        assert cancelled.is_set()
        wait_until(lambda: "13:00" in page.report_center.updated_label.text())
    finally:
        release.set()
    wait_until(lambda: not page._snapshot_jobs)
    assert "13:00" in page.report_center.updated_label.text()
    window.polling.device_updated.emit(0)
    wait_until(lambda: "14:00" in page.report_center.updated_label.text())
    assert reads == [12, 13, 14]
