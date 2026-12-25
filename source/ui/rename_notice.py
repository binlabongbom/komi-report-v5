"""An informational, non-modal notice. No user decision is required."""
from PyQt6.QtCore import QObject, QTimer, Qt, pyqtSlot
from PyQt6.QtWidgets import QLabel, QSystemTrayIcon

from i18n import tr
from services.subject_rename_notice import notice_text


class RenameNotice(QObject):
    def __init__(self, parent, tray, window=None):
        super().__init__(parent)
        self.tray, self.window = tray, window
        self.banner = None

    @pyqtSlot(object)
    def show(self, changes):
        title = tr("ตรวจพบการเปลี่ยนชื่อ", "Name change detected")
        message = notice_text(changes)
        if not self.window or not self.window.isVisible() or self.window.isMinimized():
            if self.tray is not None:
                self.tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 10000)
            return
        if self.banner is None:
            label = self.banner = QLabel(self.window)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            label.setWordWrap(True)
            label.setStyleSheet("background:#13395A;color:white;border-radius:10px;padding:14px;font-size:14px")
            self.timer = QTimer(self)
            self.timer.setSingleShot(True)
            self.timer.timeout.connect(label.hide)
        self.banner.setFixedWidth(min(500, self.window.width() - 36))
        self.banner.setText(f"{title}\n{message}")
        self.banner.adjustSize()
        self.banner.move(self.window.width() - self.banner.width() - 18, 16)
        self.banner.show()
        self.banner.raise_()
        self.timer.start(10000)
