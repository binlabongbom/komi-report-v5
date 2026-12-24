"""Devices UI; owns its widgets and their lifecycle."""
from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime
from math import ceil
from time import monotonic

from PyQt6.QtCore import QItemSelectionModel, QRect, QSignalBlocker, QSize, Qt, QTimer, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QFontMetricsF, QPainter
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyleOptionHeader,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from database import get_db_path, read_only_connection, report_read_database
from i18n import get_language, tr, translate_text
from komi_snmp_profiler.subject_identity import subject_name_is_placeholder
from services import collector_activation
from services.account_print import card_read_scope, latest_print_report, latest_synced_status, latest_synced_web
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.reader_status import display_time, newest_time
from services.reconciliation import ReconciliationReport, reconcile_web_counters
from services.runtime_snapshots import RuntimeCounterRow, runtime_snapshots
from services.snmp_probe import PaperTrayStatus, SnmpTotalProbe
from services.subject_preview import SubjectPreviewRow, build_subject_preview_rows
from services.summary_service import _runtime_status
from services.usage import _identity, _source_identity, latest_counters
from services.web_observations import WebObservationStore
from ui.components.toner_bar import TonerBar
from ui.styles import devices as devices_styles
from ui.styles import text as text_styles
from ui.styles.tokens import (
    C_BORDER,
    C_MUTED_TEXT,
    C_STATUS_OFFLINE,
    C_STATUS_ONLINE,
    C_STATUS_PENDING,
    C_TABLE_ALT,
    C_TEXT2,
    F_2XL,
    F_MD,
    F_SM,
    F_XS,
    SLOT_COLORS,
)
from ui.web_read_status import read_tooltip, serial_warning, web_error_code, web_warning
from widgets import btn, fnt


class _TonerLevelBar(TonerBar):
    """Device-card geometry and compatibility name for the shared toner track."""

    def __init__(self, key: str, value: object, color: str, parent=None) -> None:
        super().__init__(key, value, color, parent)


class _PulsingStatusIndicator(QWidget):
    """Large connection light that pulses while a printer is online."""

    def __init__(self, status: str, color: str, tooltip: str, parent=None) -> None:
        super().__init__(parent)
        self.status = status
        self.color = QColor(color)
        self._pulse = 0.35
        self.setObjectName("device_connection_indicator")
        self.setProperty("connectionStatus", status or "unknown")
        self.setFixedSize(30, 30)
        self.setToolTip(tooltip)
        # Keep the semantic color discoverable to styles, accessibility tools,
        # and lightweight UI regression tests. Painting remains custom.
        self.setStyleSheet(text_styles.label(color))
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(1_200)
        self._animation.setStartValue(0.35)
        self._animation.setKeyValueAt(0.5, 1.0)
        self._animation.setEndValue(0.35)
        self._animation.setLoopCount(-1)
        self._animation.valueChanged.connect(self._set_pulse)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.status == "online":
            self._animation.start()

    def hideEvent(self, event) -> None:
        self._animation.stop()
        super().hideEvent(event)

    def _set_pulse(self, value: object) -> None:
        self._pulse = float(value)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = self.rect().center()
        pulse = self._pulse if self.status == "online" else 0.55
        halo = QColor(self.color)
        halo.setAlphaF(0.18 + (0.22 * pulse))
        halo_radius = 9.0 + (3.0 * pulse)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(center, int(halo_radius), int(halo_radius))
        core = QColor(self.color)
        core.setAlphaF(0.75 + (0.25 * pulse))
        painter.setBrush(core)
        painter.drawEllipse(center, 6, 6)


class _DeviceCardContent(QWidget):
    def heightForWidth(self, width: int) -> int:
        # A card's wrapped labels need their full height, but the scroll area
        # can shrink its tables to their minimum before scrolling the card.
        return self.layout().minimumHeightForWidth(width)


class _DeviceCardScroll(QScrollArea):
    def sizeHint(self) -> QSize:
        content = self.widget()
        return content.sizeHint() if content is not None else super().sizeHint()


class _AccountCounterHeader(QHeaderView):
    group_height = 22

    def __init__(self, parent):
        super().__init__(Qt.Orientation.Horizontal, parent)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.count() == 5:
            fixed_width = sum(self.sectionSize(i) for i in (0, 2, 3, 4))
            minimum = max(78, self.fontMetrics().horizontalAdvance("Username") + 16)
            self.resizeSection(1, max(minimum, self.viewport().width() - fixed_width))

    def paintSection(self, painter, rect, column):
        if column >= 2:
            rect = rect.adjusted(0, self.group_height, 0, 0)
        super().paintSection(painter, rect, column)

    def paintEvent(self, event):
        super().paintEvent(event)
        first_counter = 2
        if self.count() <= first_counter:
            return
        start = self.sectionViewportPosition(first_counter)
        width = sum(self.sectionSize(column) for column in range(first_counter, self.count()))
        option = QStyleOptionHeader()
        self.initStyleOption(option)
        option.rect = QRect(start, 0, width, self.group_height)
        option.section = first_counter
        option.text = "Counter"
        option.textAlignment = Qt.AlignmentFlag.AlignCenter
        painter = QPainter(self.viewport())
        self.style().drawControl(QStyle.ControlElement.CE_Header, option, painter, self)


class _DeviceReadVersion:
    """Watch commits through SQLite, including writes that are still in the WAL."""

    def __init__(self):
        self.connection = None
        self.file = None

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None
            self.file = None

    def read(self):
        path = get_db_path()
        stat = path.stat()
        identity = (path, stat.st_dev, stat.st_ino)
        if identity != self.file:
            self.close()
            self.connection = read_only_connection(path)
            self.connection.execute("PRAGMA busy_timeout = 0")
            self.file = identity
        # A data_version is comparable only on the same connection. This
        # statement leaves no cursor or transaction open between refreshes.
        version, = self.connection.execute("PRAGMA data_version").fetchone()
        return self.connection, version


