from __future__ import annotations

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import sys
from time import monotonic

from PyQt6.QtCore import QLockFile
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
import pytest

from services import agent_handoff
from services.background_agent import desktop_lock_path


# โปรเซสลูกนี้ทดสอบเฉพาะลำดับการรับส่งสัญญาณกับไฟล์ล็อกในพื้นที่จำลอง
# ตัวอ่านแยกของ 5.3 ยังคงถูกปฏิเสธตามนโยบายจริงและตรวจแยกด้านล่าง
CHILD = r'''
import os, sys, time
from pathlib import Path
from PyQt6.QtCore import QCoreApplication, QLockFile
from services.agent_handoff import clean_rendezvous
from services.background_agent import desktop_lock_path
application = QCoreApplication(sys.argv)
directory = Path(sys.argv[sys.argv.index("--handoff") + 1])
db = Path(os.environ["KOMI_V53_DB_PATH"])
started = Path(os.environ['TEST_STARTED'])
assert db.parent == started.parent
lock = QLockFile(str(desktop_lock_path(db)))
lock.setStaleLockTime(0)
deadline = time.monotonic() + 12
(directory / "ready").touch()
try:
    while not (directory / "cancel").exists():
        if time.monotonic() >= deadline:
            raise SystemExit(4)
        if (directory / "commit").exists() and lock.tryLock(0):
            started.touch()
            lock.unlock()
            break
        time.sleep(0.025)
finally:
    clean_rendezvous(directory)
'''


def test_actual_separate_agent_is_blocked_before_starting_a_reader(tmp_path):
    import subprocess

    directory = tmp_path / "handoff"
    directory.mkdir()
    db = tmp_path / "unused.sqlite3"
    child = subprocess.run(
        [sys.executable, "-c", "from services import background_agent; raise SystemExit(background_agent.main())",
         "--tray", "--handoff", str(directory)],
        cwd=Path(__file__).resolve().parents[1],
        env=dict(os.environ, KOMI_V53_DB_PATH=str(db)),
        capture_output=True, text=True, timeout=15,
    )
    assert child.returncode == 3
    assert "collector_cutover_authority_unavailable" in child.stderr
    assert not db.exists() and not (directory / "ready").exists()


def wait_until(condition, seconds=15):
    deadline = monotonic() + seconds
    while not condition() and monotonic() < deadline:
        QTest.qWait(20)
    assert condition()


@pytest.mark.parametrize("commit", [True, False])
def test_real_child_waits_for_commit_and_desktop_drain(monkeypatch, tmp_path, commit):
    app = QApplication.instance() or QApplication([])
    database = tmp_path / "isolated.sqlite3"
    marker = tmp_path / "started"
    monkeypatch.setattr(agent_handoff, "get_db_path", lambda: database)
    monkeypatch.setattr(agent_handoff, "launch_command", lambda: [sys.executable, "-c", CHILD])
    monkeypatch.setenv("TEST_STARTED", str(marker))
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1]))
    desktop = QLockFile(str(desktop_lock_path(database)))
    assert desktop.tryLock(0)
    handoff = agent_handoff.AgentHandoff()
    ready, failures = [], []
    handoff.ready.connect(lambda: ready.append(True))
    handoff.failed.connect(failures.append)
    try:
        handoff.start()
        wait_until(lambda: ready or failures)
        assert ready and not failures
        assert not marker.exists()
        if commit:
            assert handoff.commit()
            QTest.qWait(250)
            assert not marker.exists(), "child started before old desktop released ownership"
            desktop.unlock()
            wait_until(marker.exists)
        else:
            handoff.cancel()
        wait_until(lambda: handoff.process.poll() is not None)
        assert handoff.process.returncode == 0
        assert marker.exists() == commit
        assert not handoff.directory.exists()
    finally:
        desktop.unlock()
        handoff.timer.stop()
        if handoff.process is not None and handoff.process.poll() is None:
            handoff.process.kill()
            handoff.process.wait(timeout=5)
        agent_handoff.clean_rendezvous(handoff.directory)
        app.processEvents()


def test_launch_failure_reports_failure_without_committing(monkeypatch):
    app = QApplication.instance() or QApplication([])
    handoff = agent_handoff.AgentHandoff()
    failures = []
    handoff.failed.connect(failures.append)
    def fail(*args, **kwargs):
        raise OSError("synthetic launch failure")
    monkeypatch.setattr(agent_handoff.subprocess, "Popen", fail)
    handoff.start()
    assert failures == ["launch_failed"]
    assert not handoff.committed
    assert not handoff.directory.exists()
    app.processEvents()


def test_cancelled_or_unready_handoff_cannot_be_committed(monkeypatch):
    from types import SimpleNamespace
    app = QApplication.instance() or QApplication([])
    handoff = agent_handoff.AgentHandoff()
    process = SimpleNamespace(poll=lambda: None)
    monkeypatch.setattr(agent_handoff.subprocess, "Popen", lambda *a, **kw: process)
    ready = []
    handoff.ready.connect(lambda: ready.append(True))
    try:
        handoff.start()
        assert not handoff.commit()
        (handoff.directory / "ready").touch()
        handoff.cancel()
        handoff.check()
        assert not ready
        assert not handoff.commit()
        assert not (handoff.directory / "commit").exists()
    finally:
        handoff.timer.stop()
        agent_handoff.clean_rendezvous(handoff.directory)
        app.processEvents()
