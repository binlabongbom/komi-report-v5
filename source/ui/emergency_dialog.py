"""Exchange a signed installation request for a permanent, device-bound grant."""

from pathlib import Path

from PyQt6.QtCore import QObject, Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLabel, QVBoxLayout

from i18n import tr
from ui.policy import issuer_available, unavailable_issuer_message
from widgets import btn


class _ActivationWorker(QObject):
    finished = pyqtSignal(bool)

    def __init__(self, runtime, grant_path):
        super().__init__()
        self.runtime, self.grant_path = runtime, grant_path

    def run(self):
        try:
            self.runtime.activate_emergency(self.grant_path)
        except Exception:
            self.finished.emit(False)
        else:
            self.finished.emit(True)


class EmergencyDialog(QDialog):
    def __init__(self, runtime, parent=None):
        super().__init__(parent)
        self.runtime = runtime
        self.setObjectName('emergency_request')
        from ui.styles.history_preview import dialog_qss
        self.setStyleSheet(dialog_qss('emergency_request'))
        self.resize(680, 300)
        self._message_key = 'initial'
        self.setWindowTitle(tr("โหมดฉุกเฉิน", "Emergency mode"))
        self.setMinimumWidth(400)
        self.thread = self.worker = None
        self._success = False
        layout = QVBoxLayout(self)
        self.steps = QLabel()
        self.steps.setWordWrap(True)
        self.steps.setProperty('i18n_data', True)
        self.steps.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.steps)
        self.status = QLabel(
            tr(
                "ส่งออกคำขอให้ผู้ดูแล แล้วนำเข้าไฟล์อนุมัติที่ลงนามสำหรับเครื่องนี้เพื่อใช้งานออฟไลน์ถาวร",
                "Export a request for your administrator, then import the signed authorization for this computer to use it offline permanently.",
            )
        )
        self.status.setWordWrap(True)
        self.status.setProperty('i18n_data', True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        actions.addStretch()
        self.cancel_button = btn(tr("ยกเลิก", "Cancel"), "outline")
        self.export_button = btn(tr("ส่งออกคำขอ", "Export request"), "outline")
        self.import_button = btn(tr("นำเข้าไฟล์อนุมัติ", "Import authorization"), "primary")
        self.cancel_button.clicked.connect(self.reject)
        self.export_button.clicked.connect(self._export)
        self.import_button.clicked.connect(self._import)
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.export_button)
        actions.addWidget(self.import_button)
        layout.addLayout(actions)
        for widget in (self.cancel_button, self.export_button, self.import_button):
            widget.setProperty('i18n_data', True)
        self._apply_i18n_visibility(None)

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(
            self, tr("ส่งออกคำขอ", "Export request"), "KOMI.komirequest", "KOMI (*.komirequest)"
        )
        if not path:
            return
        target = Path(path)
        if not target.suffix:
            target = target.with_suffix(".komirequest")
        try:
            self.runtime.create_emergency_request(target)
        except Exception:
            self._set_status('request_failed')
        else:
            self._set_status('request_created')

    def _import(self):
        if self.thread is not None:
            return
        path, _ = QFileDialog.getOpenFileName(
            self, tr("นำเข้าไฟล์อนุมัติ", "Import authorization"), "", "KOMI (*.komilicense)"
        )
        if not path:
            return
        self.import_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.cancel_button.setEnabled(False)
        self._set_status('verifying')
        self._success = False
        self.thread = QThread(self)
        self.worker = _ActivationWorker(self.runtime, Path(path))
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.finished.connect(self._record_result)
        self.worker.finished.connect(self.thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self._finish)
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.start()

    def _record_result(self, success):
        self._success = success

    def _finish(self):
        self.thread = self.worker = None
        if self._success:
            self.runtime.configuration_changed()
            self.accept()
            return
        self._set_status('invalid')
        self.export_button.setEnabled(True)
        self.import_button.setEnabled(True)
        self.cancel_button.setEnabled(True)
        self.import_button.setFocus()

    def _set_status(self, key):
        self._message_key = key
        messages = {
            'initial': ('ยังไม่เปิดใช้โหมดฉุกเฉิน · ต้องมีไฟล์อนุมัติที่ลงนามสำหรับเครื่องนี้',
                'Emergency mode is not activated. A signed authorization for this computer is required.'),
            'request_failed': ('สร้างไฟล์คำขอไม่สำเร็จ · ตรวจตำแหน่งที่บันทึกและการตั้งค่าเครื่อง แล้วลองใหม่',
                'Could not create the request. Review the save location and local setup, then try again.'),
            'request_created': ('สร้างไฟล์คำขอแล้ว · ส่งให้ผู้ดูแลและรอไฟล์อนุมัติ ยังไม่เปิดใช้โหมดฉุกเฉิน',
                'Request created. Send it to your administrator and wait for authorization. Emergency mode is not activated.'),
            'verifying': ('กำลังตรวจไฟล์อนุมัติ… ยังไม่ยืนยันผล', 'Verifying the authorization… The result is not confirmed yet.'),
            'invalid': ('ไฟล์อนุมัติสำหรับเครื่องนี้ยังไม่ผ่าน · ให้ผู้ดูแลตรวจไฟล์ ยังไม่เปิดใช้โหมดฉุกเฉิน',
                'The authorization for this computer was not accepted. Ask an administrator to review it. Emergency mode is not activated.'),
        }
        self.status.setText(tr(*messages[key]))

    def _apply_i18n_visibility(self, _language):
        self.setWindowTitle(tr('โหมดฉุกเฉิน', 'Emergency mode'))
        self.steps.setText(tr('1. สร้างไฟล์คำขอสำหรับเครื่องนี้\n2. ให้ผู้ดูแลอนุมัติและส่งไฟล์กลับมา\n3. นำเข้าไฟล์อนุมัติเพื่อใช้ออฟไลน์ถาวร',
            '1. Create a request for this computer\n2. Have an administrator approve and return the authorization\n3. Import the authorization for permanent offline use'))
        self.cancel_button.setText(tr('ยกเลิก', 'Cancel'))
        self.export_button.setText(tr('ส่งออกคำขอ', 'Export request'))
        self.import_button.setText(tr('นำเข้าไฟล์อนุมัติ', 'Import authorization'))
        if not issuer_available():
            self.steps.hide()
            self.export_button.setEnabled(False)
            self.import_button.setEnabled(False)
            self.status.setText(unavailable_issuer_message())
            return
        self._set_status(self._message_key)

    def reject(self):
        if self.thread is not None:
            return
        super().reject()