class PageImportV5(QWidget):
    """Device-first live intake view for SNMP, Web and RAM counters."""

    changed = pyqtSignal()
    settings_requested = pyqtSignal(int)
    sync_requested = pyqtSignal()
    account_sync_requested = pyqtSignal(int)
    account_history_requested = pyqtSignal(int)
    sync_log_requested = pyqtSignal()

    def __init__(
        self,
        legacy_import: QWidget | None = None,
        repository: DeviceConfigRepository | None = None,
        cache: DailyCacheStore | None = None,
        parent=None,
        *, read_action_available=None, defer_initial_refresh: bool = False,
    ) -> None:
        super().__init__(parent)
        self._read_action_available = read_action_available
        self.legacy = legacy_import
        self.repository = repository or DeviceConfigRepository()
        self.cache = cache or DailyCacheStore()
        self._device_cards: list[QWidget] = []
        self._card_hosts: list[QWidget] = []
        self._open_sections: set[tuple[int, str, str, str]] = set()
        self._grid_columns = 0
        self._empty_device_state: QWidget | None = None
        self._read_version = _DeviceReadVersion()
        self.destroyed.connect(self._read_version.close)
        self._last_inputs = None
        self._checked_at = 0.0
        self._build()
        if not defer_initial_refresh:
            self.refresh()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 8)
        root.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel("รับข้อมูลรายเครื่อง")
        title.setFont(fnt(F_2XL, True))
        header.addWidget(title)
        header.addStretch()

        sync_actions = QHBoxLayout()
        sync_actions.setContentsMargins(0, 0, 0, 0)
        sync_actions.setSpacing(10)
        self.sync_log_button = btn("สถานะการอ่าน", "outline")
        self.sync_log_button.clicked.connect(self.sync_log_requested.emit)
        sync_actions.addWidget(self.sync_log_button)
        self.sync_button = btn("อ่านจากเครื่อง", "primary")
        self.sync_button.clicked.connect(self._request_sync)
        sync_actions.addWidget(self.sync_button)
        header.addLayout(sync_actions)
        root.addLayout(header)

        self.device_selector = QComboBox()
        self.device_selector.setObjectName("devices_printer_selector")
        self.device_selector.setAccessibleName(tr("เลือกเครื่องพิมพ์", "Choose printer"))
        self.device_selector.setProperty("i18n_data", True)
        self.device_selector.currentIndexChanged.connect(lambda _index: self._reflow_device_cards(force=True))
        self.device_selector.hide()
        root.addWidget(self.device_selector)

        self.device_grid = QGridLayout()
        self.device_grid.setContentsMargins(0, 4, 0, 0)
        self.device_grid.setHorizontalSpacing(16)
        self.device_grid.setVerticalSpacing(18)
        root.addLayout(self.device_grid, 1)

        if self.legacy is not None:
            self.legacy.setParent(self)
            self.legacy.setVisible(False)
            if hasattr(self.legacy, "changed"):
                self.legacy.changed.connect(self.changed)

    def _can_request_sync(self) -> bool:
        if self._read_action_available is not None:
            return self._read_action_available()
        return collector_activation.desktop_collection_permitted()

    def _request_sync(self) -> None:
        if not self._can_request_sync():
            self._refresh_sync_action()
            return
        self.sync_button.setEnabled(False)
        if collector_activation.desktop_collection_permitted():
            self.sync_button.setText(tr("กำลัง Sync…", "Syncing…"))
        self.sync_requested.emit()

    def sync_completed(self) -> None:
        self.sync_button.setText(tr("อ่านจากเครื่อง", "Read from printers"))
        self._refresh_sync_action()

    @staticmethod
    def _format_number(value: object) -> str:
        if value in (None, ""):
            return "—"
        if type(value) is int:
            return f"{value:,}"
        try:
            return f"{float(value):,.0f}"
        except (TypeError, ValueError):
            return str(value)

    def _detail_section(self, scroll: _DeviceCardScroll, device: DeviceConfig, name: str, title: str) -> QVBoxLayout:
        layout = scroll.widget().layout()
        key = (device.slot, device.host, device.serial, name)
        toggle = QToolButton(scroll.widget())
        toggle.setObjectName(f"device_{name}_toggle")
        toggle.setText(title)
        toggle.setToolTip(title)
        toggle.setFont(fnt(F_SM, True))
        toggle.setStyleSheet(devices_styles.import_section_toggle())
        toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        toggle.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        toggle.setCheckable(True)
        layout.addWidget(toggle)

        panel = QWidget(scroll.widget())
        panel.setObjectName(f"device_{name}_details")
        body = QVBoxLayout(panel)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(6)
        layout.addWidget(panel)

        def set_expanded(expanded: bool) -> None:
            if expanded:
                self._open_sections.add(key)
            else:
                self._open_sections.discard(key)
            panel.setVisible(expanded)
            scroll.updateGeometry()
            toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)

        expanded = key in self._open_sections
        toggle.setChecked(expanded)
        set_expanded(expanded)
        toggle.toggled.connect(set_expanded)
        return body

    @staticmethod
    def _divider() -> QFrame:
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet(text_styles.label(C_BORDER))
        return line

    @staticmethod
    def _value_row(label: str, value: str, source: str = "", *, object_name: str = "") -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(8)
        name = QLabel(label)
        if object_name:
            name.setObjectName(object_name + '_caption')
        name.setStyleSheet(text_styles.label(C_TEXT2, background='transparent'))
        # ให้คำอธิบายที่มาของมิเตอร์ขึ้นบรรทัดใหม่ได้เมื่อการ์ดแคบ
        name.setWordWrap(True)
        name.setMinimumWidth(100)
        name.setMaximumWidth(212)
        name.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        row.addWidget(name)
        number = QLabel(value)
        number.setTextFormat(Qt.TextFormat.PlainText)
        if object_name:
            number.setObjectName(object_name)
        number.setFont(fnt(F_MD, True))
        number.setAlignment(Qt.AlignmentFlag.AlignRight)
        number.setWordWrap(True)
        number.setMinimumWidth(0)
        number.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        row.addWidget(number, 1)
        if source:
            badge = QLabel(source)
            badge.setStyleSheet(text_styles.label('#64748B', font_size='10px'))
            badge.setFixedWidth(45)
            badge.setAlignment(Qt.AlignmentFlag.AlignRight)
            row.addWidget(badge)
        return row

    def _snapshot(self, device: DeviceConfig) -> dict:
        state = self.cache.load(device.slot, date.today()) or {}
        identity = _identity(device.serial, device.host)
        cached_identity = _source_identity(state)
        different_printer = bool(cached_identity and cached_identity != identity)
        if not identity or cached_identity != identity:
            state = {}
        ram_snapshot = runtime_snapshots.get(device.slot)
        if ram_snapshot and (ram_snapshot.serial != device.serial or ram_snapshot.host != device.host):
            ram_snapshot = None
        snmp_total = state.get("last_snmp_total", None if different_printer else device.last_total)
        toner = state.get("snmp_toner") or {}
        paper = state.get("snmp_paper") or []
        paper_alerts = state.get("snmp_paper_alerts") or []
        ram_rows = ram_snapshot.web_rows if ram_snapshot else ()
        web_rows = ram_rows
        if not web_rows:
            counters = latest_counters(device.slot)
            web_rows = tuple(
                RuntimeCounterRow(key, key, value, "Daily Cache")
                for key, value in sorted(counters.items())
            )
        history_reading = None
        history_unavailable = False
        if not web_rows and device.serial:
            try:
                history_reading = WebObservationStore().latest_device_reading(device.slot, device.serial, device.host)
            except (ValueError, OSError, sqlite3.Error):
                history_unavailable = True
            if history_reading:
                web_rows = tuple(RuntimeCounterRow.from_counter(c) for c in history_reading.counters)
        subject_rows = ram_snapshot.subject_rows if ram_snapshot is not None else ()
        subject_at = ram_snapshot.collected_at if subject_rows and ram_snapshot.serial == device.serial else ""
        if not subject_rows and device.serial:
            try:
                subject_reading = WebObservationStore().latest_subject_reading(device.slot, device.serial, device.host)
            except (ValueError, OSError, sqlite3.Error):
                subject_reading = None
            if subject_reading:
                subject_rows = tuple(RuntimeCounterRow.from_counter(counter) for counter in subject_reading.counters)
                subject_at = subject_reading.collected_at
        # Time belongs to the displayed payload, not the last failed attempt.
        # Preserve all values/rows; only describe provenance we can establish.
        web_at = ''
        if history_reading:
            web_at = history_reading.collected_at
        elif ram_rows:
            if device.serial and ram_snapshot.serial == device.serial:
                web_at = ram_snapshot.collected_at
        elif getattr(self.cache, 'root', None) == DailyCacheStore().root and state.get('latest'):
            web_at = state.get('last_success') or ''
        def aware(value):
            try:
                stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
                return stamp if stamp.utcoffset() is not None else None
            except (ValueError, TypeError):
                return None
        observed, checked, recorded = aware(web_at), aware(device.last_checked_at), aware(device.last_success_at)
        snmp_at = state.get("last_snmp_observed_at") if state.get("last_snmp_total") is not None else None
        try:
            manual_status = latest_synced_status(get_db_path(), device) if device.serial else None
        except (ValueError, OSError, sqlite3.Error):
            manual_status = None
        manual_checked_at = None
        if manual_status:
            manual_at, values = manual_status
            manual_time, cached_time = aware(manual_at), aware(snmp_at)
            if manual_time and (not cached_time or manual_time >= cached_time):
                snmp_at, snmp_total = manual_at, values["total"]
                toner, paper, paper_alerts = values["toner"], values["paper"], values["alerts"]
                if not checked or manual_time > checked:
                    manual_checked_at = manual_at
        try:
            synced = latest_synced_web(get_db_path(), device) if device.serial else None
        except (KeyError, TypeError, ValueError, OSError, sqlite3.Error):
            synced = None
            history_unavailable = not web_rows
        from_sync = False
        if synced:
            sync_at = aware(synced[0])
            if sync_at is not None and (observed is None or sync_at >= observed):
                web_at, web_rows = synced
                observed = sync_at
                from_sync = True
                history_unavailable = False
                if not checked or sync_at > checked:
                    manual_checked_at = newest_time((manual_checked_at, web_at))
        web_total = next((r.count for r in web_rows if r.canonical_field == "counter.total.total"), None)
        saved_accounts = None
        if device.serial and not any(str(row.subject_type).strip().lower() in {"account", "track"} for row in subject_rows):
            try:
                saved_accounts = latest_print_report(get_db_path(), device)
            except (ValueError, sqlite3.Error, OSError):
                saved_accounts = tr("อ่านประวัติ Account Track ไม่สำเร็จ", "Could not load Account Track history.")
        return {
            "snmp_total": snmp_total,
            "web_total": web_total,
            "web_from_history": history_reading is not None,
            "web_from_sync": from_sync,
            "web_history_unavailable": history_unavailable,
            "toner": toner,
            "paper": paper,
            "paper_alerts": paper_alerts,
            "web_rows": web_rows,
            "subject_rows": subject_rows,
            "saved_accounts": saved_accounts,
            "subject_observed_at": subject_at,
            "counter_count": len(web_rows),
            "last_success": state.get("last_success") or device.last_success_at,
            "snmp_source_known": bool(snmp_at) or state.get('last_snmp_total') is not None,
            "snmp_observed_at": snmp_at,
            "manual_checked_at": manual_checked_at,
            "status": _runtime_status(device, now=datetime.now().astimezone(), manual_read_at=manual_checked_at),
            "web_observed_at": web_at if observed else '',
            "web_previous": bool(device.last_error and observed and checked and observed < checked),
            "web_recorded": bool(observed and recorded and observed == recorded),
            "reconciliation": reconcile_web_counters(
                {row.canonical_field: row.count for row in web_rows}
            ),
        }

    @staticmethod
    def _configure_counter_table(table: QTableWidget, header_height: int) -> None:
        row_height = 34
        # Headers are translated on construction. Never pass customer data
        # or counter identifiers through the whole-window translation scan.
        table.setProperty("i18n_data", True)
        table.setMinimumWidth(0)
        table.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Explicit zebra-striping keeps text aligned under the global item styles.
        table.setAlternatingRowColors(False)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        table.setWordWrap(False)
        table.setTextElideMode(Qt.TextElideMode.ElideRight)
        table.ensurePolished()

        rows = table.verticalHeader()
        rows.setVisible(False)
        rows.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        rows.setDefaultSectionSize(row_height)
        rows.setMinimumSectionSize(row_height)
        table.horizontalHeader().setFixedHeight(header_height)
        available_rows = max(1, table.rowCount())
        chrome = header_height + 2 * max(1, table.frameWidth())
        table.setMinimumHeight(chrome + min(5, available_rows) * row_height)
        table.setMaximumHeight(chrome + min(7, available_rows) * row_height)

    def _web_table(self, rows: tuple[RuntimeCounterRow, ...], parent=None) -> QTableWidget:
        table = QTableWidget(parent)
        table.setObjectName("import_web_table")
        table.setColumnCount(2)
        table.setHorizontalHeaderLabels(["Counter", tr("ค่า", "Value")])
        table.setRowCount(len(rows))
        self._configure_counter_table(table, 38)
        horizontal_header = table.horizontalHeader()
        horizontal_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        horizontal_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        value_width = 84
        metrics = table.fontMetrics()
        for index, row in enumerate(rows):
            field = QTableWidgetItem(row.canonical_field)
            field.setToolTip(f"{row.label}\n{row.source_path}")
            field.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            value = QTableWidgetItem(self._format_number(row.count))
            value_width = max(value_width, metrics.horizontalAdvance(value.text()) + 22)
            value.setToolTip(value.text())
            value.setData(Qt.ItemDataRole.UserRole, row.count)
            value.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if index % 2:
                field.setBackground(QColor(C_TABLE_ALT))
                value.setBackground(QColor(C_TABLE_ALT))
            table.setItem(index, 0, field)
            table.setItem(index, 1, value)
        horizontal_header.resizeSection(1, value_width)
        return table

    @staticmethod
    def _set_zero_rows_hidden(table: QTableWidget, hidden: bool) -> None:
        for row in range(table.rowCount()):
            item = table.item(row, 1)
            raw = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
            try:
                is_zero = not isinstance(raw, bool) and float(raw) == 0.0
            except (TypeError, ValueError):
                is_zero = False
            table.setRowHidden(row, hidden and is_zero)

    @staticmethod
    def _subject_preview_rows(rows: tuple[RuntimeCounterRow, ...]) -> tuple[SubjectPreviewRow, ...]:
        return build_subject_preview_rows(rows)

    def _saved_subject_preview(self, reading):
        if isinstance(reading, str):
            return (), reading
        if reading is None:
            return (), ""
        stamp, counts, _track_print = reading
        when = display_time(stamp)
        fields = tuple(
            RuntimeCounterRow("counter.account.print.total", "Print", count, f"Account Track · {when}",
                              subject_type="account", subject_name=name)
            for name, count in counts.items()
        )
        summary = tr("{n:,} บัญชี · ซิงค์เมื่อ {time} · ยอด Print สะสม {total:,}",
                     "{n:,} accounts · synced {time} · cumulative Print {total:,}")
        return self._subject_preview_rows(fields), summary.format(n=len(counts), time=when, total=sum(counts.values()))

    def _subject_table(self, rows: tuple[SubjectPreviewRow, ...], parent=None) -> QTableWidget:
        table = QTableWidget(parent)
        table.setObjectName("import_subject_table")
        header = _AccountCounterHeader(table)
        table.setHorizontalHeader(header)
        table.setColumnCount(5)
        table.setHorizontalHeaderLabels(["ID", "Username", "Print", "Copy", "Scan"])
        table.setRowCount(len(rows))
        self._configure_counter_table(table, 48)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self._fill_subject_table(table, rows)
        return table

    def _fill_subject_table(self, table, rows):
        header = table.horizontalHeader()
        metrics = table.fontMetrics()
        widths = [34, 0, 44, 44, 44]
        # Measure each digit once. Scanning hundreds of formatted counts with
        # horizontalAdvance repeatedly invokes the full Qt text shaper.
        precise = QFontMetricsF(metrics)
        glyphs = {c: precise.horizontalAdvance(c) for c in "0123456789,—"}
        numeric = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        alternate = QColor(C_TABLE_ALT)
        no_id = tr("ยังไม่ทราบ ID", "No reported ID")
        missing_notes = {
            "missing": tr("เครื่องยังไม่มีค่านี้", "This counter was not reported."),
            "invalid": tr("ค่าที่เครื่องส่งมาไม่ถูกต้อง", "The reported counter is invalid."),
            "conflicting": tr("ค่าที่เครื่องส่งมาขัดแย้งกัน", "The reported counters disagree."),
        }
        for index, row in enumerate(rows):
            name_unverified = bool(row.subject_id) and subject_name_is_placeholder(
                row.subject_id, row.subject_name, confirmed=row.name_confirmed)
            subject_id = QTableWidgetItem(row.subject_id or "—")
            subject_id.setData(Qt.ItemDataRole.UserRole, (row.subject_type, row.subject_id, row.subject_name))
            subject_id.setToolTip(row.subject_id or no_id)
            subject_id.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            username = QTableWidgetItem("—" if name_unverified else row.subject_name)
            identity_note = (
                tr("ชื่อผู้ใช้ยังไม่ยืนยัน", "Username is not verified.") if name_unverified
                else f"{row.subject_name} · {row.subject_type}"
            )
            details = "\n".join(f"{counter.canonical_field} = {self._format_number(counter.count)}"
                                for counter in row.counters)
            username.setToolTip(f"{identity_note}\n{details}")
            username.setTextAlignment(left)
            items = [subject_id, username]
            labels = [row.subject_id or "—", ""]
            for operation in ("print", "copy", "scan"):
                value, state = row.operation_total(operation)
                text = self._format_number(value)
                labels.append(text)
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, value)
                item.setTextAlignment(numeric)
                item.setToolTip(f"{missing_notes[state]}\n{details}" if state in missing_notes else text)
                items.append(item)
            for column, item in enumerate(items):
                if column != 1:
                    text = labels[column]
                    try:
                        width = ceil(sum(map(glyphs.__getitem__, text)))
                    except KeyError:
                        width = metrics.horizontalAdvance(text)
                    widths[column] = max(widths[column], width + 16)
                if index % 2:
                    item.setBackground(alternate)
                table.setItem(index, column, item)
        for column in (0, 2, 3, 4):
            header.resizeSection(column, min(150, widths[column]))

    def _toner_row(self, toner: dict) -> QWidget:
        panel = QWidget()
        panel.setObjectName("toner_level_row")
        # Override the application-wide QWidget page background. This wrapper
        # sits inside a white device card, so any exposed gaps around/between
        # the four custom bars must match that card instead of page gray.
        panel.setStyleSheet(devices_styles.IMPORT_PANEL)
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(0, 1, 0, 1)
        layout.setSpacing(6)
        colors = {"C": "#009DC4", "Y": "#B28700", "M": "#D81B60", "K": "#1F2937"}
        for key in ("C", "Y", "M", "K"):
            layout.addWidget(_TonerLevelBar(key, toner.get(key), colors[key]), 1)
        return panel

    @staticmethod
    def _tray_display_name(tray: PaperTrayStatus) -> str | None:
        """Map vendor labels to the configured operator-facing tray slots."""
        normalized = tray.name.casefold()
        if "bypass" in normalized:
            return "Bypass Tray"
        patterns = (
            r"(?:tray|cassette|drawer)\s*(?:no\.?\s*)?([1-5])\b",
            r"\b([1-5])(?:st|nd|rd|th)\s*(?:tray|cassette|drawer)\b",
        )
        for pattern in patterns:
            match = re.search(pattern, normalized)
            if match:
                return f"Tray{match.group(1)}"
        if tray.input_index in {1, 2, 3, 4, 5}:
            return f"Tray{tray.input_index}"
        return None

    @classmethod
    def _ordered_paper_trays(cls, paper: object) -> tuple[tuple[str, PaperTrayStatus], ...]:
        discovered: dict[str, PaperTrayStatus] = {}
        for tray in SnmpTotalProbe.cached_paper_trays(paper):
            label = cls._tray_display_name(tray)
            if label is not None:
                discovered.setdefault(label, tray)
        # The two-row order mirrors the physical tray arrangement requested
        # by the operator: odd trays on top, even trays then Bypass below.
        order = ("Tray1", "Tray3", "Tray5", "Tray2", "Tray4", "Bypass Tray")
        return tuple((label, discovered[label]) for label in order if label in discovered)

    @staticmethod
    def _paper_tray_rows(
        ordered_trays: tuple[tuple[str, PaperTrayStatus], ...],
    ) -> tuple[tuple[tuple[str, PaperTrayStatus], ...], ...]:
        """Keep the physical tray matrix, with Bypass on its own row."""
        by_name = dict(ordered_trays)
        top = tuple((name, by_name[name]) for name in ("Tray1", "Tray3", "Tray5") if name in by_name)
        bottom = tuple((name, by_name[name]) for name in ("Tray2", "Tray4") if name in by_name)
        bypass = (("Bypass Tray", by_name["Bypass Tray"]),) if "Bypass Tray" in by_name else ()
        return tuple(row for row in (top, bottom, bypass) if row)

    @staticmethod
    def _paper_tray_columns(ordered_trays: tuple[tuple[str, PaperTrayStatus], ...]) -> int:
        return 3 if any(name == "Tray5" for name, _tray in ordered_trays) else 2

    @staticmethod
    def _paper_tile_state(tray: PaperTrayStatus, issues: dict[str, str]) -> tuple[str, str, str, str]:
        name = SnmpTotalProbe.paper_tray_name(tray.name) or tray.name
        state = issues.get(name)
        if state is None:
            state = SnmpTotalProbe.summarize_paper((tray,)).state
        labels = {
            "empty": ("empty", "#F59E0B", "#FFFFFF", "#D97706"),
            "low": ("low", "#FEF3C7", "#78350F", "#E5B53C"),
            "unavailable": ("unavailable", "#E5E7EB", "#475569", "#CBD5E1"),
            "available": ("available", "#E5E7EB", "#334155", "#CBD5E1"),
            "unknown": ("unknown", "#E5E7EB", "#475569", "#CBD5E1"),
        }
        return labels.get(state, labels["unknown"])

    def _paper_tray_tiles(self, paper: object, alerts: object) -> QWidget | None:
        ordered_trays = self._ordered_paper_trays(paper)
        if not ordered_trays:
            return None
        known_alerts = tuple(str(alert) for alert in alerts if str(alert).strip()) if isinstance(alerts, list) else ()
        issues = dict(SnmpTotalProbe.paper_tray_issues(
            tuple(tray for _label, tray in ordered_trays), known_alerts,
        ))
        status_labels = {
            "empty": tr("ถาดกระดาษว่าง", "Empty paper tray"),
            "low": tr("ถาดกระดาษเหลือน้อย", "Low paper"),
            "unavailable": tr("ถาดไม่พร้อมใช้งาน", "Tray unavailable"),
            "available": tr("มีกระดาษ", "Paper available"),
            "unknown": tr("อ่านสถานะกระดาษไม่ได้", "Paper status unavailable"),
        }
        short_labels = {
            "empty": tr("ว่าง", "Empty"),
            "low": tr("เหลือน้อย", "Low"),
            "unavailable": tr("ไม่พร้อม", "Unavailable"),
        }
        panel = QWidget()
        panel.setObjectName("paper_tray_tiles")
        panel.setStyleSheet(devices_styles.IMPORT_PANEL_PAPER_TRAY_TILES)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        title = QLabel("สถานะถาดกระดาษ")
        title.setStyleSheet(text_styles.label(C_TEXT2, background='transparent'))
        layout.addWidget(title)
        columns = self._paper_tray_columns(ordered_trays)
        for row_trays in self._paper_tray_rows(ordered_trays):
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(4)
            is_bypass_row = row_trays[0][0] == "Bypass Tray"
            for tray_name, tray in row_trays:
                state, background, foreground, border = self._paper_tile_state(tray, issues)
                tile = QFrame()
                tile.setObjectName("paper_tray_tile")
                tile.setProperty("trayName", tray_name)
                tile.setProperty("paperState", state)
                tile.setFixedHeight(20)
                tile_layout = QVBoxLayout(tile)
                tile_layout.setContentsMargins(4, 1, 4, 1)
                name = QLabel(f"{tray_name} · {short_labels[state]}" if state in short_labels else tray_name)
                name.setAlignment(Qt.AlignmentFlag.AlignCenter)
                name.setStyleSheet(devices_styles.IMPORT_NAME)
                tile.setStyleSheet(
                    devices_styles.import_tile(background, foreground, border)
                )
                details = [f"{tray_name} · {status_labels[state]}"]
                if tray.level is not None and tray.level >= 0 and tray.capacity is not None and tray.capacity > 0:
                    details.append(tr("ระดับที่เครื่องรายงาน", "Reported level") + f" {tray.level:,}/{tray.capacity:,}")
                named_tray = SnmpTotalProbe.paper_tray_name(tray.name) or SnmpTotalProbe.paper_tray_name(tray_name)
                if named_tray:
                    details.extend(alert for alert in known_alerts
                                   if SnmpTotalProbe.paper_tray_name(alert) == named_tray)
                tile.setToolTip("\n".join(details))
                tile.setAccessibleName(details[0])
                tile_layout.addWidget(name)
                row.addWidget(tile, columns if is_bypass_row else 1)
            if not is_bypass_row:
                for _blank in range(columns - len(row_trays)):
                    row.addStretch(1)
            layout.addLayout(row)
        return panel

    @staticmethod
    def _connection_indicator(device: DeviceConfig, snapshot: dict) -> _PulsingStatusIndicator:
        status = snapshot["status"]
        stamp = snapshot["manual_checked_at"] or device.last_checked_at
        if status == "online":
            color = C_STATUS_ONLINE
            text = tr("เชื่อมต่อแล้ว", "Online")
        elif status == "stale":
            color = C_STATUS_PENDING
            text = tr("ข้อมูลล่าช้า", "Reading overdue")
        elif status in {"pending", "unknown", ""}:
            color = C_STATUS_PENDING
            text = tr("ยังไม่ได้ตรวจสอบ", "Awaiting first check")
        else:
            color = C_STATUS_OFFLINE
            text = tr("ไม่สามารถเชื่อมต่อได้", "Offline")
        checked = tr("ตรวจล่าสุด ", "Last checked ") + display_time(stamp) if stamp else ""
        return _PulsingStatusIndicator(status, color, "\n".join(filter(None, (text, read_tooltip(device.last_error), checked))))

    def _device_card(self, device: DeviceConfig, snapshot: dict, parent: QWidget) -> QFrame:
        card = QFrame(parent)
        card.setObjectName("import_device_card")
        card._device_identity = (device.slot, device.host, device.serial)
        card.setStyleSheet(
            devices_styles.import_device_card(SLOT_COLORS[device.slot])
            + devices_styles.IMPORT_TABLE + devices_styles.IMPORT_TABLE_SUBJECT_TABLE
        )
        # The page changes between one, two and three columns.  A hard minimum
        # width makes QGridLayout overlap cards at 1024 px, so the responsive
        # reflow owns the column count and cards are allowed to shrink cleanly.
        card.setMinimumWidth(0)
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        header_inset = 16
        scrollbar_gap = 5
        right_margin = scrollbar_gap - 1  # The card stylesheet adds a one-pixel right border.
        frame = QVBoxLayout(card)
        frame.setContentsMargins(header_inset, 14, right_margin, 8)
        frame.setSpacing(9)

        header = QWidget(card)
        header.setObjectName("device_card_header")
        heading = QVBoxLayout(header)
        heading.setContentsMargins(0, 0, header_inset - right_margin, 0)
        heading.setSpacing(9)
        frame.addWidget(header)

        top = QHBoxLayout()
        name = QLabel(device.name)
        name.setTextFormat(Qt.TextFormat.PlainText)
        name.setProperty("i18n_data", True)
        name.setFont(fnt(F_MD, True))
        name.setWordWrap(True)
        name.setMinimumWidth(0)
        top.addWidget(name, 1)
        top.addStretch()
        connection_indicator = self._connection_indicator(device, snapshot)
        top.addWidget(connection_indicator)
        heading.addLayout(top)
        heading.addLayout(self._value_row("ชื่อรุ่น", device.model or "—"))
        card._connection_indicator = connection_indicator

        scroll = _DeviceCardScroll(card)
        body = _DeviceCardContent(scroll.viewport())
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, scrollbar_gap, 0)
        layout.setSpacing(9)
        scroll.setObjectName("device_card_view")
        card._scroll_view = scroll
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        scroll.setMinimumHeight(76)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        body.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        frame.addWidget(scroll, 1)

        layout.addLayout(self._value_row("Serial number", device.serial or "—"))
        layout.addLayout(self._value_row(
            tr('มิเตอร์ SNMP', 'SNMP meter') if snapshot['snmp_source_known'] or snapshot['snmp_total'] is None else tr('มิเตอร์ที่เก็บไว้ · ยังไม่ทราบแหล่ง', 'Stored meter · source unknown'),
            self._format_number(snapshot["snmp_total"]), object_name='import_snmp_total'))
        snmp_note = QLabel(tr('อ่าน SNMP เมื่อ ', 'SNMP observed ') + display_time(snapshot['snmp_observed_at'])
            if snapshot['snmp_observed_at'] else tr(
            'รออ่านมิเตอร์ SNMP ครั้งแรก', 'Awaiting the first SNMP meter reading')
            if snapshot['snmp_total'] is None else tr(
            'ค่าล่าสุดที่เก็บไว้ ไม่ใช่ยอดใช้งาน · เวลาที่อ่านยังยืนยันไม่ได้',
            'Last available total, not usage; read time unconfirmed.'))
        snmp_note.setObjectName('import_snmp_freshness')
        if snapshot["status"] == "stale":
            snmp_note.setText(tr("ข้อมูลล่าช้า", "Reading overdue") + " · " + snmp_note.text())
        snmp_note.setWordWrap(True)
        snmp_note.setFont(fnt(F_XS))
        snmp_note.setStyleSheet(text_styles.label(C_MUTED_TEXT, background='transparent'))
        layout.addWidget(snmp_note)
        if device.last_error or (not snapshot["manual_checked_at"] and device.connection_status != "online"):
            pending = not device.last_error and device.connection_status in {"pending", "unknown", ""}
            warning = serial_warning(device.last_error) or web_warning(web_error_code(device.last_error))
            read_warning = QLabel(
                warning if warning else tr("รอตรวจสอบการอ่าน", "Awaiting a reading check") if pending
                else tr(
                    "การอ่านต้องตรวจสอบ · ดูสถานะการอ่าน",
                    "Reading needs review · See Reading status",
                ) if snapshot["status"] != "offline"
                else tr("เชื่อมต่อไม่ได้ · ดูสถานะการอ่าน", "Offline · See Reading status")
            )
            read_warning.setObjectName("device_read_warning")
            read_warning.setWordWrap(True)
            read_warning.setFont(snmp_note.font())
            color = QColor(C_STATUS_PENDING).darker(195).name() if pending else C_STATUS_OFFLINE
            read_warning.setStyleSheet(text_styles.label(color, background='transparent'))
            read_warning.setToolTip(read_tooltip(device.last_error))
            layout.addWidget(read_warning)
        toner_title = QLabel("ปริมาณหมึก")
        toner_title.setStyleSheet(text_styles.label(C_TEXT2, background='transparent'))
        layout.addWidget(toner_title)
        layout.addWidget(self._toner_row(snapshot["toner"]))
        paper_tiles = self._paper_tray_tiles(snapshot["paper"], snapshot["paper_alerts"])
        if paper_tiles is not None:
            layout.addWidget(paper_tiles)

        layout.addWidget(self._divider())
        web_details = self._detail_section(scroll, device, 'web', tr('รายละเอียด Web', 'Web details'))
        web_details.addLayout(self._value_row(tr('มิเตอร์ Web', 'Web meter'), self._format_number(snapshot["web_total"]),
                                              object_name='import_web_total'))
        web_state = (tr('Web จากการซิงค์', 'Synced Web reading') if snapshot['web_from_sync'] else
                     tr('ผล Web ที่บันทึกไว้', 'Saved Web reading') if snapshot['web_from_history'] else
                     tr('Web จากรอบก่อน', 'Previous Web read') if snapshot['web_previous'] else
                     tr('Web ที่ยืนยันสำเร็จแล้ว', 'Confirmed Web read') if snapshot['web_recorded'] else
                     tr('Web ที่เก็บไว้ · ยังไม่ยืนยันการบันทึก', 'Retained Web details; recording unconfirmed'))
        observed_time = (tr('อ่านเมื่อ ', 'Observed ') + display_time(snapshot['web_observed_at'])
                         if snapshot['web_observed_at'] else tr('เวลาของรายละเอียดนี้ยังยืนยันไม่ได้', 'Read time for these details is unconfirmed'))
        detail = QLabel(
            tr("อ่านประวัติมิเตอร์ Web ไม่สำเร็จ", "Could not load saved Web readings.")
            if snapshot['web_history_unavailable'] else tr("ยังไม่มีข้อมูลมิเตอร์จากการเก็บ · ไม่ใช่ยอด 0",
               "No collected meter data yet. This is not a zero reading.")
            if not snapshot["web_rows"] else web_state + ' · ' + observed_time
            + tr(f" · {snapshot['counter_count']:,} ตัวนับ", f" · {snapshot['counter_count']:,} counters")
        )
        detail.setObjectName('import_web_freshness')
        detail.setWordWrap(True)
        detail.setFont(fnt(F_XS))
        detail.setStyleSheet(text_styles.label(C_MUTED_TEXT, background='transparent'))
        web_details.addWidget(detail)
        web_table = self._web_table(snapshot["web_rows"], web_details.parentWidget())
        zero_count = sum(
            1
            for row in snapshot["web_rows"]
            if not isinstance(row.count, bool) and isinstance(row.count, (int, float)) and float(row.count) == 0.0
        )
        zero_checkbox = QCheckBox(
            tr(
                f"ซ่อน Counter ที่มีค่าเป็น 0 ({zero_count:,} รายการ)",
                f"Hide zero-value counters ({zero_count:,} items)",
            )
        )
        zero_checkbox.toggled.connect(
            lambda checked, table=web_table: self._set_zero_rows_hidden(table, checked)
        )
        zero_checkbox.setParent(card)
        zero_checkbox.hide()
        card._zero_checkbox = zero_checkbox
        reconciliation: ReconciliationReport = snapshot["reconciliation"]
        reconciliation_label = QLabel(translate_text(reconciliation.summary(limit=3)))
        reconciliation_label.setWordWrap(True)
        if reconciliation.needs_review:
            reconciliation_label.setStyleSheet(
                text_styles.label('#A62B2B', background='#FFF1F0', border='1px solid #F2B8B5', padding='8px', font_size='10px', font_weight='700')
            )
        elif reconciliation.checked_count:
            reconciliation_label.setStyleSheet(
                text_styles.label('#176B49', background='#EDF8F2', border='1px solid #B8DFC9', padding='8px', font_size='10px', font_weight='700')
            )
        else:
            reconciliation_label.setStyleSheet(text_styles.label('#64748B', background='#F8FAFC', padding='8px', font_size='10px'))
        reconciliation_label.setToolTip(reconciliation.audit_summary(limit=max(1, len(reconciliation.issues))))
        reconciliation_label.setParent(card)
        reconciliation_label.hide()
        card._reconciliation_label = reconciliation_label
        card._web_table = web_table
        web_details.addWidget(web_table, 1)

        layout.addWidget(self._divider())
        subject_details = self._detail_section(scroll, device, 'subjects', "User Authentication / Account Track")
        subject_rows = self._subject_preview_rows(snapshot["subject_rows"])
        saved_rows, saved_note = self._saved_subject_preview(snapshot["saved_accounts"])
        if subject_rows or saved_rows:
            subject_at = snapshot["subject_observed_at"]
            observed_note = ""
            if subject_rows:
                observed_note = tr("{n:,} ผู้ใช้/บัญชี", "{n:,} users/accounts").format(n=len(subject_rows))
                if subject_at:
                    observed_note += tr(" · อ่านเมื่อ {time}", " · Read at {time}").format(time=display_time(subject_at))
            subject_detail = QLabel("\n".join(filter(None, (observed_note, saved_note))))
            subject_detail.setObjectName("subject_observation")
            card._subject_detail = subject_detail
            subject_detail.setWordWrap(True)
            subject_detail.setFont(snmp_note.font())
            subject_detail.setStyleSheet(text_styles.label(C_MUTED_TEXT, background='transparent'))
            subject_details.addWidget(subject_detail)
            subject_table = self._subject_table(subject_rows + saved_rows, subject_details.parentWidget())
            card._subject_table = subject_table
            subject_details.addWidget(subject_table, 1)
        else:
            empty = QLabel(
                saved_note or tr(
                    "ยังไม่พบข้อมูล User / Account ใน snapshot นี้; ไม่ได้ยืนยันว่าเครื่องปิด Authentication",
                    "No User / Account data in this snapshot; this does not establish that authentication is disabled.",
                )
            )
            empty.setWordWrap(True)
            empty.setMinimumWidth(0)
            empty.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            empty.setStyleSheet(
                devices_styles.import_empty()
            )
            subject_details.addWidget(empty)
            card._subject_table = None
        if device.enabled and (device.serial or "").strip():
            actions = []
            if not collector_activation.desktop_collection_permitted():
                read_action = card.addAction(tr("อ่านจากเครื่อง", "Read from printers"))
                read_action.triggered.connect(lambda: self.account_sync_requested.emit(device.slot))
                actions.append(read_action)
            history_action = card.addAction(tr("ดูประวัติยอด Print", "View Print history"))
            history_action.triggered.connect(lambda: self.account_history_requested.emit(device.slot))
            actions.append(history_action)
            card.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
            if card._subject_table is not None:
                card._subject_table.addActions(actions)
                card._subject_table.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        return card

    def _card_host(self, device, snapshot):
        # Build directly in the final widget hierarchy. Reparenting a completed
        # card makes Qt polish the full subtree again for each ancestor.
        host = QWidget(self)
        column = QVBoxLayout(host)
        column.setContentsMargins(0, 0, 0, 0)
        card = self._device_card(device, snapshot, host)
        column.addWidget(card)
        column.addStretch()
        return card, host

    def _update_print_reading(self, card, state):
        """Keep the live table when only saved Print readings have changed."""
        old = card._display_state
        if any(state[key] != old[key] for key in state if key != "snapshot"):
            return False
        previous, current = old["snapshot"], state["snapshot"]
        before, after = previous["saved_accounts"], current["saved_accounts"]
        if (current["subject_rows"] or card._subject_table is None
                or not isinstance(before, tuple) or not isinstance(after, tuple)
                or tuple(before[1]) != tuple(after[1])
                or any(previous[key] != current[key] for key in current if key != "saved_accounts")):
            return False
        rows, note = self._saved_subject_preview(after)
        table = card._subject_table
        if len(rows) != table.rowCount():
            return False
        if before[1] != after[1]:
            model = table.model()
            with QSignalBlocker(model):
                self._fill_subject_table(table, rows)
            model.dataChanged.emit(model.index(0, 0), model.index(len(rows) - 1, table.columnCount() - 1), [])
        card._subject_detail.setText(note)
        card._display_state = state
        return True

    @staticmethod
    def _responsive_columns(width: int, device_count: int) -> int:
        """Keep counter labels readable while using the available width."""
        readable_columns = max(1, min(3, width // 330))
        return max(1, min(readable_columns, device_count))

    def _clear_grid_positions(self) -> None:
        while self.device_grid.count():
            self.device_grid.takeAt(0)
        for column in range(3):
            self.device_grid.setColumnStretch(column, 0)
            self.device_grid.setColumnMinimumWidth(column, 0)

    def _reflow_device_cards(self, *, force: bool = False) -> None:
        if not self._card_hosts:
            self.device_selector.hide()
            return
        available_width = max(0, self.width() - 44)
        columns = self._responsive_columns(available_width, len(self._card_hosts))
        use_selector = columns < len(self._card_hosts)
        columns = 1 if use_selector else columns
        if not force and columns == self._grid_columns:
            return
        self._clear_grid_positions()
        self._grid_columns = columns
        self.device_selector.setVisible(use_selector)
        selected = self.device_selector.currentIndex()
        for index, host in enumerate(self._card_hosts):
            visible = not use_selector or index == selected
            if visible:
                self.device_grid.addWidget(host, 0, 0 if use_selector else index)
            host.setVisible(visible)
        for column in range(columns):
            self.device_grid.setColumnStretch(column, 1)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._reflow_device_cards()

    @staticmethod
    def _scroll_areas(card: QFrame):
        return card._scroll_view, card._web_table, card._subject_table

    @staticmethod
    def _restore_selection(old, new):
        if old is None or new is None:
            return
        # A newly added account can move every row. Match the source identity,
        # never the previous numeric row index or a name shared with another user.
        role = Qt.ItemDataRole.UserRole if new.columnCount() == 5 else Qt.ItemDataRole.DisplayRole
        selected = {index.data(role) for index in old.selectionModel().selectedRows(0)}
        if not selected:
            return
        flags = QItemSelectionModel.SelectionFlag
        for row in range(new.rowCount()):
            index = new.model().index(row, 0)
            if index.data(role) in selected:
                new.selectionModel().select(index, flags.Select | flags.Rows)
                if old.currentRow() >= 0 and old.item(old.currentRow(), 0).data(role) == index.data(role):
                    new.selectionModel().setCurrentIndex(index.siblingAtColumn(old.currentColumn()), flags.NoUpdate)

    def _queue_scroll_restore(self, card: QFrame, positions: tuple[int, ...]) -> None:
        def restore() -> None:
            for area, position in zip(self._scroll_areas(card), positions, strict=True):
                if area is None or position == 0:
                    continue
                bar = area.verticalScrollBar()
                if area.isVisible() or bar.maximum() > 0:
                    bar.setValue(position)
                else:
                    self._restore_when_scrollable(bar, position)
            timer.deleteLater()

        timer = QTimer(card)
        timer.setSingleShot(True)
        timer.timeout.connect(restore)
        timer.start(0)

    @staticmethod
    def _restore_when_scrollable(bar, position: int) -> None:
        def restore(_minimum: int, maximum: int) -> None:
            if maximum > 0:
                bar.rangeChanged.disconnect(restore)
                bar.setValue(position)

        bar.rangeChanged.connect(restore)

    def hideEvent(self, event):
        self._read_version.close()
        self._last_inputs = None
        super().hideEvent(event)

    def _current_inputs(self, devices, context):
        if not self.isVisible() or not devices:
            return None
        try:
            now, day = datetime.now().astimezone(), date.today()
            version = self._read_version.read()
            inputs = []
            for device in devices:
                # Daily cache and RAM readings can arrive before the SQLite commit.
                cache = self.cache.load(device.slot, day)
                ram = runtime_snapshots.get(device.slot)
                inputs.append((device.slot, device.host, device.serial, device.name, device.model,
                               device.last_checked_at, device.last_success_at, device.last_total,
                               device.connection_status, device.last_error, cache, ram))
            for card, device in zip(self._device_cards, devices, strict=False):
                snapshot = card._display_state["snapshot"]
                if _runtime_status(device, now=now, manual_read_at=snapshot["manual_checked_at"]) != snapshot["status"]:
                    return None
            return version, day, context, inputs
        except (OSError, sqlite3.Error):
            self._read_version.close()
            return None

    def refresh(self) -> None:
        self._refresh_sync_action()
        devices = self.repository.list(enabled_only=True)
        # Compare fresh data before rebuilding thousands of table cells. Keep credentials
        # out of the view state, and include the active language and manual actions.
        context = (get_language(), collector_activation.desktop_collection_permitted())
        inputs = self._current_inputs(devices, context)
        # Recheck historical archives and transient read failures periodically
        # even when there has been no new local reading.
        if inputs is not None and inputs == self._last_inputs and monotonic() - self._checked_at < 30:
            return
        states = []
        path = get_db_path()
        with report_read_database(path), card_read_scope(path):
            for device in devices:
                identity = (device.slot, device.host, device.serial)
                state = dict(identity=identity, name=device.name, model=device.model, status=device.connection_status,
                             error=device.last_error, checked=device.last_checked_at, context=context,
                             snapshot=self._snapshot(device))
                states.append(state)
        self._last_inputs = inputs
        self._checked_at = monotonic()
        if states and states == [card._display_state for card in self._device_cards]:
            return

        old = {card._device_identity: (card, host)
               for card, host in zip(self._device_cards, self._card_hosts, strict=True)}
        self._clear_grid_positions()
        if self._empty_device_state is not None:
            self._empty_device_state.hide()
            self._empty_device_state.deleteLater()
        self._device_cards.clear()
        self._card_hosts.clear()
        self._empty_device_state = None
        self._grid_columns = 0
        identities = {state["identity"] for state in states}
        self._open_sections = {key for key in self._open_sections if key[:3] in identities}
        selected = self.device_selector.currentData()
        with QSignalBlocker(self.device_selector):
            self.device_selector.clear()
            for device, state in zip(devices, states, strict=True):
                self.device_selector.addItem(device.name, device.slot)
                previous = old.get(state["identity"])
                if previous and (previous[0]._display_state == state or self._update_print_reading(previous[0], state)):
                    card, host = old.pop(state["identity"])
                else:
                    card, host = self._card_host(device, state["snapshot"])
                    card._display_state = state
                    if previous:
                        self._restore_selection(previous[0]._web_table, card._web_table)
                        self._restore_selection(previous[0]._subject_table, card._subject_table)
                        positions = tuple(area.verticalScrollBar().value() if area is not None else 0
                                          for area in self._scroll_areas(previous[0]))
                        if any(positions):
                            self._queue_scroll_restore(card, positions)
                self._device_cards.append(card)
                self._card_hosts.append(host)
            if selected is not None:
                index = self.device_selector.findData(selected)
                if index >= 0:
                    self.device_selector.setCurrentIndex(index)
        for _, host in old.values():
            host.hide()
            host.deleteLater()
        self._reflow_device_cards(force=True)
        if not devices:
            empty = QLabel("ยังไม่ได้ตั้งค่าเครื่องพิมพ์ · ไปที่ Settings เพื่อเพิ่ม 1–3 เครื่อง")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet(text_styles.label('#64748B', background='white', border='1px solid #CBD5E1', padding='28px'))
            self._empty_device_state = empty
            self.device_grid.addWidget(empty, 0, 0, Qt.AlignmentFlag.AlignTop)
            self.device_grid.setColumnStretch(0, 1)

    def _refresh_sync_action(self) -> None:
        available = self._can_request_sync()
        self.sync_button.setEnabled(available)
        if not available or not collector_activation.desktop_collection_permitted():
            self.sync_button.setText(tr("อ่านจากเครื่อง", "Read from printers"))
        if not available:
            self.sync_button.setToolTip(tr(
                "ยังเริ่มอ่านรอบใหม่ไม่ได้ · ดูเหตุผลและสถานะการบันทึกที่สถานะการอ่าน",
                "A new read is unavailable. Check reading status for the reason and save status.",
            ))
        else:
            self.sync_button.setToolTip("")
