"""Organization form and inline name validation."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from config import PACKAGE_VERSION
from i18n import tr
from services.build_edition import is_offline_edition
from ui.numeric_inputs import NumericSpinBox as QSpinBox
from ui.styles import setup as setup_styles
from ui.styles import surfaces as surfaces_styles
from ui.styles import text as text_styles
from ui.styles.tokens import C_TEXT2, F_LG, F_MD
from widgets import btn, fnt


class CompanyStep(QWidget):
    """Organization inputs and local validation; external work is requested by signals."""

    primary_search_requested = pyqtSignal()
    primary_join_requested = pyqtSignal()
    primary_port_changed = pyqtSignal(int)
    primary_options_requested = pyqtSignal()
    database_path_requested = pyqtSignal()
    legacy_import_requested = pyqtSignal()
    privacy_notice_requested = pyqtSignal()

    def __init__(self, database_path: Path, *, lab_mode: bool = False, parent=None) -> None:
        super().__init__(parent)
        self._texts = []
        page = self
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        self.company_scroll = QScrollArea()
        self.company_scroll.setWidgetResizable(True)
        self.company_scroll.setMinimumSize(0, 0)
        self.company_scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.company_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.company_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.company_scroll.setStyleSheet(setup_styles.SETUP_WIZARD_COMPANY_SCROLL)
        content = QWidget()
        content.setObjectName("company_setup_content")
        content.setStyleSheet(setup_styles.SETUP_WIZARD_CONTENT)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 24, 0, 0)
        layout.setSpacing(14)

        description = self._label(
            "กรอกชื่อบริษัทหรือหน่วยงาน แล้วไปเลือกเครื่องพิมพ์ในขั้นถัดไป",
            "Enter your company or organisation, then choose printers in the next step.",
        )
        description.setStyleSheet(text_styles.label(C_TEXT2))
        layout.addWidget(description)

        self.secondary_join_card = QFrame()
        self.secondary_join_card.setObjectName("secondary_join_card")
        self.secondary_join_card.setMaximumWidth(760)
        self.secondary_join_card.setStyleSheet(setup_styles.SETUP_WIZARD_SECONDARY_JOIN_CARD)
        secondary_layout = QVBoxLayout(self.secondary_join_card)
        secondary_layout.setContentsMargins(14, 11, 14, 11)
        secondary_top = QHBoxLayout()
        secondary_copy = QVBoxLayout()
        self.secondary_join_title = QLabel("มี KOMI Report เครื่องหลักอยู่แล้ว?")
        self.secondary_join_title.setFont(fnt(F_MD, True))
        self.secondary_join_status = QLabel("ค้นหาใน LAN แล้วดึงเฉพาะบริษัท เครื่องพิมพ์ ราคา และรอบบิล · ไม่คัดลอกรหัสผ่านหรือประวัติ")
        self.secondary_join_status.setWordWrap(True)
        self.secondary_join_status.setStyleSheet(text_styles.label("#52677D"))
        secondary_copy.addWidget(self.secondary_join_title)
        secondary_copy.addWidget(self.secondary_join_status)
        secondary_top.addLayout(secondary_copy, 1)
        self.secondary_join_button = btn("ค้นหาเครื่องหลัก", "outline")
        self.secondary_join_button.setAccessibleName("ค้นหา KOMI Report เครื่องหลักใน LAN")
        self.secondary_join_button.clicked.connect(self.primary_search_requested)
        secondary_top.addWidget(self.secondary_join_button)
        secondary_layout.addLayout(secondary_top)
        self.secondary_manual_row = QWidget()
        manual_primary_row = QHBoxLayout(self.secondary_manual_row)
        manual_primary_row.setContentsMargins(0, 0, 0, 0)
        manual_primary_label = QLabel(tr("หรือระบุ Primary IP", "Or enter Primary IP"))
        manual_primary_label.setStyleSheet(text_styles.label("#52677D", font_weight="650"))
        manual_primary_row.addWidget(manual_primary_label)
        self.secondary_manual_ip = QLineEdit()
        self.secondary_manual_ip.setObjectName("secondary_manual_primary_ip")
        self.secondary_manual_ip.setPlaceholderText("192.168.1.10")
        self.secondary_manual_ip.setAccessibleName(tr("Primary IP สำหรับ Sync การตั้งค่า", "Primary IP for setup sync"))
        self.secondary_manual_ip.setMaximumWidth(190)
        self.secondary_manual_ip.returnPressed.connect(self.primary_join_requested)
        manual_primary_row.addWidget(self.secondary_manual_ip)
        manual_primary_row.addWidget(QLabel("Port"))
        self.secondary_primary_port = QSpinBox()
        self.secondary_primary_port.setRange(1024, 65535)
        self.secondary_primary_port.setValue(3083)
        self.secondary_primary_port.setMaximumWidth(100)
        self.secondary_primary_port.setAccessibleName("Port ของเครื่อง Primary")
        self.secondary_primary_port.valueChanged.connect(self.primary_port_changed)
        manual_primary_row.addWidget(self.secondary_primary_port)
        self.secondary_manual_button = btn(tr("เชื่อมต่อ", "Connect"), "outline")
        self.secondary_manual_button.setAccessibleName(tr("ค้นหาเครื่องหลักตาม Primary IP", "Find Primary at this IP"))
        self.secondary_manual_button.clicked.connect(self.primary_join_requested)
        manual_primary_row.addWidget(self.secondary_manual_button)
        manual_primary_row.addStretch()
        secondary_layout.addWidget(self.secondary_manual_row)
        self._add_card(layout, self.secondary_join_card)
        self.secondary_join_card.setVisible(False)

        self.company_card = QFrame()
        self.company_card.setObjectName("company_setup_card")
        self.company_card.setMaximumWidth(760)
        self.company_card.setStyleSheet(setup_styles.SETUP_WIZARD_COMPANY_CARD)
        self.company_form = QFormLayout(self.company_card)
        self.company_form.setContentsMargins(18, 14, 18, 14)
        self.company_form.setHorizontalSpacing(18)
        self.company_form.setVerticalSpacing(14)
        self.company_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.company_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        self.company_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.company_form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.company_name_input = QLineEdit()
        self.company_name_input.setObjectName("company_name_input")
        self.company_name_input.setPlaceholderText("เช่น บริษัท ตัวอย่าง จำกัด")
        self.company_name_input.setMaxLength(160)
        self.company_name_input.setMinimumHeight(44)
        self.company_name_input.setMinimumWidth(0)
        self.company_name_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.company_name_input.setFont(fnt(F_LG))
        self._company_name_normal_style = setup_styles.COMPANY_PAGE_COMPANY_NAME_NORMAL_STYLE
        self._company_name_error_style = setup_styles.COMPANY_PAGE_COMPANY_NAME_ERROR_STYLE
        self.company_name_input.setStyleSheet(self._company_name_normal_style)
        self.company_name_error = QLabel("กรุณากรอกชื่อบริษัท")
        self.company_name_error.setObjectName("company_name_error")
        self.company_name_error.setStyleSheet(
            text_styles.label("#B42318", background="transparent", border="none", font_weight="600")
        )
        self.company_name_error.setWordWrap(True)
        self.company_name_error.setVisible(False)
        self.company_name_container = QWidget()
        company_name_layout = QVBoxLayout(self.company_name_container)
        company_name_layout.setContentsMargins(0, 0, 0, 0)
        company_name_layout.setSpacing(6)
        company_name_layout.addWidget(self.company_name_input)
        self.name_hint = self._label("ใช้ชื่อบริษัทหรือหน่วยงาน ไม่ใช้ชื่อบุคคล",
                                     "Use an organisation name, not a person's name.")
        self.name_hint.setStyleSheet(text_styles.label(C_TEXT2))
        company_name_layout.addWidget(self.name_hint)
        self.secondary_existing_button = self._authored(QPushButton(),
            "เชื่อมกับคอมพิวเตอร์ที่ใช้ KOMI Report อยู่แล้ว", "Connect to a computer already running KOMI Report")
        self.secondary_existing_button.setObjectName("secondary_existing_button")
        self.secondary_existing_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.secondary_existing_button.setAccessibleName(
            tr(
                "เชื่อมต่อ KOMI Report เครื่องหลักที่มีอยู่",
                "Connect to an existing KOMI Report Primary",
            )
        )
        self.secondary_existing_button.setStyleSheet(setup_styles.SETUP_WIZARD_SECONDARY_EXISTING_BUTTON)
        self.secondary_existing_button.clicked.connect(self.primary_options_requested)
        company_name_layout.addWidget(
            self.secondary_existing_button,
            0,
            Qt.AlignmentFlag.AlignLeft,
        )
        company_name_layout.addWidget(self.company_name_error)
        self.company_name_input.textChanged.connect(self._clear_company_name_error)
        self.first_started_input = QLineEdit()
        self.first_started_input.setReadOnly(True)
        self.first_started_input.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.first_started_input.setFixedSize(150, 38)
        self.version_input = QLineEdit(PACKAGE_VERSION)
        self.version_input.setReadOnly(True)
        self.version_input.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.version_input.setFixedSize(100, 38)
        readonly_style = setup_styles.COMPANY_PAGE_SYSTEM_VALUE_STYLE
        self.first_started_input.setStyleSheet(readonly_style)
        self.version_input.setStyleSheet(readonly_style)

        self.database_path_container = QWidget()
        self.database_path_container.setMinimumHeight(92)
        self.database_path_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        database_layout = QVBoxLayout(self.database_path_container)
        database_layout.setContentsMargins(0, 0, 0, 0)
        database_layout.setSpacing(7)
        database_path_row = QHBoxLayout()
        database_path_row.setContentsMargins(0, 0, 0, 0)
        database_path_row.setSpacing(8)
        self.database_path_input = QLineEdit(str(database_path))
        self.database_path_input.setReadOnly(True)
        self.database_path_input.setMinimumHeight(42)
        self.database_path_input.setMinimumWidth(0)
        self.database_path_input.setStyleSheet(readonly_style)
        self.database_path_input.setToolTip(str(database_path))
        database_path_row.addWidget(self.database_path_input, 1)
        self.choose_database_path_button = self._authored(btn("", "outline"),
            "เลือกที่เก็บฐานใหม่…", "Choose new database location…")
        self.choose_database_path_button.clicked.connect(self.database_path_requested)
        database_path_row.addWidget(self.choose_database_path_button)
        database_layout.addLayout(database_path_row)
        database_actions = QHBoxLayout()
        database_actions.setContentsMargins(0, 0, 0, 0)
        database_actions.setSpacing(9)
        self.legacy_import_button = self._authored(btn("", "outline"),
            "นำเข้าประวัติ V4.6…", "Import V4.6 history…")
        self.legacy_import_button.clicked.connect(self.legacy_import_requested)
        database_actions.addWidget(self.legacy_import_button)
        self.database_path_status = QLabel("")
        self.database_path_status.setWordWrap(True)
        self.database_path_status.setStyleSheet(text_styles.label("#52677D", border="none"))
        self.database_path_status.setVisible(False)
        database_actions.addStretch(1)
        database_layout.addLayout(database_actions)
        database_layout.addWidget(self.database_path_status)

        self.company_form_labels = []
        metadata_container = QWidget()
        metadata_layout = QHBoxLayout(metadata_container)
        metadata_layout.setContentsMargins(0, 0, 0, 0)
        metadata_layout.setSpacing(10)
        metadata_layout.addWidget(self.first_started_input)
        version_label = self._label("รุ่นโปรแกรม", "App version")
        version_label.setFont(fnt(F_MD, True))
        version_label.setStyleSheet(text_styles.label("#334155", background="transparent", border="none"))
        version_label.setBuddy(self.version_input)
        metadata_layout.addSpacing(12)
        metadata_layout.addWidget(version_label)
        metadata_layout.addWidget(self.version_input)
        metadata_layout.addStretch(1)

        name_label = self._label("ชื่อบริษัท *", "Company name *")
        name_label.setFont(fnt(F_MD, True))
        name_label.setStyleSheet(text_styles.label("#334155", background="transparent", border="none"))
        name_label.setBuddy(self.company_name_input)
        self.company_form_labels.append(name_label)
        self.company_form.addRow(name_label, self.company_name_container)
        self.company_form_labels.append(version_label)
        self.company_name_input.setAccessibleName(tr("ชื่อบริษัท", "Company name"))
        self.company_name_input.setAccessibleDescription(tr(
            "ใช้แสดงในรายงานและระบุการติดตั้งนี้", "Used in reports and to identify this installation"))
        self._add_card(layout, self.company_card)

        self.options_card = QFrame()
        self.options_card.setObjectName("company_setup_options")
        self.options_card.setMaximumWidth(760)
        self.options_card.setStyleSheet(setup_styles.COMPANY_PAGE_OPTIONS_STYLE)
        options = QVBoxLayout(self.options_card)
        options.setContentsMargins(18, 14, 18, 14)
        options.setSpacing(10)
        options.addWidget(self._label("ข้อมูลที่โปรแกรมกำหนดให้ ไม่ต้องกรอก",
                                      "Set by the program; no input needed"))
        system_form = QFormLayout()
        system_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        system_label = self._label("วันที่เริ่มใช้งาน", "First-use date")
        system_label.setBuddy(self.first_started_input)
        self.company_form_labels.append(system_label)
        system_form.addRow(system_label, metadata_container)
        options.addLayout(system_form)
        path_label = self._label("ไฟล์ฐานข้อมูลที่เลือก", "Selected database file")
        path_label.setBuddy(self.database_path_input)
        self.company_form_labels.append(path_label)
        options.addWidget(path_label)
        options.addWidget(self._label(
            "เลือกตำแหน่งใหม่เพื่อสร้างฐานเมื่อบันทึกการตั้งค่า ยังไม่เขียนไฟล์จากการเลือกตำแหน่ง",
            "Choose a new location to create the database when setup is saved. Choosing a location writes no file.",
        ))
        options.addWidget(self.database_path_container)
        options.addWidget(self._label(
            "นำเข้าประวัติ V4.6: ตรวจตัวอย่างและยืนยันก่อนเพิ่มประวัติลงฐานที่กำลังใช้ ระบบสำรองให้ก่อนนำเข้า",
            "V4.6 history: review and confirm before adding history to the active database. A backup is made before import.",
        ))
        for label in (system_label, path_label):
            label.setStyleSheet(text_styles.label("#334155", background="transparent", border="none"))
        self.options_toggle = self._authored(QToolButton(),
            "ที่เก็บฐานข้อมูลและข้อมูลโปรแกรม", "Database location and program details")
        self.options_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.options_toggle.setCheckable(True)
        self.options_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.options_toggle.setStyleSheet(setup_styles.COMPANY_PAGE_DISCLOSURE_STYLE)
        self.options_card.hide()
        def show_options(expanded):
            self.options_card.setVisible(expanded)
            self.options_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.options_toggle.toggled.connect(show_options)

        privacy_card = QFrame()
        privacy_card.setObjectName("registration_privacy_card")
        privacy_card.setMaximumWidth(760)
        privacy_card.setStyleSheet(setup_styles.SETUP_WIZARD_PRIVACY_CARD)
        privacy_layout = QVBoxLayout(privacy_card)
        privacy_layout.setContentsMargins(14, 12, 14, 12)
        privacy_layout.setSpacing(8)
        privacy_row = QHBoxLayout()
        privacy_copy = QVBoxLayout()
        privacy_title = self._label("ข้อมูลที่ใช้ลงทะเบียน", "Registration data")
        privacy_title.setFont(fnt(F_MD, True))
        self.privacy_notice_status = QLabel()
        self.privacy_notice_status.setWordWrap(True)
        privacy_copy.addWidget(privacy_title)
        privacy_copy.addWidget(self.privacy_notice_status)
        privacy_row.addLayout(privacy_copy, 1)
        self.view_privacy_notice_button = self._authored(btn("", "outline"),
            "อ่านประกาศฉบับเต็ม", "Read full notice")
        self.view_privacy_notice_button.setAccessibleName("เปิดดูประกาศข้อมูลการลงทะเบียน")
        self.view_privacy_notice_button.clicked.connect(self.privacy_notice_requested)
        privacy_row.addWidget(self.view_privacy_notice_button)
        privacy_layout.addLayout(privacy_row)
        self.company_notice = self._label(
            "ส่ง: ชื่อบริษัท รหัสการติดตั้ง วันที่เริ่มใช้ ข้อมูลโปรแกรมและระบบ เครื่องพิมพ์ที่ค้นพบ สถานะโปรแกรม และมิเตอร์รวมของเครื่องที่เลือกพร้อมเวลาอ่าน\n"
            "ไม่ส่ง: ที่อยู่เครือข่าย รหัสผ่าน ผู้ใช้หรือบัญชี เอกสาร งานพิมพ์ มิเตอร์แยกประเภท หรือบันทึกเหตุการณ์",
            "Sent: company name, installation ID, first-use date, app/system information, discovered printers, app status and selected printers' total meters with observation times.\n"
            "Not sent: network addresses, credentials, users/accounts, documents, print jobs, detailed counters or logs.",
        )
        self.company_notice.setWordWrap(True)
        self.company_notice.setStyleSheet(setup_styles.SETUP_WIZARD_COMPANY_NOTICE)
        privacy_layout.addWidget(self.company_notice)
        # Save records the notice acknowledgement. Registration may complete later.
        self.privacy_notice_accepted = QCheckBox()
        self.privacy_notice_accepted.setChecked(False)
        self.privacy_notice_accepted.setVisible(False)
        if is_offline_edition():
            self._authored(privacy_title, "การเปิดใช้รุ่นออฟไลน์", "Offline activation")
            self._authored(self.privacy_notice_status,
                "นำเข้าไฟล์อนุมัติที่ลงนามสำหรับเครื่องนี้เพื่อเปิดใช้งาน",
                "Import the signed authorization issued for this computer.")
            self._authored(self.company_notice,
                "อ่านเครื่องพิมพ์ผ่าน LAN และทำรายงานในเครื่อง · ไม่ส่งข้อมูลลงทะเบียน สถานะ หรือมิเตอร์ไปยัง Host",
                "Read printers over LAN and generate local reports. Registration, status and meter data are not sent to the Host.")
            self.view_privacy_notice_button.hide()
        else:
            self._authored(self.privacy_notice_status,
                "ใช้ฟรี · เมื่อบันทึก จะลงทะเบียนเพื่อเก็บสถิติการใช้งาน หากยังไม่สำเร็จจะลองใหม่ทุกครั้งที่เปิดโปรแกรม",
                "Free to use. Saving registers this installation for usage statistics. If pending, registration retries at each launch.")
        self._add_card(layout, privacy_card)
        layout.addWidget(self.options_toggle)
        self._add_card(layout, self.options_card)
        # Keep hidden compatibility controls for older integrations while the
        # customer Wizard follows one unambiguous Online-first path.
        self.registration_mode_group = QButtonGroup(self)
        self.registration_mode_group.setExclusive(True)
        self.registration_online_mode = QRadioButton()
        self.registration_offline_mode = QRadioButton()
        self.registration_mode_group.addButton(self.registration_online_mode)
        self.registration_mode_group.addButton(self.registration_offline_mode)
        self.registration_online_mode.setChecked(True)
        self.registration_online_mode.setVisible(False)
        self.registration_offline_mode.setVisible(False)
        if lab_mode:
            lab_notice = QLabel(
                "<b>SETUP LAB</b> · หน้านี้ใช้ Wizard ตัวจริง แต่ใช้ฐานข้อมูลชั่วคราวและ "
                "Virtual Printer บน LAN ข้อมูลจะไม่ปนกับโปรแกรมที่ใช้งานอยู่"
            )
            lab_notice.setWordWrap(True)
            lab_notice.setMaximumWidth(760)
            lab_notice.setStyleSheet(surfaces_styles.WARNING_BOX)
            layout.addWidget(lab_notice, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch()
        self.company_scroll.setWidget(content)
        page_layout.addWidget(self.company_scroll)
        order = (self.company_name_input, self.secondary_existing_button, self.view_privacy_notice_button,
                 self.options_toggle, self.database_path_input, self.choose_database_path_button, self.legacy_import_button)
        for previous, following in zip(order, order[1:], strict=False):
            self.setTabOrder(previous, following)
        self._apply_i18n_visibility(None)

    def _authored(self, widget, thai, english):
        widget.setProperty("i18n_data", True)
        self._texts.append((widget, thai, english))
        widget.setText(tr(thai, english))
        return widget

    def _label(self, thai, english):
        label = self._authored(QLabel(), thai, english)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setMinimumWidth(0)
        return label

    @staticmethod
    def _add_card(layout, card):
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch()
        row.addWidget(card, 1)
        row.addStretch()
        layout.addLayout(row)

    def _apply_i18n_visibility(self, _language):
        for widget, thai, english in self._texts:
            widget.setText(tr(thai, english))
        self.company_name_input.setAccessibleName(tr("ชื่อบริษัท", "Company name"))
        self.view_privacy_notice_button.setAccessibleName(tr("อ่านประกาศข้อมูลการลงทะเบียนฉบับเต็ม", "Read the full registration data notice"))
        self.secondary_existing_button.setAccessibleName(tr("เชื่อมต่อ KOMI Report เครื่องหลักที่มีอยู่", "Connect to an existing KOMI Report main computer"))
        for widget, labels in (
            (self.database_path_input, ("ไฟล์ฐานข้อมูลที่เลือก", "Selected database file")),
            (self.first_started_input, ("วันที่เริ่มใช้งาน", "First-use date")),
            (self.version_input, ("รุ่นโปรแกรม", "App version")),
        ):
            widget.setAccessibleName(tr(*labels))

    def _clear_company_name_error(self) -> None:
        if self.company_name_error.isHidden():
            return
        self.company_name_error.setVisible(False)
        self.company_name_input.setStyleSheet(self._company_name_normal_style)
        self.company_name_input.setAccessibleDescription(
            tr(
                "ใช้แสดงในรายงานและระบุการติดตั้งนี้",
                "Used in reports and to identify this installation",
            )
        )

    def _show_company_name_error(self) -> None:
        self.company_name_error.setText(tr("กรุณากรอกชื่อบริษัท", "Enter the company name to continue"))
        self.company_name_error.setVisible(True)
        self.company_name_input.setStyleSheet(self._company_name_error_style)
        self.company_name_input.setAccessibleDescription(self.company_name_error.text())
        self.company_name_input.setFocus()

    def validate(self) -> bool:
        """Normalize the organization name and show the inline error when empty."""
        name = " ".join(self.company_name_input.text().split())
        if not name:
            self._show_company_name_error()
            return False
        self.company_name_input.setText(name)
        return True
