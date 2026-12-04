"""Masked emergency-code entry; verification never blocks Qt's UI thread."""
from PyQt6.QtCore import QObject, QThread, pyqtSignal
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout

from i18n import tr
from widgets import btn


class _ActivationWorker(QObject):
    finished = pyqtSignal(bool)

    def __init__(self, runtime, code):
        super().__init__()
        self.runtime, self.code = runtime, code

    def run(self):
        code, self.code = self.code, ''
        try:
            self.runtime.activate_emergency(code)
        except Exception:
            self.finished.emit(False)
        else:
            self.finished.emit(True)
        finally:
            code = ''


class EmergencyDialog(QDialog):
    def __init__(self, runtime, parent=None):
        super().__init__(parent)
        self.runtime = runtime
        self.setWindowTitle(tr('โหมดฉุกเฉิน', 'Emergency mode'))
        self.setMinimumWidth(400)
        self.thread = self.worker = None
        self._success = False
        layout = QVBoxLayout(self)
        self.status = QLabel(tr('ใส่รหัสเพื่อเปิดใช้งานแบบออฟไลน์ถาวร',
                               'Enter the code to enable permanent offline use'))
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.code = QLineEdit()
        self.code.setEchoMode(QLineEdit.EchoMode.Password)
        self.code.setMaxLength(128)
        self.code.setAccessibleName(tr('รหัสโหมดฉุกเฉิน', 'Emergency mode code'))
        layout.addWidget(self.code)
        actions = QHBoxLayout()
        actions.addStretch()
        self.cancel_button = btn(tr('ยกเลิก', 'Cancel'), 'outline')
        self.activate_button = btn(tr('เปิดใช้งาน', 'Activate'), 'primary')
        self.cancel_button.clicked.connect(self.reject)
        self.activate_button.clicked.connect(self._activate)
        self.code.returnPressed.connect(self._activate)
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.activate_button)
        layout.addLayout(actions)

    def _activate(self):
        if self.thread is not None or not self.code.text().strip():
            return
        code = self.code.text()
        self.code.clear()
        self.code.setEnabled(False)
        self.activate_button.setEnabled(False)
        self.cancel_button.setEnabled(False)
        self.status.setText(tr('กำลังตรวจสอบ…', 'Verifying…'))
        self._success = False
        self.thread = QThread(self)
        self.worker = _ActivationWorker(self.runtime, code)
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
        self.status.setText(tr('เปิดใช้งานไม่สำเร็จ กรุณาตรวจสอบรหัสแล้วลองอีกครั้ง',
                               'Activation failed. Check the code and try again'))
        self.code.setEnabled(True)
        self.activate_button.setEnabled(True)
        self.cancel_button.setEnabled(True)
        self.code.setFocus()

    def reject(self):
        if self.thread is not None:
            return
        self.code.clear()
        super().reject()
