"""Network settings controls and local dialog ownership."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from i18n import tr
from ui.numeric_inputs import NumericSpinBox as QSpinBox
from ui.settings.sections.common import collapsible_card, editor_actions
from ui.styles import settings as settings_styles
from ui.styles import text as text_styles
from ui.styles.reports import LEGACY_FILTER_INPUTS
from widgets import ChevronComboBox, btn


class NetworkSection:
    """Network controls with explicit actions; service transactions stay with Fleet."""

    def __init__(
        self,
        program_body: QVBoxLayout,
        *,
        parent: QWidget,
        on_open: Callable[[], None],
        on_copy: Callable[[], None],
        on_change_code: Callable[[], None],
        on_authorize: Callable[[], None],
        on_peer_refresh: Callable[[], None],
        subscribe_changes: Callable[[Callable], object],
        on_save: Callable[[], None],
        on_cancel: Callable[[], None],
        on_dirty: Callable[[], None],
    ) -> None:
        self._peer_status = None
        def section_title(text):
            label = QLabel(text)
            label.setStyleSheet(text_styles.label("#123262", font_weight="700", padding="4px 0"))
            return label

        web_service_card = QFrame()
        web_service_card.setObjectName("web_service_settings")
        web_service_card.setStyleSheet(settings_styles.BUILD_NETWORK_SETTINGS_WEB_SERVICE_CARD)
        web_service_layout = QVBoxLayout(web_service_card)
        web_service_layout.setContentsMargins(14, 12, 14, 12)
        web_service_layout.setSpacing(10)
        web_service_layout.addWidget(section_title("รายงานผ่านเว็บ"))
        web_service_row = QHBoxLayout()
        self.web_service_enabled = QCheckBox("ให้คอมอื่นในเครือข่ายดูรายงานผ่านเว็บ")
        self.web_service_enabled.setAccessibleName("เปิดรายงานผ่าน Web สำหรับเครื่องอื่นใน LAN")
        web_service_row.addWidget(self.web_service_enabled, 1)
        self.web_port = QSpinBox()
        self.web_port.setRange(1024, 65535)
        self.web_port.setValue(3083)
        self.web_port.setMaximumWidth(100)
        self.web_port.setAccessibleName("Port สำหรับ Web Report ใน LAN")
        self.web_port.setToolTip(tr("พอร์ตสำหรับเปิดรายงานผ่านเว็บ · ค่าเริ่มต้น 3083", "Web report port · default 3083"))
        web_service_layout.addLayout(web_service_row)
        self.web_service_status = QLabel()
        self.web_service_status.setWordWrap(True)
        status_row = QHBoxLayout()
        status_row.addWidget(self.web_service_status, 1)
        self.web_log_button = btn("เปิดบันทึก Web Report", "outline")
        self.web_log_button.hide()
        status_row.addWidget(self.web_log_button)
        web_service_layout.addLayout(status_row)
        address_row = QHBoxLayout()
        self.web_service_url = QLabel()
        self.web_service_url.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.web_service_url.setWordWrap(True)
        self.web_service_url.setAccessibleName("ที่อยู่ Web Report สำหรับเครื่องอื่นใน LAN")
        self.web_service_url.setStyleSheet(settings_styles.BUILD_NETWORK_SETTINGS_WEB_SERVICE_URL)
        address_row.addWidget(self.web_service_url, 1)
        self.open_web_button = btn("ดูรายงานในเบราว์เซอร์", "outline")
        self.open_web_button.setEnabled(False)
        self.open_web_button.clicked.connect(on_open)
        address_row.addWidget(self.open_web_button)
        self.copy_web_button = btn("คัดลอก", "outline")
        self.copy_web_button.setEnabled(False)
        self.copy_web_button.clicked.connect(on_copy)
        address_row.addWidget(self.copy_web_button)
        web_service_layout.addLayout(address_row)
        self.web_advanced_toggle = QToolButton()
        self.web_advanced_toggle.setCheckable(True)
        self.web_advanced_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.web_advanced_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.web_advanced_toggle.setStyleSheet(settings_styles.BUILD_NETWORK_SETTINGS_WEB_ADVANCED_TOGGLE)
        web_service_layout.addWidget(self.web_advanced_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.web_advanced_panel = QWidget()
        port_layout = QHBoxLayout(self.web_advanced_panel)
        port_layout.setContentsMargins(0, 0, 0, 0)
        port_layout.addWidget(QLabel("พอร์ต"))
        port_layout.addWidget(self.web_port)
        port_hint = QLabel("ค่าเริ่มต้น 3083 · เปลี่ยนเมื่อพอร์ตถูกใช้งาน")
        port_hint.setWordWrap(True)
        port_layout.addWidget(port_hint, 1)
        self.web_advanced_panel.hide()
        self.web_advanced_toggle.toggled.connect(self.web_advanced_panel.setVisible)
        self.web_advanced_toggle.toggled.connect(
            lambda opened: self.web_advanced_toggle.setArrowType(
                Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow
            )
        )
        web_service_layout.addWidget(self.web_advanced_panel)
        program_body.addWidget(web_service_card)

        web_security = QFrame()
        web_security.setObjectName("web_security")
        web_security.setStyleSheet(settings_styles.BUILD_NETWORK_SETTINGS_WEB_SECURITY)
        web_security_layout = QHBoxLayout(web_security)
        web_security_layout.setContentsMargins(14, 12, 14, 12)
        web_security_copy = QVBoxLayout()
        web_security_copy.addWidget(section_title("การเข้าดูรายงาน"))
        self.web_report_require_password = QCheckBox("ล็อก Web Report ด้วยรหัสผ่าน")
        self.web_report_require_password.setAccessibleName("ล็อก Web Report ด้วยรหัสผ่าน")
        self.web_report_require_password.setToolTip(
            tr(
                "ค่าเริ่มต้นเปิดรายงานได้ทันที · เลือกตัวเลือกนี้เมื่อต้องการตั้งรหัสก่อนเข้าดู",
                "Reports open immediately by default. Enable this option to protect them with a password.",
            )
        )
        web_security_copy.addWidget(self.web_report_require_password)
        self.web_report_access_note = QLabel(
            tr(
                "ค่าเริ่มต้น: เครื่องใน LAN เปิดที่อยู่ด้านล่างเพื่อดูรายงานได้ทันทีโดยไม่ต้องใส่รหัส · ตั้งรหัสและเปิดการล็อกได้เมื่อต้องการ",
                "By default, LAN computers can open the address below to view reports immediately. Set a password and enable the lock whenever needed.",
            )
        )
        self.web_report_access_note.setWordWrap(True)
        self.web_report_access_note.hide()
        self.web_access_status = QLabel()
        self.web_access_status.setWordWrap(True)
        self.web_access_status.setAccessibleName("สถานะรหัสเข้า Web Report")
        web_security_copy.addWidget(self.web_access_status)
        web_security_layout.addLayout(web_security_copy, 1)
        self.change_web_access_button = btn("ตั้งรหัส", "outline")
        self.change_web_access_button.setAccessibleName("ตั้งหรือเปลี่ยนรหัสเข้า Web Report")
        self.change_web_access_button.clicked.connect(on_change_code)
        web_security_layout.addWidget(self.change_web_access_button)
        program_body.addWidget(web_security)

        (
            self.web_save_status,
            web_save_actions,
            self.web_save_button,
        ) = editor_actions(
            "บันทึกการเข้าถึงรายงานผ่านเว็บ",
            on_save,
            on_cancel,
        )
        program_body.addLayout(web_save_actions)


        peer_sync = QFrame()
        peer_sync.setObjectName("peer_sync_authorization")
        peer_sync.setStyleSheet(settings_styles.BUILD_NETWORK_SETTINGS_PEER_SYNC)
        peer_card_layout = QVBoxLayout(peer_sync)
        peer_card_layout.setContentsMargins(14, 12, 14, 12)
        peer_sync_layout = QHBoxLayout()
        peer_card_layout.addLayout(peer_sync_layout)
        peer_sync_copy = QVBoxLayout()
        peer_sync_title = section_title("เชื่อมคอมพิวเตอร์เข้ากลุ่ม")
        self.peer_sync_status = QLabel()
        self.peer_sync_status.setWordWrap(True)
        self.peer_sync_status.setAccessibleName("สถานะการอนุญาตรับการตั้งค่า")
        peer_sync_copy.addWidget(peer_sync_title)
        peer_sync_copy.addWidget(self.peer_sync_status)
        self.peer_sync_note = setup_note = QLabel()
        setup_note.setProperty('i18n_data', True)
        setup_note.setWordWrap(True)
        peer_card_layout.addWidget(setup_note)
        peer_sync_layout.addLayout(peer_sync_copy, 1)
        self.peer_sync_mode = ChevronComboBox()
        self.peer_sync_mode.setStyleSheet(LEGACY_FILTER_INPUTS)
        self.peer_sync_mode.setMinimumWidth(128)
        self.peer_sync_mode.setProperty("i18n_items", True)
        self.peer_sync_mode.addItem("ปิด", "off")
        self.peer_sync_mode.addItem("เปิดตลอด", "always")
        self.peer_sync_mode.currentIndexChanged.connect(lambda *_: self.apply_language())
        self.peer_sync_mode.setAccessibleName("ระยะเวลาอนุญาตรับการตั้งค่า")
        peer_sync_layout.addWidget(self.peer_sync_mode)
        self.peer_sync_authorize_button = btn(tr("บันทึกสิทธิ์รับคอมเข้ากลุ่ม", "Save member access"), "primary")
        self.peer_sync_authorize_button.setAccessibleName("ใช้การตั้งค่าสิทธิ์ให้คอมพิวเตอร์อื่นรับการตั้งค่า")
        self.peer_sync_authorize_button.clicked.connect(on_authorize)
        peer_sync_layout.addWidget(self.peer_sync_authorize_button)
        program_body.addWidget(peer_sync)
        from ui.peer_enrollment_approval import EnrollmentApprovalDialog

        self.enroll_member_button = btn("รายละเอียดการเข้าร่วมกลุ่ม", "outline")

        def approve_member():
            dialog = EnrollmentApprovalDialog(parent)
            dialog.finished.connect(on_peer_refresh)
            dialog.open()
            self._enrollment_approval_dialog = dialog

        self.enroll_member_button.clicked.connect(approve_member)
        member_actions = QHBoxLayout()
        peer_card_layout.addLayout(member_actions)
        member_actions.addWidget(self.enroll_member_button)
        from ui.shared_settings_history import show_shared_settings_history

        self.shared_history_button = btn("ประวัติการตั้งค่าร่วม", "outline")
        self.shared_history_button.clicked.connect(lambda: show_shared_settings_history(parent))
        member_actions.addWidget(self.shared_history_button)
        member_actions.addStretch()
        from ui.network_activity import NetworkActivityPanel

        self.network_activity = NetworkActivityPanel(parent)
        subscribe_changes(self.network_activity.schedule_refresh)
        self.network_activity_card = collapsible_card("", self.network_activity)
        peer_card_layout.addWidget(self.network_activity_card)
        self.web_service_enabled.toggled.connect(lambda _checked: on_dirty())
        self.web_port.valueChanged.connect(lambda _value: on_dirty())
        self.web_report_require_password.toggled.connect(lambda _checked: on_dirty())
        self._web_log_path = None
        self.web_log_button.clicked.connect(self._open_web_log)

    def show_web_log_action(self, status) -> None:
        self._web_log_path = status.log_path
        self.web_log_button.setVisible(status.state == "failed" and status.log_path.is_file())

    def _open_web_log(self) -> None:
        if self._web_log_path and self._web_log_path.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._web_log_path)))

    def refresh_peer_status(self, status) -> None:
        self._peer_status = status
        self.apply_language()

    def apply_language(self) -> None:
        status = self._peer_status
        self.web_advanced_toggle.setText(tr("ตั้งค่าพอร์ต", "Port settings"))
        self.network_activity_card.toggle.setText(tr("สถานะการเชื่อมต่อและการรับส่งข้อมูล", "Connection and transfer status"))
        self.peer_sync_status.setProperty('i18n_data', True)
        self.peer_sync_authorize_button.setProperty('i18n_data', True)
        self.peer_sync_authorize_button.setText(tr('บันทึกสิทธิ์รับคอมเข้ากลุ่ม', 'Save member access'))
        if status is None:
            self.peer_sync_status.setText(tr('ยังไม่ยืนยันสถานะรับเครื่องใหม่', 'Access for new computers is not confirmed'))
        elif status.always_open:
            self.peer_sync_status.setText(tr('ปัจจุบัน: เปิดรับเครื่องใหม่ตลอด · จำค่าหลังเปิดโปรแกรมใหม่',
                'Current access: open for new computers, including after restart'))
        elif status.open:
            self.peer_sync_status.setText(tr('ปัจจุบัน: เปิดรับเครื่องใหม่ · เหลือ {seconds} วินาที',
                'Current access: open for new computers · {seconds} seconds remaining').format(seconds=status.seconds_remaining)
                + (tr(' · มีคำขอรับสิทธิ์แล้ว', ' · a request has claimed access') if status.claimed else ''))
        else:
            self.peer_sync_status.setText(tr('ปัจจุบัน: ปิดรับเครื่องใหม่', 'Current access: closed for new computers'))
        self.peer_sync_status.setStyleSheet(text_styles.label('#16875D' if status is not None and status.open else '#64748B', font_weight='700'))
        changed = status is not None and (self.peer_sync_mode.currentData() == 'always') != status.open
        note = tr('เมื่อปิดรับ สมาชิกเดิมยังใช้งานได้', 'Existing members keep access when enrollment closes.')
        if changed:
            note = tr('ยังไม่ได้บันทึกสิทธิ์รับเครื่องใหม่', 'Changes to member access are unsaved.') + ' · ' + note
        self.peer_sync_note.setText(note)
