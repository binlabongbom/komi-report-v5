"""Desktop release checks shared by Settings and the automatic timer."""
from __future__ import annotations

import logging
from pathlib import Path
from threading import Event

from PyQt6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from database import get_db_path
from i18n import tr
from services import github_updates, update_service
from services.build_edition import is_offline_edition
from services.update_service import UpdateBlocked, UpdateManager, configured_policy
from widgets import btn

log = logging.getLogger(__name__)


def failure_message(code):
    """Operator actions only; no retry, acceptance or apply policy is changed."""
    github_errors = {
        'github_unavailable': ('ติดต่อ GitHub ไม่สำเร็จ ลองตรวจอีกครั้งเมื่อเชื่อมต่อได้', 'Could not reach GitHub. Check again when connected.'),
        'github_access_limited': ('GitHub จำกัดการเข้าถึงชั่วคราว ลองตรวจภายหลัง', 'GitHub limited this request. Try again later.'),
        'github_installer_missing': ('พบรุ่นใหม่ แต่ผู้เผยแพร่ยังไม่ได้แนบตัวติดตั้ง Windows x64', 'A new release is published without its Windows x64 installer.'),
        'github_invalid_release': ('ข้อมูลรุ่นหรือข้อมูลตรวจสอบไฟล์บน GitHub ไม่ครบ', 'GitHub release or file verification metadata is invalid.'),
        'github_untrusted_redirect': ('ที่อยู่ดาวน์โหลดอยู่นอกแหล่งเผยแพร่ GitHub ของโปรแกรม', 'The download address is outside the GitHub release channel.'),
        'artifact_digest_mismatch': ('ไฟล์ที่ดาวน์โหลดไม่ตรงกับ SHA-256 ของรุ่น จึงหยุดก่อนเปิดตัวติดตั้ง', 'The downloaded file did not match the release SHA-256. Setup was stopped.'),
        'untrusted_publisher': ('ตรวจสอบลายเซ็น ผู้เผยแพร่ หรือรุ่นของตัวติดตั้งไม่ผ่าน', 'Installer signature, publisher or version verification failed.'),
        'github_launch_failed': ('Windows ยังเปิดตัวติดตั้งไม่สำเร็จ กดตรวจอีกครั้งเพื่อเปิดใหม่', 'Windows could not open Setup. Check again to retry.'),
        'github_backup_failed': ('สำรองฐานข้อมูลไม่สำเร็จ ตรวจพื้นที่ว่างและสิทธิ์ในโฟลเดอร์ข้อมูล แล้วลองอีกครั้ง', 'Database backup failed. Check free space and permissions in the data folder, then retry.'),
        'github_deferred': ('พักการเปิดตัวติดตั้งไว้ ตรวจอีกครั้งเมื่อพร้อม', 'Setup was deferred. Check again when ready.'),
    }
    if code in github_errors:
        return tr(*github_errors[code])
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
    completed = pyqtSignal(object, bool)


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
            log.warning("Update check did not finish", exc_info=True)
            self.result.completed.emit("failed", False)
        else:
            self.result.completed.emit(value or "", True)


class ReleaseChecks(QObject):
    started = pyqtSignal()
    completed = pyqtSignal(str, bool)

    def __init__(self, parent=None, *, registration=None, load_policy=None, database_path=None):
        super().__init__(parent)
        self.load_policy = load_policy or configured_policy
        self.database_path = database_path or get_db_path
        self.work = None
        self.registration = registration
        self.available_version = ""
        self.github_result = None
        self.last_result = None
        self.cancel_github = Event()
        if parent is not None:
            parent.destroyed.connect(self.cancel_github.set)

    def uses_github(self):
        # A build with a pinned local policy must never fall back on a policy error.
        return (update_service.windows_installer_supported() and update_service.TRUSTED_POLICY_SHA256 is None
                and self.load_policy() is None and not is_offline_edition())

    def availability(self):
        if is_offline_edition():
            return "offline"
        github = self.uses_github()
        if not github and self.load_policy() is None:
            return "unconfigured"
        if self.registration is None:
            return "ready" if github else "registration"
        try:
            mode = self.registration.snapshot().get("mode")
        except Exception:
            log.debug("Could not read registration mode during update check", exc_info=True)
            return "registration"
        if mode == "offline":
            return "offline"
        return "ready" if github or mode == "online" else "registration"

    def online(self):
        return self.availability() == "ready"

    def submit(self, *, withdraw=False, automatic=False):
        if self.work is not None:
            return
        policy = self.load_policy()
        if not withdraw and self.uses_github() and self.online():
            database = Path(self.database_path())
            self.cancel_github.clear()
            self.work = _Work(lambda: github_updates.check(
                database, automatic=automatic, cancelled=self.cancel_github.is_set))
        elif policy is None or (not withdraw and not self.online()):
            self._finished("policy_unavailable", False)
            return
        else:
            manager = UpdateManager(Path(self.database_path()), policy)
            self.work = _Work(manager.cancel if withdraw else lambda: manager.prepare(automatic=automatic))
        self.work.result.completed.connect(self._finished)
        self.started.emit()
        QThreadPool.globalInstance().start(self.work)

    def _finished(self, value, ok):
        self.work = None
        self.github_result = value if isinstance(value, github_updates.CheckResult) else None
        if self.github_result is not None:
            value = self.github_result.version
        self.last_result = (value, ok)
        self.available_version = value if ok else ""
        self.completed.emit(value, ok)


