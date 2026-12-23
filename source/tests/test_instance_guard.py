from __future__ import annotations

import gc
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtNetwork import QLocalSocket
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication

from services.instance_guard import SingleInstanceGuard


@pytest.mark.parametrize("command", [b"activate", b"open-web", None])
def test_pending_activation_survives_python_gc(tmp_path, monkeypatch, command):
    """ทดสอบการเปิดซ้ำตอนโปรแกรมรับสายแล้ว แต่ยังไม่ได้รับคำสั่ง"""
    app = QApplication.instance() or QApplication([])
    primary = SingleInstanceGuard(tmp_path / "activation.lock")
    client = QLocalSocket()
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda typ, value, tb: errors.append(value))
    web = QSignalSpy(primary.web_open_requested)
    desktop = QSignalSpy(primary.activation_requested)
    try:
        assert primary.acquire() and primary.server is not None
        client.connectToServer(primary.server_name)
        assert client.waitForConnected(1000)
        app.processEvents()
        QTest.qWait(15)
        gc.collect()
        app.processEvents()
        if command is not None:
            client.write(command)
            client.flush()
        QTest.qWait(350)
        assert not errors
        assert bytes(client.readAll()) == b"ok"
        assert (len(desktop), len(web)) == ((0, 1) if command == b"open-web" else (1, 0))
    finally:
        client.abort()
        primary.release()
        app.processEvents()


def test_second_launch_notifies_the_running_instance(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "komi.instance.lock"
    primary = SingleInstanceGuard(path)
    secondary = SingleInstanceGuard(path)
    spy = QSignalSpy(primary.activation_requested)
    try:
        assert primary.acquire() is True
        assert secondary.acquire() is False
        assert len(spy) or spy.wait(500)
        assert len(spy) == 1
    finally:
        secondary.release()
        primary.release()
        app.processEvents()


def test_lock_can_be_acquired_after_clean_release(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "komi.instance.lock"
    first = SingleInstanceGuard(path)
    second = SingleInstanceGuard(path)
    assert first.acquire() is True
    first.release()
    app.processEvents()
    try:
        assert second.acquire() is True
    finally:
        second.release()


def test_web_shortcut_notifies_the_same_desktop_with_web_command(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "komi.instance.lock"
    primary, secondary = SingleInstanceGuard(path), SingleInstanceGuard(path)
    web_spy = QSignalSpy(primary.web_open_requested)
    activation_spy = QSignalSpy(primary.activation_requested)
    try:
        assert primary.acquire()
        assert not secondary.acquire(command="open-web")
        assert len(web_spy) or web_spy.wait(500)
        assert len(web_spy) == 1
        assert len(activation_spy) == 0
    finally:
        secondary.release()
        primary.release()
        app.processEvents()
