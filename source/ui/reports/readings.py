"""Filter and inspect source readings without creating a widget for every cell."""

from PyQt6.QtCore import QAbstractTableModel, QEvent, QSignalBlocker, QSortFilterProxyModel, Qt, QTimer
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from i18n import tr
from services.reader_status import display_time
from services.report_display import format_report_timestamp
from ui.styles import reports as styles
from widgets import ChevronComboBox

SOURCES = {
    "snmp": ("SNMP", "SNMP"),
    "web": ("Web Counter", "Web Counter"),
    "subject": ("User / Account", "User / Account"),
    "account": ("Account Track", "Account Track"),
}

LATEST_HEADERS = (("เครื่องพิมพ์", "Printer"), ("แหล่งข้อมูล", "Source"), ("รายการ", "Reading"),
                  ("ผู้ใช้ / ID", "User / ID"), ("ค่าที่อ่าน", "Value"), ("อ่านเมื่อ", "Read at"))
HISTORY_HEADERS = (("วันที่", "Date"), ("เครื่องพิมพ์", "Printer"), ("Counter", "Counter"), ("ผู้ใช้ / ID", "User / ID"),
                   ("เปิด", "Opening"), ("ปิด", "Closing"), ("เปลี่ยนแปลง", "Change"), ("สถานะ", "Status"))


def _format(value):
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.0f}" if value.is_integer() else str(value)
    return str(value) if value is not None and value != "" else "—"