def start_automatic_checks(window):
    checks = window.release_checks
    if ((checks.load_policy() is None and not checks.uses_github())
            or getattr(window, "_approved_release_timer", None) is not None):
        return
    timer = QTimer(checks)
    timer.setInterval(6 * 60 * 60 * 1000)
    timer.timeout.connect(lambda: checks.submit(automatic=True))
    window._approved_release_timer = timer
    resume_pending = False

    def sync_timer(*_):
        nonlocal resume_pending
        # Registration may finish after the first paint. Only check once
        # when it becomes available, not on every registration heartbeat.
        if not checks.online():
            resume_pending = False
            checks.cancel_github.set()
            timer.stop()
        elif not timer.isActive():
            timer.start()
            # A cancelled download may still be unwinding when the user goes online.
            resume_pending = checks.work is not None and checks.cancel_github.is_set()
            if not resume_pending:
                checks.submit(automatic=True)

    def resume_after_cancel(*_):
        nonlocal resume_pending
        if resume_pending:
            resume_pending = False
            if timer.isActive() and checks.online():
                checks.submit(automatic=True)

    checks.completed.connect(resume_after_cancel)
    if hasattr(checks.registration, "status_changed"):
        checks.registration.status_changed.connect(sync_timer)
    QTimer.singleShot(0, sync_timer)


