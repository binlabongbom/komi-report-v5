"""Review verified printer counters before creating a new meter baseline.

This view never reads a printer or writes storage. The coordinating wizard
supplies verified evidence and decides which devices need a new baseline.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from math import isfinite

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from i18n import tr
from komi_snmp_profiler.models import MeterReading, WebCounterValue
from services.device_config import DeviceConfig
from services.slot_runtime import usable_serial
from ui.setup.appearance import style_wizard_combo
from ui.setup.controls import WizardComboBox
from ui.styles import setup as setup_styles
from ui.styles import text as text_styles
from ui.styles.tokens import C_ACCENT, C_TEXT2


@dataclass(frozen=True, slots=True)
class MeterReviewDevice:
    """Display evidence; ``error`` carries the service's validation failure.

    ``reading`` is the normalized Parser display/DailyCache view. If mapping
    overrides changed it, ``raw_reading`` supplies the original extracted source
    counters used for journal and baseline evidence. Neither is an unparsed
    HTTP response; the coordinating service owns persistence.
    """

    device: DeviceConfig
    reading: MeterReading | None
    requires_confirmation: bool = False
    error: str = ""
    raw_reading: MeterReading | None = None
    baseline_operation: str = ""
    previous_serial: str = ""
    previous_total: int | None = None
    previous_at: str = ""


def _device_counters(reading: MeterReading | None) -> tuple[WebCounterValue, ...]:
    if reading is None:
        return ()
    return tuple(counter for counter in reading.counters
                 if not counter.subject_type and not counter.subject_id)


def _total(reading: MeterReading | None) -> int | None:
    totals = [counter.count for counter in _device_counters(reading)
              if counter.canonical_field == "counter.total.total"]
    if len(totals) != 1:
        return None
    value = totals[0]
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not isfinite(value) or value < 0 or int(value) != value):
        return None
    return int(value)


def _source_key(counter: WebCounterValue) -> str:
    # Mapping overrides may rename both the canonical field and category.
    return counter.source_path


def _label(text: str = "") -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    return widget


def _read_time(reading: MeterReading | None) -> str:
    return _bangkok_time(reading.collected_at if reading else "")


def _bangkok_time(value: str) -> str:
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.utcoffset() is None:
            return "—"
        return stamp.astimezone(timezone(timedelta(hours=7))).strftime("%d/%m/%Y %H:%M:%S") + " (UTC+07:00)"
    except (ValueError, TypeError):
        return "—"


class MeterStep(QWidget):
    """All selected slots are visible; only new baselines require consent."""

    readiness_changed = pyqtSignal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("setup_meter_step")
        self.devices: tuple[MeterReviewDevice, ...] = ()
        self._confirmed: set[int] = set()
        self._source_rows: dict[int, int] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(9)

        chooser = QHBoxLayout()
        self.chooser_label = _label()
        chooser.addWidget(self.chooser_label)
        self.device_combo = WizardComboBox()
        style_wizard_combo(self.device_combo, self.palette())
        chooser.addWidget(self.device_combo, 1)
        self.device_combo.hide()  # Retained selection API; the ordinary view lists every required printer.
        layout.addLayout(chooser)
        self.device_list = QListWidget()
        self.device_list.setMaximumHeight(105)
        self.device_list.currentItemChanged.connect(self._list_selected)
        layout.addWidget(self.device_list)
        self.existing_toggle = QToolButton()
        self.existing_toggle.setCheckable(True)
        self.existing_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.existing_toggle.setArrowType(Qt.ArrowType.RightArrow)
        layout.addWidget(self.existing_toggle)
        self.existing_list = QListWidget()
        self.existing_list.setMaximumHeight(105)
        self.existing_list.hide()
        self.existing_list.currentItemChanged.connect(self._list_selected)
        self.existing_toggle.toggled.connect(self.existing_list.setVisible)
        self.existing_toggle.toggled.connect(lambda checked: self.existing_toggle.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow))
        layout.addWidget(self.existing_list)
        values = QHBoxLayout()
        left, right = QVBoxLayout(), QVBoxLayout()
        self.device_total_title, self.program_total_title = _label(), _label()
        self.device_total_value, self.program_total_value = _label(), _label()
        for title, value, column in ((self.device_total_title, self.device_total_value, left),
                                     (self.program_total_title, self.program_total_value, right)):
            value.setStyleSheet(setup_styles.METER_TOTAL_VALUE_STYLE)
            column.addWidget(title)
            column.addWidget(value)
            values.addLayout(column, 1)
        layout.addLayout(values)
        self.read_time_label = _label()
        self.auth_status_label = _label()
        layout.addWidget(self.read_time_label)
        layout.addWidget(self.auth_status_label)
        self.identity_label = _label()
        self.identity_label.setStyleSheet(text_styles.label(C_TEXT2))
        self.baseline_label = _label()
        layout.addWidget(self.baseline_label)
        self.empty_label = _label()
        self.empty_label.setStyleSheet(text_styles.label(C_TEXT2))
        layout.addWidget(self.empty_label)

        self.views = QTabWidget()
        self.views.setObjectName("setup_meter_views")
        self.views.setStyleSheet(setup_styles.METER_VIEWS)
        self.raw_table = self._table(4)
        self.parser_table = self._table(3)
        self.views.addTab(self.raw_table, "")
        self.views.addTab(self.parser_table, "")
        self.parser_table.cellClicked.connect(self._show_source)
        self.parser_table.cellActivated.connect(self._show_source)
        self.views.currentChanged.connect(self._fit_rows)

        self.view_hint = _label()
        self.view_hint.setStyleSheet(text_styles.label(C_TEXT2))
        self.confirmation = QCheckBox()
        self.confirmation.toggled.connect(self._set_confirmed)
        layout.addWidget(self.confirmation)
        self.next_hint = _label()
        self.next_hint.setStyleSheet(text_styles.label(C_TEXT2))
        layout.addWidget(self.next_hint)
        self.technical_toggle = QToolButton()
        self.technical_toggle.setCheckable(True)
        self.technical_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.technical_toggle.setArrowType(Qt.ArrowType.RightArrow)
        layout.addWidget(self.technical_toggle)
        self.technical_panel = QWidget()
        technical_layout = QVBoxLayout(self.technical_panel)
        technical_layout.setContentsMargins(0, 0, 0, 0)
        technical_layout.addWidget(self.identity_label)
        technical_layout.addWidget(self.views, 1)
        technical_layout.addWidget(self.view_hint)
        self.technical_panel.hide()
        self.technical_toggle.toggled.connect(self.technical_panel.setVisible)
        self.technical_toggle.toggled.connect(lambda checked: self.technical_toggle.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow))
        layout.addWidget(self.technical_panel, 1)
        layout.addStretch()
        self.device_combo.currentIndexChanged.connect(self._select_device)
        self.retranslate()

    @property
    def ready(self) -> bool:
        return all(not item.requires_confirmation or (
            item.device.slot in self._confirmed and self._can_confirm(item)
        ) for item in self.devices)

    @property
    def confirmed_slots(self) -> tuple[int, ...]:
        return tuple(item.device.slot for item in self.devices
                     if item.requires_confirmation and item.device.slot in self._confirmed
                     and self._can_confirm(item))

    @staticmethod
    def _can_confirm(item: MeterReviewDevice) -> bool:
        baseline = item.raw_reading or item.reading
        return bool(item.reading and not item.error
                    and (not item.requires_confirmation or usable_serial(item.device.serial))
                    and item.reading.host.strip().casefold() == item.device.host.strip().casefold()
                    and baseline.host.strip().casefold() == item.device.host.strip().casefold()
                    and _total(baseline) is not None)

    def set_devices(self, devices: Sequence[MeterReviewDevice]) -> None:
        """Preserve confirmation only while configuration and evidence match."""
        selected_slot = self.device_combo.currentData()
        previous = {item.device.slot: item for item in self.devices}
        updated = tuple(sorted((item for item in devices if item.device.enabled),
                               key=lambda item: item.device.slot))
        if len({item.device.slot for item in updated}) != len(updated):
            raise ValueError("Meter review requires one entry per slot")
        self._confirmed.intersection_update(
            item.device.slot for item in updated if previous.get(item.device.slot) == item
        )
        self.devices = updated
        self._populate_devices(selected_slot)
        self.readiness_changed.emit(self.ready)

    def invalidate(self, slot: int | None = None) -> None:
        """Discard invalidated evidence so it cannot be confirmed again."""
        self.set_devices(tuple(
            replace(item, reading=None, raw_reading=None, error="")
            if slot is None or item.device.slot == slot else item
            for item in self.devices
        ))

    def summary_lines(self) -> list[str]:
        lines = []
        for item in self.devices:
            prefix = f"Slot {item.device.slot + 1} · {item.device.name}"
            if not item.requires_confirmation:
                state = tr("ใช้ฐานเดิม · ไม่เปลี่ยนประวัติ", "Keep existing baseline and history")
            else:
                value = _total(item.raw_reading or item.reading)
                total = "—" if value is None else f"{value:,}"
                if item.baseline_operation == "replacement":
                    state = tr("เปลี่ยนเครื่อง", "Replace printer") + f" · Serial {item.previous_serial} → {item.device.serial}"
                else:
                    state = tr("ฐานใหม่", "New baseline")
                state += f" · Total Meter {total} · "
                state += (tr("ยืนยันแล้ว", "Confirmed") if item.device.slot in self.confirmed_slots
                          else tr("ยังไม่ยืนยัน", "Not confirmed"))
            lines.append(f"{prefix} · {state}")
        return lines

    def initial_review_lines(self) -> list[str]:
        """Fresh-database presentation, using only the supplied classification."""
        lines = []
        for item in self.devices:
            value = _total(item.raw_reading or item.reading)
            total = "—" if value is None else f"{value:,}"
            valid = item.baseline_operation == "initial" and self._can_confirm(item)
            usage = tr("0 หน้า", "0 pages") if valid else tr("ยังยืนยันไม่ได้", "Not confirmed")
            lines.append(tr(
                "{name} · ยอดสะสมจากเครื่อง {total} หน้า · ยอดเริ่มใช้งานใหม่ {usage}",
                "{name} · Printer cumulative meter {total} pages · Starting usage {usage}",
            ).format(name=item.device.name, total=total, usage=usage))
            lines.append(tr("เวลาอ่าน: ", "Read at: ") + _read_time(item.raw_reading or item.reading))
            if not valid:
                lines.append(item.device.name + ": " + tr(
                    "ค่าที่อ่านยังใช้ตั้งต้นไม่ได้ · กลับไปตรวจสอบเครื่องพิมพ์",
                    "The reading cannot be used as a starting value. Return to printer verification."))
        return lines

    def retranslate(self) -> None:
        """Refresh UI captions without translating printer or counter data."""
        self.chooser_label.setText(tr("เลือกเครื่องพิมพ์", "Select printer"))
        self.device_total_title.setText(tr("ยอดสะสมจากเครื่อง", "Printer cumulative meter"))
        self.program_total_title.setText(tr("ยอดเริ่มนับในโปรแกรม", "Starting usage in KOMI"))
        self.technical_toggle.setText(tr("รายละเอียดทางเทคนิค", "Technical details"))
        self.device_combo.setAccessibleName(self.chooser_label.text())
        self.views.setAccessibleName(tr("มุมมองมิเตอร์เริ่มต้น", "Initial meter views"))
        self.raw_table.setHorizontalHeaderLabels((
            tr("ประเภท", "Category"), tr("ชื่อจาก Meter", "Meter name"),
            "Source path", tr("ค่า", "Value"),
        ))
        self.parser_table.setHorizontalHeaderLabels((
            "Canonical field", tr("ค่า", "Value"),
            tr("ที่มา · คลิกเพื่อดูค่าจาก Meter", "Source · select to view Meter value"),
        ))
        for index, table, title in (
            (0, self.raw_table, tr("ค่าจาก Meter", "Meter values")),
            (1, self.parser_table, tr("ค่าหลัง Parser", "Parser values")),
        ):
            self.views.setTabText(index, title)
            table.setAccessibleName(title)
        self.view_hint.setText(tr(
            "Meter แสดงค่า Counter ที่อ่านได้พร้อม Source path · Parser แสดงชื่อฟิลด์ที่โปรแกรมใช้",
            "Meter shows extracted counter values and source paths; Parser shows the fields used by the app.",
        ))
        self._populate_devices(self.device_combo.currentData())

    def _populate_devices(self, selected_slot: int | None) -> None:
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        for item in self.devices:
            state = (tr("ฐานใหม่", "New baseline") if item.requires_confirmation
                     else tr("ใช้ฐานเดิม", "Existing baseline"))
            self.device_combo.addItem(f"Slot {item.device.slot + 1} · {item.device.name} · {state}",
                                      item.device.slot)
        index = self.device_combo.findData(selected_slot)
        if index < 0:
            index = next((row for row, item in enumerate(self.devices)
                          if item.requires_confirmation), 0)
        self.device_combo.setCurrentIndex(index if self.devices else -1)
        self.device_combo.setEnabled(bool(self.devices))
        self.device_combo.blockSignals(False)
        self._select_device(self.device_combo.currentIndex())

    def _list_selected(self, item, _previous) -> None:
        if item is not None:
            self.device_combo.setCurrentIndex(self.device_combo.findData(item.data(Qt.ItemDataRole.UserRole)))

    def _refresh_lists(self) -> None:
        selected = self.device_combo.currentData()
        desired = {self.device_list: [], self.existing_list: []}
        for item in self.devices:
            if not item.requires_confirmation:
                state, listing = tr("ใช้ฐานเดิม", "Keep existing baseline"), self.existing_list
            else:
                state = (tr("ยืนยันแล้ว", "Confirmed") if item.device.slot in self.confirmed_slots else
                         tr("รอยืนยัน", "Awaiting confirmation") if self._can_confirm(item) else
                         tr("ยังอ่านข้อมูลไม่ครบ", "Reading incomplete"))
                listing = self.device_list
            desired[listing].append((f"{item.device.name} · {state}", item.device.slot))
        for listing in (self.device_list, self.existing_list):
            listing.blockSignals(True)
            present = [(listing.item(i).text(), listing.item(i).data(Qt.ItemDataRole.UserRole))
                       for i in range(listing.count())]
            # Arrow-key navigation must not replace the item emitting its
            # currentItemChanged signal. Rebuild only when row content changes.
            if present != desired[listing]:
                listing.clear()
                for text, slot in desired[listing]:
                    row = QListWidgetItem(text)
                    row.setData(Qt.ItemDataRole.UserRole, slot)
                    listing.addItem(row)
            current = next((i for i in range(listing.count())
                            if listing.item(i).data(Qt.ItemDataRole.UserRole) == selected), -1)
            listing.setCurrentRow(current)
            listing.setFixedHeight(min(105, max(30, sum(listing.sizeHintForRow(i) for i in range(listing.count()))
                                                + 2 * listing.frameWidth() + 4)))
            listing.blockSignals(False)
        self.device_list.setVisible(bool(self.device_list.count()))
        self.existing_toggle.setVisible(bool(self.existing_list.count()))
        self.existing_toggle.setText(tr("เครื่องที่ไม่ต้องยืนยัน", "Printers not requiring confirmation")
                                     + f" ({self.existing_list.count()})")

    def _table(self, columns: int) -> QTableWidget:
        result = QTableWidget(0, columns)
        result.setObjectName("setup_device_table")
        result.setStyleSheet(setup_styles.DEVICE_TABLE)
        result.verticalHeader().hide()
        result.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        result.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        result.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        result.setWordWrap(True)
        result.setTextElideMode(Qt.TextElideMode.ElideNone)
        result.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        result.setMinimumHeight(130)
        result.horizontalHeader().setMinimumSectionSize(65)
        result.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        result.horizontalHeader().sectionResized.connect(result.resizeRowsToContents)
        return result

    def _select_device(self, index: int) -> None:
        self._source_rows.clear()
        self.raw_table.setRowCount(0)
        self.parser_table.setRowCount(0)
        self.confirmation.blockSignals(True)
        self.confirmation.setChecked(False)
        self.confirmation.setVisible(False)
        self.confirmation.setEnabled(False)
        self.confirmation.blockSignals(False)
        if not 0 <= index < len(self.devices):
            self.identity_label.clear()
            self.baseline_label.clear()
            self.empty_label.setText(tr("ยังไม่ได้เลือกเครื่องพิมพ์", "No printers selected"))
            self.empty_label.show()
            self.device_total_value.setText("—")
            self.program_total_value.setText("—")
            self.read_time_label.clear()
            self.auth_status_label.clear()
            self._update_next_hint()
            return
        item = self.devices[index]
        device = item.device
        baseline = item.raw_reading or item.reading
        total = _total(baseline)
        total_text = "—" if total is None else f"{total:,}"
        collected = baseline.collected_at if baseline else "—"
        self.device_total_value.setText(total_text + tr(" หน้า", " pages") if total is not None else "—")
        initial = item.requires_confirmation and item.baseline_operation == "initial" and self._can_confirm(item)
        self.program_total_value.setText(tr("0 หน้า", "0 pages") if initial else
            tr("คงยอดเดิม", "Retain previous usage") if not item.requires_confirmation or item.baseline_operation == "replacement" else "—")
        self.read_time_label.setText(tr("เวลาอ่าน (กรุงเทพฯ): ", "Read at (Bangkok): ") + _read_time(baseline))
        self.auth_status_label.setText(tr(
            "อ่านมิเตอร์ได้ · ผลอ่านนี้ยังไม่ระบุสถานะ User Authentication / Account Track",
            "Meter read received. User Authentication / Account Track status is not provided in this reading.",
        ) if self._can_confirm(item) else "")
        self.identity_label.setText(
            f"IP {device.host} · Serial {device.serial or '—'} · Total Meter {total_text} · "
            + tr("เวลาอ่าน", "Read at") + f" {collected}"
        )
        replacement = item.baseline_operation == "replacement"
        if replacement:
            old_total = f"{item.previous_total:,}" if item.previous_total is not None else "—"
            note = tr(
                "เครื่องเดิม {old} · มิเตอร์สูงสุดที่บันทึก {meter} หน้า เมื่อ {at}\n"
                "เก็บประวัติเดิมไว้ เครื่องใหม่ {new} เริ่มนับเฉพาะหน้าที่เพิ่มจาก {base}",
                "Previous printer {old} · Highest recorded meter {meter} pages at {at}\n"
                "Keep the history and count only pages above {base} on the new printer {new}.",
            ).format(old=item.previous_serial, meter=old_total, at=_bangkok_time(item.previous_at),
                     new=usable_serial(device.serial) or "—", base=total_text)
        elif item.requires_confirmation:
            note = tr("เมื่อยืนยันและบันทึก จะเริ่มนับการใช้งานจากค่านี้ · ไม่เปลี่ยนมิเตอร์จริงที่เครื่อง",
                      "After confirmation and saving, usage starts from this reading. The printer's physical meter is unchanged.")
        else:
            note = tr("ใช้ฐานเดิม · แสดงค่าเพื่อดูข้อมูล ไม่เปลี่ยนฐานมิเตอร์หรือประวัติของเครื่องนี้",
                      "Existing baseline: values are for review only; this printer's baseline and history are unchanged.")
        self.baseline_label.setText(note)
        error = item.error
        if item.requires_confirmation and not usable_serial(device.serial):
            error = tr("ยังยืนยัน Serial ไม่ได้ · ตรวจสอบเครื่องพิมพ์อีกครั้ง",
                       "Serial unverified · Verify this printer again.")
        elif item.reading is None:
            error = error or tr("ยังไม่มีผลอ่าน Meter · ย้อนกลับไปตรวจสอบเครื่องพิมพ์",
                                "No Meter reading yet. Go back and verify the printer.")
        elif (item.reading.host.strip().casefold() != device.host.strip().casefold()
              or baseline.host.strip().casefold() != device.host.strip().casefold()):
            error = error or tr("ผลอ่านไม่ตรงกับ IP เครื่องที่เลือก · ย้อนกลับไปตรวจสอบเครื่องพิมพ์ใหม่",
                                "Reading host does not match this printer. Go back and verify it again.")
        elif total is None:
            error = error or tr("ผลอ่านไม่มี Total Meter ที่ใช้ตั้งฐานได้ · ย้อนกลับไปตรวจสอบเครื่องพิมพ์ใหม่",
                                "The reading has no valid Total Meter for a baseline. Go back and verify it again.")
        warnings = "\n".join(item.reading.warnings) if item.reading else ""
        self.empty_label.setText("\n".join(value for value in (error, warnings) if value))
        self.empty_label.setVisible(bool(error or warnings))
        caption = (tr("ยืนยันเปลี่ยนเครื่องและใช้ฐานใหม่ใน Slot", "Confirm replacement and new baseline in Slot")
                   if replacement else tr("ยืนยันมิเตอร์เริ่มต้นของ Slot", "Confirm initial meter for Slot"))
        self.confirmation.setText(f"{caption} {device.slot + 1}")
        self.confirmation.setAccessibleName(self.confirmation.text())
        self.confirmation.blockSignals(True)
        self.confirmation.setChecked(device.slot in self._confirmed)
        self.confirmation.setEnabled(item.requires_confirmation and self._can_confirm(item))
        self.confirmation.setVisible(item.requires_confirmation)
        self.confirmation.blockSignals(False)

        raw_counters = _device_counters(item.raw_reading or item.reading)
        parsed_counters = _device_counters(item.reading)
        self.raw_table.setRowCount(len(raw_counters))
        self.parser_table.setRowCount(len(parsed_counters))
        sources: dict[str, list[int]] = {}
        for row, counter in enumerate(raw_counters):
            self._fill_row(self.raw_table, row, (counter.category, counter.label, counter.source_path, counter.count))
            sources.setdefault(_source_key(counter), []).append(row)
        for row, counter in enumerate(parsed_counters):
            self._fill_row(self.parser_table, row, (counter.canonical_field, counter.count, counter.source_path))
            candidates = sources.get(_source_key(counter), []) if counter.source_path else []
            if len(candidates) == 1:
                self._source_rows[row] = candidates[0]
                source_item = self.parser_table.item(row, 2)
                source_item.setForeground(QColor(C_ACCENT))
                font = source_item.font()
                font.setUnderline(True)
                source_item.setFont(font)
        self._update_next_hint()
        QTimer.singleShot(0, self._fit_rows)

    @staticmethod
    def _fill_row(table: QTableWidget, row: int, values: tuple) -> None:
        for column, value in enumerate(values):
            numeric = isinstance(value, (int, float)) and not isinstance(value, bool)
            display = f"{value:,}" if numeric else str(value)
            # Allow long source paths and keys to wrap without losing characters.
            if not numeric:
                display = display.replace(".", ".\u200b").replace("[", "\u200b[")
            item = QTableWidgetItem(display)
            item.setData(Qt.ItemDataRole.UserRole, value)
            item.setToolTip(str(value))
            if numeric:
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            table.setItem(row, column, item)

    def _set_confirmed(self, confirmed: bool) -> None:
        index = self.device_combo.currentIndex()
        if not 0 <= index < len(self.devices):
            return
        item = self.devices[index]
        if confirmed and item.requires_confirmation and self._can_confirm(item):
            self._confirmed.add(item.device.slot)
        else:
            self._confirmed.discard(item.device.slot)
        self._update_next_hint()
        self.readiness_changed.emit(self.ready)

    def _update_next_hint(self) -> None:
        self._refresh_lists()
        required = sum(item.requires_confirmation for item in self.devices)
        if not required:
            self.next_hint.setText(tr("เครื่องเดิมใช้ฐานเดิมทั้งหมด · ไม่ต้องยืนยันฐานใหม่",
                                      "All printers retain their existing baselines. No new confirmation is needed."))
        elif self.ready:
            self.next_hint.setText(tr("ยืนยันครบแล้ว · กดถัดไปเพื่อตั้งราคา · ยังไม่มีการบันทึกข้อมูล",
                                      "All baselines confirmed. Continue to pricing; nothing has been saved yet."))
        else:
            self.next_hint.setText(tr("ยืนยันฐานใหม่แล้ว", "New baselines confirmed")
                                   + f" {len(self.confirmed_slots)}/{required} · "
                                   + tr(f"เหลืออีก {required - len(self.confirmed_slots)} เครื่องก่อนไปหน้าราคา",
                                        f"Confirm {required - len(self.confirmed_slots)} more before pricing"))

    def _show_source(self, row: int, column: int) -> None:
        if column != 2 or row not in self._source_rows:
            return
        source_row = self._source_rows[row]
        self.views.setCurrentIndex(0)
        self.raw_table.selectRow(source_row)
        self.raw_table.scrollToItem(self.raw_table.item(source_row, 1))
        self.raw_table.setFocus()

    def _fit_rows(self, *_) -> None:
        for table, fractions in ((self.raw_table, (.14, .23, .51, .12)),
                                 (self.parser_table, (.43, .12, .45))):
            table.blockSignals(True)
            header = table.horizontalHeader()
            header.blockSignals(True)
            width = max(560, table.viewport().width() - 2)
            for column, fraction in enumerate(fractions):
                table.setColumnWidth(column, int(width * fraction))
            header.blockSignals(False)
            table.resizeRowsToContents()
            table.blockSignals(False)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        QTimer.singleShot(0, self._fit_rows)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self._fit_rows)