class _ReadingModel(QAbstractTableModel):
    def __init__(self, history, parent=None):
        super().__init__(parent)
        self.history = history
        self.rows = ()
        self.headers = HISTORY_HEADERS if history else LATEST_HEADERS
        self._original = ()
        self._sort_column = -1
        self._sort_order = Qt.SortOrder.AscendingOrder

    def set_rows(self, rows):
        self.beginResetModel()
        self._original = rows
        self.rows = self._ordered_rows()
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return tr(*self.headers[section])
        return None

    def device(self, row):
        if self.history:
            return row.device_slot, row.device_serial_snapshot, row.device_name_snapshot
        return row.device_slot, row.serial, row.device_name

    def source(self, row):
        if self.history:
            return "subject" if row.subject_type else "web"
        return row.kind

    @staticmethod
    def _subject(row):
        return " · ".join(dict.fromkeys(filter(None, (row.subject_name, row.subject_id))))

    def values(self, row):
        slot, _, name = self.device(row)
        printer = name or f"Slot {slot + 1}"
        subject = self._subject(row)
        if self.history:
            status = []
            if row.pending_review or row.reset_count:
                status.append(tr("ข้อมูลไม่ครบ", "Incomplete"))
            elif row.baseline_reviewed:
                status.append(tr("ตรวจฐานแล้ว", "Baseline reviewed"))
            if row.incomplete:
                status.append(tr("ข้อมูลไม่ครบ", "Incomplete"))
            return (row.record_date.isoformat(), printer, row.label or row.canonical_field, subject,
                    row.opening_value, row.closing_value, row.delta_value, " · ".join(status))
        return (printer, tr(*SOURCES[row.kind]), row.label, subject, row.value, row.observed_at)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        col = index.column()
        row = self.rows[index.row()]
        if role == Qt.ItemDataRole.TextAlignmentRole and col in ((4, 5, 6) if self.history else (4,)):
            numeric = self.history or isinstance(row.value, (int, float)) or (
                isinstance(row.value, str) and row.value.endswith("%")
            )
            alignment = Qt.AlignmentFlag.AlignRight if numeric else Qt.AlignmentFlag.AlignLeft
            return alignment | Qt.AlignmentFlag.AlignVCenter
        if role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.UserRole):
            return None
        value = self.values(row)[col]
        if role == Qt.ItemDataRole.UserRole:
            return value
        if self.history and col == 0:
            return row.record_date.strftime("%d/%m/%Y")
        if not self.history and col == 5:
            return display_time(value) if role == Qt.ItemDataRole.DisplayRole and value else format_report_timestamp(value, keep_seconds=True)
        return _format(value)

    def searchable(self, row):
        if self.history:
            metadata = (row.canonical_field, row.source_path, row.source_name, row.device_serial_snapshot,
                        row.subject_type, row.record_date.strftime("%d/%m/%Y"), row.first_success, row.last_success, *row.remarks)
        else:
            metadata = (row.key, row.source_path, row.source, row.serial, row.host, row.subject_type)
        return " ".join(str(value) for value in (*self.values(row), *metadata) if value is not None).casefold()

    def _ordered_rows(self):
        column = self._sort_column
        if column < 0:
            return self._original

        def key(row):
            if column == 3:
                value = self._subject(row)
            elif column == 4 and not self.history:
                value = row.value
            else:
                value = self.values(row)[column]
            if value is None:
                return (0, "")
            if isinstance(value, (int, float)):
                return (1, value)
            return (2, str(value).casefold())

        return tuple(sorted(self._original, key=key, reverse=self._sort_order == Qt.SortOrder.DescendingOrder))

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        if (column, order) == (self._sort_column, self._sort_order):
            return
        self._sort_column, self._sort_order = column, order
        ordered = self._ordered_rows()
        self.layoutAboutToBeChanged.emit()
        indexes = self.persistentIndexList()
        previous, self.rows = self.rows, ordered
        if indexes:
            positions = {id(row): i for i, row in enumerate(ordered)}
            self.changePersistentIndexList(indexes, [
                self.index(positions[id(previous[index.row()])], index.column()) for index in indexes
            ])
        self.layoutChanged.emit()

    def identity(self, row):
        slot, serial, _ = self.device(row)
        kind = row.record_date if self.history else row.kind
        counter = row.canonical_field if self.history else (row.key or row.label)
        return slot, serial, kind, counter, row.source_path, row.subject_type, row.subject_id or row.subject_name

    def details(self, row):
        slot, serial, name = self.device(row)
        pairs = [(tr("เครื่อง", "Printer"), f"Slot {slot + 1} · {name} · Serial {_format(serial)}"),
                 (tr("รายการ", "Reading"), row.label or (row.canonical_field if self.history else row.key))]
        if self.history:
            pairs.extend(((tr("ค่าเปิด / ค่าปิด / เปลี่ยนแปลง", "Opening / Closing / Change"),
                           " / ".join(map(_format, (row.opening_value, row.closing_value, row.delta_value)))),
                          (tr("อ่านครั้งแรก / ล่าสุด", "First / Last read"),
                           " / ".join(format_report_timestamp(stamp, keep_seconds=True)
                                      for stamp in (row.first_success, row.last_success))),
                          (tr("จำนวนรอบอ่าน / รีเซ็ต", "Reads / Resets"), f"{row.sample_count} / {row.reset_count}"),
                          (tr("สถานะ", "Status"), self.values(row)[-1])))
            if row.remarks:
                pairs.append((tr("หมายเหตุ", "Notes"), " · ".join(row.remarks)))
        else:
            pairs.extend(((tr("ค่าที่อ่าน", "Value"), row.value),
                          (tr("อ่านเมื่อ", "Read at"), format_report_timestamp(row.observed_at, keep_seconds=True))))
        pairs.extend((("Counter key", row.canonical_field if self.history else row.key),
                      (tr("ตำแหน่งต้นทาง", "Source path"), row.source_path),
                      (tr("แหล่งข้อมูล", "Source"), row.source_name if self.history else row.source)))
        if not self.history:
            pairs.append(("IP / Host", row.host))
        if row.subject_type:
            pairs.append((tr("บัญชี", "Account"), f"{row.subject_type} · {_format(row.subject_name)} · ID {_format(row.subject_id)}"))
        return "\n".join(f"{label}  {_format(value)}" for label, value in pairs)


class _ReadingFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.printer = None
        self.kind = None
        self.terms = ()

    def filterAcceptsRow(self, index, parent):
        model = self.sourceModel()
        row = model.rows[index]
        if self.printer and model.device(row)[:2] != self.printer:
            return False
        if self.kind and model.source(row) != self.kind:
            return False
        if not self.terms:
            return True
        haystack = model.searchable(row)
        return all(term in haystack for term in self.terms)

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        # Sort once by key instead of crossing Qt/Python for every pair of cells.
        if self.sourceModel() is not None:
            self.sourceModel().sort(column, order)


