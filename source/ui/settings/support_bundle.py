"""ฟอร์มและหน้าตรวจไฟล์ก่อนสร้าง ZIP ในเครื่อง ไม่มีตัวส่งข้อมูล."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PyQt6.QtCore import QDateTime, QStandardPaths, Qt, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QDateTimeEdit,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from i18n import get_language, tr
from services import raw_meter_archive as raw
from services import support_bundle as bundle
from ui.settings import support_views
from widgets import btn


def _note(text):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setProperty("i18n_data", True)
    return label


def _downloads():
    path = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
    return Path(path) if path else Path.home() / "Downloads"


def _open_folder(folder):
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


def _missing_text(code):
    if get_language() == "en":
        return code.replace("_", " ").replace("/", " · ")
    details = {
        "app_log": "บันทึกแอปไม่ครบหรือไม่มีเหตุการณ์ในช่วงที่เลือก",
        "update": "ไม่มีเหตุการณ์อัปเดตในช่วงที่เลือก",
        "update_marker": "อ่านเวลาตรวจอัปเดตไม่ได้",
        "reader_and_ack": "ไม่มีข้อมูลการรับช่วงหรือยืนยันซิงก์ครบในช่วงที่เลือก",
        "identity": "ไม่พบชื่อบริษัทหรือรหัสติดตั้งที่แนบได้",
        "web_observations": "ไม่มีข้อมูล Web ที่ยืนยันกับเครื่องปัจจุบันได้",
        "runtime_snapshots": "ไม่มีตัวนับใน RAM ที่ตรงกับเครื่องปัจจุบัน",
        "database": "อ่านฐานข้อมูลได้ไม่ครบ ตรวจสิทธิ์และขนาดฐานข้อมูล",
        "snapshot": "ไม่มีข้อมูลมิเตอร์รายวันที่ตรงกับเครื่อง หรือแนบได้บางส่วน",
        "original": "ไม่มี TXT ที่เลือกหรือไฟล์เปลี่ยนระหว่างตรวจ",
        "raw_cache": "เก็บ TXT ได้ไม่ครบ ตรวจพื้นที่จัดเก็บและชนิดไฟล์",
        "views": "ข้ามภาพบางส่วนที่ยังไม่โหลดหรือมีข้อมูลที่ไม่ควรแนบ",
    }
    return details.get(code.partition("/")[0], code)


class SupportBundleDialog(QDialog):
    def __init__(self, settings, database, logs):
        super().__init__(settings)
        self.settings = settings
        self.database, self.logs = Path(database), Path(logs)
        self.preview = self._future = None
        self._cancelled = threading.Event()
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._finished)
        self.setObjectName("support_bundle")
        self.setWindowTitle("Support Bundle")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.finished.connect(self._stop)
        self.destroyed.connect(self._cancelled.set)
        area = self.screen().availableGeometry()
        self.resize(min(720, area.width() - 32), min(710, area.height() - 60))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(_note(tr(
            "บันทึกเป็น ZIP ใน Downloads คุณตรวจไฟล์ก่อนส่งเองได้ ห้ามใส่รหัสผ่านหรือคีย์ในคำอธิบาย",
            "Save a ZIP in Downloads. Review it and send it yourself. Do not enter passwords or keys.")))
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self._form()
        self.review = QWidget()
        self.stack.addWidget(self._scroll(self.review))
        self.review_layout = QVBoxLayout(self.review)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMinimumHeight(230)
        self.review_layout.addWidget(self.details)
        self.message = _note("")
        layout.addWidget(self.message)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.cancel = btn(tr("ยกเลิก", "Cancel"), "outline")
        self.cancel.clicked.connect(self.reject)
        row.addWidget(self.cancel)
        row.addStretch()
        self.back = btn(tr("แก้รายการ", "Edit selection"), "outline")
        self.back.clicked.connect(self._edit)
        self.back.hide()
        row.addWidget(self.back)
        self.next = btn(tr("ตรวจรายการไฟล์", "Review files"), "primary")
        self.next.clicked.connect(self._prepare)
        row.addWidget(self.next)
        self.save = btn(tr("บันทึก ZIP", "Save ZIP"), "primary")
        self.save.clicked.connect(self._save)
        self.save.hide()
        row.addWidget(self.save)
        for button in (self.cancel, self.back, self.next, self.save):
            button.setAutoDefault(False)
        self.title.setFocus()

    @staticmethod
    def _scroll(widget):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(widget)
        return scroll

    def _form(self):
        page = QWidget()
        self.stack.addWidget(self._scroll(page))
        form = QFormLayout(page)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.title = QLineEdit()
        self.title.setMaxLength(160)
        self.title.setPlaceholderText(tr("หน้าที่พบปัญหาและสิ่งที่เกิดขึ้น", "Page and issue"))
        form.addRow(tr("หัวข้อ *", "Title *"), self.title)
        self.symptoms = QPlainTextEdit()
        self.symptoms.setPlaceholderText(tr("ขั้นตอนที่ทำและผลที่เห็น", "Steps and actual result"))
        self.symptoms.setFixedHeight(86)
        form.addRow(tr("อาการ *", "Symptoms *"), self.symptoms)
        self.expected = QLineEdit()
        self.expected.setMaxLength(2000)
        self.expected.setPlaceholderText(tr("ถ้ามี", "Optional"))
        form.addRow(tr("ผลที่คาดหวัง", "Expected"), self.expected)
        self.specify_time = QCheckBox(tr("ระบุเวลาเกิดปัญหา", "Incident time"))
        self.occurred = QDateTimeEdit(QDateTime.currentDateTime())
        self.occurred.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        self.occurred.setCalendarPopup(True)
        self.occurred.setEnabled(False)
        self.specify_time.toggled.connect(self.occurred.setEnabled)
        form.addRow(self.specify_time, self.occurred)
        form.addRow(_note(tr(
            "แนบเวอร์ชัน ระบบ ภาษา เขตเวลา รุ่นและช่องเครื่องพิมพ์ และค่าตั้งที่จำเป็นไว้เสมอ",
            "Always includes version, OS, language, time zone, printer models, slots and safe settings.")))
        self.logs_choice = QCheckBox(tr("เหตุการณ์แอป อัปเดต และสลับผู้อ่าน ±30 นาที",
                                       "App, update and reader events ±30 min"))
        self.logs_choice.setChecked(True)
        self.identifiers = QCheckBox(tr("ชื่อบริษัท และรหัสการติดตั้ง", "Company and installation ID"))
        self.counters = QCheckBox(tr("ตัวนับ Web และ RAM ใกล้เวลาที่ระบุหรือล่าสุด (แทนชื่อบัญชีด้วยเลข)",
                                     "Web and RAM counters near the incident or latest, with account aliases"))
        self.snapshot = QCheckBox(tr("สำเนา SQLite เฉพาะค่าตั้งและยอดเครื่องรายวัน ±1 วัน",
                                     "Filtered SQLite snapshot of settings and meter totals ±1 day"))
        self.screens = QCheckBox(tr("ภาพส่วนสรุปใน KOMI ที่โหลดแล้ว ตรวจภาพก่อนบันทึกได้",
                                    "Loaded KOMI summary panels, shown before saving"))
        for option in (self.logs_choice, self.identifiers, self.counters, self.snapshot, self.screens):
            form.addRow(option)
        form.addRow(_note(tr(
            "ภาพอาจมียอดการใช้งาน ถ้าเลือกข้อมูลบริษัทด้วยจะรวมส่วนหัวที่มีชื่อเครื่องพิมพ์",
            "Images may show usage. Selecting company details also includes printer name headers.")))
        self.raw_choice = QCheckBox(tr("เลือก TXT ต้นฉบับจากแคชในเครื่อง", "Choose original TXT files from this PC"))
        form.addRow(self.raw_choice)
        self.raw_note = _note(tr(
            "แนบชื่อผู้ใช้ บัญชี Host และ Serial ตามที่มีใน TXT กับข้อมูลไฟล์ เลือกได้ไม่เกิน 6 ไฟล์ ระบุเวลาเพื่อดูเฉพาะชั่วโมงนั้น",
            "TXT and file details may include names, accounts, host and serial. Choose up to six. Set incident time to filter by hour."))
        form.addRow(self.raw_note)
        self.raw_source = _note("")
        form.addRow(self.raw_source)
        self.raw_list = QListWidget()
        self.raw_list.setFixedHeight(152)
        form.addRow(self.raw_list)
        self.raw_note.hide()
        self.raw_source.hide()
        self.raw_list.hide()
        self.raw_choice.toggled.connect(self._show_originals)
        self._raw_refresh = QTimer(self)
        self._raw_refresh.setSingleShot(True)
        self._raw_refresh.timeout.connect(lambda: self._show_originals(self.raw_choice.isChecked()))
        self.specify_time.toggled.connect(self._time_changed)
        self.occurred.dateTimeChanged.connect(self._time_changed)

    def _time_changed(self, *_):
        if self.raw_choice.isChecked():
            self.raw_list.clear()
            self._raw_refresh.start(250)

    def _show_originals(self, enabled):
        self._raw_refresh.stop()
        self.raw_list.clear()
        self.raw_list.setVisible(enabled)
        self.raw_note.setVisible(enabled)
        self.raw_source.setVisible(enabled)
        if enabled:
            when = self.occurred.dateTime().toPyDateTime().astimezone() if self.specify_time.isChecked() else None
            self.raw_source.setText(tr("ชั่วโมงที่ระบุ", "Incident hour") if when else
                                    tr("ล่าสุดแยกตามเครื่องและชนิด", "Latest by printer and type"))
            for key, record in raw.available(self.database, at=when, latest=True):
                text = (f"{record['report_day']}  ·  Slot {record['slot']}  ·  {record['kind']}  ·  "
                        f"{record['downloaded_at'][11:19]} {record['downloaded_at'][-6:]}  ·  {record['bytes']:,} B")
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, (key, record["sha256"]))
                item.setCheckState(Qt.CheckState.Unchecked)
                self.raw_list.addItem(item)
            if not self.raw_list.count():
                self.raw_source.setText(tr("ไม่พบไฟล์ในชั่วโมงนี้", "No TXT for this hour.") if when else
                                        tr("ไม่พบ TXT ต้นฉบับในเครื่องนี้", "No original TXT on this PC."))
            self.stack.widget(0).ensureWidgetVisible(self.raw_list)

    def _choices(self):
        selected = tuple(item.data(Qt.ItemDataRole.UserRole)
                         for item in (self.raw_list.item(i) for i in range(self.raw_list.count()))
                         if item.checkState() == Qt.CheckState.Checked)
        return bundle.Choices(logs=self.logs_choice.isChecked(), identifiers=self.identifiers.isChecked(),
                              counters=self.counters.isChecked(), snapshot=self.snapshot.isChecked(),
                              screens=self.screens.isChecked(), originals=selected)

    def _prepare(self):
        if self._future is not None:
            return
        issue = bundle.Issue(self.title.text(), self.symptoms.toPlainText(), self.expected.text(),
                             self.occurred.dateTime().toPyDateTime().astimezone()
                             if self.specify_time.isChecked() else None)
        try:
            issue.sanitized()
        except ValueError:
            self.message.setText(tr("กรอกหัวข้อและอาการไม่เกิน 4,000 ตัวอักษร",
                                    "Enter a title and symptoms of up to 4,000 characters."))
            return
        choices = self._choices()
        if len(choices.originals) > bundle.MAX_FILES:
            self.message.setText(tr("เลือกไฟล์ TXT ไม่เกิน 6 ไฟล์", "Choose up to six TXT files."))
            return
        self.stack.setEnabled(False)
        self.next.setEnabled(False)
        self.message.setText(tr("กำลังตรวจและเตรียมข้อมูลในเครื่อง…", "Preparing files locally…"))
        self._images, skipped = (support_views.capture(self.settings, choices.identifiers)
                                 if choices.screens else ((), ()))
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="komi-support")
        self._future = executor.submit(bundle.prepare, self.database, self.logs, issue, choices,
                                       language=get_language(), images=self._images, skipped_screens=skipped,
                                       cancelled=self._cancelled)
        executor.shutdown(wait=False)
        self._timer.start()

    def _finished(self):
        if self._future is None or not self._future.done():
            return
        self._timer.stop()
        future, self._future = self._future, None
        self.stack.setEnabled(True)
        self.next.setEnabled(True)
        try:
            self.preview = future.result()
        except Exception:
            self.message.setText(tr("เตรียมไฟล์ไม่ได้ ตรวจสิทธิ์และขนาดข้อมูล หรือลดรายการที่เลือก",
                                    "Unable to prepare files. Check access and size or select fewer items."))
            self._images = ()
            return
        info = self.preview
        lines = [f"{n:,} B   {name}" for name, n in info.files]
        if info.identifiers:
            lines.append("\n" + tr("ข้อมูลบริษัทที่เลือก", "Selected identity") + "\n" + "\n".join(info.identifiers))
        if info.missing:
            lines.append("\n" + tr("ข้อมูลที่ขาดหรือแนบได้บางส่วน", "Unavailable or partial data"))
            lines.extend(dict.fromkeys(_missing_text(code) for code in info.missing))
        lines.extend(("", info.issue))
        self.details.setPlainText("\n".join(lines))
        for name, png, _ in self._images:
            if f"views/{name}.png" not in dict(info.files):
                continue
            image = QPixmap()
            image.loadFromData(png)
            label = QLabel()
            label.setPixmap(image.scaledToWidth(min(550, self.width() - 100, image.width()),
                                                 Qt.TransformationMode.SmoothTransformation))
            title = {"overview": tr("ภาพรวม", "Overview"), "reports": tr("รายงาน", "Reports"),
                     "settings": tr("ตั้งค่า", "Settings")}.get(name, name.replace("device-", tr("อุปกรณ์ ", "Device ")))
            self.review_layout.addWidget(_note(title))
            self.review_layout.addWidget(label)
        self.stack.setCurrentIndex(1)
        self.stack.widget(1).verticalScrollBar().setValue(0)
        self.message.setText(tr(
            f"ZIP ขนาด {len(info.data):,} ไบต์ · ตรวจรายการและข้อความก่อนบันทึก",
            f"ZIP size {len(info.data):,} bytes · Review the files and description before saving."))
        self.back.show()
        self.next.hide()
        self.save.show()
        self.back.setFocus()

    def _edit(self):
        self.preview = None
        self._images = ()
        self.details.clear()
        while self.review_layout.count() > 1:
            self.review_layout.takeAt(1).widget().deleteLater()
        self.stack.setCurrentIndex(0)
        self.message.clear()
        self.back.hide()
        self.next.show()
        self.save.hide()

    def _save(self):
        if self.preview is None or self.stack.currentIndex() != 1:
            return
        self.save.setEnabled(False)
        try:
            path = bundle.save(self.preview, _downloads())
        except OSError:
            self.message.setText(tr("บันทึกไม่ได้ ตรวจพื้นที่และสิทธิ์โฟลเดอร์ Downloads ในเครื่อง",
                                    "Check free space and access to the local Downloads folder."))
            self.save.setEnabled(True)
            return
        self.preview = None
        if _open_folder(path.parent):
            self.accept()
        else:
            self.message.setText(tr("บันทึกแล้วที่ ", "Saved to ") + str(path))
            self.save.hide()
            self.back.hide()
            self.cancel.setText(tr("ปิด", "Close"))

    def _stop(self, *_):
        self._timer.stop()
        self._cancelled.set()
        self.preview = None
        self._images = ()
