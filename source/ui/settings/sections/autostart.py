"""Auto-start controls and operating-system status presentation."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtWidgets import (
    QCheckBox,
    QLabel,
    QVBoxLayout,
)

from i18n import tr
from ui.settings.sections.common import editor_actions
from ui.styles import settings as settings_styles
from ui.styles import text as text_styles
from ui.styles.tokens import F_MD
from widgets import fnt


class AutostartSection:
    """Auto-start controls; the owner coordinates OS registration changes."""

    def __init__(
        self,
        autostart_body: QVBoxLayout,
        *,
        on_save: Callable[[], None],
        on_cancel: Callable[[], None],
        on_dirty: Callable[[], None],
    ) -> None:
        self.autostart = QCheckBox("เปิดโปรแกรมอัตโนมัติเมื่อเข้าสู่ระบบ")
        self.autostart.setAccessibleName("เปิดโปรแกรมอัตโนมัติเมื่อเข้าสู่ระบบ")
        self.autostart_status = QLabel()
        self.autostart_status.setWordWrap(True)
        self.autostart_title = autostart_title = QLabel("เปิดโปรแกรมอัตโนมัติ")
        autostart_title.setFont(fnt(F_MD, True))
        autostart_title.setStyleSheet(text_styles.label("#102A43", border="none"))
        self.autostart_note = autostart_note = QLabel("กำหนดให้ KOMI Report เริ่มทำงานเมื่อผู้ใช้เข้าสู่ระบบปฏิบัติการ")
        autostart_note.setWordWrap(True)
        autostart_note.setStyleSheet(text_styles.label("#52677D", border="none"))
        autostart_body.addWidget(autostart_title)
        autostart_body.addWidget(autostart_note)
        autostart_body.addWidget(self.autostart)
        autostart_body.addWidget(self.autostart_status)
        (
            self.autostart_save_status,
            autostart_actions,
            self.autostart_save_button,
        ) = editor_actions(
            "บันทึกการเปิดโปรแกรม",
            on_save,
            on_cancel,
        )
        autostart_body.addLayout(autostart_actions)

        self.autostart.toggled.connect(lambda _checked: on_dirty())

    def refresh_status(self, registered: bool | None) -> None:
        self.registered = registered
        self.apply_language()

    def apply_language(self):
        for widget in (self.autostart, self.autostart_title, self.autostart_note, self.autostart_status):
            widget.setProperty('i18n_data', True)
        self.autostart.setText(tr('เปิดเมื่อผู้ใช้เข้าสู่ระบบ', 'Start when a user signs in'))
        self.autostart.setAccessibleName(self.autostart.text())
        self.autostart_title.setText(tr('เปิดเมื่อเข้าสู่ระบบ', 'Start at sign-in'))
        self.autostart_note.setText(tr('ตั้งให้ตัวอ่านเริ่มหลังเข้าสู่ Windows',
            'Start the reader after signing in to Windows.'))
        registered = getattr(self, 'registered', None)
        if registered is True:
            text = tr('เปิดการเริ่มเมื่อเข้าสู่ Windows แล้ว', 'Start at Windows sign-in is enabled.')
            style = settings_styles.FLEET_SETTINGS_AUTOSTART_STATUS
        elif registered is False:
            text = tr('ปิดการเริ่มเมื่อเข้าสู่ Windows', 'Start at Windows sign-in is disabled.')
            style = settings_styles.FLEET_SETTINGS_AUTOSTART_STATUS_INACTIVE
        else:
            text = tr('ยังตรวจรายการเปิดเมื่อเข้าสู่ระบบไม่ได้ · ช่องเลือกแสดงค่าที่บันทึกไว้',
                      'The sign-in entry could not be checked. The option shows the stored setting.')
            style = settings_styles.FLEET_SETTINGS_AUTOSTART_STATUS_INACTIVE
        self.autostart_status.setText(text)
        self.autostart_status.setStyleSheet(style)
