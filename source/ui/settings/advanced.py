"""Single-selection navigation for the existing advanced settings forms."""
from __future__ import annotations

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from i18n import tr
from ui.styles import settings as styles
from widgets import ChevronComboBox

# The key, not the translated label or menu position, identifies each tool.
_TOOLS = {
    "database": (("ฐานข้อมูล", "Database backups"),
                 ("ฐานข้อมูลและสำเนาสำรอง", "Database and backups"),
                 "M4 6a8 3 0 1 0 16 0a8 3 0 1 0 -16 0 M4 6v12a8 3 0 0 0 16 0V6 M4 12a8 3 0 0 0 16 0"),
    "archive": (("จัดเก็บประวัติเก่า", "Archive history"),
                ("จัดเก็บประวัติเก่า", "Archive older history"),
                "M3 4h18v5H3z M5 9v11h14V9 M10 13h4"),
    "history": (("ประวัติการตั้งค่า", "Settings history"),
                ("ประวัติการเปลี่ยนแปลงการตั้งค่า", "Settings change history"),
                "M3 5v5h5 M3 10a9 9 0 1 1 2 8 M12 7v5l4 2"),
    "updates": (("อัปเดตโปรแกรม", "App updates"),
                ("อัปเดตโปรแกรม", "Application updates"),
                "M12 16V5 M7 10l5 -5 5 5 M4 15v5h16v-5"),
    "logs": (("บันทึกการทำงาน", "Application logs"),
             ("บันทึกการทำงานและไฟล์ชั่วคราว", "Application logs and temporary files"),
             "M5 3h10l4 4v14H5z M14 3v5h5 M9 12h6 M9 16h6"),
    "parser": (("จับคู่ค่ามิเตอร์", "Counter mapping"),
               ("จับคู่ค่ามิเตอร์ (Parser Mapping)", "Counter mapping"),
               "M3 6h12m-4 -4 4 4 -4 4 M21 18H9m4 -4 -4 4 4 4"),
    "reset": (("ล้างข้อมูลและคืนค่า", "Clear and reset"),
              ("ล้างข้อมูลและคืนค่า", "Clear data and restore defaults"),
              "M12 3 2 21h20Z M12 9v5 M12 17v.2"),
}


def _icon(path, color):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
           f'<path d="{path}" fill="none" stroke="{color}" stroke-width="1.8" '
           'stroke-linecap="round" stroke-linejoin="round"/></svg>')
    pixmap = QPixmap(60, 60)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(3)
    return QIcon(pixmap)


class AdvancedTools(QWidget):
    def __init__(self, panels: dict[str, QWidget]):
        super().__init__()
        self.setObjectName("advanced_tools")
        self.setStyleSheet(styles.ADVANCED_TOOLS)
        self.keys = [key for key in _TOOLS if key in panels]
        self.buttons = QButtonGroup(self)
        self.groups = []
        self.headings = []
        self.selector = ChevronComboBox()
        self.selector.setProperty("i18n_data", True)
        self.selector.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.selector.setIconSize(QSize(19, 19))
        self.selector.hide()
        self.menu = QFrame()
        self.menu.setObjectName("tool_menu")
        self.menu.setMinimumWidth(210)
        self.menu.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)
        menu = QVBoxLayout(self.menu)
        menu.setContentsMargins(10, 12, 10, 12)
        menu.setSpacing(4)
        self.details = QStackedWidget()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.selector)
        row = QHBoxLayout()
        row.setSpacing(0)
        row.addWidget(self.menu)
        row.addWidget(self.details, 1)
        layout.addLayout(row, 1)
        for index, key in enumerate(self.keys):
            if key in ("database", "updates"):
                if index:
                    menu.addSpacing(8)
                label = QLabel()
                label.setObjectName("tool_group")
                label.setProperty("i18n_data", True)
                self.groups.append((label, ("ข้อมูล", "Data") if key == "database" else ("ระบบ", "System")))
                menu.addWidget(label)
            if key == "reset":
                menu.addSpacing(6)
                line = QFrame()
                line.setObjectName("tool_divider")
                line.setFixedHeight(1)
                menu.addWidget(line)
                menu.addSpacing(6)
            button = QToolButton()
            button.setObjectName("reset_tool" if key == "reset" else "tool_item")
            button.setProperty("i18n_data", True)
            button.setCheckable(True)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.setIconSize(QSize(20, 20))
            button.setIcon(_icon(_TOOLS[key][2], "#B33440" if key == "reset" else "#235E8F"))
            self.buttons.addButton(button, index)
            menu.addWidget(button)
            self.selector.addItem(button.icon(), "", key)
            self.details.addWidget(self._detail_page(key, panels[key]))
        menu.addStretch()
        self.buttons.idClicked.connect(self.selector.setCurrentIndex)
        self.selector.currentIndexChanged.connect(self._selected)
        self._apply_i18n_visibility(None)
        self._selected(0)

    def _detail_page(self, key, panel):
        # Each tool owns its own scrolling. Long forms cannot stretch the
        # navigation column or change the scroll position of another form.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        host = QWidget()
        host.setObjectName("tool_body")
        body = QVBoxLayout(host)
        body.setContentsMargins(20, 14, 20, 14)
        body.setSpacing(10)
        title = QLabel()
        title.setProperty("i18n_data", True)
        title.setObjectName("tool_title")
        title.setWordWrap(True)
        self.headings.append(title)
        body.addWidget(title)
        if panel.layout() is not None:
            panel.layout().setContentsMargins(0, 0, 0, 0)
        panel.setStyleSheet(styles.ADVANCED_FORM)
        body.addWidget(panel, 1 if key == "history" else 0)
        if key != "history":
            body.addStretch()
        scroll.setWidget(host)
        return scroll

    def _selected(self, index):
        self.buttons.button(index).setChecked(True)
        self.details.setCurrentIndex(index)

    def select(self, key):
        index = self.keys.index(key)
        self.selector.setCurrentIndex(index)
        self.details.currentWidget().verticalScrollBar().setValue(0)
        (self.selector if self.menu.isHidden() else self.buttons.button(index)).setFocus()

    def _apply_i18n_visibility(self, _language):
        self.selector.setAccessibleName(tr("เครื่องมือขั้นสูง", "Advanced tools"))
        for label, text in self.groups:
            label.setText(tr(*text))
        for index, key in enumerate(self.keys):
            short, long, _ = _TOOLS[key]
            button = self.buttons.button(index)
            button.setText(" " + tr(*short))
            button.setAccessibleName(tr(*long))
            self.selector.setItemText(index, tr(*short))
            self.headings[index].setText(tr(*long))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < 760 or self.height() < self.menu.minimumSizeHint().height()
        self.menu.setVisible(not compact)
        self.selector.setVisible(compact)
