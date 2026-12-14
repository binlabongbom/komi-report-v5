"""Searchable reference, not an event log: every registered application code."""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from i18n import ENGLISH, THAI, get_language, tr
from services.error_reference import error_references
from ui.styles import tables as tables_styles
from ui.styles import text as text_styles
from ui.styles.reports import LEGACY_FILTER_INPUTS
from widgets import btn


class ErrorListPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._catalogs = {lang: error_references(lang) for lang in (THAI, ENGLISH)}
        self._search_index = {}
        for catalog in self._catalogs.values():
            for entry in catalog:
                text = f"{entry.code}\n{entry.problem}\n{entry.check}\n{entry.action}".casefold()
                self._search_index[entry.code] = self._search_index.get(entry.code, '') + '\n' + text
        self.entries = ()
        body = QVBoxLayout(self)
        body.setContentsMargins(16, 16, 16, 16)
        heading = QHBoxLayout()
        title = QLabel(tr('คู่มือรหัสข้อผิดพลาด', 'Error code reference'))
        self.title = title
        title.setProperty('i18n_data', True)
        title.setStyleSheet(text_styles.label('#123262', font_size='18px', font_weight='700'))
        heading.addWidget(title)
        heading.addStretch()
        self.copy_button = btn('คัดลอกรายละเอียด', 'outline')
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(self._copy)
        heading.addWidget(self.copy_button)
        body.addLayout(heading)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setStyleSheet(LEGACY_FILTER_INPUTS)
        body.addWidget(self.search)
        self.count_label = QLabel()
        self.count_label.setProperty('i18n_data', True)
        body.addWidget(self.count_label)
        self.table = QTableWidget(0, 3)
        self.table.setProperty('i18n_data', True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 158)
        self.table.setStyleSheet(tables_styles.ERROR_LIST_PANEL_TABLE)
        body.addWidget(self.table, 1)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMinimumHeight(150)
        self.details.setMaximumHeight(240)
        body.addWidget(self.details)
        self.table.itemSelectionChanged.connect(self._show_details)
        self.search.textChanged.connect(self._filter)
        self._apply_i18n_visibility(get_language())

    def _apply_i18n_visibility(self, language):
        catalog = self._catalogs[language]
        self.title.setText(tr('คู่มือรหัสข้อผิดพลาด', 'Error code reference'))
        self.search.setPlaceholderText(tr('ค้นหา Error code, ปัญหา หรือวิธีแก้ไข', 'Search error code, problem or solution'))
        self.details.setPlaceholderText(tr('เลือกแถวเพื่อดูสาเหตุ วิธีตรวจ และวิธีแก้ไข',
                                         'Select a row for the problem, checks, and solution'))
        self.table.setHorizontalHeaderLabels([tr('รหัส', 'Code'), tr('ปัญหา', 'Problem'),
                                              tr('แนวทางแก้ไข', 'Solution')])
        if catalog is not self.entries:
            self.entries = catalog
            self._render_rows(self.search.text())

    def _filter(self, text=''):
        self.table.clearSelection()
        self._render_rows(text)

    def _render_rows(self, text):
        terms = text.casefold().split()
        rows = [entry for entry in self.entries if all(term in self._search_index[entry.code] for term in terms)]
        self._rows = rows
        self.table.setRowCount(len(rows))
        for row, entry in enumerate(rows):
            for col, value in enumerate((entry.code, entry.problem, entry.action)):
                item = QTableWidgetItem(value.splitlines()[0] if value else "")
                item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row, col, item)
        self.count_label.setText(tr('แสดง {shown} / {total} รหัส', '{shown} / {total} codes').format(
            shown=len(rows), total=len(self.entries)))
        self._show_details()

    def _show_details(self):
        row = self.table.currentRow()
        if row < 0 or not self.table.selectedItems():
            self.details.clear()
            self.copy_button.setEnabled(False)
            return
        entry = self._rows[row]
        record = ((tr('ปัญหา', 'Problem'), entry.problem),
                  (tr('แนวทางตรวจสอบ', 'Checks'), entry.check),
                  (tr('แนวทางแก้ไข', 'Solution'), entry.action))
        self.details.setPlainText(entry.code + '\n\n' + '\n\n'.join(
            f'{label}\n{value}' for label, value in record
        ))
        self.copy_button.setEnabled(True)

    def _copy(self):
        if self.copy_button.isEnabled():
            QApplication.clipboard().setText(self.details.toPlainText())
