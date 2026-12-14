"""Nonmodal native historical comparison, over verified disposable copies only."""

import json
from concurrent.futures import CancelledError, ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Event

from PyQt6.QtCore import QDate, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLayout,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from i18n import tr
from services import history_preview_model as model
from services.import_preview import PreviewBlocked, relative_name
from ui.numeric_inputs import NumericDateEdit
from ui.resource_cleanup import close_executor_with
from ui.review_components import labeled_control, technical_details
from ui.styles import reports as report_styles
from ui.styles import text as text_styles
from ui.styles.history_preview import dialog_qss
from ui.styles.tokens import C_TEXT2, F_MD
from widgets import fnt

TITLE = ("ตรวจยอดจากสำเนาฐานข้อมูล", "Review usage from a database copy")
STATUSES = {
    "matched": ("ตรงแล้ว", "Matched"),
    "recomputable": ("คำนวณใหม่ได้", "Recomputable"),
    "insufficient": ("ข้อมูลไม่พอ", "Insufficient evidence"),
}
KINDS = {
    "device": ("มิเตอร์เครื่อง", "Device total"),
    "track": ("Track", "Track"),
    "user": ("User", "User"),
    "account": ("Account", "Account"),
    "public": ("Public", "Public"),
}
REASONS = {
    "staging_destination_exists": (
        "ปลายทางมีอยู่แล้ว เลือกชื่อชุดร่างใหม่ จะไม่เขียนทับ",
        "Destination exists. Choose a new draft folder; nothing is overwritten",
    ),
    "staging_destination_overlaps_protected_data": (
        "ปลายทางทับขอบเขตข้อมูลที่ป้องกันไว้ เลือกโฟลเดอร์ใหม่ที่อยู่นอกต้นฉบับ สำเนาที่ตรวจแล้ว ฐานใช้งาน และโฟลเดอร์โปรแกรม",
        "Destination overlaps protected data. Choose a new folder outside the original source, checked copy, active database and program folders",
    ),
    "recovery_original_source_boundary_unverified": (
        "ชุดกู้คืนนี้ไม่มีหลักฐานขอบเขตต้นฉบับ จึงกู้คืนต่อไม่ได้ ยังเปิดตรวจข้อมูลได้ ให้ใช้ชุดนำเข้าเดิมที่ตรวจแล้วและปลายทางใหม่ อย่าแก้ metadata เพื่อให้ผ่าน",
        "This recovered copy lacks original-source boundary evidence; further recovery is blocked. Diagnostic viewing remains available. Use the original checked staging package and a new destination; do not edit metadata to bypass the check",
    ),
    "invalid_staging_destination": ("ระบุชื่อโฟลเดอร์ใหม่เพียงหนึ่งระดับ", "Enter one new folder name"),
    "draft_text_not_exportable": (
        "ข้อความในหลักฐานบางรายการส่งเป็น Excel ไม่ได้ ต้องตรวจต้นฉบับ",
        "Some recorded text cannot be exported to Excel. Review the original evidence",
    ),
    "draft_evidence_limit": (
        "หลักฐานเกินขอบเขตร่างนี้ เลือกช่วงที่แคบลง",
        "Evidence exceeds this draft limit. Choose a smaller range",
    ),
    "draft_export_unavailable": (
        "ตรวจสิทธิ์เขียน พื้นที่ว่าง และโฟลเดอร์ปลายทาง แล้วลองใหม่",
        "Check write access, free space and the destination, then retry",
    ),
    "copy_or_record_unavailable": (
        "อ่านสำเนาหรือหลักฐานไม่ได้ โปรดตรวจสำเนาอีกครั้ง",
        "Copy or evidence is unavailable. Check the copy again",
    ),
    "source_version_provenance_unverified": ("ยังยืนยันแหล่งที่มาของรุ่นไม่ได้", "Source version provenance is unverified"),
    "credential_bearing_copy_refused": (
        "สำเนามีข้อมูลลับ ต้องเตรียมสำเนาที่ลบข้อมูลลับแล้ว",
        "Prepare a copy with stored credentials removed",
    ),
    "imported_missing_or_changed": (
        "ไฟล์นำเข้าขาดหรือไม่ตรงกับหลักฐาน ให้นำไฟล์ต้นฉบับจาก archive เดิมกลับไว้ที่ path ที่ระบุภายในสำเนาที่เลือก แล้วตรวจสำเนาอีกครั้ง อย่าแก้ฐานหรือไฟล์หลักฐานเพื่อให้ผ่าน หากไม่มีต้นฉบับยังนำเข้าไม่ได้",
        "Imported files are missing or changed. Restore the original file from your archive to the listed path inside the selected copy, then check the copy again. Do not change the database or provenance to make it pass. Without the original, import stays blocked",
    ),
    "referenced_archive_missing_or_changed": (
        "Archive ที่อ้างถึงขาดหรือเปลี่ยน",
        "Referenced archives are missing or changed",
    ),
    "source_changed_since_review": (
        "สำเนาเปลี่ยนหลังตรวจ โปรดตรวจสำเนาใหม่",
        "The copy changed after review. Check it again",
    ),
    "source_changed": (
        "สำเนาเปลี่ยนระหว่างอ่าน โปรดเตรียมสำเนาที่คงที่",
        "The copy changed while reading. Prepare a stable copy",
    ),
    "source_stability_unproven": ("ยืนยันความคงที่ของสำเนาไม่ได้", "Copy stability could not be verified"),
    "sanitized_disposable_copy_required": ("ต้องเป็นสำเนาทิ้งได้ที่ลบข้อมูลลับแล้ว", "A sanitized disposable copy is required"),
    "path_outside_scope": ("เลือกไฟล์ภายในสำเนาที่กำหนด", "Choose files inside the selected copy"),
    "invalid_preview_model": ("รูปแบบผลตรวจไม่ครบหรือไม่สอดคล้อง", "Preview data is incomplete or inconsistent"),
    "history_evidence_limit": ("หลักฐานเกินขอบเขตพรีวิวนี้", "Evidence exceeds this preview limit"),
    "observed_interval_not_proven_within_selection": (
        "ไม่มีหลักฐานต้น–ปลายครบภายในวันที่เลือก",
        "The observed interval is not proven within the selected dates",
    ),
    "recorded_observation_times_unverified": ("เวลาที่บันทึกยังยืนยันไม่ได้", "Recorded observation times are unverified"),
    "opening_or_closing_unavailable": ("ขาดค่าต้นหรือปลายช่วง", "Opening or closing counter is unavailable"),
    "no_verified_endpoint_pair": ("ไม่มีคู่ค่าต้น–ปลายที่ตรวจได้", "No verified endpoint pair"),
    "first_cumulative_is_not_usage": (
        "ค่ามิเตอร์สะสมครั้งแรกยังไม่ใช่ยอดเพิ่ม",
        "An initial cumulative reading is not added usage",
    ),
    "counter_decreased_reset_unconfirmed": (
        "มิเตอร์ลดลง ยังยืนยัน reset ไม่ได้",
        "The counter decreased; reset is unconfirmed",
    ),
    "reset_or_incomplete_evidence": ("มี reset หรือหลักฐานไม่ครบ", "Reset or incomplete evidence"),
    "epoch_bound_original_events_required": (
        "ต้องตรวจหลักฐาน epoch เดิมเพิ่มเติม",
        "Original epoch evidence requires review",
    ),
    "unattributed_historical_identity": ("ยังระบุเครื่องจากหลักฐานเดิมไม่ได้", "Historical printer identity is unverified"),
    "subject_identity_unverified": ("ยังยืนยันตัวตนบัญชีไม่ได้", "Account identity is unverified"),
    "ambiguous_saved_projection": ("ยอดที่บันทึกเดิมกำกวม", "Saved projections are ambiguous"),
    "conflicting_original_endpoints": ("ค่าต้น–ปลายขัดแย้งกัน", "Original endpoint pairs conflict"),
    "ambiguous_or_unsafe_opening_anchor": (
        "หลักฐานค่าเริ่มต้นกำกวมหรือรอตรวจ",
        "The opening anchor is ambiguous or requires review",
    ),
    "opening_does_not_match_previous_evidence": (
        "ค่าเริ่มไม่ตรงกับหลักฐานก่อนหน้า",
        "The opening differs from previous evidence",
    ),
    "counter_review_requires_original_events": ("ตัวนับรอตรวจหลักฐานเดิม", "Counter review requires original events"),
    "raw_review_metadata_missing": ("ขาดข้อมูลสถานะตรวจตัวนับ", "Counter review metadata is missing"),
    "reset_identity_order_or_revision_review": (
        "รอตรวจ reset ตัวตน ลำดับ หรือฉบับแก้ไข",
        "Reset, identity, ordering or revision needs review",
    ),
    "counter_relationships_require_review": ("ความสัมพันธ์ของตัวนับยังรอตรวจ", "Counter relationships require review"),
    "unreadable_evidence_metadata": ("อ่านข้อมูลประกอบหลักฐานไม่ได้", "Evidence metadata is unreadable"),
    "canonical_counter_unverified": ("ยังยืนยันชนิดตัวนับไม่ได้", "The canonical counter is unverified"),
    "intentionally_reversed_report": (
        "รายการเดิมถูกกลับบัญชีไว้ ต้องตรวจแยก",
        "The original entry was intentionally reversed",
    ),
}
REVIEW_STEPS = {
    "no_verified_endpoint_pair": (
        "ตรวจสำเนาหรือ archive เดิมของช่วงนี้ จะไม่ใช้มิเตอร์ปัจจุบันแทนหรือเดายอดที่ขาด",
        "Please check the original copy or archive for this period; a current meter cannot replace it and missing usage is not inferred",
    ),
}


