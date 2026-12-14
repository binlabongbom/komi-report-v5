"""Opt-in Users view bound to one settled report snapshot; no independent DB load."""

from concurrent.futures import CancelledError, ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from html import escape
from pathlib import Path
from threading import Event

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QRectF, QSortFilterProxyModel, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from i18n import get_language, tr
from services.users_visualization import LABELS, STATUS, export_accounts, number, totals
from ui.resource_cleanup import close_executor_with
from ui.styles.reports import users_visualization_qss
from ui.styles.typography import fnt

COLORS = ("#3977D5", "#39A8D5", "#7B67C6", "#51B49A", "#D3DAE4")


class AccountTableModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = ()

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = tuple(rows)
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else 8

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return LABELS[section][get_language() == "en"]
        return super().headerData(section, orientation, role)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return (
                row.label,
                " / ".join(row.ids) or "—",
                *(number(v) for v in row.buckets),
                number(row.total),
                STATUS[row.status][get_language() == "en"],
            )[col]
        if role == Qt.ItemDataRole.UserRole:
            return row.key
        if role == Qt.ItemDataRole.ToolTipRole:
            return (
                tr(
                    "บัญชีที่พบจากหลักฐาน ไม่ใช่ทะเบียนพนักงาน · — ไม่ใช่ 0",
                    "Accounts found in evidence, not an employee roster · — is not zero",
                )
                + "\n"
                + row.search_text
            )
        if role == Qt.ItemDataRole.TextAlignmentRole and 2 <= col <= 6:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


