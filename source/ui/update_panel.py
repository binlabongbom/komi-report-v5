"""Local signed release checks, shared by Settings and the automatic timer."""
from __future__ import annotations

import logging
from pathlib import Path

from PyQt6.QtCore import Qt, QObject, QRunnable, QThreadPool, QTimer, pyqtSignal
from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

from database import get_db_path
from i18n import tr
from services.build_edition import is_offline_edition
from services.update_service import UpdateBlocked, UpdateManager, configured_policy
from widgets import btn

log = logging.getLogger(__name__)


def failure_message(code):
    """Operator actions only; no retry, acceptance or apply policy is changed."""
    if code == 'policy_unavailable':
        return tr('ยังไม่มีแหล่งอัปเดตที่อนุมัติ ให้ผู้ดูแลเตรียมแหล่งไฟล์และสิทธิ์ก่อนตรวจ รุ่นปัจจุบันยังไม่เปลี่ยน',
                  'No approved update source is configured. Ask an administrator to provision the source and authorization before checking. The current version is unchanged.')
    if code in {'incomplete_artifact', 'artifact_size_mismatch'}:
        return tr(
            'คัดลอกไฟล์ไม่ครบหรือขนาดไม่ตรงกับรุ่นที่อนุมัติ รอไฟล์ที่ครบแล้วลองตรวจอีกครั้ง รุ่นปัจจุบันยังไม่เปลี่ยน',
            'The local package copy is incomplete or its size differs from approval. Check again after the complete file is available. The current version is unchanged.',
        )
    if code == 'failed':
        return tr(
            'อ่านหรือเตรียมไฟล์ไม่สำเร็จ ตรวจไฟล์ต้นทางและสิทธิ์ให้พร้อมแล้วลองตรวจอีกครั้ง รุ่นปัจจุบันยังไม่เปลี่ยน',
            'The local check or preparation did not finish. Check again after verifying the source files and access. The current version is unchanged.',
        )
    if code == 'expired_or_not_newer':
        return tr(
            'แพ็กเกจหมดอายุหรือไม่ใหม่กว่ารุ่นปัจจุบัน ต้องขอรุ่นที่ใหม่กว่าซึ่งได้รับอนุมัติแล้ว ไม่ใช้แพ็กเกจเดิมนี้',
            'This package is expired or not newer than the current version. Request a newer approved release instead of using this package.',
        )
    if code == 'release_withdrawn':
        return tr(
            'รุ่นนี้ถูกยกเลิกการเตรียมไว้ การตรวจอัตโนมัติจะไม่เตรียมซ้ำ ให้ผู้ดูแลตรวจและสั่งเตรียมใหม่หากยังต้องการใช้',
            'This release was withdrawn and automatic checks will not prepare it again. An administrator must review it before manually preparing it again.',
        )
    if code in {'pending_transaction', 'recovery_required'}:
        return tr(
            'มีงานอัปเดตหรือการกู้คืนค้างอยู่ ให้ผู้ดูแลตรวจสถานะเดิมก่อนดำเนินการ ไม่แทนที่ชุดเดิมอัตโนมัติ',
            'An update or recovery is pending. Have an administrator review the existing state before continuing; it is not replaced automatically.',
        )
    return tr(
        'ชุดไฟล์หรือการอนุมัติยังไม่ผ่าน ให้ผู้ดูแลตรวจชุดที่ครบและได้รับอนุมัติก่อนใช้ รุ่นปัจจุบันยังไม่เปลี่ยน',
        'The package or its approval was not accepted. Have an administrator review the complete approved set before use. The current version is unchanged.',
    )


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
        self.setObjectName('approved_update_panel')
        from ui.styles.settings import review_panel_qss
        self.setStyleSheet(review_panel_qss('approved_update_panel'))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(9)
        self.title = QLabel()
        layout.addWidget(self.title)
        self.checks = ReleaseChecks(self, registration=registration)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.note = QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.check = btn('', 'outline')
        self.cancel = btn('', 'outline')
        for widget in (self.title, self.status, self.note, self.check, self.cancel):
            widget.setProperty('i18n_data', True)
        for button in (self.check, self.cancel):
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        self.check.clicked.connect(lambda: self._submit(False))
        self.cancel.clicked.connect(lambda: self._submit(True))
        self.checks.completed.connect(self._completed)
        if hasattr(registration, 'status_changed'):
            registration.status_changed.connect(self.refresh_availability)
        self._presentation = ('unconfigured', '', False)
        self.refresh_availability()
        self._apply_i18n_visibility(None)

    def refresh_availability(self, *_):
        if self.checks.work is not None:
            return
        available = configured_policy() is not None
        online = available and self.checks.online()
        self.check.setEnabled(online)
        self.cancel.setEnabled(available)
        state = 'ready' if online else 'registration'
        if not available:
            state = 'unconfigured'
        elif is_offline_edition():
            state = 'offline'
        elif not online and self.checks.registration is not None:
            try:
                if self.checks.registration.snapshot().get('mode') == 'offline':
                    state = 'offline'
            except Exception:
                pass
        self._presentation = (state, '', False)
        self._render_status()

    def _submit(self, withdraw):
        self.check.setEnabled(False)
        self.cancel.setEnabled(False)
        self._presentation = ('working', '', False)
        self._render_status()
        self.checks.submit(withdraw=withdraw)

    def _completed(self, value, ok):
        available = configured_policy() is not None
        self.check.setEnabled(available and self.checks.online())
        self.cancel.setEnabled(available)
        self._presentation = ('result', value, ok)
        self._render_status()

    def _render_status(self):
        state, value, ok = self._presentation
        copy = {
            'unconfigured': ('ยังไม่มีแหล่งอัปเดตที่อนุมัติ · ยังไม่เริ่มตรวจรุ่น ให้ผู้ดูแลเตรียมแหล่งไฟล์และสิทธิ์ก่อน',
                'No approved update source is configured. Checks have not started. Ask an administrator to provision the source and authorization.'),
            'offline': ('พักการตรวจรุ่นในโหมดออฟไลน์ · รุ่นปัจจุบันยังใช้งานได้ตามสิทธิ์เดิม',
                'Release checks are paused in offline mode. The current version retains its existing authorization.'),
            'registration': ('ยังยืนยันโหมดการลงทะเบียนไม่ได้ · ให้ผู้ดูแลตรวจการลงทะเบียนก่อน',
                'The registration mode is not confirmed. Ask an administrator to review registration first.'),
            'ready': ('พร้อมตรวจชุดรุ่นที่ได้รับอนุมัติ · ระบบยังต้องตรวจไฟล์และสิทธิ์ทุกครั้ง',
                'Ready to check an approved release. Files and authorization are verified on every check.'),
            'working': ('กำลังตรวจและเตรียมชุดไฟล์… กรุณารอผล', 'Checking and preparing files… Please wait for the result'),
        }
        if state != 'result':
            text = tr(*copy[state])
        elif ok and value:
            text = tr('ตรวจสอบรุ่น {version} และสร้างข้อมูลสำรองแล้ว · ยังไม่ติดตั้ง',
                      'Release {version} verified and backed up. It has not been installed.').format(version=value)
        elif ok:
            text = tr('ถอนชุดที่เตรียมไว้แล้ว · เก็บข้อมูลสำรองเดิมไว้',
                      'The prepared release was withdrawn. Its existing backup was retained.')
        else:
            text = failure_message(value)
        self.status.setText(text)

    def _apply_i18n_visibility(self, _language):
        self.title.setText(tr('อัปเดตโปรแกรม', 'Application updates'))
        self.note.setText(tr('ตรวจชุดไฟล์จากโฟลเดอร์ในเครื่องเท่านั้น · ไม่ดาวน์โหลดหรือติดตั้งรุ่นให้โดยอัตโนมัติ',
            'Checks use a local folder only. This panel does not automatically download or install a release.'))
        self.check.setText(tr('ตรวจและเตรียมอัปเดต', 'Check and prepare update'))
        self.cancel.setText(tr('ถอนชุดที่เตรียมไว้', 'Withdraw prepared update'))
        self._render_status()