def reason_text(code):
    return (
        tr(*REASONS[code])
        if code in REASONS
        else tr("ต้องตรวจหลักฐานเพิ่มเติม", "Evidence needs further review") + f" ({code})"
    )


def count_text(value):
    if value is None:
        return "—"
    return f"{int(value):,}" if value % 1 == 0 else f"{value:,}"


def evidence_summary_text(record):
    """Readable facts from the bounded model; raw values remain technical text."""
    from services.history_preview import stamp

    body = json.loads(record.evidence_text)
    lines = []
    counters = [f"{tr(*label)} {count_text(model.number(body[key]))}" for key, label in (
        ('opening', ('ค่าต้น', 'Opening')), ('closing', ('ค่าปลาย', 'Closing')),
    ) if key in body]
    if counters:
        lines.append('  →  '.join(counters))
    observed = []
    for key in ('observed_start', 'observed_end'):
        try:
            observed.append(stamp(body.get(key)).strftime('%d/%m/%Y %H:%M:%S'))
        except (ValueError, TypeError, OverflowError):
            observed.append(None)
    if all(observed):
        lines.append(tr('ช่วงหลักฐาน', 'Observed interval') + ': ' + ' – '.join(observed) + ' (+07:00)')
    else:
        lines.append(tr('ยังไม่มีช่วงเวลาที่ตรวจยืนยันได้', 'An observed interval is not verified'))
    if type(body.get('evidence')) is list:
        lines.append(tr('หลักฐานอ้างอิง {count} รายการ', '{count} evidence references').format(count=len(body['evidence'])))
    # Keep long diagnostic lists in the existing explicit technical disclosure.
    for code in record.reasons[:2]:
        lines.append(reason_text(code))
        if code in REVIEW_STEPS:
            lines.append(tr(*REVIEW_STEPS[code]))
    if len(record.reasons) > 2:
        lines.append(tr('มีเหตุผลเพิ่มเติมในรายละเอียดทางเทคนิค', 'More reasons are available in technical details'))
    return '\n'.join(lines)


