"""Nonmodal native historical comparison, over verified disposable copies only."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

from PyQt6.QtCore import QDate, QTimer, Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from i18n import tr
from services import history_preview_model as model
from services.import_preview import PreviewBlocked, relative_name
from ui.numeric_inputs import NumericDateEdit
from ui.resource_cleanup import close_executor_with
from ui.styles import text as text_styles
from ui.styles.tokens import C_TEXT2, F_MD
from widgets import fnt

TITLE = ("ตรวจและอ่านยอดย้อนหลัง", "Review historical usage")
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
    "copy_or_record_unavailable": (
        "อ่านสำเนาหรือหลักฐานไม่ได้ โปรดตรวจสำเนาอีกครั้ง",
        "Copy or evidence is unavailable. Check the copy again",
    ),
    "source_version_provenance_unverified": ("ยังยืนยันแหล่งที่มาของรุ่นไม่ได้", "Source version provenance is unverified"),
    "credential_bearing_copy_refused": (
        "สำเนามีข้อมูลลับ ต้องเตรียมสำเนาที่ลบข้อมูลลับแล้ว",
        "Prepare a copy with stored credentials removed",
    ),
    "imported_missing_or_changed": ("ไฟล์นำเข้าขาดหรือไม่ตรงกับหลักฐาน", "Imported files are missing or changed"),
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


class HistoryPreviewDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("historical_usage_preview")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setFont(fnt(F_MD))
        self.setModal(False)
        self.resize(1060, 760)
        self.setMinimumSize(720, 620)
        self._texts = []
        self.checked = self.view = self.future = None
        self._generation = 0
        self._closed = False
        self._status_key, self._status_args = "choose", {}
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="komi-history-preview")
        close_executor_with(self, self.pool)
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

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(8)
        layout.addWidget(
            self._plain(
                "พรีวิวจากสำเนาเท่านั้น · ยังไม่แก้ฐานหรือบัญชี · ไม่ยืนยันยอดเต็มวันหรือค่าใช้จ่าย",
                "Preview from a copy only. No database/account changes, full-day approval or billing.",
            )
        )
        self.origin_label = self._plain(
            "ขณะนี้รับตัวอย่าง source ที่ตรวจแหล่งมาแล้ว รุ่นติดตั้งจริงที่ยังไม่ยืนยันจะไม่ผ่าน",
            "Currently accepts checked source fixtures. Unverified installed-copy provenance is rejected.",
        )
        self.origin_label.setStyleSheet(text_styles.label(C_TEXT2))
        layout.addWidget(self.origin_label)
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
        selection = QHBoxLayout()
        self.printers = QComboBox()
        self.accounts = QComboBox()
        self.printers.setMinimumContentsLength(14)
        self.accounts.setMinimumContentsLength(12)
        self.printers.currentIndexChanged.connect(self._printer_changed)
        self.accounts.currentIndexChanged.connect(self._scope_changed)
        selection.addWidget(self._plain("เครื่อง", "Printer"))
        selection.addWidget(self.printers, 1)
        selection.addWidget(self._plain("บัญชี / ตัวนับ", "Account / counter"))
        selection.addWidget(self.accounts, 1)
        layout.addLayout(selection)
        dates = QHBoxLayout()
        self.start_date, self.end_date = NumericDateEdit(), NumericDateEdit()
        for editor in (self.start_date, self.end_date):
            editor.setCalendarPopup(True)
            editor.setMinimumWidth(135)
            editor.dateChanged.connect(self._dates_changed)
        self.preview_button = self._button("เปิดตัวอย่าง", "Open preview", self.preview)
        dates.addWidget(self._plain("จากวันที่", "From"))
        dates.addWidget(self.start_date)
        dates.addWidget(self._plain("ถึงวันที่", "To"))
        dates.addWidget(self.end_date)
        dates.addStretch()
        dates.addWidget(self.preview_button)
        layout.addLayout(dates)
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
        self.table = QTableWidget(0, 6)
        self.table.setMinimumHeight(140)
        self.table.setProperty("i18n_data", True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(1, 180)
        self.table.setWordWrap(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.itemSelectionChanged.connect(self._show_evidence)
        results_layout.addWidget(self.table, 1)
        self.evidence_label = self._plain(
            "หลักฐานของรายการที่เลือก (ข้อความอ่านอย่างเดียว)", "Selected row evidence (read-only text)"
        )
        results_layout.addWidget(self.evidence_label)
        self.evidence = QPlainTextEdit()
        self.evidence.setReadOnly(True)
        self.evidence.setProperty("i18n_data", True)
        self.evidence.setMaximumHeight(100)
        self._authored(
            self.evidence,
            "เลือกรายการเพื่อดูค่าต้น–ปลายและ fingerprint",
            "Select a row for endpoints and evidence fingerprints",
            "setPlaceholderText",
        )
        results_layout.addWidget(self.evidence)
        layout.addWidget(self.results_panel, 1)
        self._show_result_widgets(False)
        footer = QHBoxLayout()
        footer.addStretch()
        self.close_button = self._button("ปิด", "Close", self.reject)
        footer.addWidget(self.close_button)
        layout.addLayout(footer)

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
            self._set_status("blocked", code="path_outside_scope")
            return
        (self.database_path if family == "database" else self.provenance_path).setText(name)

    def invalidate(self, *_):
        self._generation += 1
        self.checked = self.view = None
        self.printers.clear()
        self.accounts.clear()
        self._clear_rows()
        self._set_status("choose")
        self._update_enabled()

    def _clear_rows(self):
        self.view = None
        self.table.setRowCount(0)
        self.evidence.clear()
        self._show_result_widgets(False)

    def _show_result_widgets(self, visible):
        for widget in (self.table, self.evidence_label, self.evidence):
            widget.setVisible(visible)

    def _busy(self):
        return self.future is not None

    def _update_enabled(self):
        busy = self._busy() or self._closed
        self.source_panel.setVisible(self.checked is None)
        self.reviewed_panel.setVisible(self.checked is not None)
        self.reviewed_path.setText(self.root_path.text())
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
        self.progress.setVisible(self._busy() and not self._closed)

    def _submit(self, operation, function, *args, **kwargs):
        if self._busy() or self._closed:
            return
        self._clear_rows()
        self._operation, self._submitted_generation = operation, self._generation
        self._set_status("checking" if operation == "check" else "reading")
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
            self._submit(
                "preview",
                model.open_preview,
                self.checked,
                self.accounts.currentData(),
                self.start_date.date().toPyDate(),
                self.end_date.date().toPyDate(),
            )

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
            else:
                if not isinstance(result, model.HistoryView):
                    raise PreviewBlocked("invalid_preview_model")
                self.view = result
                self._render_rows()
                self._set_status(
                    "opened", count=len(result.rows), held=sum(r.status == "insufficient" for r in result.rows)
                )
        except Exception as error:
            code = str(error) if isinstance(error, PreviewBlocked) else "copy_or_record_unavailable"
            self.checked = None
            self.printers.clear()
            self.accounts.clear()
            self._clear_rows()
            self._set_status("blocked", code=code if code in REASONS else "copy_or_record_unavailable")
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
            "choose": ("เลือกสำเนาและตรวจแหล่งที่มาก่อนเปิดตัวอย่าง", "Choose and check a copy before opening a preview"),
            "checking": ("กำลังตรวจสำเนาและขอบเขตหลักฐาน…", "Checking the copy and evidence scope…"),
            "reading": ("กำลังอ่านหลักฐานย้อนหลัง…", "Reading historical evidence…"),
            "checked": (
                "ตรวจสำเนาแล้ว · รุ่น {version} · {count} ขอบเขต · เลือกเครื่อง/บัญชีและวันที่",
                "Copy checked · Version {version} · {count} scopes · Select printer/account and dates",
            ),
            "empty": (
                "ตรวจสำเนาแล้ว แต่ยังไม่มีขอบเขตหลักฐานที่ระบุเครื่องได้",
                "Copy checked, but no attributable historical scope is available",
            ),
            "ready": ("เลือกเปิดตัวอย่างเพื่อเปรียบเทียบ ยังไม่มีการบันทึกยอด", "Open a preview to compare. No usage is saved"),
            "range": ("เลือกวันที่เริ่มไม่เกินวันสิ้นสุดและไม่เกิน 366 วัน", "Choose an ordered date range of at most 366 dates"),
            "opened": (
                "เปิดตัวอย่าง {count} รายการ · ข้อมูลไม่พอ {held} รายการ · ยอดเป็นช่วงที่มีหลักฐานเท่านั้น",
                "Opened {count} rows · Insufficient evidence: {held} · Observed intervals only",
            ),
            "blocked": ("เปิดตัวอย่างไม่ได้ · {reason}", "Preview unavailable · {reason}"),
        }
        values = dict(self._status_args)
        if self._status_key == "blocked":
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

    def _show_evidence(self):
        row = self.table.currentRow()
        self.evidence.setPlainText(
            self.view.rows[row].evidence_text if self.view and 0 <= row < len(self.view.rows) else ""
        )

    def _apply_i18n_visibility(self, _language):
        self.setWindowTitle(tr(*TITLE))
        for widget, setter, labels in self._texts:
            getattr(widget, setter)(tr(*labels))
        if self.checked:
            self.copy_summary.setText(
                tr("สำเนาที่ตรวจแล้ว · {version}", "Checked copy · {version}").format(version=self.checked.version)
            )
        self.table.setHorizontalHeaderLabels(
            [
                tr("วัน", "Day"),
                tr("ชื่อจากหลักฐาน", "Recorded name"),
                tr("ยอดเดิม", "Old usage"),
                tr("คำนวณใหม่", "Recalculated"),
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
