"""Manual Account Track read and cumulative history, independent of the scheduler."""
import sqlite3
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from database import get_db_path
from i18n import tr
from komi_snmp_profiler.connectors import WebConnectionError
from komi_snmp_profiler.credential_store import CredentialStoreError
from services.account_print import load_snapshot_with_previous, read_printer_card, save_snapshot, snapshot_times
from services.activity_timeline import record_event
from services.device_config import DatabaseCredentialStore


class _Result(QObject):
    ready = pyqtSignal(object, object, str)


class _Read(QRunnable):
    def __init__(self, device, store, path, probe, preferred_oid):
        super().__init__()
        self.device = device
        self.store = store
        self.path = path
        self.probe = probe
        self.preferred_oid = preferred_oid
        self.result = _Result()

    def run(self):
        try:
            result = read_printer_card(self.device, self.store, self.path, self.probe, self.preferred_oid)
        except (WebConnectionError, CredentialStoreError, ValueError, OSError, sqlite3.Error) as exc:
            self.result.ready.emit(self.device, None, str(exc))
        except Exception:
            self.result.ready.emit(self.device, None, tr("ซิงค์ข้อมูลเครื่องไม่สำเร็จ", "Printer sync failed."))
        else:
            self.result.ready.emit(self.device, result, "")


def _compare_readings(counts, previous):
    prior = previous or {}
    missing = [name for name in prior if name not in counts]
    drops = {name: prior[name] for name, total in counts.items() if name in prior and total < prior[name]}
    summary = tr("ยอด Print รวม {total:,} จาก {n} บัญชี",
                 "Total Print {total:,} across {n} accounts").format(total=sum(counts.values()), n=len(counts))
    if previous is None:
        comparison = tr("รอบแรกของเครื่องนี้", "First reading for this printer")
    elif missing or drops:
        comparison = tr("บัญชีที่หาย {m} · บัญชีที่ยอดลด {d}",
                        "Missing accounts {m} · decreased counters {d}").format(m=len(missing), d=len(drops))
    else:
        comparison = tr("เทียบรอบก่อนแล้ว ไม่มีบัญชีหายหรือยอดลด",
                        "Compared with the previous reading. No missing accounts or decreased counters.")
    return missing, drops, summary + " · " + comparison


def _report_devices(repository, slot):
    # ประวัติผูกกับเครื่องที่ลงทะเบียนและหมายเลขเครื่อง ไม่อิงชื่อรุ่นหรือช่องเพียงอย่างเดียว
    return [d for d in repository.list(enabled_only=True)
            if (slot is None or slot == d.slot) and (d.serial or "").strip()]


class AccountPrintSync(QObject):
    """One explicit printer read, independent of the history window."""
    feedback = pyqtSignal(str)
    snapshot_saved = pyqtSignal()

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.busy = False

    def start(self, slot):
        if self.busy or self.window._quitting or not self.window._registration_usage_eligibility()[0]:
            return
        devices = _report_devices(self.window.polling.repository, slot)
        if not devices:
            self.feedback.emit(tr("ยังไม่มีเครื่องพิมพ์ที่เปิดใช้งานและมีหมายเลขเครื่องสำหรับการอ่านครั้งนี้",
                                  "No enabled printer with a serial number is available for this read."))
            return
        if len(devices) > 1:
            self.feedback.emit(tr("คลิกขวาบนการ์ดเครื่องที่หน้าอุปกรณ์ แล้วเลือก อ่านจากเครื่อง",
                                  "In Devices, right-click the desired printer card and select Read from printers."))
            return
        device = devices[0]
        self.path = Path(get_db_path()).resolve()
        polling = self.window.polling
        job = _Read(device, DatabaseCredentialStore(polling.repository), self.path,
                    polling.probe, polling._preferred_total_oid(device))
        job.result.ready.connect(self.finish)
        self.busy = True
        self.feedback.emit(tr("กำลังอ่านข้อมูลเครื่อง", "Reading printer data") + " · " + device.name)
        QThreadPool.globalInstance().start(job)

    @pyqtSlot(object, object, str)
    def finish(self, device, result, error):
        self.busy = False
        if self.window._quitting:
            return
        if not error and result.web is None and result.status is None:
            error = " · ".join(result.notes)
        if error:
            self.feedback.emit(tr("อ่านรอบนี้ไม่สำเร็จ · ", "Read failed · ") + error)
            return
        try:
            if (not self.window._registration_usage_eligibility()[0]
                    or self.path != Path(get_db_path()).resolve()):
                raise ValueError(tr("สิทธิ์หรือฐานข้อมูลเปลี่ยน", "Access or database changed"))
            if result.status is not None:
                record_event("snmp", device, at=datetime.fromisoformat(result.status_at),
                             amount=result.status["total"], path=self.path)
            web = result.web
            stamp = web.collected_at if web else None
            if web is not None:
                at = datetime.fromisoformat(stamp)
                record_event("web", device, at=at, amount=len(web.counters), path=self.path)
                if result.counts:
                    record_event("user", device, at=at, amount=len(result.counts), path=self.path)
            save_snapshot(self.path, device, stamp, result.counts, web=web, epoch=result.epoch,
                          status=result.status, status_at=result.status_at, track_print=result.track_print)
        except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
            record_event("db_error", device, path=self.path)
            self.feedback.emit(tr("บันทึกรอบนี้ไม่สำเร็จ · ", "Reading was not saved · ") + str(exc))
            return
        record_event("db_snapshot", device, path=self.path)
        self.snapshot_saved.emit()
        parts = [device.name]
        if result.status is not None:
            parts.append(f"SNMP {result.status['total']:,}")
        if web is None:
            self.feedback.emit(" · ".join(parts + result.notes))
            return
        try:
            saved, prior = load_snapshot_with_previous(self.path, device, stamp)
            if not saved:
                raise ValueError(tr("ไม่พบรอบที่บันทึก", "Saved reading missing"))
            missing, drops, summary = _compare_readings(saved, prior)
            notes = [tr("ไม่พบ ", "Missing ") + name for name in missing]
            notes.extend(f"{name} {old:,} → {saved[name]:,}" for name, old in drops.items())
            total = next(c.count for c in web.counters if c.canonical_field == "counter.total.total")
            self.feedback.emit(" · ".join([*parts, f"Web {total:,}", summary, *result.notes, *notes]))
        except (ValueError, OSError, sqlite3.Error) as exc:
            self.feedback.emit(tr("บันทึกแล้ว แต่อ่านประวัติไม่ได้ · ", "Saved, but history could not be read · ") + str(exc))


class AccountPrintDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.window = parent
        self.setWindowTitle(tr("ประวัติยอด Print รายบัญชี", "Account Print history"))
        self.resize(680, 460)
        self.printers = QComboBox()
        self.history = QComboBox()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([
            "Account Name", tr("Print สะสม", "Cumulative Print"), tr("เทียบกับรอบก่อน", "Compared with previous reading")])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        form = QFormLayout()
        form.addRow(tr("เครื่องพิมพ์", "Printer"), self.printers)
        form.addRow(tr("รอบที่บันทึก", "Saved reading"), self.history)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.table)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        layout.addWidget(buttons)
        buttons.rejected.connect(self.reject)
        self.printers.currentIndexChanged.connect(self.refresh_history)
        self.history.currentIndexChanged.connect(self.display_snapshot)

    def open_for(self, slot):
        self.show()
        self.raise_()
        self.activateWindow()
        self.path = Path(get_db_path()).resolve()
        devices = _report_devices(self.window.polling.repository, slot)
        self.printers.blockSignals(True)
        self.printers.clear()
        for device in devices:
            self.printers.addItem(f"{device.name} ({device.host})", device)
        self.printers.blockSignals(False)
        self.refresh_history()

    def refresh_history(self):
        device = self.printers.currentData()
        self.history.blockSignals(True)
        self.history.clear()
        self.status.setText(tr("ยังไม่มีรอบที่บันทึกไว้", "No saved readings yet."))
        try:
            for stamp in snapshot_times(self.path, device) if device else ():
                local = datetime.fromisoformat(stamp).astimezone()
                self.history.addItem(local.isoformat(sep=" ", timespec="seconds"), stamp)
        except (ValueError, OSError, sqlite3.Error) as exc:
            self.status.setText(str(exc))
        finally:
            self.history.blockSignals(False)
        self.display_snapshot()

    def display_snapshot(self):
        self.table.setRowCount(0)
        stamp = self.history.currentData()
        if not stamp:
            return
        try:
            counts, previous = load_snapshot_with_previous(self.path, self.printers.currentData(), stamp)
        except (ValueError, OSError, sqlite3.Error) as exc:
            self.status.setText(str(exc))
            return
        if not counts:
            self.status.setText(tr("ไม่พบรอบที่เลือกในประวัติ", "The selected reading is no longer in history."))
            return
        prior_counts = previous or {}
        missing, drops, summary = _compare_readings(counts, previous)
        self.table.setRowCount(len(counts) + len(missing))
        for i, (name, total) in enumerate(counts.items()):
            self.table.setItem(i, 0, QTableWidgetItem(name))
            self.table.setItem(i, 1, QTableWidgetItem(f"{total:,}"))
            if name in drops:
                note = tr("ยอดลดจาก {old:,} เป็น {new:,}", "Decreased from {old:,} to {new:,}")
                self.table.setItem(i, 2, QTableWidgetItem(note.format(old=prior_counts[name], new=total)))
        for i, name in enumerate(missing, start=len(counts)):
            self.table.setItem(i, 0, QTableWidgetItem(name))
            self.table.setItem(i, 1, QTableWidgetItem("—"))
            note = tr("ไม่พบในรอบนี้ · รอบก่อน {old:,}", "Missing this reading · previous {old:,}")
            self.table.setItem(i, 2, QTableWidgetItem(note.format(old=prior_counts[name])))
        self.status.setText(summary)