class AccountProxy(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.query = ""

    def set_query(self, value):
        self.query = value.strip().casefold()
        self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        return self.query in self.sourceModel().rows[row].search_text

    def lessThan(self, left, right):
        a, b = (self.sourceModel().rows[i.row()] for i in (left, right))
        col = left.column()
        if 2 <= col <= 6:
            av, bv = (r.buckets[col - 2] if col < 6 else r.total for r in (a, b))
            if av is None:
                return bv is not None and self.sortOrder() == Qt.SortOrder.DescendingOrder
            if bv is None:
                return self.sortOrder() != Qt.SortOrder.DescendingOrder
            if av != bv:
                return av < bv
        else:
            av, bv = ((r.name.casefold() if col == 0 else " / ".join(r.ids) if col == 1 else r.status) for r in (a, b))
            if av != bv:
                return av < bv
        return a.key < b.key


class AccountRanking(QWidget):
    activated = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = ()
        self.setMinimumHeight(90)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.selected = 0
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_rows(self, rows):
        self.rows = tuple(
            sorted(
                (r for r in rows if r.status == "known" and r.total and r.total > 0), key=lambda r: (-r.total, r.key)
            )[:5]
        )
        self.selected = 0
        self.setMinimumHeight(max(90, len(self.rows) * 42 + 30))
        self.update()
        self.setAccessibleName(tr("เปรียบเทียบ 5 บัญชีที่มียอดสูงสุด", "Compare the five highest observed accounts"))
        self.setAccessibleDescription("; ".join(f"{r.label} {' / '.join(r.ids)}: {number(r.total)}" for r in self.rows))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(fnt(10))
        if not self.rows:
            p.setPen(QColor("#65758B"))
            p.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                tr("ยังไม่มียอดมากกว่า 0 ที่ยืนยันได้สำหรับเปรียบเทียบ", "No confirmed usage above zero to rank"),
            )
            return
        label_width = min(225, max(135, self.width() // 3))
        bar_width = max(40, self.width() - label_width - 85)
        maximum = max(r.total for r in self.rows)
        for i, row in enumerate(self.rows):
            y = i * 42 + 4
            p.setPen(QColor("#23374F"))
            label = f"{row.name} · {' / '.join(row.ids) or row.kind}"
            if row.scope_label:
                label = row.scope_label + " · " + label
            p.drawText(
                QRectF(0, y, label_width - 12, 34),
                Qt.AlignmentFlag.AlignVCenter,
                p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, label_width - 14),
            )
            x = label_width
            for value, color in zip(row.segments, COLORS, strict=False):
                width = bar_width * float(value / maximum)
                if width > 0:
                    p.fillRect(QRectF(x, y + 7, width, 22), QColor(color))
                x += width
            p.setPen(QColor("#23374F"))
            p.drawText(QRectF(x + 8, y, 78, 34), Qt.AlignmentFlag.AlignVCenter, number(row.total))
            if self.hasFocus() and i == self.selected:
                p.setPen(QPen(QColor("#3977D5"), 1, Qt.PenStyle.DashLine))
                p.drawRect(QRectF(1, y, self.width() - 3, 36))
        p.setPen(QColor("#65758B"))
        p.setFont(fnt(9))
        axis_y = len(self.rows) * 42 + 3
        for fraction in (0, 0.5, 1):
            x = label_width + bar_width * fraction
            p.drawText(
                QRectF(x - 25, axis_y, 60, 24), Qt.AlignmentFlag.AlignCenter, number(maximum * Decimal(str(fraction)))
            )

    def mouseReleaseEvent(self, event):
        i = int((event.position().y() - 4) // 42)
        if 0 <= i < len(self.rows):
            self.selected = i
            self.activated.emit(self.rows[i].key)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up) and self.rows:
            self.selected = (self.selected + (1 if event.key() == Qt.Key.Key_Down else -1)) % len(self.rows)
            self.update()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.rows:
            self.activated.emit(self.rows[self.selected].key)
        else:
            super().keyPressEvent(event)


class UsersVisualization(QWidget):
    detail_requested = pyqtSignal(str)
    export_state_changed = pyqtSignal()

    def __init__(self, ready, parent=None):
        super().__init__(parent)
        self.ready = ready
        self.snapshot = None
        self.revision = 0
        self._view_signature = None
        self._available = False
        self._closed = False
        self.future = None
        self.cancelled = Event()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="komi-accounts-export")
        close_executor_with(self, self.pool, self.cancelled)
        self.setObjectName("users_visualization")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(users_visualization_qss())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.context = QLabel()
        self.context.setWordWrap(True)
        layout.addWidget(self.context)
        metrics = QHBoxLayout()
        self.cards = []
        for _ in range(3):
            frame = QFrame()
            frame.setObjectName("account_metric")
            box = QVBoxLayout(frame)
            title, value = QLabel(), QLabel()
            value.setFont(fnt(20, True))
            box.addWidget(title)
            box.addWidget(value)
            title.setWordWrap(True)
            metrics.addWidget(frame, 1)
            self.cards.append((title, value))
        layout.addLayout(metrics)
        self.population = QLabel()
        self.population.setWordWrap(True)
        layout.addWidget(self.population)
        self.rank_title = QLabel()
        self.rank_title.setFont(fnt(12, True))
        layout.addWidget(self.rank_title)
        self.ranking = AccountRanking()
        self.ranking.activated.connect(self.detail_requested)
        layout.addWidget(self.ranking)
        self.legend = QLabel()
        self.legend.setWordWrap(True)
        layout.addWidget(self.legend)
        self.search = QLineEdit()
        self.search.setObjectName("account_search")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._search_changed)
        layout.addWidget(self.search)
        self.table = QTableView()
        self.model = AccountTableModel(self)
        self.proxy = AccountProxy(self)
        self.proxy.setSourceModel(self.model)
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(6, Qt.SortOrder.DescendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(0, 240)
        self.table.setMinimumHeight(300)
        self.table.activated.connect(self._detail)
        layout.addWidget(self.table, 1)
        actions = QHBoxLayout()
        self.detail_button = QPushButton()
        self.detail_button.clicked.connect(self._detail)
        self.export_button = QPushButton()
        self.export_button.clicked.connect(self.export_visible)
        self.cancel_button = QPushButton()
        self.cancel_button.clicked.connect(self.cancel_export)
        self.cancel_button.hide()
        actions.addWidget(self.detail_button)
        actions.addStretch()
        actions.addWidget(self.export_button)
        actions.addWidget(self.cancel_button)
        layout.addLayout(actions)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self._collect)
        self.proxy.layoutChanged.connect(self._view_changed)
        for label in self.findChildren(QLabel):
            label.setTextFormat(Qt.TextFormat.PlainText)
        self.legend.setTextFormat(Qt.TextFormat.RichText)  # Authored labels/colors only, never source content.
        self.apply_language()

    def set_available(self, available):
        if self._available != available:
            self._available = available
            if not available:
                self.invalidate()
        self.export_button.setEnabled(
            bool(available and not self._closed and self.snapshot and self.visible_rows() and self.future is None)
        )

    def set_snapshot(self, snapshot):
        current = self.table.currentIndex()
        selected = None
        if current.isValid():
            source = self.proxy.mapToSource(current)
            if source.isValid():
                row = self.model.rows[source.row()]
                selected = (row.key, row.kind, row.ids, row.sources)
        self.revision += 1
        self.cancelled.set()
        self.snapshot = snapshot
        self.model.set_rows(snapshot.rows)
        self.apply_language()
        self._view_changed()
        # A model reset clears Qt's selection. Restore only the same evidenced
        # account, never a coincidentally equal name, total or reused row index.
        if selected is not None:
            for i, row in enumerate(snapshot.rows):
                if (row.key, row.kind, row.ids, row.sources) == selected:
                    index = self.proxy.mapFromSource(self.model.index(i, current.column()))
                    if index.isValid():
                        self.table.selectRow(index.row())
                        self.table.setCurrentIndex(index)
                    break
        self.export_state_changed.emit()

    def invalidate(self):
        self.revision += 1
        self.cancelled.set()
        self.export_button.setEnabled(False)

    def visible_rows(self):
        return tuple(
            self.model.rows[self.proxy.mapToSource(self.proxy.index(i, 0)).row()] for i in range(self.proxy.rowCount())
        )

    def _search_changed(self, value):
        self.revision += 1
        self.cancelled.set()
        self.proxy.set_query(value)
        self._view_changed()
        self.export_state_changed.emit()

    def _view_changed(self):
        rows = self.visible_rows()
        signature = tuple(r.key for r in rows)
        if self._view_signature is not None and signature != self._view_signature:
            self.revision += 1
            self.cancelled.set()
        self._view_signature = signature
        amount, printing, copying, incomplete = totals(rows)
        for (title, value), (th, en), card_amount in zip(
            self.cards,
            (
                ("ยอดบัญชีที่ยืนยันได้", "Confirmed accounts"),
                ("พิมพ์ · บัญชีที่ยืนยันได้", "Print · confirmed accounts"),
                ("ถ่าย · บัญชีที่ยืนยันได้", "Copy · confirmed accounts"),
            ),
            (amount, printing, copying),
            strict=False,
        ):
            title.setText(tr(th, en))
            value.setText(number(card_amount) + " " + tr("หน้า", "pages"))
        self.population.setText(
            tr(
                "แสดง {shown} จาก {all} กลุ่มบัญชีที่พบ · ยังไม่ครบ/ระบุบัญชีไม่ได้ {unknown} · ไม่ใช่ทะเบียนพนักงาน",
                "Showing {shown} of {all} observed account groups · Incomplete/unattributed {unknown} · Not an employee roster",
            ).format(shown=len(rows), all=len(self.model.rows), unknown=incomplete)
        )
        self.ranking.set_rows(rows)
        self.export_button.setEnabled(
            bool(not self._closed and self.snapshot and rows and self.ready() and self.future is None)
        )
        self.detail_button.setEnabled(bool(rows))

    def apply_language(self):
        self.context.setText(
            tr(
                "เลือกช่วงวันที่จากรายงานด้านบน · ทุกเครื่องในชุดรายงาน · หน้าใช้งาน ไม่ใช่หน้าคิดเงินหรือบาท",
                "Uses the report date range above · All printers in this snapshot · Usage pages, not billable pages or THB",
            )
            + (
                "\n" + " – ".join(date.fromisoformat(v).strftime("%d/%m/%Y") for v in self.snapshot.period)
                if self.snapshot
                else ""
            )
        )
        self.rank_title.setText(
            tr(
                "เปรียบเทียบ 5 บัญชีที่มียอดสูงสุด · ตารางด้านล่างมีทุกบัญชีที่พบ",
                "Compare five highest observed accounts · The table contains all known accounts",
            )
        )
        names = (
            tr("พิมพ์ขาวดำ", "Print B&W"),
            tr("พิมพ์สี", "Print color"),
            tr("ถ่ายขาวดำ", "Copy B&W"),
            tr("ถ่ายสี", "Copy color"),
            tr("ยังแยกประเภทไม่ได้", "Unclassified"),
        )
        self.legend.setText(
            " · ".join(
                f'<span style="color:{color}">■</span> {escape(name)}'
                for name, color in zip(names, COLORS, strict=False)
            )
            + "<br>"
            + tr(
                "0 = มีหลักฐานว่าไม่มีการใช้ · — = ยังยืนยันไม่ได้ · กราฟเฉพาะยอดบัญชีที่ยืนยันได้และมากกว่า 0",
                "0 = observed no usage · — = unverified · Ranking uses confirmed account usage above zero",
            )
        )
        self.search.setPlaceholderText(tr("ค้นหาชื่อ รหัสบัญชี หรือเครื่อง", "Search name, account ID or printer"))
        self.search.setAccessibleName(tr("ค้นหาบัญชีที่พบ", "Search known accounts"))
        self.detail_button.setText(tr("ดูรายละเอียดรายเครื่อง", "View printer details"))
        self.export_button.setText(tr("บันทึกรายการที่แสดงเป็น Excel…", "Save visible accounts to Excel…"))
        self.cancel_button.setText(tr("ยกเลิกบันทึก", "Cancel save"))
        self.model.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, 7)
        if self.model.rows:
            self.model.dataChanged.emit(self.model.index(0, 0), self.model.index(len(self.model.rows) - 1, 7))
        self._view_changed()

    def _detail(self, index=None):
        index = index if isinstance(index, QModelIndex) else self.table.currentIndex()
        if index.isValid():
            self.detail_requested.emit(self.model.rows[self.proxy.mapToSource(index).row()].key)

    def export_visible(self):
        if self._closed or self.future is not None or self.snapshot is None:
            return
        if not self.ready():
            self.status.setText(
                tr(
                    "ยังส่งออกรายการนี้ไม่ได้ โปรดโหลดรายงานช่วงที่เลือกอีกครั้ง",
                    "This selection is not ready to export. Reload the selected report.",
                )
            )
            self._view_changed()
            self.export_state_changed.emit()
            return
        revision = self.revision
        snapshot = self.snapshot
        rows = self.visible_rows()
        language = get_language()
        if not rows:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, tr("บันทึกรายการบัญชีที่แสดง", "Save visible accounts"), "KOMI-known-accounts.xlsx", "Excel (*.xlsx)"
        )
        if not path:
            return
        if (
            revision != self.revision
            or snapshot is not self.snapshot
            or not self.ready()
            or rows != self.visible_rows()
            or language != get_language()
        ):
            self.status.setText(
                tr(
                    "รายงานหรือรายการที่เลือกเปลี่ยนแล้ว โปรดตรวจและบันทึกใหม่",
                    "The report or visible selection changed. Review it and save again.",
                )
            )
            self._view_changed()
            self.export_state_changed.emit()
            return
        target = Path(path).with_suffix(".xlsx")
        if target.exists():
            self.status.setText(
                tr(
                    "มีไฟล์ชื่อนี้แล้ว โปรดเลือกชื่อใหม่ ไฟล์เดิมไม่ถูกแก้ไข",
                    "That file already exists. Choose a new name; the existing file is unchanged.",
                )
            )
            return
        self.cancelled.clear()
        self._export_period = snapshot.period
        self.future = self.pool.submit(
            export_accounts, target, snapshot, rows, language=language, cancelled=self.cancelled
        )
        self.export_button.setEnabled(False)
        self.cancel_button.show()
        self.timer.start()
        self.status.setText(tr("กำลังบันทึกรายการที่แสดง…", "Saving the visible accounts…"))
        self.export_state_changed.emit()

    def shutdown_export(self):
        self._closed = True
        self.cancelled.set()
        self.timer.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.export_button.setEnabled(False)

    def cancel_export(self):
        self.cancelled.set()

    def _collect(self):
        if self.future is None or not self.future.done():
            return
        future, self.future = self.future, None
        self.timer.stop()
        self.cancel_button.hide()
        try:
            path = future.result()
        except CancelledError:
            self.status.setText(tr("ยกเลิกแล้ว ยังไม่ได้บันทึกรายการนี้", "Cancelled. This selection was not saved."))
        except FileExistsError:
            self.status.setText(
                tr(
                    "มีไฟล์ชื่อนี้แล้ว โปรดเลือกชื่อใหม่ ไฟล์เดิมไม่ถูกแก้ไข",
                    "That file already exists. Choose a new name; the existing file is unchanged.",
                )
            )
        except Exception:
            self.status.setText(
                tr(
                    "บันทึกไฟล์ไม่ได้ โปรดเลือกโฟลเดอร์ที่เขียนได้แล้วลองอีกครั้ง",
                    "Could not save. Choose a writable folder and try again.",
                )
            )
        else:
            self.status.setText(
                tr("บันทึกรายการที่เลือกแล้ว: {name} · {period}", "Saved the selected accounts: {name} · {period}").format(
                    name=path.name,
                    period=" – ".join(date.fromisoformat(v).strftime("%d/%m/%Y") for v in self._export_period),
                )
            )
        self._view_changed()
        self.export_state_changed.emit()
