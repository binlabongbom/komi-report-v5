"""Administrator workflow for new inactive staging packages, never activation."""

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PyQt6.QtCore import QAbstractTableModel, Qt, QTimer
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLayout,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from i18n import tr
from services import copy_import as service
from services import copy_import_model as model
from services.history_preview_model import CopySelection
from services.import_preview import PreviewBlocked, relative_name
from ui.history_preview import reason_text
from ui.resource_cleanup import close_executor_with
from ui.review_components import TechnicalDetails
from ui.styles.history_preview import dialog_qss
from ui.styles.tokens import F_MD
from widgets import fnt

TITLE = ("นำเข้าจากสำเนา · ชุดทดสอบแยก", "Import a copy · Separate test package")
ERRORS = {
    "staging_destination_exists": (
        "ปลายทางมีอยู่แล้ว เลือกชื่อโฟลเดอร์ใหม่ จะไม่เขียนทับ",
        "Destination exists. Choose a new folder name; nothing is overwritten",
    ),
    "invalid_staging_destination": ("ระบุชื่อโฟลเดอร์ใหม่เพียงหนึ่งระดับ", "Enter one new folder name"),
    "ordinary_directory_required": ("เลือกโฟลเดอร์แม่ที่มีอยู่และเข้าถึงได้", "Choose an existing accessible parent folder"),
    "staging_operation_busy": (
        "ชุดแยกกำลังถูกใช้งาน รอให้การทำงานเดิมเสร็จ",
        "The package is busy. Wait for its current operation",
    ),
    "staging_upgrade_failed": (
        "สร้างชุดแยกไม่สำเร็จ กด “เปลี่ยนสำเนา” แล้ว “ตรวจสำเนา” เพื่อลองใหม่",
        "Could not create the separate copy. Click Change copy, then Check copy to retry",
    ),
    "staging_copy_unavailable": (
        "สร้างชุดแยกไม่สำเร็จ ตรวจสิทธิ์อ่านสำเนา สิทธิ์เขียนและพื้นที่ว่างปลายทาง เมื่อแก้แล้วกด “ตรวจปลายทางใหม่” และยืนยันอีกครั้ง อย่าแก้ฐานต้นฉบับ",
        "Could not create the separate package. Check copy read access, destination write access and free space. After resolving the problem, click Check new destination and confirm again. Do not alter the original database",
    ),
    "source_rows_not_preserved": (
        "เก็บแถวข้อมูลเดิมได้ไม่ครบ จึงไม่สร้างชุดแยก",
        "Original rows could not all be retained; no package was published",
    ),
    "source_migration_runner_unavailable": (
        "ตัวรัน migration ที่รองรับยังไม่พร้อมสำหรับแพ็กเกจติดตั้งนี้ ต้องใช้ source runner ที่ตรวจแล้ว",
        "This installed package has no supported migration runner. Use the verified source runner",
    ),
    "schema_contract_changed": (
        "นิยาม migration เปลี่ยนหลังตรวจ ต้องตรวจสำเนาใหม่",
        "Migration definitions changed after review. Check the copy again",
    ),
    "operation_unavailable": (
        "ดำเนินการไม่ได้ ตรวจสิทธิ์เขียน พื้นที่ว่าง และโฟลเดอร์ที่เลือก แล้วลองตรวจใหม่",
        "Operation unavailable. Check write access, free space and selected folders, then check again",
    ),
}
REVIEWS = {
    "raw_counter_history_missing_no_reconstruction": (
        "ประวัติตัวนับดิบขาด ไม่สร้างหรือเดาค่าทดแทน ตรวจสำเนาหรือ archive เดิมของช่วงที่ต้องการ และเปิด “ตรวจยอดจากสำเนาฐานข้อมูล” เพื่อดูหลักฐานที่ยังตรวจได้",
        "Raw counter history is missing; no values are reconstructed. Check the original copy or archive for this period and open Review usage from a database copy to inspect the retained evidence",
    ),
    "unreferenced_archives_inventory_only": (
        "Archive ที่ไม่ถูกอ้างถึงเก็บเฉพาะรายการตรวจ ไม่คัดลอกโดยเดาความหมาย",
        "Unreferenced archives are inventory-only; they are not copied by inference",
    ),
    "installed_origin_unverified": ("ยังไม่ยืนยันที่มาจากโปรแกรมติดตั้งจริง", "Installed origin is unverified"),
    "collector_drain_unproven": ("ยังไม่ยืนยันการบันทึกสุดท้ายของ Collector", "Final Collector commit is unproven"),
    "no_usage_or_identity_inference": ("ไม่เดายอดหรือชื่อบัญชี", "No usage or account names are inferred"),
    "imported_row_links_ambiguous_or_missing": (
        "ยังจับคู่ไฟล์นำเข้ากับบางรายการไม่ได้",
        "Some imported files cannot yet be linked to records",
    ),
}


