"""Local signed release checks, shared by Settings and the automatic timer."""
from __future__ import annotations

import logging
from pathlib import Path

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, QTimer, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from database import get_db_path
from i18n import tr
from services.build_edition import is_offline_edition
from services.update_service import UpdateBlocked, UpdateManager, configured_policy
from widgets import btn

log = logging.getLogger(__name__)


class _Result(QObject):
    completed = pyqtSignal(str, bool)


class _Work(QRunnable):
    def __init__(self, operation):
        super().__init__()
        self.operation = operation
        self.result = _Result()

    def run(self):
        try:
            value = self.operation()
        except UpdateBlocked as error:
            self.result.completed.emit(str(error), False)
        except Exception:
            log.warning("Local approved update verification did not finish")
            self.result.completed.emit("failed", False)
        else:
            self.result.completed.emit(value or "", True)


class ReleaseChecks(QObject):
    completed = pyqtSignal(str, bool)

    def __init__(self, parent=None, *, registration=None, load_policy=None, database_path=None):
        super().__init__(parent)
        self.load_policy = load_policy or configured_policy
        self.database_path = database_path or get_db_path
        self.work = None
        self.registration = registration

    def online(self):
        if is_offline_edition() or self.registration is None:
            return False
        try:
            return self.registration.snapshot().get("mode") == "online"
        except Exception:
            return False

    def submit(self, *, withdraw=False, automatic=False):
        if self.work is not None:
            return
        policy = self.load_policy()
        if policy is None or (not withdraw and not self.online()):
            self.completed.emit("policy_unavailable", False)
            return
        manager = UpdateManager(Path(self.database_path()), policy)
        self.work = _Work(manager.cancel if withdraw else lambda: manager.prepare(automatic=automatic))
        self.work.result.completed.connect(self._finished)
        QThreadPool.globalInstance().start(self.work)

    def _finished(self, value, ok):
        self.work = None
        self.completed.emit(value, ok)


def start_automatic_checks(window):
    if configured_policy() is None or getattr(window, "_approved_release_timer", None) is not None:
        return
    checks = ReleaseChecks(window, registration=getattr(window, "registration", None))
    timer = QTimer(checks)
    timer.setInterval(6 * 60 * 60 * 1000)
    timer.timeout.connect(lambda: checks.submit(automatic=True))
    window._approved_release_timer = timer
    timer.start()
    QTimer.singleShot(0, lambda: checks.submit(automatic=True))


class UpdatePanel(QWidget):
    def __init__(self, parent=None, *, registration=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(tr("อัปเดตโปรแกรม", "Application updates")))
        self.checks = ReleaseChecks(self, registration=registration)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        self.check = btn(tr("ตรวจและเตรียมรุ่นที่อนุมัติ", "Check and prepare an approved release"), "outline")
        self.cancel = btn(tr("ยกเลิกรุ่นที่เตรียมไว้", "Withdraw prepared release"), "outline")
        actions.addWidget(self.check)
        actions.addWidget(self.cancel)
        actions.addStretch()
        layout.addLayout(actions)
        self.check.clicked.connect(lambda: self._submit(False))
        self.cancel.clicked.connect(lambda: self._submit(True))
        self.checks.completed.connect(self._completed)
        if hasattr(registration, "status_changed"):
            registration.status_changed.connect(self.refresh_availability)
        self.refresh_availability()

    def refresh_availability(self, *_):
        if self.checks.work is not None:
            return
        available = configured_policy() is not None
        online = available and self.checks.online()
        self.check.setEnabled(online)
        self.cancel.setEnabled(available)
        if not available:
            self.status.setText(tr("ยังไม่ได้กำหนดแหล่งรุ่นและผู้ลงนามที่อนุมัติ", "An approved release source and signer have not been provisioned."))
        elif not online:
            self.status.setText(tr("พักการตรวจรุ่นขณะใช้งานออฟไลน์", "Release checks are paused while offline."))
        else:
            self.status.setText(tr("ตรวจรุ่นที่อนุมัติจากตำแหน่งในเครื่องโดยอัตโนมัติ", "Approved releases are checked automatically in the configured local folder."))

    def _submit(self, withdraw):
        self.check.setEnabled(False)
        self.cancel.setEnabled(False)
        self.status.setText(tr("กำลังดำเนินการ…", "Working…"))
        self.checks.submit(withdraw=withdraw)

    def _completed(self, value, ok):
        available = configured_policy() is not None
        self.check.setEnabled(available and self.checks.online())
        self.cancel.setEnabled(available)
        if ok and value:
            self.status.setText(tr(f"ตรวจสอบรุ่น {value} และสร้างข้อมูลสำรองแล้ว", f"Release {value} verified and backed up."))
        elif ok:
            self.status.setText(tr("ยกเลิกรุ่นที่เตรียมไว้แล้ว เก็บข้อมูลสำรองไว้แล้ว", "The prepared release was withdrawn. Its backup was retained."))
        else:
            self.status.setText(tr("ดำเนินการไม่สำเร็จ โปรดตรวจรุ่นที่อนุมัติและข้อมูลสำรอง", "Could not complete the operation. Check the approved release and backup."))