class UpdateNotice(QToolButton):
    """A single sidebar shortcut, shared by manual and scheduled checks."""

    def __init__(self, checks):
        super().__init__()
        from ui.styles.shell import SIDEBAR_UPDATE
        self.checks = checks
        self.setObjectName("sidebar_update")
        self.setProperty("i18n_data", True)
        self.setStyleSheet(SIDEBAR_UPDATE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(40)
        self.setIconSize(QSize(22, 22))
        self.setIcon(self._update_icon())
        checks.completed.connect(self.refresh)
        if hasattr(checks.registration, "status_changed"):
            checks.registration.status_changed.connect(self.refresh)
        self.refresh()

    @staticmethod
    def _update_icon():
        pixmap = QPixmap(66, 66)
        pixmap.setDevicePixelRatio(3)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#91DAFF"), 2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(1, 3, 17, 17, 75 * 16, 300 * 16)
        painter.drawLine(10, 15, 10, 8)
        painter.drawLine(7, 11, 10, 8)
        painter.drawLine(13, 11, 10, 8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#FFC857"))
        painter.drawEllipse(15, 1, 6, 6)
        painter.end()
        return QIcon(pixmap)

    def refresh(self, *_):
        version = self.checks.available_version
        last = self.checks.last_result
        needs_attention = last in {("github_launch_failed", False), ("github_backup_failed", False)}
        if not (version or needs_attention) or not self.checks.online():
            self.hide()
            return
        if needs_attention:
            self.setText(tr("ตรวจอัปเดต", "Check update"))
            description = failure_message(last[0])
        else:
            self.setText(tr("มีอัปเดต {version}", "Update {version}").format(version=version))
            description = tr("ดูรายละเอียดอัปเดตรุ่น {version}", "View update details for version {version}").format(version=version)
        self.setAccessibleName(description)
        self.setToolTip(description)
        self.show()

    def _apply_i18n_visibility(self, _language):
        self.refresh()


class UpdatePanel(QWidget):
    def __init__(self, parent=None, *, registration=None, checks=None):
        super().__init__(parent)
        self.setObjectName('approved_update_panel')
        from ui.styles.settings import ADVANCED_STATUS, review_panel_qss
        self.setStyleSheet(review_panel_qss('approved_update_panel'))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(9)
        self.title = QLabel()
        layout.addWidget(self.title)
        self.version = QLabel()
        self.version.setProperty("i18n_data", True)
        self.version.setStyleSheet(ADVANCED_STATUS)
        layout.addWidget(self.version)
        self.checks = checks if checks is not None else ReleaseChecks(self, registration=registration)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.note = QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.check = btn('', 'primary')
        self.cancel = btn('', 'outline')
        for widget in (self.title, self.status, self.note, self.check, self.cancel):
            widget.setProperty('i18n_data', True)
        actions = QHBoxLayout()
        actions.addWidget(self.check)
        actions.addWidget(self.cancel)
        actions.addStretch()
        layout.addLayout(actions)
        self.check.clicked.connect(lambda: self._submit(False))
        self.cancel.clicked.connect(lambda: self._submit(True))
        self.checks.started.connect(self._working)
        self.checks.completed.connect(self.refresh_availability)
        if hasattr(self.checks.registration, 'status_changed'):
            self.checks.registration.status_changed.connect(self.refresh_availability)
        self._presentation = ('unconfigured', '', False)
        self.refresh_availability()
        self._apply_i18n_visibility(None)

    def refresh_availability(self, *_):
        state = self.checks.availability()
        online = state == "ready"
        if online and self.checks.work is not None:
            self._working()
            return
        self.check.setEnabled(online)
        self.cancel.setVisible(not self.checks.uses_github())
        self.cancel.setEnabled(self.checks.work is None and self.checks.load_policy() is not None)
        if online and self.checks.last_result is not None:
            self._presentation = ('result', *self.checks.last_result)
        else:
            self._presentation = (state, '', False)
        self._render_status()

    def _submit(self, withdraw):
        if withdraw and self.checks.uses_github():
            if self.checks.work is not None:
                self.checks.cancel_github.set()
                self._working()
            return
        self.checks.submit(withdraw=withdraw)

    def _working(self):
        self.check.setEnabled(False)
        github = self.checks.uses_github()
        stopping = github and self.checks.cancel_github.is_set()
        self.cancel.setVisible(True)
        self.cancel.setEnabled(github and not stopping)
        self._presentation = ('stopping' if stopping else 'working', '', False)
        self._render_status()

    def _render_status(self):
        state, value, ok = self._presentation
        copy = {
            'unconfigured': ('ยังตรวจรุ่นใหม่ไม่ได้ กรุณาให้ผู้ดูแลกำหนดแหล่งอัปเดตที่อนุมัติก่อน',
                'Ask an administrator to configure an approved update source before checking for new versions.'),
            'offline': ('พักการตรวจรุ่นในโหมดออฟไลน์ · รุ่นปัจจุบันยังใช้งานได้ตามสิทธิ์เดิม',
                'Release checks are paused in offline mode. The current version retains its existing authorization.'),
            'registration': ('ยังยืนยันโหมดการลงทะเบียนไม่ได้ · ให้ผู้ดูแลตรวจการลงทะเบียนก่อน',
                'The registration mode is not confirmed. Ask an administrator to review registration first.'),
            'ready': ('พร้อมตรวจชุดรุ่นที่ได้รับอนุมัติ · ระบบยังต้องตรวจไฟล์และสิทธิ์ทุกครั้ง',
                'Ready to check an approved release. Files and authorization are verified on every check.'),
            'working': ('กำลังตรวจและเตรียมชุดไฟล์… กรุณารอผล', 'Checking and preparing files… Please wait for the result'),
            'stopping': ('กำลังยกเลิกการตรวจอัปเดต…', 'Cancelling the update check…'),
        }
        result = self.checks.github_result
        if state == 'ready' and self.checks.uses_github():
            text = tr('พร้อมตรวจรุ่นบน GitHub', 'Ready to check GitHub Releases')
        elif state != 'result':
            text = tr(*copy[state])
        elif ok and result is not None:
            github_copy = {
                'current': ('ยังไม่มีรุ่น 5.3 ที่ใหม่กว่าบน GitHub', 'No newer 5.3 release is available on GitHub.'),
                'opened': ('สำรองข้อมูลแล้วและเปิดตัวติดตั้ง {version} แล้ว บันทึกงานและเลือกออกจากโปรแกรมที่ไอคอนข้างนาฬิกาก่อนติดตั้ง',
                           'Database backed up. Setup for {version} has opened. Save your work and choose Exit from the tray icon before installing.'),
                'already_opened': ('เคยเปิดตัวติดตั้ง {version} แล้ว กดตรวจอีกครั้งเพื่อเปิดใหม่', 'Setup for {version} was opened previously. Check again to reopen it.'),
            }
            text = tr(*github_copy[result.status]).format(version=result.version)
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
        from komi_version import APP_VERSION
        self.version.setText(tr('รุ่นที่ใช้อยู่', 'Current version') + '    ' + APP_VERSION)
        self.title.setText(tr('อัปเดตโปรแกรม', 'Application updates'))
        self.note.setText(tr('ตรวจชุดไฟล์จากโฟลเดอร์ในเครื่องเท่านั้น · ไม่ดาวน์โหลดหรือติดตั้งรุ่นให้โดยอัตโนมัติ',
            'Checks use a local folder only. This panel does not automatically download or install a release.'))
        self.check.setText(tr('ตรวจและเตรียมอัปเดต', 'Check and prepare update'))
        self.cancel.setText(tr('ถอนชุดที่เตรียมไว้', 'Withdraw prepared update'))
        github = self.checks.uses_github()
        self.cancel.setVisible(not github or self._presentation[0] in ('working', 'stopping'))
        if github:
            self.cancel.setText(tr('ยกเลิก', 'Cancel'))
            self.note.setText(tr('ตรวจ GitHub เมื่อเปิดโปรแกรมและทุก 6 ชั่วโมง เมื่อพบรุ่นใหม่จะตรวจไฟล์ สำรองฐานข้อมูล และเปิดตัวติดตั้ง Windows',
                                 'Checks GitHub at startup and every 6 hours. A new release is verified and the database backed up before Windows Setup opens.'))
            self.check.setText(tr('ตรวจ GitHub และเปิดตัวติดตั้งถ้ามีรุ่นใหม่', 'Check GitHub and open Setup if available'))
        self._render_status()