class LegacyReadingsPanel(QWidget):
    def __init__(self, *, history=False):
        super().__init__()
        self.history = history
        self.devices = ()
        self.failed_sources = ()
        self.message = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.filter_bar = QWidget(self)
        filters = QHBoxLayout(self.filter_bar)
        filters.setContentsMargins(0, 0, 0, 0)
        filters.setSpacing(8)
        self.printer = ChevronComboBox()
        self.kind = ChevronComboBox()
        for combo in (self.printer, self.kind):
            combo.setProperty("i18n_data", True)
            combo.setSizeAdjustPolicy(ChevronComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(13)
            filters.addWidget(combo)
            combo.currentIndexChanged.connect(self._filter)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(130)
        self.search_timer.timeout.connect(self._filter)
        self.search.textChanged.connect(lambda _: self.search_timer.start())
        filters.addWidget(self.search, 1)

        self.summary = QLabel()
        self.summary.setProperty("i18n_data", True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.summary.setObjectName("cloud_subtitle")
        layout.addWidget(self.summary)

        self.model = _ReadingModel(history, self)
        self.proxy = _ReadingFilter(self)
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setObjectName("legacy_readings_table")
        self.table.setStyleSheet(styles.LEGACY_READINGS_TABLE)
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(28)
        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(56)
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.table.setSortingEnabled(True)
        self.table.selectionModel().currentRowChanged.connect(self._details)
        widths = (116, 164, 240, 124, 86, 86, 110, 139) if history else (164, 138, 240, 124, 196, 170)
        self._minimum_reading_width = widths[2]
        for col, width in enumerate(widths):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            header.resizeSection(col, width)
        self.table.viewport().installEventFilter(self)
        layout.addWidget(self.table, 1)

        detail_layout = QHBoxLayout()
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setFixedHeight(95)
        self.detail.setStyleSheet(styles.LEGACY_READING_DETAILS)
        detail_layout.addWidget(self.detail, 1)
        self.copy = QPushButton()
        self.copy.setObjectName("cloud_retry")
        self.copy.clicked.connect(lambda: QApplication.clipboard().setText(self.detail.toPlainText()))
        detail_layout.addWidget(self.copy, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(detail_layout)
        self.apply_language()

    def eventFilter(self, watched, event):
        if watched is self.table.viewport() and event.type() == QEvent.Type.Resize:
            header = self.table.horizontalHeader()
            remaining = event.size().width() - (header.length() - header.sectionSize(2))
            stretch = QHeaderView.ResizeMode.Stretch
            if remaining >= self._minimum_reading_width:
                if header.sectionResizeMode(2) != stretch:
                    header.setSectionResizeMode(2, stretch)
            elif header.sectionResizeMode(2) == stretch:
                header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
                header.resizeSection(2, self._minimum_reading_width)
        return super().eventFilter(watched, event)

    def apply_language(self):
        self.search.setPlaceholderText(tr("ค้นหาชื่อ Counter, ID หรือรหัสต้นทาง", "Search counter name, ID, or source key"))
        self.search.setAccessibleName(self.search.placeholderText())
        self.printer.setAccessibleName(tr("กรองตามเครื่องพิมพ์", "Filter by printer"))
        self.kind.setAccessibleName(tr("กรองตามแหล่งข้อมูล", "Filter by source"))
        self.copy.setText(tr("คัดลอกหลักฐาน", "Copy evidence"))
        self.detail.setPlaceholderText(tr("เลือกแถวเพื่อดูค่าดิบ เวลาอ่าน และแหล่งข้อมูล", "Select a row to see its value, timestamp and source"))
        self.model.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, self.model.columnCount() - 1)
        self._filter_choices()

    def set_readings(self, rows, devices, *, failed_sources=(), message=""):
        selected = self.proxy.mapToSource(self.table.currentIndex())
        identity = self.model.identity(self.model.rows[selected.row()]) if selected.isValid() else None
        vertical = self.table.verticalScrollBar()
        horizontal = self.table.horizontalScrollBar()
        old_top, old_left = vertical.value(), horizontal.value()
        top = self.proxy.mapToSource(self.proxy.index(self.table.rowAt(0), 0))
        anchor = self.model.identity(self.model.rows[top.row()]) if top.isValid() else None
        self.devices = devices
        self.failed_sources = failed_sources
        self.message = message
        self.model.set_rows(rows)
        self._filter_choices()
        if identity is not None or anchor is not None:
            for index, row in enumerate(self.model.rows):
                key = self.model.identity(row)
                if key != identity and key != anchor:
                    continue
                restored = self.proxy.mapFromSource(self.model.index(index, 0))
                if not restored.isValid():
                    continue
                if key == identity:
                    self.table.setCurrentIndex(restored)
                    identity = None
                if key == anchor:
                    old_top = restored.row()
                    anchor = None
                if identity is None and anchor is None:
                    break
            vertical.setValue(old_top)
            horizontal.setValue(old_left)

    def _filter_choices(self):
        names = {(device.slot, device.serial): device.name for device in self.devices}
        for row in self.model.rows:
            slot, serial, name = self.model.device(row)
            names.setdefault((slot, serial), name)
        counts = {}
        for slot, _ in names:
            counts[slot] = counts.get(slot, 0) + 1
        printer, kind = self.printer.currentData(), self.kind.currentData()
        with QSignalBlocker(self.printer), QSignalBlocker(self.kind):
            self.printer.clear()
            self.printer.addItem(tr("ทุกเครื่อง", "All printers"), None)
            for (slot, serial), name in sorted(names.items(), key=lambda item: (item[0][0], item[0][1] or "")):
                suffix = f" · {serial}" if serial and counts[slot] > 1 else ""
                self.printer.addItem(f"Slot {slot + 1} · {name}{suffix}", (slot, serial))
                # PyQt compares tuple user data by object identity in findData.
                if (slot, serial) == printer:
                    self.printer.setCurrentIndex(self.printer.count() - 1)
            self.kind.clear()
            self.kind.addItem(tr("ทุกแหล่งข้อมูล", "All sources"), None)
            for key in (("web", "subject") if self.history else SOURCES):
                self.kind.addItem(tr(*SOURCES[key]), key)
            self.kind.setCurrentIndex(max(0, self.kind.findData(kind)))
        self._filter()

    def _filter(self, *_):
        self.proxy.printer = self.printer.currentData()
        self.proxy.kind = self.kind.currentData()
        self.proxy.terms = tuple(self.search.text().casefold().split())
        self.proxy.invalidateFilter()
        count, total = self.proxy.rowCount(), len(self.model.rows)
        if count == total:
            text = tr("{count:,} รายการ", "{count:,} readings").format(count=count)
        else:
            text = tr("{count:,} จาก {total:,} รายการ", "{count:,} of {total:,} readings").format(count=count, total=total)
        if self.message:
            text += " · " + self.message
        elif not total:
            text = tr("ยังไม่มีค่าที่อ่านได้", "No readings available yet")
        elif not count:
            text += " · " + tr("ไม่มีข้อมูลตรงกับตัวกรอง", "No readings match the filters")
        elif not self.history:
            text += " · " + tr("ค่าล่าสุดของแต่ละแหล่งอาจอ่านคนละเวลา", "Latest readings can have different timestamps")
        visible_failures = [f"Slot {slot + 1} · {tr(*SOURCES[kind])}" for slot, kind in self.failed_sources
                            if (not self.proxy.printer or self.proxy.printer[0] == slot)
                            and (not self.proxy.kind or self.proxy.kind == kind)]
        if visible_failures:
            text += "\n" + tr("เปิดข้อมูลบางแหล่งไม่สำเร็จ", "Could not open some sources") + " · " + ", ".join(visible_failures)
        self.summary.setText(text)
        self._details(self.table.currentIndex())

    def _details(self, current, *_):
        source = self.proxy.mapToSource(current)
        self.detail.setPlainText(self.model.details(self.model.rows[source.row()]) if source.isValid() else "")
        self.copy.setEnabled(source.isValid())