def error_text(code):
    return tr(*ERRORS[code]) if code in ERRORS else reason_text(code)


class InventoryModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = ()

    def replace(self, rows):
        self.beginResetModel()
        self.rows = tuple(rows)
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else 3

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.rows):
            return None
        row = self.rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            states = {
                "checked": ("ตรวจแล้ว", "Checked"),
                "unconfirmed": ("ยังไม่ยืนยัน", "Unconfirmed"),
                "missing_or_changed": ("ขาดหรือเปลี่ยน", "Missing or changed"),
            }
            return (row.path, "—" if row.size is None else f"{row.size:,}", tr(*states[row.state]))[index.column()]
        if role == Qt.ItemDataRole.TextAlignmentRole and index.column() == 1:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return (tr("ไฟล์ในสำเนา", "Source file"), tr("ขนาด (ไบต์)", "Size (bytes)"), tr("ผลตรวจ", "Check result"))[
                section
            ]
        return None


class CopyImportDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("inactive_copy_import")
        self.setStyleSheet(dialog_qss('inactive_copy_import'))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setModal(False)
        self.setFont(fnt(F_MD))
        self.resize(1040, 780)
        self.setMinimumSize(720, 660)
        self.review = self.receipt = self.destination = self.future = None
        self.generation = 0
        self.closed = False
        self.operation = None
        self.phase, self.error_code = "choose", ""
        self.texts = []
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="komi-copy-import")
        close_executor_with(self, self.pool)
        self.timer = QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self.collect)
        QApplication.instance().aboutToQuit.connect(self.shutdown)
        self._build()
        self._apply_i18n_visibility(None)
        self.update_controls()

    def authored(self, widget, thai, english):
        widget.setProperty("i18n_data", True)
        self.texts.append((widget, (thai, english)))
        return widget

    def label(self, thai="", english=""):
        label = self.authored(QLabel(), thai, english)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setMinimumWidth(0)
        return label

    def button(self, thai, english, handler):
        button = self.authored(QPushButton(), thai, english)
        button.setAutoDefault(False)
        button.clicked.connect(handler)
        return button

    def path_editor(self):
        editor = QLineEdit()
        editor.setReadOnly(True)
        editor.setProperty("i18n_data", True)
        editor.setMinimumWidth(0)
        return editor

    def _build(self):
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        self.body_scroll = QScrollArea()
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body.setObjectName('copy_import_body')
        layout = QVBoxLayout(body)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        layout.setContentsMargins(18, 16, 18, 16)
        self.body_scroll.setWidget(body)
        root_layout.addWidget(self.body_scroll, 1)
        layout.addWidget(
            self.label(
                "เครื่องมือผู้ดูแล · สร้างชุดทดสอบแยก เมนูนี้ไม่สลับฐานที่โปรแกรมกำลังใช้ ไม่ติดตั้งทับหรือเริ่ม Collector",
                "Administrator tool · Creates a separate test copy. This tool does not switch the active database, replace an installation or start the Collector.",
            )
        )
        layout.addWidget(
            self.label(
                "รับเฉพาะสำเนาทดสอบที่ยืนยันที่มาแล้ว · สำเนารุ่นติดตั้งที่ยังไม่ยืนยันจะไม่ผ่าน · ไม่คัดลอกข้อมูลเข้าสู่ระบบ",
                "Only verified source fixtures are admitted. Unverified installed copies are rejected; credentials are not copied.",
            )
        )
        self.source_panel = QWidget()
        source_layout = QVBoxLayout(self.source_panel)
        source_layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        form.setVerticalSpacing(6)
        self.root_path, self.database_path, self.provenance_path = (self.path_editor() for _ in range(3))
        self.database_path.setText("data/baseline.sqlite3")
        self.provenance_path.setText("baseline.json")
        self.copy_button = self.button("เลือกสำเนา…", "Choose copy…", self.choose_copy)
        self.database_button = self.button("เลือกฐาน…", "Choose database…", lambda: self.choose_file("database"))
        self.provenance_button = self.button(
            "เลือกหลักฐาน…", "Choose provenance…", lambda: self.choose_file("provenance")
        )
        for editor, button, labels in (
            (self.root_path, self.copy_button, ("โฟลเดอร์สำเนา", "Copy folder")),
            (self.database_path, self.database_button, ("ฐานในสำเนา", "Copied database")),
            (self.provenance_path, self.provenance_button, ("หลักฐานรุ่น", "Version provenance")),
        ):
            row = QHBoxLayout()
            row.addWidget(editor, 1)
            row.addWidget(button)
            form.addRow(self.label(*labels), row)
            editor.textChanged.connect(self.invalidate_source)
        source_layout.addLayout(form)
        row = QHBoxLayout()
        self.acknowledged = self.authored(
            QCheckBox(), "เป็นสำเนาทิ้งได้ที่ลบข้อมูลลับแล้ว", "This is a sanitized disposable copy"
        )
        self.acknowledged.toggled.connect(self.invalidate_source)
        self.inspect_button = self.button("ตรวจสำเนา", "Check copy", self.inspect)
        row.addWidget(self.acknowledged, 1)
        row.addWidget(self.inspect_button)
        source_layout.addLayout(row)
        layout.addWidget(self.source_panel)
        self.reviewed_panel = QWidget()
        row = QHBoxLayout(self.reviewed_panel)
        row.setContentsMargins(0, 0, 0, 0)
        self.reviewed_path = self.path_editor()
        self.change_copy_button = self.button("เปลี่ยนสำเนา", "Change copy", self.invalidate_source)
        row.addWidget(self.reviewed_path, 1)
        row.addWidget(self.change_copy_button)
        layout.addWidget(self.reviewed_panel)
        self.summary = self.label()
        layout.addWidget(self.summary)
        self.inventory_model = InventoryModel(self)
        self.inventory = QTableView()
        self.inventory.setModel(self.inventory_model)
        self.inventory.setProperty("i18n_data", True)
        self.inventory.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.inventory.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.inventory.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.inventory.setColumnWidth(1, 110)
        self.inventory.setColumnWidth(2, 180)
        self.inventory.verticalHeader().hide()
        self.inventory.setMinimumHeight(140)
        layout.addWidget(self.inventory, 1)
        self.review_notes = self.label()
        layout.addWidget(self.review_notes)
        self.technical = TechnicalDetails('', self)
        self.details = self.technical.findChild(QPlainTextEdit)
        self.details.setMaximumHeight(85)
        self.details.setProperty("i18n_data", True)
        self.authored(self.technical.toggle, "รายละเอียดทางเทคนิค", "Technical details")
        self.authored(self.technical.findChild(QPushButton), "คัดลอกหลักฐาน", "Copy evidence")
        layout.addWidget(self.technical)
        self.destination_panel = QWidget()
        destination_layout = QVBoxLayout(self.destination_panel)
        destination_layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        form.setVerticalSpacing(6)
        self.parent_path, self.destination_path = self.path_editor(), self.path_editor()
        self.folder_name = QLineEdit()
        self.folder_name.setMaxLength(120)
        self.folder_name.setProperty("i18n_data", True)
        self.folder_name.textChanged.connect(self.invalidate_destination)
        self.parent_path.textChanged.connect(self.invalidate_destination)
        self.parent_button = self.button("เลือกโฟลเดอร์แม่…", "Choose parent folder…", self.choose_parent)
        row = QHBoxLayout()
        row.addWidget(self.parent_path, 1)
        row.addWidget(self.parent_button)
        form.addRow(self.label("โฟลเดอร์แม่ปลายทาง", "Destination parent"), row)
        form.addRow(self.label("ชื่อโฟลเดอร์ใหม่", "New folder name"), self.folder_name)
        form.addRow(self.label("ชุดทดสอบที่จะสร้าง", "New test package"), self.destination_path)
        destination_layout.addLayout(form)
        self.validate_button = self.button("ตรวจปลายทางใหม่", "Check new destination", self.validate_destination)
        self.confirmed = self.authored(
            QCheckBox(),
            "ยืนยันสร้างเฉพาะชุดทดสอบใหม่ที่ปลายทางนี้ ไม่เปิดใช้ฐาน",
            "Confirm a new test package at this destination, without activating a database",
        )
        self.confirmed.toggled.connect(self.update_controls)
        self.create_button = self.button("สร้างชุดทดสอบแยก", "Create separate test package", self.create)
        row = QHBoxLayout()
        row.addWidget(self.validate_button)
        row.addStretch()
        row.addWidget(self.create_button)
        destination_layout.addWidget(self.confirmed)
        destination_layout.addLayout(row)
        layout.addWidget(self.destination_panel)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        root_layout.addWidget(self.progress)
        self.status = self.label()
        self.status.setContentsMargins(18, 4, 18, 0)
        root_layout.addWidget(self.status)
        self.retry_help = self.label()
        self.retry_help.setContentsMargins(18, 0, 18, 0)
        root_layout.addWidget(self.retry_help)
        row = QHBoxLayout()
        row.addStretch()
        self.close_button = self.button("ปิด", "Close", self.reject)
        row.addWidget(self.close_button)
        row.setContentsMargins(18, 4, 18, 12)
        root_layout.addLayout(row)

    def choose_copy(self):
        path = QFileDialog.getExistingDirectory(self, tr("เลือกสำเนาทิ้งได้", "Choose a disposable copy"))
        if path:
            self.root_path.setText(path)

    def choose_file(self, kind):
        root = Path(self.root_path.text()).absolute()
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("เลือกไฟล์ในสำเนา", "Choose a file inside the copy"),
            str(root),
            "JSON (*.json)" if kind == "provenance" else "SQLite (*.sqlite3 *.sqlite *.db)",
        )
        if not path:
            return
        try:
            name = relative_name(Path(path).absolute().relative_to(root).as_posix())
        except ValueError:
            self.set_error("path_outside_scope")
            return
        (self.database_path if kind == "database" else self.provenance_path).setText(name)

    def choose_parent(self):
        path = QFileDialog.getExistingDirectory(self, tr("เลือกโฟลเดอร์แม่ที่มีอยู่", "Choose an existing parent folder"))
        if path:
            self.parent_path.setText(path)

    def invalidate_source(self, *_):
        if self.operation == "create" and self.future is not None:
            return
        self.generation += 1
        self.review = self.receipt = self.destination = None
        self.inventory_model.replace(())
        self.details.clear()
        self.technical.toggle.setChecked(False)
        self.confirmed.setChecked(False)
        self.phase = "choose"
        self.update_controls()
        self.render()

    def invalidate_destination(self, *_):
        if self.operation == "create" and self.future is not None:
            return
        self.generation += 1
        self.destination = None
        self.confirmed.setChecked(False)
        self.destination_path.setText(
            str(Path(self.parent_path.text()) / self.folder_name.text()) if self.parent_path.text() else ""
        )
        if self.review and self.review.plan and not self.receipt:
            self.phase = "destination"
        self.update_controls()
        self.render()

    def submit(self, operation, function, *args, **kwargs):
        if self.future is not None or self.closed:
            return
        self.operation, self.submitted_generation = operation, self.generation
        self.phase = {"review": "checking", "validate": "validating", "create": "creating"}[operation]
        self.future = self.pool.submit(function, *args, **kwargs)
        self.timer.start()
        self.update_controls()
        self.render()

    def inspect(self):
        if self.inspect_button.isEnabled():
            self.review = self.receipt = self.destination = None
            self.confirmed.setChecked(False)
            self.inventory_model.replace(())
            self.details.clear()
            self.technical.toggle.setChecked(False)
            self.submit(
                "review",
                model.inspect_copy,
                CopySelection(Path(self.root_path.text()), self.database_path.text(), self.provenance_path.text()),
                acknowledged=self.acknowledged.isChecked(),
            )

    def validate_destination(self):
        if self.validate_button.isEnabled():
            self.submit(
                "validate", model.destination, self.review.plan, self.parent_path.text(), self.folder_name.text()
            )

    def create(self):
        if self.create_button.isEnabled():
            self.created_path = self.destination
            self.submit("create", service.stage_copy, self.review.plan, self.destination, confirmed=True)

    def collect(self):
        if self.closed or self.future is None or not self.future.done():
            return
        self.timer.stop()
        future, self.future = self.future, None
        if self.operation != "create" and self.submitted_generation != self.generation:
            self.update_controls()
            return
        try:
            result = future.result()
            if self.operation == "review":
                if not isinstance(result, model.CopyReview):
                    raise PreviewBlocked("invalid_preview_model")
                self.review = result
                self.inventory_model.replace(result.rows)
                self.phase = "reviewed" if result.plan else "held"
            elif self.operation == "validate":
                if not isinstance(result, Path):
                    raise PreviewBlocked("invalid_preview_model")
                self.destination = result
                self.phase = "ready"
            else:
                if (
                    not isinstance(result, dict)
                    or result.get("status") != "staged_ready"
                    or result.get("database_activated") is not False
                    or result.get("collector_started") is not False
                    or result.get("activation_allowed") is not False
                    or result.get("history_apply_allowed") is not False
                    or result.get("credentials_retained") is not False
                    or result.get("source_unchanged") is not True
                    or result.get("all_original_rows_retained") is not True
                    or type(result.get("files")) is not dict
                    or result.get("source_version") != self.review.plan.provenance[0]
                    or result.get("target_schema") != self.review.plan.target_schema
                ):
                    raise PreviewBlocked("invalid_preview_model")
                self.receipt = result
                self.phase = "created"
                self.confirmed.setChecked(False)
        except Exception as error:
            code = str(error) if isinstance(error, PreviewBlocked) else "operation_unavailable"
            if self.operation == "create" and code == "copy_or_record_unavailable":
                code = "staging_copy_unavailable"
            self.set_error(code)
            if self.operation == "review":
                self.review = None
                self.inventory_model.replace(())
            if self.operation in {"validate", "create"}:
                self.destination = None
                self.confirmed.setChecked(False)
        self.update_controls()
        self.render()

    def set_error(self, code):
        self.phase, self.error_code = "error", code if re.fullmatch("[a-z_]{1,100}", code) else "operation_unavailable"
        self.render()

    def update_controls(self, *_):
        busy = self.future is not None or self.closed
        plan = self.review.plan if self.review else None
        self.source_panel.setVisible(plan is None)
        self.reviewed_panel.setVisible(plan is not None)
        self.reviewed_path.setText(Path(self.root_path.text()).name)
        self.reviewed_path.setAccessibleDescription(self.root_path.text())
        self.change_copy_button.setEnabled(not busy)
        self.destination_panel.setVisible(plan is not None)
        self.inventory.setVisible(self.review is not None)
        self.technical.setVisible(self.review is not None)
        self.review_notes.setVisible(self.review is not None)
        for widget in (self.copy_button, self.acknowledged):
            widget.setEnabled(not busy)
        for widget in (self.database_button, self.provenance_button):
            widget.setEnabled(not busy and bool(self.root_path.text()))
        self.inspect_button.setEnabled(not busy and bool(self.root_path.text()) and self.acknowledged.isChecked())
        for widget in (self.parent_button, self.folder_name):
            widget.setEnabled(not busy and plan is not None and self.receipt is None)
        self.validate_button.setEnabled(
            not busy
            and plan is not None
            and bool(self.parent_path.text())
            and bool(self.folder_name.text())
            and self.receipt is None
        )
        self.confirmed.setEnabled(not busy and self.destination is not None and self.receipt is None)
        self.create_button.setEnabled(
            not busy
            and plan is not None
            and self.destination is not None
            and self.confirmed.isChecked()
            and self.receipt is None
        )
        self.close_button.setEnabled(not (self.future is not None and self.operation == "create"))
        self.progress.setVisible(self.future is not None and not self.closed)

    def render(self):
        messages = {
            "choose": ("เลือกสำเนาและตรวจรุ่น/ไฟล์ก่อน", "Choose a copy and check version/files first"),
            "checking": ("กำลังตรวจสำเนา แหล่งที่มา และไฟล์…", "Checking copy provenance and files…"),
            "reviewed": (
                "ไฟล์ผ่านการตรวจตามขอบเขตนี้ เลือกปลายทางใหม่ ยังไม่สร้างชุดแยก",
                "Files passed this review scope. Choose a new destination; no package created yet",
            ),
            "held": (
                "สำเนายังไม่ผ่าน ดูไฟล์ที่ขาด/เปลี่ยนและเหตุผลด้านล่าง",
                "Copy held. Review missing/changed files and reasons below",
            ),
            "destination": ("ตรวจปลายทางใหม่ก่อนยืนยันสร้างชุดทดสอบ", "Check the new destination before confirming creation"),
            "validating": (
                "กำลังตรวจว่าปลายทางใหม่แยกจากข้อมูลที่ใช้งาน…",
                "Checking that the new destination is separate from active data…",
            ),
            "ready": (
                "ปลายทางยังไม่มีอยู่ ยืนยันเพื่อสร้างชุดทดสอบแยกเท่านั้น",
                "Destination does not exist. Confirm to create a separate test package only",
            ),
            "creating": (
                "กำลังสร้างและตรวจชุดทดสอบแยก… กรุณารอผลก่อนปิด",
                "Creating and verifying the separate test package… Wait for the result before closing",
            ),
            "created": (
                "สร้างชุดทดสอบแยกแล้ว · ยังไม่เปิดใช้ฐาน ไม่ติดตั้งทับ และไม่เริ่ม Collector",
                "Separate test package created. Database inactive, no replacement install, Collector not started",
            ),
        }
        self.status.setText(error_text(self.error_code) if self.phase == "error" else tr(*messages[self.phase]))
        hint = ""
        if self.phase == "held":
            if self.review and "imported_missing_or_changed" in self.review.issues:
                hint = tr(
                    "นำไฟล์ต้นฉบับที่ยืนยันได้กลับไว้ในสำเนาที่เลือกตามรายการข้างบน แล้วกด “ตรวจสำเนา” หากหาไฟล์เดิมไม่ได้ ยังนำเข้าไม่ได้",
                    "Put the verified originals back into the selected copy at the listed locations, then click Check copy. Without the originals, import stays blocked",
                )
        elif self.phase in {"choose", "error"}:
            # Conditional guidance only: this dialog does not inspect a prior
            # process or verify an old staging result. Never assert data safety
            # or tell an operator to delete a path based on an absent receipt.
            hint = tr(
                "หากครั้งก่อนปิดก่อนเห็นผล ยังยืนยันไม่ได้ว่างานเสร็จ อย่าใช้ชุดที่ค้างและไม่ลบไฟล์เอง ให้ผู้ดูแลตรวจ",
                "If the previous attempt closed before showing a result, completion is not confirmed. Do not use an unfinished copy and do not delete files yourself; ask an administrator to review it",
            )
        if self.phase in {"choose", "held", "error"}:
            hint = tr(
                "เมนูนี้ไม่สลับฐานที่โปรแกรมกำลังใช้",
                "This tool does not switch the active database",
            ) + ("\n" + hint if hint else "")
            hint += ("\n" if hint else "") + tr(
                "กลับมาหน้านี้ได้ที่ รายงาน → เพิ่มเติม → นำเข้าจากสำเนา (ผู้ดูแล)",
                "Return via Reports → More → Import a copy (administrator)",
            )
        self.retry_help.setText(hint)
        self.retry_help.setVisible(bool(hint))
        plan = self.review.plan if self.review else None
        self.summary.setText(
            tr(
                "รุ่นที่ผ่านการตรวจ: {version} · สำเนาทดสอบเท่านั้น", "Admitted version: {version} · Source fixture only"
            ).format(version=plan.provenance[0])
            if plan
            else tr("รุ่นยังไม่ผ่านการยืนยัน", "Version not yet admitted")
        )
        if self.review:
            missing = sum(row.state == "missing_or_changed" for row in self.review.rows)
            self.summary.setText(
                self.summary.text()
                + tr(
                    " · รายการไฟล์ {count} · ขาด/เปลี่ยน {missing}", " · File entries {count} · Missing/changed {missing}"
                ).format(count=len(self.review.rows), missing=missing)
            )
        notes = []
        if self.review:
            notes.extend(error_text(code) for code in self.review.issues)
            codes = tuple(
                dict.fromkeys(
                    (*self.review.review_items, *(self.receipt.get("review_items", []) if self.receipt else ()))
                )
            )
            notes.extend(tr(*REVIEWS[code]) if code in REVIEWS else code for code in codes)
            if self.review.unresolved_links is not None:
                notes.append(
                    tr("รายการที่ยังจับคู่ไฟล์ไม่ได้: {count}", "Unresolved imported links: {count}").format(
                        count=self.review.unresolved_links
                    )
                )
        self.review_notes.setText("\n".join(notes))
        if plan:
            notes.append(f"Source ref: {plan.provenance[1]}\nSnapshot SHA-256: {plan.snapshot_sha256}")
        if self.receipt:
            notes.insert(0, tr("ชุดแยกที่สร้าง: ", "Created package: ") + str(self.created_path))
            notes.insert(
                1,
                tr(
                    "ตรวจรายการครบและเก็บแถวเดิมแล้ว แต่ยังไม่ยืนยันความครบเชิงธุรกิจหรือ installed provenance",
                    "Inventory and original rows retained; business completeness and installed provenance remain unproven",
                ),
            )
        self.details.setPlainText("\n".join(notes))
        self.technical.text = self.details.toPlainText()

    def _apply_i18n_visibility(self, _language):
        self.parent_path.setPlaceholderText(tr("ยังไม่เลือกโฟลเดอร์", "No folder selected"))
        self.destination_path.setPlaceholderText(tr("เลือกโฟลเดอร์แม่และตั้งชื่อชุดใหม่ก่อน", "Choose a parent and name the new package first"))
        self.setWindowTitle(tr(*TITLE))
        for widget, labels in self.texts:
            widget.setText(tr(*labels))
        self.inventory_model.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, 2)
        if self.inventory_model.rows:
            self.inventory_model.dataChanged.emit(
                self.inventory_model.index(0, 0), self.inventory_model.index(len(self.inventory_model.rows) - 1, 2)
            )
        self.render()

    def shutdown(self):
        self.closed = True
        self.generation += 1
        self.timer.stop()
        if self.future:
            self.future.cancel()
        self.pool.shutdown(wait=False, cancel_futures=True)

    def reject(self):
        if self.future is not None and self.operation == "create":
            return
        self.shutdown()
        super().reject()

    def closeEvent(self, event):
        if self.future is not None and self.operation == "create":
            event.ignore()
            return
        self.shutdown()
        super().closeEvent(event)