def _paint_chevron(widget):
    # Same native QPainter pattern used by Setup controls, kept local here.
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QPen(QColor(report_styles.SLATE if widget.isEnabled() else report_styles.MUTED), 1.6))
    x, y = widget.width() - 15, widget.height() / 2
    shape = QPainterPath()
    shape.moveTo(x - 4, y - 2)
    shape.lineTo(x, y + 2)
    shape.lineTo(x + 4, y - 2)
    painter.drawPath(shape)
    painter.end()


class _ScopeCombo(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        _paint_chevron(self)


class _ScopeDate(NumericDateEdit):
    def paintEvent(self, event):
        super().paintEvent(event)
        _paint_chevron(self)


class HistoryPreviewDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("historical_usage_preview")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setFont(fnt(F_MD))
        self.setStyleSheet(dialog_qss())
        self.setModal(False)
        self.resize(1060, 760)
        self.setMinimumSize(720, 620)
        self._texts = []
        self._field_labels = []
        self.checked = self.view = self.future = None
        self._generation = 0
        self._closed = False
        self._shown_context = self._preview_request = None
        self._operation = None
        self._choosing_export = False
        self._export_cancel = Event()
        self._status_key, self._status_args = "choose", {}
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="komi-history-preview")
        close_executor_with(self, self.pool, self._export_cancel)
        self.timer = QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self.collect)
        QApplication.instance().aboutToQuit.connect(self.shutdown)
        self._build()
        self._apply_i18n_visibility(None)
        self._update_enabled()

    def _authored(self, widget, thai, english, setter="setText"):
        widget.setProperty("i18n_data", True)
        self._texts.append((widget, setter, (thai, english)))
        return widget

    def _plain(self, thai="", english=""):
        label = QLabel()
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setMinimumWidth(0)
        return self._authored(label, thai, english)

    def _button(self, thai, english, handler):
        button = self._authored(QPushButton(), thai, english)
        button.setAutoDefault(False)
        button.clicked.connect(handler)
        return button

    def _field(self, widget, thai, english):
        host = labeled_control(widget, thai, english)
        label = host.findChild(QLabel)
        label.setObjectName('history_field_label')
        self._authored(label, thai, english)
        self._field_labels.append((widget, label))
        return host

    def _disclosure(self, thai, english, content):
        toggle = self._authored(QToolButton(), thai, english)
        toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        toggle.setCheckable(True)
        toggle.setArrowType(Qt.ArrowType.RightArrow)
        content.hide()
        def expand(checked):
            content.setVisible(checked)
            toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
        toggle.toggled.connect(expand)
        return toggle

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.body_scroll = QScrollArea()
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body.setObjectName('history_preview_body')
        self.body_scroll.setWidget(body)
        outer.addWidget(self.body_scroll, 1)
        layout = QVBoxLayout(body)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinAndMaxSize)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(8)
        self.preview_notice = self._plain(
            "ตัวอย่างจากสำเนา · ยังไม่ได้แก้ยอดจริง",
            "Preview from a copy · Actual usage is unchanged",
        )
        self.preview_notice.setObjectName('history_preview_notice')
        layout.addWidget(self.preview_notice)
        self.origin_label = self._plain(
            "รับเฉพาะสำเนาทดสอบที่ยืนยันที่มาแล้ว · ไม่รับสำเนารุ่นติดตั้งที่ยังไม่ยืนยันที่มา",
            "Currently accepts checked source fixtures. Unverified installed-copy provenance is rejected.",
        )
        self.origin_label.setStyleSheet(text_styles.label(C_TEXT2))
        self.copy_limits = QWidget()
        limits_layout = QVBoxLayout(self.copy_limits)
        limits_layout.setContentsMargins(12, 0, 12, 6)
        limits_layout.addWidget(self.origin_label)
        self.limits_notice = self._plain(
            "ไม่แก้ฐานหรือบัญชี · ไม่ยืนยันยอดเต็มวันหรือค่าใช้จ่าย",
            "No database/account changes, full-day approval or billing.",
        )
        limits_layout.addWidget(self.limits_notice)
        self.copy_details_toggle = self._disclosure(
            'เกี่ยวกับสำเนาและข้อจำกัด', 'About the copy and limits', self.copy_limits)
        layout.addWidget(self.copy_details_toggle)
        layout.addWidget(self.copy_limits)
        self.source_panel = QWidget()
        source_layout = QVBoxLayout(self.source_panel)
        source_layout.setContentsMargins(0, 0, 0, 0)
        self.source_panel.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        form = QFormLayout()
        self.root_path, self.database_path, self.provenance_path = (QLineEdit() for _ in range(3))
        self.database_path.setText("data/baseline.sqlite3")
        self.provenance_path.setText("baseline.json")
        self.copy_button = self._button("เลือกสำเนา…", "Choose copy…", self.choose_copy)
        self.database_button = self._button("เลือกฐาน…", "Choose database…", lambda: self.choose_file("database"))
        self.provenance_button = self._button(
            "เลือกหลักฐาน…", "Choose provenance…", lambda: self.choose_file("provenance")
        )
        for editor, button, labels in (
            (self.root_path, self.copy_button, ("โฟลเดอร์สำเนา", "Copy folder")),
            (self.database_path, self.database_button, ("ฐานในสำเนา", "Copied database")),
            (self.provenance_path, self.provenance_button, ("หลักฐานแหล่งที่มา", "Provenance record")),
        ):
            editor.setReadOnly(True)
            editor.setMinimumWidth(0)
            editor.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            editor.setProperty("i18n_data", True)
            editor.textChanged.connect(self.invalidate)
            host = QWidget()
            row = QHBoxLayout(host)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(editor, 1)
            row.addWidget(button)
            form.addRow(self._plain(*labels), host)
        source_layout.addLayout(form)
        self.acknowledged = self._authored(
            QCheckBox(), "เป็นสำเนาทิ้งได้ที่ลบข้อมูลลับแล้ว", "This is a sanitized disposable copy"
        )
        self.acknowledged.toggled.connect(self.invalidate)
        self.inspect_button = self._button("ตรวจสำเนา", "Check copy", self.inspect)
        check_row = QHBoxLayout()
        check_row.addWidget(self.acknowledged, 1)
        check_row.addWidget(self.inspect_button)
        source_layout.addLayout(check_row)
        layout.addWidget(self.source_panel)
        self.reviewed_panel = QWidget()
        reviewed_layout = QHBoxLayout(self.reviewed_panel)
        reviewed_layout.setContentsMargins(0, 0, 0, 0)
        self.copy_summary = self._plain()
        self.reviewed_path = QLineEdit()
        self.reviewed_path.setReadOnly(True)
        self.reviewed_path.setMinimumWidth(0)
        self.reviewed_path.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.reviewed_path.setProperty("i18n_data", True)
        self.change_copy_button = self._button("เปลี่ยนสำเนา", "Change copy", self.invalidate)
        reviewed_layout.addWidget(self.copy_summary)
        reviewed_layout.addWidget(self.reviewed_path, 1)
        reviewed_layout.addWidget(self.change_copy_button)
        layout.addWidget(self.reviewed_panel)
        controls = QWidget()
        controls.setObjectName('history_scope_controls')
        selection = QGridLayout(controls)
        selection.setContentsMargins(14, 12, 14, 14)
        selection.setHorizontalSpacing(14)
        selection.setVerticalSpacing(10)
        for column in range(4):
            selection.setColumnStretch(column, 1)
        self.printers = _ScopeCombo()
        self.accounts = _ScopeCombo()
        self.printers.setMinimumContentsLength(14)
        self.accounts.setMinimumContentsLength(12)
        self.printers.currentIndexChanged.connect(self._printer_changed)
        self.accounts.currentIndexChanged.connect(self._scope_changed)
        selection.addWidget(self._field(self.printers, 'เครื่อง', 'Printer'), 0, 0, 1, 2)
        selection.addWidget(self._field(self.accounts, 'บัญชี / ตัวนับ', 'Account / counter'), 0, 2, 1, 2)
        self.start_date, self.end_date = _ScopeDate(), _ScopeDate()
        for editor in (self.start_date, self.end_date):
            editor.setCalendarPopup(True)
            editor.setMinimumWidth(170)
            editor.dateChanged.connect(self._dates_changed)
        self.preview_button = self._button("เปรียบเทียบยอด", "Compare usage", self.preview)
        self.preview_button.setObjectName('history_preview_open')
        for editor in (self.printers, self.accounts, self.start_date, self.end_date):
            editor.setMinimumHeight(42)
            editor.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        selection.addWidget(self._field(self.start_date, 'จากวันที่', 'From'), 1, 0)
        selection.addWidget(self._field(self.end_date, 'ถึงวันที่', 'To'), 1, 1)
        selection.addWidget(self.preview_button, 1, 2, 1, 2, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        layout.addWidget(controls)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.status = self._plain()
        layout.addWidget(self.status)
        self.results_panel = QWidget()
        results_layout = QVBoxLayout(self.results_panel)
        results_layout.setContentsMargins(0, 0, 0, 0)
        results_layout.setSpacing(6)
        self.comparison = QWidget()
        self.comparison.setObjectName('history_usage_comparison')
        comparison_layout = QVBoxLayout(self.comparison)
        comparison_layout.setContentsMargins(14, 10, 14, 10)
        comparison_layout.setSpacing(4)
        self.selected_day = self._plain()
        comparison_layout.addWidget(self.selected_day)
        values = QHBoxLayout()
        self.old_usage, self.new_usage = self._plain(), self._plain()
        for label, value in ((('ยอดเดิม', 'Old usage'), self.old_usage),
                             (('ยอดจากหลักฐาน', 'Usage from evidence'), self.new_usage)):
            column = QVBoxLayout()
            column.addWidget(self._plain(*label))
            value.setObjectName('history_usage_value')
            value.setFont(fnt(22, True))
            value.ensurePolished()
            value.setMinimumHeight(value.fontMetrics().lineSpacing() + 10)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
            column.addWidget(value)
            values.addLayout(column, 1)
        comparison_layout.addLayout(values)
        self.usage_interval_note = self._plain(
            'เฉพาะช่วงที่มีหลักฐาน · — คือยังยืนยันไม่ได้ ไม่ใช่ 0',
            'Observed intervals only · — means unverified, not zero',
        )
        comparison_layout.addWidget(self.usage_interval_note)
        results_layout.addWidget(self.comparison)
        self.table = QTableWidget(0, 6)
        self.table.setMinimumHeight(140)
        self.table.setProperty("i18n_data", True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setTabKeyNavigation(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(1, 180)
        self.table.setWordWrap(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.itemSelectionChanged.connect(self._show_evidence)
        results_layout.addWidget(self.table, 1)
        self.evidence_card = QWidget()
        self.evidence_card.setObjectName('history_evidence_card')
        evidence_layout = QVBoxLayout(self.evidence_card)
        evidence_layout.setContentsMargins(14, 10, 14, 10)
        evidence_layout.setSpacing(4)
        self.evidence_summary = self._plain()
        self.evidence_summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.evidence_toggle = self._disclosure(
            'ดูค่ามิเตอร์ต้น–ปลายและที่มาของยอด', 'Meter endpoints and usage evidence', self.evidence_summary)
        evidence_layout.addWidget(self.evidence_toggle)
        evidence_layout.addWidget(self.evidence_summary)
        results_layout.addWidget(self.evidence_card)
        self.technical = technical_details('', self)
        self.technical.setObjectName('history_technical')
        self._authored(self.technical.toggle, 'รายละเอียดทางเทคนิค', 'Technical details')
        self.technical_copy = self.technical.content.findChild(QPushButton)
        self._authored(self.technical_copy, 'คัดลอกหลักฐาน', 'Copy evidence')
        self.evidence = self.technical.content.findChild(QPlainTextEdit)
        self.evidence.setProperty("i18n_data", True)
        self.evidence.setMaximumHeight(100)
        self._authored(
            self.evidence,
            "เลือกรายการเพื่อดูค่าต้น–ปลายและ fingerprint",
            "Select a row for endpoints and evidence fingerprints",
            "setPlaceholderText",
        )
        results_layout.addWidget(self.technical)
        self.export_scope = self._plain()
        results_layout.addWidget(self.export_scope)
        self.draft_path = QLineEdit()
        self.draft_path.setReadOnly(True)
        self.draft_path.setProperty("i18n_data", True)
        results_layout.addWidget(self.draft_path)
        layout.addWidget(self.results_panel, 1)
        self._show_result_widgets(False)
        footer = QHBoxLayout()
        footer.setContentsMargins(20, 0, 20, 18)
        self.export_button = self._button("บันทึก Excel สำหรับตรวจทาน…", "Save review Excel…", self.export_draft)
        self.cancel_export_button = self._button("ยกเลิกส่งออก", "Cancel export", self.cancel_export)
        self.cancel_export_button.hide()
        footer.addWidget(self.export_button)
        footer.addWidget(self.cancel_export_button)
        footer.addStretch()
        self.close_button = self._button("ปิด", "Close", self.reject)
        footer.addWidget(self.close_button)
        outer.addLayout(footer)
        scope_controls = (self.printers, self.accounts, self.start_date, self.end_date)
        for editor in scope_controls:
            editor.ensurePolished()
        control_height = max(44, *(editor.sizeHint().height() + 2 for editor in scope_controls))
        for editor in scope_controls:
            editor.setFixedHeight(control_height)
        order = (self.printers, self.accounts, self.start_date, self.end_date, self.preview_button,
                 self.table, self.evidence_toggle, self.evidence_summary, self.technical.toggle, self.evidence,
                 self.technical_copy, self.export_button, self.cancel_export_button, self.close_button)
        for previous, following in zip(order, order[1:], strict=False):
            self.setTabOrder(previous, following)

    def choose_copy(self):
        selected = QFileDialog.getExistingDirectory(self, tr("เลือกโฟลเดอร์สำเนา", "Choose copy folder"))
        if selected:
            self.root_path.setText(selected)

    def choose_file(self, family):
        if not self.root_path.text():
            return
        root = Path(self.root_path.text()).absolute()
        selected, _ = QFileDialog.getOpenFileName(
            self,
            tr("เลือกไฟล์ภายในสำเนา", "Choose a file inside the copy"),
            str(root),
            "JSON (*.json)" if family == "provenance" else "SQLite (*.sqlite3 *.sqlite *.db)",
        )
        if not selected:
            return
        try:
            name = relative_name(Path(selected).absolute().relative_to(root).as_posix())
        except ValueError:
            self._set_status("check_blocked", code="path_outside_scope")
            return
        (self.database_path if family == "database" else self.provenance_path).setText(name)

    def invalidate(self, *_):
        self._generation += 1
        self._export_cancel.set()
        self.checked = self.view = None
        self.printers.clear()
        self.accounts.clear()
        self._clear_rows()
        self._set_status("choose")
        self._update_enabled()

    def _clear_rows(self):
        self.view = None
        self._shown_context = None
        self.table.setRowCount(0)
        self.evidence.clear()
        self.evidence_summary.clear()
        self.selected_day.clear()
        self.old_usage.clear()
        self.new_usage.clear()
        self.evidence_toggle.setChecked(False)
        self.technical.text = ''
        self.technical.toggle.setChecked(False)
        self.draft_path.clear()
        self._show_result_widgets(False)

    def _show_result_widgets(self, visible):
        for widget in (self.comparison, self.table, self.evidence_card, self.technical, self.export_scope):
            widget.setVisible(visible)
        self.draft_path.setVisible(visible and bool(self.draft_path.text()))

    def _busy(self):
        return self.future is not None

    def _update_enabled(self):
        busy = self._busy() or self._closed or self._choosing_export
        self.source_panel.setVisible(self.checked is None)
        self.reviewed_panel.setVisible(self.checked is not None)
        self.reviewed_path.setText(Path(self.root_path.text()).name)
        self.reviewed_path.setAccessibleDescription(self.root_path.text())
        self.change_copy_button.setEnabled(not busy)
        if self.checked:
            self.copy_summary.setText(
                tr("สำเนาที่ตรวจแล้ว · {version}", "Checked copy · {version}").format(version=self.checked.version)
            )
        source_ready = bool(
            self.root_path.text()
            and self.database_path.text()
            and self.provenance_path.text()
            and self.acknowledged.isChecked()
        )
        for widget in (self.copy_button, self.acknowledged):
            widget.setEnabled(not busy)
        for widget in (self.database_button, self.provenance_button):
            widget.setEnabled(not busy and bool(self.root_path.text()))
        self.inspect_button.setEnabled(not busy and source_ready)
        for widget in (self.printers, self.accounts, self.start_date, self.end_date):
            widget.setEnabled(not busy and self.checked is not None and bool(self.checked.scopes))
        scope = self.accounts.currentData()
        start, end = self.start_date.date().toPyDate(), self.end_date.date().toPyDate()
        valid = bool(scope and scope.first <= start <= end <= scope.last and (end - start).days <= 365)
        self.preview_button.setEnabled(not busy and self.checked is not None and valid)
        self.export_button.setEnabled(
            not busy
            and self.acknowledged.isChecked()
            and self.view is not None
            and self._shown_context is not None
            and self._shown_context == self._context()
        )
        exporting = self._busy() and self._operation == "export" and not self._closed
        self.cancel_export_button.setVisible(exporting)
        self.cancel_export_button.setEnabled(exporting and not self._export_cancel.is_set())
        self.progress.setVisible(self._busy() and not self._closed)

    def _submit(self, operation, function, *args, **kwargs):
        if self._busy() or self._closed:
            return
        if operation != "export":
            self._clear_rows()
        else:
            self._export_cancel.clear()
            self.draft_path.clear()
            self.draft_path.hide()
        self._operation, self._submitted_generation = operation, self._generation
        self._set_status({"check": "checking", "preview": "reading", "export": "exporting"}[operation])
        self.future = self.pool.submit(function, *args, **kwargs)
        self._update_enabled()
        self.timer.start()

    def inspect(self):
        if self.inspect_button.isEnabled():
            source = model.CopySelection(
                Path(self.root_path.text()), self.database_path.text(), self.provenance_path.text()
            )
            self._submit("check", model.inspect_copy, source, acknowledged=self.acknowledged.isChecked())

    def preview(self):
        if self.preview_button.isEnabled():
            self._preview_request = self._context()
            self._submit(
                "preview",
                model.open_preview,
                self.checked,
                self.accounts.currentData(),
                self.start_date.date().toPyDate(),
                self.end_date.date().toPyDate(),
            )

    def _context(self):
        return (
            self.checked,
            self.accounts.currentData(),
            self.start_date.date().toPyDate(),
            self.end_date.date().toPyDate(),
        )

    def export_draft(self):
        if not self.export_button.isEnabled():
            return
        context, expected_view = self._shown_context, self.view
        self._choosing_export = True
        self._update_enabled()
        try:
            parent = QFileDialog.getExistingDirectory(
                self, tr("เลือกโฟลเดอร์เก็บชุดร่างใหม่", "Choose a parent folder for the new draft")
            )
            if not parent or self._closed:
                return
            name, accepted = QInputDialog.getText(
                self,
                tr("ชื่อชุดร่างใหม่", "New draft folder"),
                tr(
                    "ชื่อโฟลเดอร์ใหม่ · มี draft.xlsx และหลักฐาน · ไม่แก้ยอดจริง",
                    "New folder name · draft.xlsx and evidence · no usage changes",
                ),
                text="reconciliation-draft",
            )
            if not accepted or self._closed:
                return
            if context != self._context() or self.view is not expected_view:
                self._set_status("draft_reload")
                return
            if relative_name(name) != name or "/" in name or len(name) > 120:
                raise PreviewBlocked("invalid_staging_destination")
            destination = Path(parent) / name
        except (OSError, ValueError):
            self._set_status("draft_failed", code="invalid_staging_destination")
            return
        finally:
            self._choosing_export = False
            if not self._closed:
                self._update_enabled()
        checked, scope, start, end = context
        chosen = [
            {
                "slot": scope.slot,
                "serial": scope.serial,
                "kind": scope.kind,
                "subject_id": scope.subject_id,
                "start": start.isoformat(),
                "end": end.isoformat(),
            }
        ]
        self._export_destination = destination
        # Lazy import keeps the workbook library and file work off the Qt thread.
        self._submit(
            "export",
            self._export_review,
            checked,
            chosen,
            destination,
            expected_view=expected_view,
            cancelled=self._export_cancel,
        )

    @staticmethod
    def _export_review(*args, **kwargs):
        from services.historical_reconciliation_draft import export

        return export(*args, **kwargs)

    def cancel_export(self):
        if self._busy() and self._operation == "export":
            self._export_cancel.set()
            self.future.cancel()
            self._set_status("export_cancelling")
            self._update_enabled()

    def collect(self):
        if self._closed or self.future is None or not self.future.done():
            return
        self.timer.stop()
        future, self.future = self.future, None
        if self._submitted_generation != self._generation:
            self._update_enabled()
            return
        try:
            result = future.result()
            if self._operation == "check":
                if not isinstance(result, model.CheckedCopy):
                    raise PreviewBlocked("invalid_preview_model")
                self.checked = result
                self._populate_printers()
                self._set_status(
                    "checked" if result.scopes else "empty", version=result.version, count=len(result.scopes)
                )
            elif self._operation == "preview":
                if not isinstance(result, model.HistoryView):
                    raise PreviewBlocked("invalid_preview_model")
                self.view = result
                self._shown_context = self._preview_request
                self._render_rows()
                self._set_status(
                    "opened", count=len(result.rows), held=sum(r.status == "insufficient" for r in result.rows)
                )
            else:
                if (
                    type(result) is not dict
                    or result.get("review_only") is not True
                    or any(
                        result.get(k) is not False
                        for k in (
                            "apply_allowed",
                            "approval_evidence",
                            "installed_origin_verified",
                            "monetary_recalculation",
                        )
                    )
                ):
                    raise PreviewBlocked("invalid_preview_model")
                self.draft_path.setText(str(self._export_destination / "draft.xlsx"))
                self.draft_path.show()
                self._set_status(
                    "exported",
                    changes=sum(g["changes"] for g in result["groups"]),
                    excluded=sum(g["excluded"] for g in result["groups"]),
                    matched=sum(g["matched"] for g in result["groups"]),
                )
        except CancelledError:
            self._set_status("export_cancelled")
        except Exception as error:
            code = (
                str(error)
                if isinstance(error, PreviewBlocked)
                else ("draft_export_unavailable" if self._operation == "export" else "copy_or_record_unavailable")
            )
            if self._operation == "export" and code not in {
                "source_changed",
                "source_changed_since_review",
                "draft_source_changed_recreate_required",
                "draft_preview_changed_reload_required",
                "source_stability_unproven",
            }:
                self._set_status("draft_failed", code=code if code in REASONS else "draft_export_unavailable")
                self._update_enabled()
                return
            self.checked = None
            self.printers.clear()
            self.accounts.clear()
            self._clear_rows()
            if self._operation == "export":
                self._set_status("draft_reload")
            else:
                self._set_status("check_blocked" if self._operation == "check" else "blocked",
                                 code=code if code in REASONS else "copy_or_record_unavailable")
        self._update_enabled()

    def _populate_printers(self):
        selected = self.printers.currentData()
        self.printers.blockSignals(True)
        self.printers.clear()
        if self.checked:
            for key in sorted({(s.slot, s.serial) for s in self.checked.scopes}):
                self.printers.addItem(f"Slot {key[0] + 1} · {key[1]}", key)
        index = self.printers.findData(selected)
        if index >= 0:
            self.printers.setCurrentIndex(index)
        self.printers.blockSignals(False)
        self._printer_changed()

    def _printer_changed(self, *_):
        self.accounts.blockSignals(True)
        self.accounts.clear()
        key = self.printers.currentData()
        if self.checked and key:
            for scope in sorted(
                (s for s in self.checked.scopes if (s.slot, s.serial) == key),
                key=lambda s: (s.kind != "device", s.kind, s.subject_id),
            ):
                text = tr(*KINDS[scope.kind]) + (f" · {scope.subject_id}" if scope.subject_id else "")
                self.accounts.addItem(text, scope)
        self.accounts.blockSignals(False)
        self._scope_changed()

    def _scope_changed(self, *_):
        self._generation += 1
        if self._operation == "export" and self._busy():
            self._export_cancel.set()
        self._clear_rows()
        scope = self.accounts.currentData()
        if scope:
            first = max(scope.first, scope.last - timedelta(days=365))
            for editor, value in ((self.start_date, first), (self.end_date, scope.last)):
                editor.blockSignals(True)
                editor.setDateRange(
                    QDate(scope.first.year, scope.first.month, scope.first.day),
                    QDate(scope.last.year, scope.last.month, scope.last.day),
                )
                editor.setDate(QDate(value.year, value.month, value.day))
                editor.blockSignals(False)
            self._set_status("ready")
        self._update_enabled()

    def _dates_changed(self, *_):
        self._generation += 1
        if self._operation == "export" and self._busy():
            self._export_cancel.set()
        self._clear_rows()
        self._set_status(
            "ready"
            if self.start_date.date() <= self.end_date.date()
            and self.start_date.date().daysTo(self.end_date.date()) <= 365
            else "range"
        )
        self._update_enabled()

    def _set_status(self, key, **kwargs):
        self._status_key, self._status_args = key, kwargs
        self._render_status()

    def _render_status(self):
        messages = {
            "choose": ("เลือกสำเนาแล้วกดตรวจสำเนา ก่อนเปรียบเทียบยอด", "Choose a copy, then check it before comparing usage"),
            "checking": ("กำลังตรวจสำเนาและขอบเขตหลักฐาน…", "Checking the copy and evidence scope…"),
            "reading": ("กำลังอ่านหลักฐานย้อนหลัง…", "Reading historical evidence…"),
            "exporting": (
                "กำลังสร้างร่าง Excel ตรวจทาน · ไม่แก้ยอดจริง…",
                "Creating a review-only Excel draft · no usage changes…",
            ),
            "export_cancelling": ("กำลังยกเลิก รอขั้นตอนปัจจุบันจบ…", "Cancelling; waiting for the current step…"),
            "export_cancelled": ("ยกเลิกส่งออกแล้ว ยังไม่เผยแพร่ชุดร่าง", "Export cancelled; no draft package was published"),
            "exported": (
                "ส่งออกร่างแล้ว · ผลต่าง {changes} · ตัดออก {excluded} · ตรงแล้ว {matched} · ไม่แก้ยอดจริง",
                "Draft exported · Changes {changes} · Excluded {excluded} · Matched {matched} · No usage changes",
            ),
            "draft_reload": (
                "สำเนาหรือพรีวิวเปลี่ยน ต้องตรวจสำเนาและเปิดตัวอย่างใหม่ก่อนส่งออก",
                "The copy or preview changed. Check the copy and reopen the preview before exporting",
            ),
            "draft_failed": ("ส่งออกร่างไม่ได้ · {reason}", "Draft export unavailable · {reason}"),
            "checked": (
                "ตรวจสำเนาแล้ว · รุ่น {version} · {count} ขอบเขต · เลือกเครื่อง/บัญชีและวันที่",
                "Copy checked · Version {version} · {count} scopes · Select printer/account and dates",
            ),
            "empty": (
                "ตรวจสำเนาแล้ว แต่ยังไม่มีขอบเขตหลักฐานที่ระบุเครื่องได้",
                "Copy checked, but no attributable historical scope is available",
            ),
            "ready": ("กดเปรียบเทียบยอดเพื่อดูยอดเดิมและยอดจากหลักฐาน", "Compare usage to see the saved and evidence-based values"),
            "range": ("เลือกวันที่เริ่มไม่เกินวันสิ้นสุดและไม่เกิน 366 วัน", "Choose an ordered date range of at most 366 dates"),
            "opened": (
                "เปรียบเทียบแล้ว {count} รายการ · ข้อมูลไม่พอ {held} รายการ",
                "Compared {count} rows · Insufficient evidence: {held}",
            ),
            "check_blocked": (
                "ตรวจสำเนาไม่ได้ · {reason}\nเลือกสำเนาที่มีหลักฐานครบ แล้วตรวจสำเนาอีกครั้ง",
                "Copy check unavailable · {reason}\nChoose a copy with complete evidence, then check it again",
            ),
            "blocked": (
                "ดูยอดเปรียบเทียบไม่ได้ · {reason}\nตรวจสำเนาอีกครั้งก่อนเปรียบเทียบยอด",
                "Comparison unavailable · {reason}\nCheck the copy again before comparing usage",
            ),
        }
        values = dict(self._status_args)
        if self._status_key in {"check_blocked", "blocked", "draft_failed"}:
            values["reason"] = reason_text(values.pop("code"))
        self.status.setText(tr(*messages[self._status_key]).format(**values))

    def _render_rows(self):
        self._show_result_widgets(self.view is not None)
        selected = max(0, self.table.currentRow())
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.view.rows) if self.view else 0)
        for index, row in enumerate(self.view.rows if self.view else ()):
            values = (
                row.day.strftime("%d/%m/%Y"),
                row.name or "—",
                count_text(row.old_value),
                count_text(row.new_value),
                tr(*STATUSES[row.status]),
                "; ".join(reason_text(r) for r in row.reasons) or "—",
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column in (2, 3):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(index, column, item)
        self.table.blockSignals(False)
        if self.table.rowCount():
            self.table.selectRow(min(selected, self.table.rowCount() - 1))
        self._show_evidence()
        self._render_export_scope()

    def _render_export_scope(self):
        if self._shown_context is None:
            self.export_scope.clear()
            return
        _, scope, start, end = self._shown_context
        label = tr(*KINDS[scope.kind]) + (f" · {scope.subject_id}" if scope.subject_id else "")
        self.export_scope.setText(
            tr(
                "Excel สำหรับตรวจทาน · Slot {slot} · {serial} · {account} · {start}–{end} · ไม่แก้ยอดจริง",
                "Review Excel · Slot {slot} · {serial} · {account} · {start}–{end} · Actual usage unchanged",
            ).format(
                slot=scope.slot + 1,
                serial=scope.serial,
                account=label,
                start=start.strftime("%d/%m/%Y"),
                end=end.strftime("%d/%m/%Y"),
            )
        )

    def _show_evidence(self):
        row = self.table.currentRow()
        text = ""
        summary = tr('เลือกรายการเพื่อดูสรุปหลักฐาน', 'Select a row to review its evidence')
        self.selected_day.clear()
        self.old_usage.clear()
        self.new_usage.clear()
        if self.view and 0 <= row < len(self.view.rows):
            record = self.view.rows[row]
            self.selected_day.setText(tr('รายการที่เลือก · {day}', 'Selected row · {day}').format(
                day=record.day.strftime('%d/%m/%Y')))
            for widget, value in ((self.old_usage, record.old_value), (self.new_usage, record.new_value)):
                widget.setText(tr('ยังยืนยันไม่ได้', 'Unverified') if value is None else
                               tr('{count} หน้า', '{count} pages').format(count=count_text(value)))
            summary = evidence_summary_text(record)
            text = record.evidence_text
            if record.reasons:
                guidance = "\n".join(
                    reason_text(code) + ("\n" + tr(*REVIEW_STEPS[code]) if code in REVIEW_STEPS else "")
                    for code in record.reasons
                )
                text = (
                    tr("เหตุผลและขั้นตอนถัดไป", "Reason and next step") + "\n" + guidance + "\n\n"
                    + tr("ข้อมูลหลักฐานเดิม (อ่านอย่างเดียว)", "Original evidence data (read-only)") + "\n" + text
                )
        self.evidence.setPlainText(text)
        self.technical.text = text
        self.evidence_summary.setText(summary)

    def _apply_i18n_visibility(self, _language):
        self.setWindowTitle(tr(*TITLE))
        for widget, setter, labels in self._texts:
            getattr(widget, setter)(tr(*labels))
        for field, label in self._field_labels:
            field.setAccessibleName(label.text())
        if self.checked:
            self.copy_summary.setText(
                tr("สำเนาที่ตรวจแล้ว · {version}", "Checked copy · {version}").format(version=self.checked.version)
            )
        self.table.setHorizontalHeaderLabels(
            [
                tr("วัน", "Day"),
                tr("ชื่อจากหลักฐาน", "Recorded name"),
                tr("ยอดเดิม", "Old usage"),
                tr("ยอดจากหลักฐาน", "Usage from evidence"),
                tr("สถานะ", "Status"),
                tr("เหตุผล", "Reason"),
            ]
        )
        for index in range(self.accounts.count()):
            scope = self.accounts.itemData(index)
            self.accounts.setItemText(
                index, tr(*KINDS[scope.kind]) + (f" · {scope.subject_id}" if scope.subject_id else "")
            )
        self._render_status()
        if self.view:
            self._render_rows()

    def shutdown(self):
        if not self._closed:
            self._closed = True
            self._generation += 1
            self._export_cancel.set()
            self.timer.stop()
            if self.future:
                self.future.cancel()
            self.pool.shutdown(wait=False, cancel_futures=True)

    def reject(self):
        self.shutdown()
        super().reject()

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)
