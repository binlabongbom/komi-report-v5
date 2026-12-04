"""Exchange a signed installation request for a permanent, device-bound grant."""

from pathlib import Path
from PyQt6.QtCore import QObject, QThread, pyqtSignal
from PyQt6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLabel, QVBoxLayout

from i18n import tr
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
        self.setWindowTitle(tr("โหมดฉุกเฉิน", "Emergency mode"))
        self.setMinimumWidth(400)
        self.thread = self.worker = None
        self._success = False
        layout = QVBoxLayout(self)
        self.status = QLabel(
            tr(
                "ส่งออกคำขอให้ผู้ดูแล แล้วนำเข้าไฟล์อนุมัติที่ลงนามสำหรับเครื่องนี้เพื่อใช้งานออฟไลน์ถาวร",
                "Export a request for your administrator, then import the signed authorization for this computer to use it offline permanently.",
            )
        )
        self.status.setWordWrap(True)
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
            self.status.setText(
                tr("ส่งออกคำขอไม่สำเร็จ กรุณาตรวจสอบการตั้งค่าเครื่อง", "Could not export the request. Check the local setup.")
            )
        else:
            self.status.setText(
                tr(
                    "ส่งไฟล์คำขอให้ผู้ดูแล แล้วนำเข้าไฟล์อนุมัติที่ได้รับสำหรับเครื่องนี้",
                    "Send the request to your administrator and import the authorization issued for this computer.",
                )
            )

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
        self.status.setText(tr("กำลังตรวจสอบ…", "Verifying…"))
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
        self.status.setText(
            tr("ตรวจสอบไฟล์อนุมัติสำหรับเครื่องนี้ไม่สำเร็จ", "Could not verify the authorization for this computer.")
        )
        self.export_button.setEnabled(True)
        self.import_button.setEnabled(True)
        self.cancel_button.setEnabled(True)
        self.import_button.setFocus()

    def reject(self):
        if self.thread is not None:
            return
        super().reject()
