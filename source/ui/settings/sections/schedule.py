"""Schedule editor, row lifecycle, validation, and display summaries."""

from __future__ import annotations

from collections.abc import Callable
from datetime import time, timedelta

from PyQt6.QtCore import Qt, QTime
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTableWidget,
    QVBoxLayout,
)

from i18n import get_language, tr
from services.polling import ScheduleWindow
from services.sync_schedule import default_schedule_windows, schedule_overlap, valid_window_times
from ui.numeric_inputs import NumericSpinBox as QSpinBox
from ui.settings.controls import ScheduleTimeRangeEditor, WeekdaySelector
from ui.settings.sections.common import editor_actions
from ui.styles import settings as settings_styles
from ui.styles import surfaces as surfaces_styles
from ui.styles import tables as tables_styles
from ui.styles import text as text_styles
from widgets import btn


class ScheduleSection:
    """Own the schedule editor and validate its draft without saving it."""

    def __init__(
        self,
        editor: QFrame,
        *,
        on_save: Callable[[], None],
        on_cancel: Callable[[], None],
        on_dirty: Callable[[], None],
    ) -> None:
        self._on_dirty = on_dirty
        self.using_defaults = False
        self._rendered_windows = None
        schedule_body = editor.layout()
        self.schedule = QLabel()
        self.schedule.setWordWrap(True)
        self.schedule.setMinimumHeight(54)
        self.schedule.setAccessibleName("สรุปเวลาการอ่านข้อมูลอัตโนมัติ")
        self.schedule.setStyleSheet(surfaces_styles.INFO_BOX)
        schedule_body.addWidget(self.schedule)
        self.advanced_schedule_button = btn(
            "ปรับเวลาแบบละเอียด",
            "outline",
        )
        self.advanced_schedule_button.setCheckable(True)
        self.advanced_schedule_button.setAccessibleName("แสดงหรือซ่อนการตั้งเวลาแบบละเอียด")
        self.advanced_schedule_button.toggled.connect(self.toggle_editor)
        schedule_body.addWidget(self.advanced_schedule_button, 0, Qt.AlignmentFlag.AlignLeft)

        self.schedule_editor = QFrame()
        self.schedule_editor.setObjectName("schedule_editor")
        self.schedule_editor.setStyleSheet(settings_styles.FLEET_SETTINGS_SCHEDULE_EDITOR)
        schedule_editor_layout = QVBoxLayout(self.schedule_editor)
        schedule_editor_layout.setContentsMargins(10, 10, 10, 10)
        schedule_editor_layout.setSpacing(8)
        schedule_hint = QLabel(
            tr(
                "รอบ Web คือระยะห่างขั้นต่ำ · เลือก «เมื่อมิเตอร์เปลี่ยน» เพื่ออ่านเมื่อพบยอดเปลี่ยน",
                "Web interval is the minimum spacing. Select “On meter change” to read only when a change is detected.",
            )
        )
        schedule_hint.setWordWrap(True)
        schedule_hint.setStyleSheet(text_styles.label("#64748B", border="none"))
        schedule_editor_layout.addWidget(schedule_hint)
        self.schedule_windows_table = QTableWidget(0, 7)
        self.schedule_windows_table.setHorizontalHeaderLabels(
            [
                tr("ชื่อช่วงเวลา", "Window name"),
                tr("เริ่ม–สิ้นสุด", "Start–end"),
                tr("วันที่ทำงาน", "Days"),
                tr("SNMP (นาที)", "SNMP (min)"),
                tr("Web (นาที)", "Web (min)"),
                tr("เมื่อมิเตอร์เปลี่ยน", "On meter change"),
                "",
            ]
        )
        self.schedule_windows_table.setAccessibleName(tr("ตารางเวลาการอ่านข้อมูลแบบละเอียด", "Detailed reading schedule"))
        self.schedule_windows_table.verticalHeader().setVisible(False)
        self.schedule_windows_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.schedule_windows_table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.schedule_windows_table.setMinimumHeight(230)
        self.schedule_windows_table.setMaximumHeight(330)
        self.schedule_windows_table.setAlternatingRowColors(True)
        self.schedule_windows_table.setShowGrid(False)
        self.schedule_windows_table.setFrameShape(QFrame.Shape.NoFrame)
        header = self.schedule_windows_table.horizontalHeader()
        header.setMinimumHeight(42)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for column in (3, 4, 5, 6):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
        self.schedule_windows_table.setColumnWidth(0, 126)
        header.setMinimumSectionSize(40)
        self.schedule_windows_table.setColumnWidth(3, 90)
        self.schedule_windows_table.setColumnWidth(4, 90)
        self.schedule_windows_table.setColumnWidth(5, 152)
        self.schedule_windows_table.setColumnWidth(6, 42)
        self.schedule_windows_table.setStyleSheet(tables_styles.SCHEDULE)
        schedule_editor_layout.addWidget(self.schedule_windows_table)
        self.add_schedule_window_button = btn(
            tr("เพิ่มช่วงเวลา", "Add time window"),
            "outline",
        )
        self.add_schedule_window_button.clicked.connect(self.add_window)
        row_actions = QHBoxLayout()
        row_actions.addWidget(self.add_schedule_window_button)
        recommended = btn(tr("ใส่ตารางแนะนำ", "Load recommended schedule"), "outline")
        recommended.clicked.connect(self.load_recommended)
        row_actions.addWidget(recommended)
        row_actions.addStretch()
        schedule_editor_layout.addLayout(row_actions)
        self.row_controls: list[tuple[QLineEdit, ScheduleTimeRangeEditor, WeekdaySelector, QSpinBox, QSpinBox, QCheckBox]] = []
        self.schedule_editor.hide()
        schedule_body.addWidget(self.schedule_editor)
        (
            self.schedule_save_status,
            schedule_actions,
            self.schedule_save_button,
        ) = editor_actions(
            "บันทึกเวลาและตรวจสอบ",
            on_save,
            on_cancel,
        )
        schedule_body.addLayout(schedule_actions)

    def load_recommended(self) -> None:
        self.replace_windows(default_schedule_windows())
        self.mark_dirty()

    def toggle_editor(self, visible: bool) -> None:
        self.schedule_editor.setVisible(visible)
        self.advanced_schedule_button.setText(
            tr("ซ่อนการตั้งเวลาแบบละเอียด", "Hide detailed schedule")
            if visible
            else tr("ปรับเวลาแบบละเอียด", "Edit detailed schedule")
        )

    def refresh_summary(self) -> None:
        self.schedule.setProperty('i18n_data', True)
        try:
            windows = self.values()
        except ValueError:
            from database import get_cfg
            from services.sync_schedule import load_schedule_windows
            saved = load_schedule_windows(get_cfg('sync_schedule_windows', ''))
            if saved:
                previous = tr('ตารางที่บันทึกไว้: {count} ช่วง · {start}–{end}',
                    'Saved schedule: {count} windows · {start}–{end}').format(count=len(saved),
                    start=min(w.start for w in saved).strftime('%H:%M'), end=max(w.end for w in saved).strftime('%H:%M'))
            elif saved == ():
                previous = tr('ตารางที่บันทึกไว้: ไม่มีช่วงอ่านอัตโนมัติ', 'Saved schedule: no automatic reading windows')
            else:
                previous = tr('ยังยืนยันตารางจากค่าบันทึกไม่ได้ · ค่าแนะนำไม่ใช่หลักฐานว่าตัวอ่านกำลังทำงาน',
                    'The saved schedule is not confirmed. Recommended values do not prove a running collector.')
            self.schedule.setText(tr('มีค่าตารางเวลาที่ต้องตรวจ · ยังไม่บันทึก ตารางเดิมยังไม่เปลี่ยน',
                'The draft schedule needs review. It is not saved; the previous schedule is unchanged.')
                + '\n' + previous + '\n' + tr('เปิดรายละเอียดเพื่อตรวจวันและเวลา หรือกดยกเลิกเพื่อคืนค่าเดิม',
                    'Open details to check days and times, or use Cancel to restore the previous values.'))
            return
        if windows:
            first_start = min(window.start for window in windows)
            last_end = max(window.end for window in windows)
            summary = tr(
                f"{len(windows)} ช่วง · เวลาแรก {first_start:%H:%M} · เวลาสุดท้าย {last_end:%H:%M}",
                f"{len(windows)} windows · Earliest {first_start:%H:%M} · Latest {last_end:%H:%M}",
            )
        else:
            summary = tr(
                "ยังไม่ได้ตั้งเวลาอ่านข้อมูลอัตโนมัติ",
                "No automatic reading schedule is configured",
            )
        default_prefix = tr("แผนที่ใช้อยู่\n", "Active schedule\n") if self.using_defaults and self._rendered_windows else ""
        self.schedule.setText(f"{default_prefix}{summary}")

    def replace_windows(self, windows: tuple[ScheduleWindow, ...]) -> None:
        signature = (windows, get_language())
        if self._rendered_windows == signature:
            return
        self.schedule_windows_table.setRowCount(0)
        self.row_controls.clear()
        for window in windows:
            self.append_window(window, mark_dirty=False)
        self._rendered_windows = signature
        self.refresh_summary()

    def append_window(self, window: ScheduleWindow, *, mark_dirty: bool) -> None:
        row = self.schedule_windows_table.rowCount()
        self.schedule_windows_table.insertRow(row)
        self.schedule_windows_table.setRowHeight(row, 56)
        display_labels = {
            "Lazyload": tr("นอกเวลางาน", "Off hours"),
            "Active": tr("ช่วงเร่งด่วน", "Active"),
            "Standard": tr("เวลาทำงาน", "Standard"),
        }
        name = QLineEdit(display_labels.get(window.label, window.label))
        name.setMinimumWidth(90)
        clock_range = ScheduleTimeRangeEditor(window.start, window.end)
        weekdays = WeekdaySelector(window.weekdays)
        snmp_interval = QSpinBox()
        snmp_interval.setRange(1, 1_440)
        from database import get_cfg
        fallback = timedelta(minutes=max(1, int(get_cfg("snmp_interval_minutes", "5") or 5)))
        snmp_interval.setValue(int((window.snmp_interval or fallback).total_seconds() // 60))
        if window.snmp_interval is None:
            snmp_interval.setProperty("inherited_snmp_minutes", snmp_interval.value())
        web_interval = QSpinBox()
        web_interval.setRange(1, 1_440)
        web_interval.setValue(int(window.web_interval.total_seconds() // 60))
        # Keep the action column narrow without clipping a translated word.
        # The tooltip and accessible name retain the full action label.
        remove = btn("✕", "outline")
        remove.setAccessibleName(tr("ลบช่วงเวลานี้", "Remove this time window"))
        remove.setToolTip(tr("ลบช่วงเวลานี้", "Remove this time window"))
        remove.setMinimumWidth(30)
        remove.setMaximumWidth(34)
        remove.setStyleSheet(settings_styles.FLEET_SETTINGS_REMOVE)
        change_only = QCheckBox()
        change_only.setChecked(not window.periodic_web)
        change_only.setAccessibleName(tr("อ่าน Web เมื่อมิเตอร์เปลี่ยน", "Read Web on meter change"))
        change_only.setToolTip(change_only.accessibleName())
        change_cell = QFrame()
        change_layout = QHBoxLayout(change_cell)
        change_layout.setContentsMargins(0, 0, 0, 0)
        change_layout.addWidget(change_only, 0, Qt.AlignmentFlag.AlignCenter)
        for control in (name, snmp_interval, web_interval):
            control.setMinimumHeight(32)
        self.schedule_windows_table.setCellWidget(row, 0, name)
        self.schedule_windows_table.setCellWidget(row, 1, clock_range)
        self.schedule_windows_table.setCellWidget(row, 2, weekdays)
        self.schedule_windows_table.setCellWidget(row, 3, snmp_interval)
        self.schedule_windows_table.setCellWidget(row, 4, web_interval)
        self.schedule_windows_table.setCellWidget(row, 5, change_cell)
        self.schedule_windows_table.setCellWidget(row, 6, remove)
        controls = (name, clock_range, weekdays, snmp_interval, web_interval, change_only)
        self.row_controls.append(controls)
        remove.clicked.connect(lambda _checked=False, row_controls=controls: self.remove_window(row_controls))
        name.textChanged.connect(self.mark_dirty)
        clock_range.changed.connect(self.mark_dirty)
        weekdays.changed.connect(self.mark_dirty)
        snmp_interval.valueChanged.connect(self.mark_dirty)
        web_interval.valueChanged.connect(self.mark_dirty)
        change_only.toggled.connect(self.mark_dirty)
        if mark_dirty:
            self.mark_dirty()

    def add_window(self) -> None:
        start = QTime.currentTime()
        start = QTime(start.hour(), 0)
        end = start.addSecs(60 * 60)
        self.append_window(
            ScheduleWindow(
                start=time(start.hour(), start.minute()),
                end=time(end.hour(), end.minute()),
                web_interval=timedelta(minutes=60),
                label=f"ช่วงที่ {len(self.row_controls) + 1}",
                snmp_interval=timedelta(minutes=15),
                weekdays=frozenset(range(5)),
            ),
            mark_dirty=True,
        )

    def remove_window(
        self,
        controls: tuple[QLineEdit, ScheduleTimeRangeEditor, WeekdaySelector, QSpinBox, QSpinBox],
    ) -> None:
        try:
            index = self.row_controls.index(controls)
        except ValueError:
            return
        self.schedule_windows_table.removeRow(index)
        self.row_controls.pop(index)
        self.mark_dirty()

    def mark_dirty(self, *_args) -> None:
        self.invalidate()
        self._on_dirty()

    def values(self) -> tuple[ScheduleWindow, ...]:
        windows: list[ScheduleWindow] = []
        for index, (name, clock_range, weekdays, snmp_interval, web_interval, change_only) in enumerate(self.row_controls, start=1):
            start_clock, end_clock = clock_range.values()
            label = name.text().strip() or f"ช่วงที่ {index}"
            if not valid_window_times(start_clock, end_clock):
                raise ValueError(f"{label}: เวลาสิ้นสุดต้องอยู่หลังเวลาเริ่ม")
            selected_days = weekdays.values()
            if not selected_days:
                raise ValueError(f"{label}: เลือกอย่างน้อย 1 วันในสัปดาห์")
            snmp_minutes = snmp_interval.value()
            inherit_snmp = change_only.isChecked() and snmp_minutes == snmp_interval.property("inherited_snmp_minutes")
            windows.append(
                ScheduleWindow(
                    start=start_clock,
                    end=end_clock,
                    web_interval=timedelta(minutes=web_interval.value()),
                    label=label,
                    snmp_interval=None if inherit_snmp else timedelta(minutes=snmp_minutes),
                    weekdays=selected_days,
                    web_on_change_only=change_only.isChecked(),
                )
            )
        ordered = tuple(sorted(windows, key=lambda item: item.start))
        if overlap := schedule_overlap(ordered):
            previous, current = overlap
            raise ValueError(f"ช่วงเวลา {previous.label} และ {current.label} ซ้อนกันในวันเดียวกัน กรุณาแก้ไขก่อนบันทึก")
        return ordered

    def invalidate(self) -> None:
        self._rendered_windows = None
