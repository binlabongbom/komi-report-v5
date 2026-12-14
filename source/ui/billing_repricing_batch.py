"""Review every changed posting before an atomic date-range price correction."""

import logging
import socket
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from PyQt6.QtCore import QDate, QTimer
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from i18n import tr
from services.billing_repricing_batch import BatchRepricingService
from ui.counter_review import plain
from ui.numeric_inputs import NumericDateEdit
from ui.resource_cleanup import close_executor_with
from ui.review_components import field_label, labeled_control


class BatchRepricingDialog(QDialog):
    def __init__(self, parent=None, *, service=None, today=None):
        super().__init__(parent)
        self.service = service or BatchRepricingService()
        self.preview = None
        self.result_ids = ()
        self.future = None
        self.operation = None
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="komi-reprice-preview")
        close_executor_with(self, self.pool)
        self.setWindowTitle("คำนวณราคาใหม่ตามช่วงวันที่")
        self.resize(1200, 650)
        layout = QVBoxLayout(self)
        layout.addWidget(plain("ใช้ราคาตามวันบังคับใช้ เลือกใช้ส่วนลดและวันตัดรอบปัจจุบันได้ ตรวจรายการก่อนยืนยัน ระบบสร้างรายการแก้ไขพร้อมประวัติบนคอมนี้ โดยเก็บรายการเดิมไว้"))
        controls = QHBoxLayout()
        now = today or date.today()
        self.start = NumericDateEdit(QDate(now.replace(day=1)))
        self.end = NumericDateEdit(QDate(now))
        for picker, thai, english in ((self.start, "วันที่เริ่มต้น", "Start date"), (self.end, "วันที่สิ้นสุด", "End date")):
            picker.setCalendarPopup(True)
            controls.addWidget(labeled_control(picker, thai, english))
        self.slots = QComboBox()
        self.slots.setProperty("i18n_items", True)
        self.slots.addItem("ทุก Slot", [0, 1, 2])
        for slot in range(3):
            self.slots.addItem(f"Slot {slot + 1}", [slot])
        controls.addWidget(self.slots)
        self.load_button = QPushButton("ตรวจรายการที่เปลี่ยน")
        self.load_button.clicked.connect(self.load)
        controls.addWidget(self.load_button)
        layout.addLayout(controls)
        self.current_discount = QCheckBox("ใช้ส่วนลดปัจจุบันกับรายการในช่วงวันที่นี้ (ถ้าไม่เลือก จะคงส่วนลดเดิม)")
        layout.addWidget(self.current_discount)
        self.current_period = QCheckBox("จัดรอบบิลใหม่ตามวันตัดรอบปัจจุบัน (รวมสรุปเดือนของข้อมูล Archive ที่เกี่ยวข้อง)")
        layout.addWidget(self.current_period)
        self.status = plain("เลือกช่วงวันที่ใช้งาน แล้วตรวจยอดก่อนยืนยัน")
        layout.addWidget(self.status)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(["รายการ", "วันที่ใช้งาน", "เครื่อง / Serial", "ส่วนลดเดิม → ใหม่", "สุทธิเดิม", "สุทธิใหม่", "รอบเดิม → ใหม่", "ผลตรวจ"])
        from PyQt6.QtWidgets import QHeaderView
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        layout.addWidget(self.table, 1)
        self.reason = QLineEdit()
        self.reason.setMaxLength(300)
        self.reason.setPlaceholderText("เหตุผลที่คำนวณใหม่")
        field_label(layout, self.reason)
        layout.addWidget(self.reason)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.confirm_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm_button.setText("ยืนยันรายการที่เปลี่ยนทั้งหมด")
        self.confirm_button.setEnabled(False)
        self.confirm_button.setAutoDefault(False)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr('ยกเลิก', 'Cancel'))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        self.buttons.accepted.connect(self.confirm)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.reason.textChanged.connect(self.validate)
        self.start.dateChanged.connect(self.invalidate)
        self.end.dateChanged.connect(self.invalidate)
        self.slots.currentIndexChanged.connect(self.invalidate)
        self.current_discount.toggled.connect(self.invalidate)
        self.current_period.toggled.connect(self.invalidate)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.collect)
        self.finished.connect(lambda _: self.timer.stop())

    def invalidate(self, *_):
        self.preview = None
        self.table.setRowCount(0)
        self.status.setText(tr('ตัวเลือกเปลี่ยน กรุณาตรวจรายการใหม่', 'Options changed. Review the entries again.'))
        self.validate()

    def validate(self, *_):
        self.confirm_button.setEnabled(bool(self.preview and self.preview["changed"] and self.reason.text().strip() and self.future is None))

    def load(self):
        if self.future is not None:
            return
        self.invalidate()
        self.scope = self.start.date().toPyDate(), self.end.date().toPyDate(), self.slots.currentData()
        self.discount_selected = self.current_discount.isChecked()
        self.period_selected = self.current_period.isChecked()
        self.operation = "preview"
        for widget in self.controls():
            widget.setEnabled(False)
        self.status.setText(tr('กำลังตรวจรายการและประวัติราคา…', 'Checking entries and dated prices…'))
        self.future = self.pool.submit(self.service.preview, *self.scope, apply_current_discount=self.discount_selected,
                                      apply_current_period=self.period_selected)
        self.timer.start()

    def controls(self):
        return self.start, self.end, self.slots, self.load_button, self.current_discount, self.current_period

    def collect(self):
        if self.future is None or not self.future.done():
            return
        self.timer.stop()
        future, self.future = self.future, None
        operation, self.operation = self.operation, None
        for widget in self.controls():
            widget.setEnabled(True)
        self.reason.setEnabled(True)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setEnabled(True)
        if operation == "confirm":
            try:
                self.result_ids = future.result()
            except Exception:
                logging.getLogger(__name__).exception("Batch repricing failed")
                self.preview = None
                self.status.setText(tr('บันทึกไม่สำเร็จหรือข้อมูลเปลี่ยน ไม่มีการแก้เพียงบางรายการ กรุณาตรวจรายการใหม่', 'Save failed or data changed. No partial corrections were saved. Review the entries again.'))
                self.validate()
                return
            self.accept()
            return
        try:
            self.preview = future.result()
        except Exception as error:
            logging.getLogger(__name__).exception("Batch repricing preview failed")
            self.status.setText(str(error) if isinstance(error, ValueError) else "อ่านข้อมูลไม่สำเร็จ กรุณาลองใหม่")
            return
        p = self.preview
        self.status.setText(tr("เปลี่ยน {changed:,} รายการ · ไม่เปลี่ยน {unchanged:,} · ข้ามรายการรอตรวจ {skipped:,}\nยอดสุทธิของรายการที่เปลี่ยน: ฿{before:,.2f} → ฿{after:,.2f} · ปรับสรุป Archive {archives} ไฟล์",
            "Changed: {changed:,} · Unchanged: {unchanged:,} · Held entries skipped: {skipped:,}\nNet amount of changed entries: ฿{before:,.2f} → ฿{after:,.2f} · Archive summaries to update: {archives}").format(
                changed=len(p['changed']), unchanged=p['unchanged'], skipped=len(p['skipped']), before=p['old_net_cents']/100, after=p['net_cents']/100, archives=p['archive_count']))
        self.table.setRowCount(len(p["changed"]) + len(p["skipped"]))
        for index, row in enumerate(p["changed"]):
            values = (row["ledger_id"], row["record_date"], f"{row['device_name']} / {row['serial']}",
                f"{row['old_waste_basis_points']/100:.2f}% → {row['waste_basis_points']/100:.2f}%",
                f"{row['old_net_cents']/100:,.2f}", f"{row['net_cents']/100:,.2f}",
                f"{row['old_period_start']} – {row['old_period_end']}\n→ {row['period_start']} – {row['period_end']}",
                f"ใช้ราคาตั้งแต่ {row['price_effective_date']}")
            for column, value in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(str(value)))
        for index, ledger_id in enumerate(p["skipped"], start=len(p["changed"])):
            self.table.setItem(index, 0, QTableWidgetItem(str(ledger_id)))
            self.table.setItem(index, 7, QTableWidgetItem("ข้าม: รอตรวจ / ปรับด้วยมือ / ราคาไม่ครบ"))
        self.table.resizeColumnsToContents()
        self.table.resizeRowsToContents()
        self.validate()

    def confirm(self):
        if not self.confirm_button.isEnabled():
            return
        self.confirm_button.setEnabled(False)
        self.operation = "confirm"
        for widget in self.controls():
            widget.setEnabled(False)
        self.reason.setEnabled(False)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setEnabled(False)
        self.status.setText(tr('กำลังบันทึกรายการแก้ไขและสรุปรายเดือน…', 'Saving corrections and monthly summaries…'))
        self.future = self.pool.submit(self.service.confirm, *self.scope, expected_revision=self.preview["revision"],
            actor=socket.gethostname(), reason=self.reason.text(), apply_current_discount=self.discount_selected,
            apply_current_period=self.period_selected)
        self.timer.start()

    def reject(self):
        if self.operation != "confirm":
            super().reject()

    def closeEvent(self, event):
        if self.operation == "confirm":
            event.ignore()
        else:
            super().closeEvent(event)
