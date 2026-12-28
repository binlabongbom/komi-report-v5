from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from html import escape

from PyQt6.QtCharts import (
    QChart,
    QChartView,
)
from PyQt6.QtCore import QDate, QEvent, QPointF, QSignalBlocker, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QMouseEvent, QPainter
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLayout,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from i18n import ENGLISH, ITEM_TRANSLATABLE_ROLE, apply_language, get_language, tr, translate_text
from services.legacy_history_import import build_legacy_usage_intervals
from services.legacy_readings import LatestReadings
from services.report_chart_models import (
    build_overview_timeline,
    build_paper_mix,
    build_printer_timeline,
    slot_label,
)
from services.report_display import format_report_timestamp
from services.report_models import (
    RawCell,
    _combined,
    _operation_available,
    _record_total,
    build_legacy_raw_tables,
    build_printer_rows,
    build_user_rows,
)
from services.report_period_policy import (
    ReportPeriodLimitError,
    current_preview_period,
    validate_preview_period,
)
from services.report_public_users import build_public_user_rows
from services.report_subject_names import reported_subject_ids
from ui.chart_lifecycle import replace_chart
from ui.components.metric_card import MetricCard
from ui.flow_layout import FlowLabel, FlowLayout, FlowWidget
from ui.numeric_inputs import NumericDateEdit as QDateEdit
from ui.page_tabs import PageHeading
from ui.page_tabs import PageTabs as QTabWidget
from ui.reports.charts import paper_legend_entries, render_chart
from ui.reports.readings import LegacyReadingsPanel
from ui.styles import reports as report_styles
from ui.styles import text as text_styles
from ui.styles.reports import (
    BLUE,
    DEVICE_COLORS,
    MUTED,
    NAVY,
)
from ui.usage_table import PrinterUsageTable, UsageTable
from ui.web_read_status import serial_warning, web_error_code, web_warning
from widgets import ChevronComboBox, FrozenLeftTable, VisibleCheckBox

TOTAL_CUMULATIVE_PRINT = "Total"

USAGE_METRICS = (
    ("print_a3_color", "Print A3 Color", "print"),
    ("print_a3_bw", "Print A3 B&W", "print"),
    ("print_a4_color", "Print A4 Color", "print"),
    ("print_a4_bw", "Print A4 B&W", "print"),
    ("print_other", "Print Other", "print"),
    ("copy_a3_color", "Copy A3 Color", "copy"),
    ("copy_a3_bw", "Copy A3 B&W", "copy"),
    ("copy_a4_color", "Copy A4 Color", "copy"),
    ("copy_a4_bw", "Copy A4 B&W", "copy"),
    ("copy_other", "Copy Other", "copy"),
    ("scan", "Scan", "always"),
    ("total", "รวม", "always"),
    ("cost", "ค่าใช้จ่ายโดยประมาณ", "cost"),
)

USAGE_GROUPS = (
    ("Print", 5, "#DDF4E4"),
    ("Copy", 5, "#DCEFF8"),
    ("Scan", 1, "#DDEAF8"),
    ("รวม", 1, "#FBE8DC"),
    ("ค่าใช้จ่าย", 1, "#F3DDF3"),
)

class CalendarDateEdit(QDateEdit):
    """A date field whose full surface opens the calendar popup.

    Native QDateEdit only opens its calendar from the narrow drop-down arrow;
    customers understandably click the date text itself.  Forwarding a left
    click to the native drop-down sub-control keeps the platform calendar and
    all built-in date validation while removing the typing-first behaviour.
    """

    def _popup_event(self, event: QMouseEvent) -> QMouseEvent:
        local = QPointF(max(1, self.width() - 6), self.height() / 2)
        global_position = QPointF(self.mapToGlobal(local.toPoint()))
        return QMouseEvent(
            event.type(),
            local,
            global_position,
            event.button(),
            event.buttons(),
            event.modifiers(),
            event.pointingDevice(),
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton and self.calendarPopup():
            super().mousePressEvent(self._popup_event(event))
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton and self.calendarPopup():
            super().mouseReleaseEvent(self._popup_event(event))
            return
        super().mouseReleaseEvent(event)

    def open_calendar(self) -> None:
        """Open the native popup from the adjacent visible calendar button."""
        local = QPointF(self.rect().center())
        global_position = QPointF(self.mapToGlobal(local.toPoint()))
        press = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            local,
            global_position,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        release = QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            local,
            global_position,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        self.mousePressEvent(press)
        self.mouseReleaseEvent(release)


def _number(value: float | int) -> str:
    return f"{value:,.0f}"


def _money(value: float | int) -> str:
    return f"{value:,.2f}"


def _record_identity(record) -> str:
    identity = str(getattr(record, "device_identity", "") or "").strip()
    return identity or f"slot:{int(getattr(record, 'device_slot', 0))}"




class _CloudOverviewMetricCard(MetricCard):
    """Overview summary card styled to match the operational Overview page."""

    def __init__(self, title: str, *, accent: str, full_width_detail: bool = False, parent=None) -> None:
        super().__init__(
            title, object_prefix="cloud_overview_metric", accent=accent,
            transparent_value=True, parent=parent,
        )
        self._full_title = title
        self._full_value = "—"
        self._full_detail = ""
        self._full_width_detail = full_width_detail
        self._compact = None
        self._accent = accent
        self._value_pixel_size = None
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout = QGridLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setHorizontalSpacing(6)
        layout.setVerticalSpacing(2)
        layout.setColumnStretch(0, 1)

        self.lbl_title.setWordWrap(False)
        for label in (self.lbl_title, self.lbl_val, self.lbl_detail):
            label.setMinimumWidth(0)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.lbl_val.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.lbl_title, 0, 0)
        if full_width_detail:
            self.lbl_detail.setWordWrap(True)
            layout.addWidget(self.lbl_detail, 1, 0, 1, 2)
            layout.addWidget(self.lbl_val, 0, 1)
        else:
            layout.addWidget(self.lbl_detail, 1, 0)
            layout.addWidget(self.lbl_val, 0, 1, 2, 1)
        self.set_compact(False)

    def set_compact(self, compact: bool) -> None:
        if compact == self._compact:
            return
        self._compact = compact
        self.lbl_title.setFixedHeight(self.lbl_title.fontMetrics().height())
        self.lbl_detail.setFixedHeight(max(14, self.lbl_detail.fontMetrics().height()))
        value_font = QFont(self.lbl_val.font())
        value_font.setPixelSize(24 if compact else 32)
        text_height = (
            self.lbl_title.height() + self.lbl_detail.height()
            + self.layout().verticalSpacing()
        )
        self.lbl_val.setFixedHeight(QFontMetrics(value_font).height())
        margins = self.layout().contentsMargins()
        self.setMinimumHeight(
            max(text_height, self.lbl_val.height())
            + margins.top() + margins.bottom() + 2
        )
        self.refresh_elision()

    def set_metric(self, value: str, detail: str = "", *, available: bool = True) -> None:
        self._full_value = value if available else "—"
        self._full_detail = detail if available else "ไม่มี Counter แยกประเภท"
        self.lbl_val.setToolTip(self._full_value)
        self.lbl_val.setAccessibleName(self._full_value)
        self.lbl_detail.setToolTip(self._full_detail)
        self.refresh_elision()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self.refresh_elision()

    def refresh_elision(self) -> None:
        # Values are data: never replace digits with an ellipsis. The grid
        # reflows first, then the value font can fit a particularly long total.
        margins = self.layout().contentsMargins()
        available = max(1, self.contentsRect().width() - margins.left() - margins.right()
                        - self.layout().horizontalSpacing())
        value_limit = max(1, available - min(140, max(40, int(available * 0.45))))
        value_font = QFont(self.lbl_val.font())
        pixel_size = 24 if self._compact else 32
        minimum_size = 16 if self._compact else 20
        while True:
            value_font.setPixelSize(pixel_size)
            natural_width = QFontMetrics(value_font).horizontalAdvance(self._full_value) + 2
            if natural_width <= value_limit or pixel_size == minimum_size:
                break
            pixel_size -= 1
        if self._value_pixel_size != pixel_size:
            self._value_pixel_size = pixel_size
            self.lbl_val.setStyleSheet(
                text_styles.label(self._accent, background='transparent', border='0', font_size=f'{pixel_size}px')
            )
        self.lbl_val.setFixedWidth(min(available, natural_width + 2))
        self.layout().setColumnMinimumWidth(1, self.lbl_val.width())
        self.layout().activate()
        full_title = translate_text(self._full_title) if get_language() == ENGLISH else self._full_title
        self.lbl_title.setToolTip(full_title)
        self.lbl_title.setAccessibleName(full_title)
        self.lbl_title.setText(self.lbl_title.fontMetrics().elidedText(
            full_title, Qt.TextElideMode.ElideRight,
            max(1, self.lbl_title.contentsRect().width()),
        ))
        self.lbl_val.setText(self._full_value)
        full_detail = translate_text(self._full_detail) if get_language() == ENGLISH else self._full_detail
        self.lbl_detail.setToolTip(full_detail)
        if self._full_width_detail:
            self._set_detail(full_detail)
            width = max(1, self.contentsRect().width() - margins.left() - margins.right())
            detail_height = max(14, self.lbl_detail.heightForWidth(width))
            self.lbl_detail.setFixedHeight(detail_height)
            self.setMinimumHeight(
                max(self.lbl_title.height(), self.lbl_val.height()) + detail_height
                + self.layout().verticalSpacing() + margins.top() + margins.bottom() + 2
            )
            return
        detail = self.lbl_detail.fontMetrics().elidedText(
            full_detail, Qt.TextElideMode.ElideRight,
            max(1, self.lbl_detail.contentsRect().width()),
        )
        self._set_detail(detail)



def _table(
    headers: tuple[str, ...],
    *,
    text_columns: tuple[int, ...] = (0,),
) -> QTableWidget:
    table = QTableWidget()
    table.setColumnCount(len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    # The global application QSS applies a different paint path to alternate
    # rows, which adds an unwanted left inset on macOS. Reports prioritises
    # stable column edges over zebra striping.
    table.setAlternatingRowColors(False)
    table.setWordWrap(False)
    table.setTextElideMode(Qt.TextElideMode.ElideRight)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(34)
    table.horizontalHeader().setStretchLastSection(True)
    table.horizontalHeader().setDefaultAlignment(
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
    )
    table.horizontalHeader().setMinimumSectionSize(58)
    table._cloud_text_columns = frozenset(text_columns)
    for column in range(len(headers)):
        table.horizontalHeader().setSectionResizeMode(
            column,
            QHeaderView.ResizeMode.Stretch
            if column == 0
            else QHeaderView.ResizeMode.ResizeToContents,
        )
        header = table.horizontalHeaderItem(column)
        if header is not None:
            alignment = (
                Qt.AlignmentFlag.AlignLeft
                if column in table._cloud_text_columns
                else Qt.AlignmentFlag.AlignRight
            )
            header.setTextAlignment(alignment | Qt.AlignmentFlag.AlignVCenter)
    return table


def _panel(title: str, subtitle: str = "") -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("cloud_report_panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 16, 16, 16)
    layout.setSpacing(8)
    frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
    layout.setAlignment(Qt.AlignmentFlag.AlignTop)
    heading_layout = QVBoxLayout()
    heading_layout.setContentsMargins(0, 0, 0, 0)
    heading_layout.setSpacing(4)
    heading = QLabel(title)
    heading.setObjectName("cloud_panel_title")
    heading.setWordWrap(True)
    heading_layout.addWidget(heading)
    if subtitle:
        detail = QLabel(subtitle)
        detail.setObjectName("cloud_panel_subtitle")
        detail.setWordWrap(True)
        heading_layout.addWidget(detail)
    layout.addLayout(heading_layout)
    return frame, layout


class CloudReportsWidget(QWidget):
    """Cloud-style presentation for truthful KOMI counter data.

    The widget only presents records supplied by PageHistoryV5. It never reads,
    writes, reconciles, or posts billing data by itself.
    """

    refresh_requested = pyqtSignal()
    export_requested = pyqtSignal()
    export_range_requested = pyqtSignal(object)
    period_changed = pyqtSignal(object)
    reading_status_requested = pyqtSignal()
    history_preview_requested = pyqtSignal()
    copy_import_requested = pyqtSignal()

    def __init__(self, parent=None, *, staged: bool = False) -> None:
        super().__init__(parent)
        self._staged = staged
        self._export_busy = False
        self._has_data = False
        self._total_unverified = False
        self._data_tab: int | None = None
        self._prepared_models = {}
        self._rendered_tokens = {}
        self._snapshot_token = None
        self._loaded_tabs: set[int] = set()
        self._context_pending: set[int] = set()
        self._context_rendering: set[int] = set()
        self._context_placeholders = {}
        self._data_revision = 0
        self._render_generation = 0
        self._pending_render_tail = None
        self._render_tail_timer = QTimer(self)
        self._render_tail_timer.setSingleShot(True)
        self._render_tail_timer.timeout.connect(self._run_render_tail)
        self._row_revisions = {"users": -1, "printers": -1}
        self._loading = False
        self._loading_message = ("กำลังโหลดรายงาน…", "Loading reports…")
        self._report_language = None
        self._tab_loading: set[int] = set()
        self._built_tabs: set[int] = set()
        self._tab_hosts: dict[int, QWidget] = {}
        self._tab_placeholders: dict[int, QLabel] = {}
        self._usage_meter_baselines: tuple = ()
        self.users_page = self.printers_page = self.usage_page = None
        self.legacy_raw_page = None
        self._records: tuple = ()
        self._daily_records: tuple = ()
        self._usage_daily_records: tuple = ()
        self._chart_daily_records: tuple = ()
        self._selected_chart_days: tuple = ()
        self._monthly_records: tuple = ()
        self._subjects: tuple = ()
        self._devices: tuple = ()
        self._legacy_history: tuple = ()
        self._legacy_usage_records: tuple = ()
        self._raw_counter_records: tuple = ()
        self._period: tuple[str, str] | None = None
        self._preview_blocked_period: tuple[str, str] | None = None
        self._last_sync_at: str | None = None
        self._selected_user: str | None = None
        self._user_rows: list[dict] = []
        self._public_user_rows: tuple = ()
        self._show_public_users = False
        self._user_grouping = "name"
        self._printer_rows: list[dict] = []
        self._usage_selected_slots: set[int] = set()
        self.usage_device_filters: dict[int, VisibleCheckBox] = {}
        self._responsive_grids: list[tuple[QGridLayout, tuple[QWidget, ...], int, int]] = []
        self._period_toolbars: list[tuple[QGridLayout, tuple[QWidget, ...]]] = []
        self._layout_timer = QTimer(self)
        self._layout_timer.setSingleShot(True)
        self._layout_timer.timeout.connect(self._apply_responsive_layout)
        self._build()
        self._layout_timer.start(0)
        if self._staged:
            self.export_button.setEnabled(False)

    def _build(self) -> None:
        self.setObjectName("cloud_reports")
        self._base_qss = report_styles.base_qss()
        self._initial_compact = self.width() < 1144 or self.height() < 760
        self.setStyleSheet(self._base_qss + report_styles.density_qss(self._initial_compact))
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(12)

        self.header = QWidget()
        self.header.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        heading = QGridLayout(self.header)
        heading.setContentsMargins(0, 0, 0, 0)
        heading.setSpacing(12)
        self._header_grid = heading
        self._header_title = PageHeading("รายงาน", "ภาพรวมการใช้งานจากเครื่องพิมพ์ทั้งหมด")
        title = self._header_title.title
        title.setObjectName("cloud_title")
        subtitle = self._header_title.description
        self._header_subtitle = subtitle
        heading.addWidget(self._header_title, 0, 0)
        heading.setColumnStretch(0, 1)
        self.updated_label = QLabel("กำลังอ่านข้อมูลล่าสุด…")
        self.updated_label.setObjectName("cloud_subtitle")
        self.updated_label.setMinimumWidth(0)
        self.updated_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.updated_label.setWordWrap(False)
        self.updated_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.export_button = QPushButton("ส่งออก Excel")
        self.export_button.setObjectName("cloud_export")
        self.export_button.setAccessibleName("ส่งออกรายงานเป็นไฟล์ Excel")
        self.export_button.clicked.connect(self.export_requested.emit)
        heading.addWidget(self.export_button, 0, 2)
        self.refresh_button = QPushButton("โหลดรายงานอีกครั้ง")
        self.refresh_button.setObjectName("cloud_primary")
        self.refresh_button.setAccessibleName(tr("โหลดรายงานจากข้อมูลที่บันทึกไว้", "Reload report from saved readings"))
        self.refresh_button.setToolTip(self.refresh_button.accessibleName())
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        heading.addWidget(self.refresh_button, 0, 3)
        self.report_tools_button = QToolButton()
        self.report_tools_button.setText('⋯')
        self.report_tools_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.report_tools_button.setProperty('i18n_data', True)
        self.report_tools_button.setFixedWidth(40)
        self.report_tools_button.setAccessibleName(tr('เพิ่มเติม', 'More'))
        self.report_tools_button.setToolTip(tr('เพิ่มเติม', 'More'))
        self.report_tools_menu = QMenu(self.report_tools_button)
        self.history_preview_action = self.report_tools_menu.addAction(tr('ตรวจยอดจากสำเนาฐานข้อมูล', 'Review usage from a database copy'))
        self.history_preview_action.triggered.connect(self.history_preview_requested.emit)
        self.copy_import_action = self.report_tools_menu.addAction(tr('นำเข้าจากสำเนา (ผู้ดูแล)', 'Import a copy (administrator)'))
        self.copy_import_action.triggered.connect(self.copy_import_requested.emit)
        self.report_tools_menu.aboutToShow.connect(lambda: self.copy_import_action.setText(tr('นำเข้าจากสำเนา (ผู้ดูแล)', 'Import a copy (administrator)')))
        self.report_tools_menu.aboutToShow.connect(lambda: self.history_preview_action.setText(tr('ตรวจยอดจากสำเนาฐานข้อมูล', 'Review usage from a database copy')))
        self.report_tools_button.setMenu(self.report_tools_menu)
        heading.addWidget(self.report_tools_button, 0, 4)
        root.addWidget(self.header)

        self.error_label = QLabel("")
        self.error_label.setProperty("i18n_data", True)
        self.error_label.setObjectName("cloud_error")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        root.addWidget(self.error_label)

        self.preview_limit_panel = QFrame()
        self.preview_limit_panel.setObjectName('cloud_report_toolbar')
        limit_layout = QHBoxLayout(self.preview_limit_panel)
        limit_layout.setContentsMargins(12, 8, 12, 8)
        self.preview_limit_label = QLabel()
        self.preview_limit_label.setWordWrap(True)
        self.preview_export_button = QPushButton(tr('Export ช่วงที่เลือก', 'Export selected period'))
        self.preview_export_button.setObjectName('cloud_export')
        self.preview_export_button.clicked.connect(
            lambda: self.export_range_requested.emit(self._preview_blocked_period)
            if self._preview_blocked_period is not None else None)
        limit_layout.addWidget(self.preview_limit_label, 1)
        limit_layout.addWidget(self.preview_export_button)
        self.preview_limit_panel.hide()
        root.addWidget(self.preview_limit_panel)

        self.loading_panel = QWidget()
        loading_layout = QHBoxLayout(self.loading_panel)
        loading_layout.setContentsMargins(0, 0, 0, 0)
        loading_layout.setSpacing(6)
        self.loading_indicator = QProgressBar()
        self.loading_indicator.setRange(0, 0)
        self.loading_indicator.setTextVisible(False)
        self.loading_indicator.setFixedSize(36, 8)
        self.loading_indicator.setAccessibleName(tr("กำลังโหลดรายงาน", "Loading reports"))
        self.loading_label = QLabel(tr("กำลังโหลดรายงาน…", "Loading reports…"))
        self.loading_label.setProperty("i18n_data", True)
        self.loading_label.setObjectName("cloud_subtitle")
        self.loading_label.setWordWrap(True)
        self.loading_label.setMinimumWidth(0)
        self.retry_button = QPushButton(tr("ลองอีกครั้ง", "Retry"))
        self.retry_button.setObjectName("cloud_retry")
        self.retry_button.setToolTip(tr("เริ่มโหลดรายงานอีกครั้ง", "Restart report loading"))
        self.retry_button.clicked.connect(self.refresh_requested.emit)
        loading_layout.addWidget(self.loading_indicator)
        loading_layout.addWidget(self.loading_label, 1)
        loading_layout.addWidget(self.retry_button)
        # Swap status inside a fixed header slot. Loading, long-running work
        # and Retry must never add a row or move the report's viewport.
        self.header_status = QStackedWidget()
        self.header_status.setFixedSize(280, 48)
        self.header_status.addWidget(self.updated_label)
        self.header_status.addWidget(self.loading_panel)
        self._empty_header_status = QWidget()
        self.header_status.addWidget(self._empty_header_status)
        self.header_status.setCurrentWidget(self.updated_label)
        # Start narrow so Qt cannot enlarge a newly shown Windows widget before
        # the first responsive-layout timer has run. Widen after measuring the
        # actual control hints (font, locale and platform all affect them).
        for widget in (self._header_title, self.header_status, self.export_button,
                       self.refresh_button, self.report_tools_button):
            heading.removeWidget(widget)
        heading.addWidget(self._header_title, 0, 0, 1, 5)
        for column, widget in enumerate((self.header_status, self.export_button,
                                         self.refresh_button, self.report_tools_button), 1):
            heading.addWidget(widget, 1, column)
        self._compact_header = True
        self._slow_loading_timer = QTimer(self)
        self._slow_loading_timer.setSingleShot(True)
        self._slow_loading_timer.setInterval(5000)
        self._slow_loading_timer.timeout.connect(self._show_slow_loading)

        self.tabs = QTabWidget(self)
        self.tabs.setAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect, True)
        self.tabs.setObjectName("cloud_report_tabs")
        self.tabs.setDocumentMode(False)
        self.tabs.tabBar().setObjectName("cloud_report_tabbar")
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.tabBar().setUsesScrollButtons(True)
        self.period_edit_pairs: list[tuple[QDateEdit, QDateEdit]] = []
        self.overview_page = self._build_overview()
        self.tab_scrolls: list[QScrollArea] = []
        self._built_tabs.add(0)
        if self._staged:
            for index, title in enumerate(("ภาพรวม", "ผู้ใช้", "เครื่องพิมพ์", "การใช้งาน", "ค่าที่อ่านจากเครื่อง")):
                host = QWidget(self.tabs)
                layout = QVBoxLayout(host)
                layout.setContentsMargins(0, 0, 0, 0)
                self._tab_hosts[index] = host
                self.tabs.addTab(host, title)
                if index == 0:
                    layout.addWidget(self._scrolling_tab(self.overview_page, host))
                else:
                    placeholder = QLabel("กำลังเตรียมรายงาน…")
                    placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    layout.addWidget(placeholder)
                    self._tab_placeholders[index] = placeholder
        else:
            self.users_page = self._build_users()
            self.printers_page = self._build_printers()
            self.usage_page = self._build_usage()
            self.legacy_raw_page = self._build_legacy_raw()
            for page, title in (
                (self.overview_page, "ภาพรวม"), (self.users_page, "ผู้ใช้"),
                (self.printers_page, "เครื่องพิมพ์"), (self.usage_page, "การใช้งาน"),
                (self.legacy_raw_page, "ค่าที่อ่านจากเครื่อง"),
            ):
                self.tabs.addTab(self._scrolling_tab(page), title)
            self._built_tabs.update(range(5))
        self.tabs.currentChanged.connect(self._render_selected_tab)
        root.addWidget(self.tabs, 1)

    @property
    def has_data(self) -> bool:
        return (not self._total_unverified and self.tabs.currentIndex() not in (self._context_pending | self._context_rendering) and self._has_data
                and (self._data_tab is None or self.tabs.currentIndex() in self._loaded_tabs))

    def hide_previous_context(self, index: int) -> None:
        """Keep date controls available while hiding quantities for another scope."""
        self._context_pending.add(index)
        self._context_rendering.discard(index)
        self._cancel_render_tail()
        self._update_context_visibility()
        self._update_loading_visibility()

    def _update_context_visibility(self) -> None:
        hidden = self._context_pending | self._context_rendering
        for index, name in enumerate(('overview_page', 'users_page', 'printers_page', 'usage_page', 'legacy_raw_page')):
            page = getattr(self, name, None)
            for scroll in self.tab_scrolls:
                if scroll.widget() is page:
                    scroll.setVisible(self._preview_blocked_period is None and index not in hidden)
        for page, label in self._context_placeholders.items():
            label.setVisible(self._preview_blocked_period is None and any(
                getattr(self, name, None) is page and index in hidden
                for index, name in enumerate(('overview_page', 'users_page', 'printers_page', 'usage_page', 'legacy_raw_page'))))

    def _can_render_tab(self, index: int) -> bool:
        return (index not in self._context_pending and self._preview_blocked_period is None and index in self._built_tabs and self._has_data
                and (self._data_tab is None or self._data_tab == index))

    @property
    def built_tabs(self) -> frozenset[int]:
        return frozenset(self._built_tabs)

    def ensure_tab(self, index: int) -> QWidget:
        """Construct one public tab once without changing the selected index."""
        if index not in range(5):
            raise ValueError("Report tab index must be between 0 and 4")
        if index not in self._built_tabs:
            attributes = ("overview_page", "users_page", "printers_page", "usage_page", "legacy_raw_page")
            builders = (self._build_overview, self._build_users, self._build_printers,
                        self._build_usage, self._build_legacy_raw)
            page = builders[index]()
            setattr(self, attributes[index], page)
            placeholder = self._tab_placeholders.pop(index)
            host = self._tab_hosts[index]
            host.layout().removeWidget(placeholder)
            placeholder.deleteLater()
            host.layout().addWidget(self._scrolling_tab(page, host))
            self._built_tabs.add(index)
            if self._period is not None:
                self.set_periods((), self._period)
            if index == 3 and self._can_render_tab(3):
                self._sync_usage_device_filters()
            # New children inherit the existing stylesheet. Invalidating the
            # density here restyled every already-built tab on each first visit.
            self._layout_timer.start(0)

        return self.tabs.widget(index)

    def prewarm_tab(self, index: int) -> QWidget:
        return self.ensure_tab(index)

    def set_loading(self, loading: bool) -> None:
        was_loading = self._loading
        self._loading = bool(loading)
        if loading:
            self._cancel_render_tail()
            self.error_label.hide()
            if not was_loading:
                self._slow_loading_timer.start()
                if self.has_data:
                    self._set_loading_message("กำลังอัปเดตรายงาน…", "Updating reports…")
                else:
                    self._set_loading_message("กำลังโหลดรายงาน…", "Loading reports…")
        else:
            self._slow_loading_timer.stop()
        self._update_loading_visibility()

    def set_tab_loading(self, index: int, loading: bool) -> None:
        if index not in range(5):
            raise ValueError("Report tab index must be between 0 and 4")
        if loading:
            if index == self.tabs.currentIndex():
                self._cancel_render_tail()
            self._tab_loading.add(index)
        else:
            self._tab_loading.discard(index)
        self._update_loading_visibility()

    def _update_loading_visibility(self) -> None:
        tail_busy = self._pending_render_tail is not None and self._pending_render_tail[2] == self.tabs.currentIndex()
        busy = self._loading or self.tabs.currentIndex() in self._tab_loading or tail_busy
        if busy:
            placeholder = tr('กำลังโหลดช่วงที่เลือก…\nยอดจะแสดงเมื่อข้อมูลพร้อม',
                             'Loading the selected period…\nTotals will appear when the data is ready')
        elif self._total_unverified:
            placeholder = tr('ยอดจะแสดงอัตโนมัติเมื่อข้อมูลครบ', 'Totals will appear automatically when the data is complete')
        else:
            placeholder = tr('ยังแสดงยอดช่วงที่เลือกไม่ได้\nกดลองใหม่ หรือเลือกช่วงวันอื่น',
                             'Totals for the selected period are unavailable\nRetry or choose another period')
        for label in self._context_placeholders.values():
            label.setText(placeholder)
        self.header_status.setCurrentWidget(
            self.loading_panel if busy or not self.error_label.isHidden() else
            self._empty_header_status if self._preview_blocked_period is not None else self.updated_label)
        self.loading_indicator.setVisible(busy)
        if busy and not self._slow_loading_timer.isActive() and not self._loading:
            self._set_loading_message("กำลังโหลดรายงาน…", "Loading reports…")
            self._slow_loading_timer.start()
        if not busy:
            self._slow_loading_timer.stop()
        self.retry_button.setVisible(not self._total_unverified and (not busy or not self._slow_loading_timer.isActive()))
        self.export_button.setEnabled(not self._total_unverified and not self._export_busy and (
            self.has_data or self._preview_blocked_period is not None or not self._staged))
        self.preview_export_button.setEnabled(not self._total_unverified and not self._export_busy)
        if hasattr(self, 'user_visualization'):
            self.user_visualization.set_available(self._users_visual_ready())
            if self.tabs.currentIndex() == 1 and self._user_table_mode == 'visual':
                self.export_button.setEnabled(self._users_visual_ready()
                                              and self.user_visualization.future is None
                                              and bool(self.user_visualization.visible_rows()))
                self.export_button.setToolTip(tr('บันทึกเฉพาะบัญชีที่แสดงในมุมมองทดลอง',
                                                'Save only the accounts visible in the pilot view'))
            else:
                self.export_button.setToolTip(tr('ส่งออกรายงาน Excel', 'Export reports to Excel'))

    def set_export_busy(self, busy: bool) -> None:
        self._export_busy = busy
        self.export_button.setText("กำลังส่งออก…" if busy else "ส่งออก Excel")
        self._update_loading_visibility()

    def _show_slow_loading(self) -> None:
        if self._loading or self.tabs.currentIndex() in self._tab_loading:
            self._set_loading_message("ใช้เวลานานกว่าปกติ · ยังโหลดอยู่", "Taking longer · Still loading")
            self.retry_button.setVisible(not self._total_unverified)

    def _set_loading_message(self, thai: str, english: str) -> None:
        self._loading_message = thai, english
        self.loading_label.setText(tr(thai, english))

    def _apply_i18n_visibility(self, language: str) -> None:
        """Relabel a completed report in place, without reloading its evidence."""
        if self._report_language == language:
            return
        self._report_language = language
        self.tabs.setTabToolTip(4, tr("ค่าที่อ่านจากเครื่องและประวัติมิเตอร์", "Printer readings and meter history"))
        if self._total_unverified:
            from services.report_source_consistency import ReportSourceAmbiguity
            self.error_label.setText(ReportSourceAmbiguity.message(language))
        self.history_preview_action.setText(tr('ตรวจยอดจากสำเนาฐานข้อมูล', 'Review usage from a database copy'))
        self.copy_import_action.setText(tr('นำเข้าจากสำเนา (ผู้ดูแล)', 'Import a copy (administrator)'))
        self.report_tools_button.setAccessibleName(tr('เพิ่มเติม', 'More'))
        self.report_tools_button.setToolTip(tr('เพิ่มเติม', 'More'))
        self.loading_label.setText(tr(*self._loading_message))
        self.loading_indicator.setAccessibleName(tr("กำลังโหลดรายงาน", "Loading reports"))
        self.retry_button.setText(tr("ลองอีกครั้ง", "Retry"))
        self.retry_button.setToolTip(tr("เริ่มโหลดรายงานอีกครั้ง", "Restart report loading"))
        self.updated_label.setText(
            tr("ข้อมูลล่าสุด", "Last update") + " " + format_report_timestamp(self._last_sync_at)
            if self._last_sync_at else tr("ยังไม่มีเวลาซิงก์ล่าสุด", "No last sync yet"))
        if hasattr(self, 'users_evidence_note'):
            self.users_evidence_note.setText(self._users_evidence_text())
            self._update_public_user_checkbox()
        for _layout, controls in self._period_toolbars:
            controls[0].setText(tr("ช่วงรายงาน · สูงสุด 12 เดือน", "Report period · up to 12 months"))
        if hasattr(self, "usage_monthly_table"):
            self.usage_waste_checkbox.setToolTip(self._waste_adjustment_help())
            self.usage_filter_title.setText(tr("เครื่องพิมพ์ที่แสดง", "Displayed printers"))
            table = self.usage_monthly_table
            heading = {"D": tr("วัน", "Day"), "M": tr("เดือน", "Month"), "Y": tr("ปี", "Year")}[self.usage_granularity]
            for item in (table.horizontalHeaderItem(0), table.groupedHeaderItem(0, 0)):
                if item is not None:
                    item.setText(heading)
            column = 1
            for label, span, _color in self._usage_group_headers():
                if (item := table.groupedHeaderItem(0, column)) is not None:
                    item.setText(label)
                column += span
            for column, label in enumerate(self._compact_usage_labels(), 1):
                if (item := table.groupedHeaderItem(1, column)) is not None:
                    item.setText(label)
            table._fit_timer.start(0)
            self._localize_matrix_headers(self.usage_printer_table, heading, include_total=False)
        if hasattr(self, "users_table"):
            self._localize_matrix_headers(self.users_table, "User / Account", include_total=True)
            for index, row in enumerate(self._visible_user_rows()):
                item = self.users_table.item(index, 0)
                if item is not None and item.data(Qt.ItemDataRole.UserRole) == row['key']:
                    self._annotate_user_quantity(item, row)
            self.user_visual_button.setText(tr('กราฟ · ทดลอง', 'Chart · Pilot'))
            self._localize_user_grouping()
            if hasattr(self, 'user_visualization'):
                self.user_visualization.apply_language()
        if hasattr(self, "legacy_latest"):
            self.legacy_latest.apply_language()
            self.legacy_evidence.apply_language()
            self._label_legacy_views()
        for checkbox in self.usage_device_filters.values():
            checkbox.setAccessibleName(tr("แสดงข้อมูล ", "Show data ") + checkbox.text())

    def _localize_matrix_headers(self, table, period_label, *, include_total):
        # Device labels are source data. Only operation headings/actions change.
        for item in (table.horizontalHeaderItem(0), table.groupedHeaderItem(0, 0)):
            if item is not None:
                item.setText(period_label)
        column_labels = list(getattr(table, 'leading_labels', ()))
        combined = bool(table._printer_groups and table._printer_groups[0][0] == "all")
        for index, label in enumerate(column_labels[1:], 2):
            if index == 2 and getattr(table, "_has_source_column", False):
                localized = tr("เครื่องพิมพ์", "Printer")
            elif combined:
                localized = TOTAL_CUMULATIVE_PRINT
            else:
                printer = label.rsplit("\n", 1)[0]
                localized = printer + "\n" + tr("Print สะสม", "Cumulative Print")
            table.groupedHeaderItem(0, index).setText(localized)
            table.horizontalHeaderItem(index).setText(localized)
            column_labels[index - 1] = localized
        for identity, source_name, expanded in table._printer_groups:
            name = tr("ทุกเครื่อง", "All printers") if identity == "all" else source_name
            start, _count = table.printer_columns[identity]
            if (item := table.groupedHeaderItem(0, start)) is not None:
                item.setText(name)
            host = table._group_right.cellWidget(0, start - 1)
            if host is not None:
                label = host.findChild(QLabel)
                label.setProperty("i18n_data", True)
                label.setText(name)
                label.setToolTip(name)
            button = table.toggle_buttons.get(identity)
            if button is not None:
                button.setProperty("i18n_data", True)
                action = tr("ยุบรายละเอียด", "Collapse details") if expanded else tr("ขยายรายละเอียด", "Expand details")
                button.setToolTip(action + " " + name)
                button.setAccessibleName(action + " " + name)
            compact = ("Print", "Copy", "Scan") + ((tr("รวม", "Total"),) if include_total else ()) + (tr("ค่าใช้จ่าย", "Cost"),)
            labels = self._compact_usage_labels() if include_total else self._compact_usage_labels()[:11] + (tr("บาท", "THB"),)
            labels = tuple(label.replace(" ", "\n", 1) if label.startswith(("A3 ", "A4 ")) else label for label in labels) if expanded else compact
            last_row = table._group_right.rowCount() - 1 if expanded else 1
            for offset, label in enumerate(labels):
                for item in (table.horizontalHeaderItem(start + offset), table.groupedHeaderItem(last_row, start + offset)):
                    if item is not None:
                        item.setText(label)
            if expanded:
                middle = start
                groups = (("Print", 5), ("Copy", 5), ("Scan", 1)) + (((tr("รวม", "Total"), 1),) if include_total else ()) + ((tr("ค่าใช้จ่าย", "Cost"), 1),)
                for label, span in groups:
                    if (item := table.groupedHeaderItem(1, middle)) is not None:
                        item.setText(label)
                    middle += span
            column_labels.extend(labels)
        table._column_labels = tuple(column_labels)
        table._fit_timer.start(0)

    def _scrolling_tab(self, page: QWidget, parent=None) -> QWidget:
        wrapper = QWidget(parent)
        wrapper.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(wrapper)
        # Hidden tabs must not retain a minimum width from an earlier toolbar arrangement.
        layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        first = page.layout().itemAt(0)
        if first is not None and first.widget() is not None:
            toolbar = first.widget()
            if toolbar.objectName() == "cloud_report_toolbar":
                page.layout().removeWidget(toolbar)
                layout.addWidget(toolbar, 0, Qt.AlignmentFlag.AlignTop)
        page.layout().setContentsMargins(0, 0, 0, 0)
        if page in (self.overview_page, self.printers_page):
            page.layout().setAlignment(Qt.AlignmentFlag.AlignTop)
        # Giving a parent before setVisible avoids a transient native window
        # when a page is created or prewarmed in the background.
        scroll = QScrollArea(wrapper)
        scroll.setObjectName("cloud_tab_scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumSize(0, 0)
        scroll.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        scroll.setWidget(page)
        scroll.viewport().installEventFilter(self)
        scroll.setVisible(self._preview_blocked_period is None)
        self.tab_scrolls.append(scroll)
        layout.addWidget(scroll, 1)
        pending = QLabel()
        pending.setObjectName('cloud_context_pending')
        pending.setProperty('i18n_data', True)
        pending.setTextFormat(Qt.TextFormat.PlainText)
        pending.setWordWrap(True)
        pending.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pending.hide()
        self._context_placeholders[page] = pending
        layout.addWidget(pending, 1)
        return wrapper

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        if hasattr(self, "_layout_timer"):
            self._layout_timer.start(0)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
        if event.type() == QEvent.Type.Resize:
            self._layout_timer.start(0)
        return super().eventFilter(watched, event)

    @staticmethod
    def _place_grid(grid: QGridLayout, widgets: tuple[QWidget, ...], columns: int) -> None:
        if getattr(grid, "_report_columns", None) == columns:
            return
        for widget in widgets:
            grid.removeWidget(widget)
        for column in range(max(grid.columnCount(), columns)):
            grid.setColumnStretch(column, 1 if column < columns else 0)
            grid.setColumnMinimumWidth(column, 0)
        for index, widget in enumerate(widgets):
            grid.addWidget(widget, index // columns, index % columns)
        grid._report_columns = columns

    def _set_density(self, compact: bool) -> None:
        if getattr(self, "_compact_density", None) == compact:
            return
        already_styled = getattr(self, "_compact_density", self._initial_compact) == compact
        self._compact_density = compact
        self.tabs.set_compact(compact)
        if not already_styled:
            self.setStyleSheet(self._base_qss + report_styles.density_qss(compact))
        self._header_subtitle.setVisible(True)
        for card in self.overview_kpis.values():
            card.set_compact(compact)

    def _apply_responsive_layout(self) -> None:
        if not hasattr(self, "tab_scrolls"):
            return
        margins = self.layout().contentsMargins()
        width = max(1, self.width() - margins.left() - margins.right())
        self._set_density(width < 1100 or self.height() < 760)
        controls = (self.export_button, self.refresh_button, self.report_tools_button)
        wide_minimum = (max(self._header_title.minimumWidth(), self._header_title.minimumSizeHint().width())
                        + 280 + sum(max(control.minimumWidth(), control.minimumSizeHint().width()) for control in controls)
                        + 4 * self._header_grid.horizontalSpacing())
        compact_header = width < max(800, wide_minimum)
        self.header_status.setFixedWidth(min(280, max(120, width - 256)))
        if getattr(self, "_compact_header", None) != compact_header:
            grid = self._header_grid
            widgets = (self._header_title, self.header_status, self.export_button, self.refresh_button, self.report_tools_button)
            for widget in widgets:
                grid.removeWidget(widget)
            if compact_header:
                grid.addWidget(self._header_title, 0, 0, 1, 5)
                grid.addWidget(self.header_status, 1, 1)
                grid.addWidget(self.export_button, 1, 2)
                grid.addWidget(self.refresh_button, 1, 3)
                grid.addWidget(self.report_tools_button, 1, 4)
            else:
                for column, widget in enumerate(widgets):
                    grid.addWidget(widget, 0, column)
            self._compact_header = compact_header
        for grid, widgets in self._period_toolbars:
            # The two calendar groups remain intact when moved to another row.
            margins = grid.contentsMargins()
            wide_minimum = (
                sum(max(w.minimumWidth(), w.minimumSizeHint().width()) for w in widgets[:5])
                + 5 * grid.horizontalSpacing() + margins.left() + margins.right()
            )
            mode = 0 if width >= max(740, wide_minimum) else (1 if width >= 540 else 2)
            if getattr(grid, "_report_mode", None) == mode:
                continue
            for widget in widgets:
                grid.removeWidget(widget)
            for column in range(7):
                grid.setColumnStretch(column, 0)
            title, start_label, start, end_label, end, note = widgets
            if mode == 0:
                for column, widget in enumerate(widgets[:5]):
                    grid.addWidget(widget, 0, column)
                grid.addWidget(note, 1, 0, 1, 7)
                grid.setColumnStretch(6, 1)
            elif mode == 1:
                grid.addWidget(title, 0, 0, 2, 1)
                grid.addWidget(start_label, 0, 1)
                grid.addWidget(start, 0, 2)
                grid.addWidget(end_label, 1, 1)
                grid.addWidget(end, 1, 2)
                grid.addWidget(note, 2, 0, 1, 4)
                grid.setColumnStretch(4, 1)
            else:
                grid.addWidget(title, 0, 0, 1, 2)
                grid.addWidget(start_label, 1, 0)
                grid.addWidget(start, 1, 1)
                grid.addWidget(end_label, 2, 0)
                grid.addWidget(end, 2, 1)
                grid.addWidget(note, 3, 0, 1, 2)
                grid.setColumnStretch(1, 1)
            grid._report_mode = mode
            grid.invalidate()
            grid.activate()
            toolbar = grid.parentWidget()
            toolbar.updateGeometry()
            wrapper = toolbar.parentWidget()
            if wrapper is not None and wrapper.layout() is not None:
                wrapper.layout().invalidate()
                wrapper.layout().activate()
                wrapper.updateGeometry()
        for grid, widgets, minimum, maximum in self._responsive_grids:
            parent = grid.parentWidget()
            available = max(1, parent.width() - grid.contentsMargins().left() - grid.contentsMargins().right())
            if widgets and isinstance(widgets[0], _CloudOverviewMetricCard):
                columns = 3 if available >= 900 else (2 if available >= 560 else 1)
                self._place_grid(grid, widgets, columns)
                grid.activate()
                for card in widgets:
                    card.refresh_elision()
                # Reconcile a wrapped cost detail with its neighbours in
                # this frame, before the first paint of the relocated cards.
                grid.activate()
                continue
            columns = max(1, min(maximum, (available + 12) // (minimum + 12)))
            self._place_grid(grid, widgets, columns)
            # Qt's grid can retain a one-line size hint while a flow legend
            # wraps. Reserve its height at the actual column width so that it
            # never overlaps the fixed-height chart or its axis labels.
            if widgets and all(widget.findChild(QChartView) is not None for widget in widgets):
                panel_width = max(1, (available - max(0, grid.horizontalSpacing()) * (columns - 1)) // columns)
                heights = [max(widget.minimumSizeHint().height(), widget.heightForWidth(panel_width))
                           for widget in widgets]
                for index, widget in enumerate(widgets):
                    widget.setMinimumHeight(max(heights) if columns > 1 else heights[index])
        if hasattr(self, "printers_table"):
            self._size_printers_table()
        if hasattr(self, "legacy_controls"):
            direction = QHBoxLayout.Direction.LeftToRight if width >= 780 else QHBoxLayout.Direction.TopToBottom
            if self.legacy_controls.direction() != direction:
                self.legacy_controls.setDirection(direction)
        for page in (self.overview_page, self.users_page, self.printers_page):
            # QScrollArea otherwise keeps the previous page height when a
            # nested flow layout changes its minimum after the initial show.
            if page is not None:
                page.layout().invalidate()
                page.setMinimumHeight(page.layout().minimumSize().height())
        self._layout_usage_device_filters()

    def _build_overview(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(12)
        self._add_period_toolbar(layout)
        self.overview_kpi_panel = QFrame()
        self.overview_kpi_panel.setObjectName("cloud_overview_kpi_panel")
        self.overview_kpi_panel.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        kpis = QGridLayout(self.overview_kpi_panel)
        kpis.setContentsMargins(12, 12, 12, 12)
        kpis.setHorizontalSpacing(8)
        kpis.setVerticalSpacing(8)
        self.overview_kpis = {
            "color_print": _CloudOverviewMetricCard("พิมพ์สี", accent=BLUE),
            "bw_print": _CloudOverviewMetricCard("พิมพ์ขาวดำ", accent="#18202C"),
            "total_usage": _CloudOverviewMetricCard("ยอดใช้งานรวม", accent=BLUE),
            "color_copy": _CloudOverviewMetricCard("สำเนาสี", accent="#F25C05"),
            "bw_copy": _CloudOverviewMetricCard("สำเนาขาวดำ", accent="#56677A"),
            "total_cost": _CloudOverviewMetricCard(
                "ค่าใช้จ่ายสุทธิ", accent="#00A651", full_width_detail=True
            ),
        }
        cards = tuple(self.overview_kpis[key] for key in (
            "color_print", "bw_print", "total_usage", "color_copy", "bw_copy", "total_cost",
        ))
        for column, card in enumerate(cards):
            kpis.addWidget(card, 0, column)
            kpis.setColumnStretch(column, 1)
        self._responsive_grids.append((kpis, cards, 100, 6))
        layout.addWidget(self.overview_kpi_panel)
        grid = QGridLayout()
        grid.setSpacing(12)
        trend, trend_layout = _panel("แนวโน้มการพิมพ์และถ่ายเอกสาร", "14 วันล่าสุดในช่วงรายงาน · เปรียบเทียบยอดพิมพ์และถ่ายเอกสาร A4/A3")
        self.overview_trend = self._chart_view()
        trend_layout.addWidget(self.overview_trend)
        self.overview_trend_legend = FlowWidget()
        trend_layout.addWidget(self.overview_trend_legend)
        grid.addWidget(trend, 0, 0)
        mix, mix_layout = _panel("พิมพ์ / ถ่ายเอกสาร / สแกน", "A4 สีเข้ม · A3 สีอ่อน")
        self.overview_mix = self._chart_view()
        mix_layout.addWidget(self.overview_mix)
        self.overview_mix_legend = FlowWidget()
        mix_layout.addWidget(self.overview_mix_legend)
        for panel in (trend, mix):
            panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        trend_layout.addStretch(1)
        mix_layout.addStretch(1)
        grid.addWidget(mix, 0, 1)
        users, users_layout = _panel("ผู้ใช้และบัญชีที่ใช้งานสูงสุด", "ยอดจากการยืนยันตัวผู้ใช้หรือบัญชีงานพิมพ์")
        self.overview_users = _table(
            ("ผู้ใช้ / บัญชี", "รหัสผู้ใช้ / บัญชี", "ประเภท", "หน้า"), text_columns=(0, 1, 2)
        )
        self.overview_users.setFixedHeight(190)
        users_layout.addWidget(self.overview_users)
        grid.addWidget(users, 1, 0)
        printers, printers_layout = _panel("เครื่องพิมพ์ที่ใช้งานสูงสุด", "สรุปยอดตามเครื่องจริง ไม่รวมซ้ำจากชื่อคิว")
        self.overview_printers = _table(
            ("เครื่องพิมพ์", "พิมพ์", "ถ่ายเอกสาร", "สแกน", "รวม")
        )
        self.overview_printers.setFixedHeight(190)
        printers_layout.addWidget(self.overview_printers)
        grid.addWidget(printers, 1, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self._responsive_grids.append((grid, (trend, mix, users, printers), 410, 2))
        layout.addLayout(grid)
        return page

    def _build_users(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(12)
        self._add_period_toolbar(layout)
        table_panel, table_layout = _panel(
            "Users",
            self._users_evidence_text(),
        )
        self.users_evidence_note = table_panel.findChild(QLabel, 'cloud_panel_subtitle')
        self.users_evidence_note.setProperty('i18n_data', True)
        table_layout.setSpacing(4)
        table_panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        table_layout.setAlignment(Qt.AlignmentFlag(0))
        heading = table_layout.itemAt(0).layout()
        title = heading.takeAt(0).widget()
        # ชื่อแท็บบอกอยู่แล้วว่าเป็นรายงานผู้ใช้ ใช้ช่องนี้เลือกวิธีรวมแถว
        title.hide()
        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        title_row.addStretch()
        self.user_recovery_button = QPushButton("ดูสถานะการอ่าน")
        self.user_recovery_button.setObjectName("cloud_reset")
        self.user_recovery_button.clicked.connect(self.reading_status_requested)
        title_row.addWidget(self.user_recovery_button)
        self.public_user_checkbox = VisibleCheckBox()
        self.public_user_checkbox.setProperty("i18n_data", True)
        self.public_user_checkbox.setChecked(self._show_public_users)
        self.public_user_checkbox.toggled.connect(self._set_public_users_visible)
        self._update_public_user_checkbox()
        title_row.addWidget(self.public_user_checkbox)
        self.user_grouping = QComboBox()
        self.user_grouping.setProperty("i18n_data", True)
        self.user_grouping.addItem("", "name")
        self.user_grouping.addItem("", "device")
        self._localize_user_grouping()
        self.user_grouping.setCurrentIndex(self.user_grouping.findData(self._user_grouping))
        self.user_grouping.currentIndexChanged.connect(self._change_user_grouping)
        title_row.insertWidget(0, self.user_grouping)
        self.user_overview_button = QPushButton(tr('ภาพรวม', 'Overview'))
        self.user_printers_button = QPushButton(tr('รายเครื่อง', 'By printer'))
        self._user_table_mode = 'overview'
        for button, mode in ((self.user_overview_button, 'overview'), (self.user_printers_button, 'printers')):
            button.setCheckable(True)
            button.setObjectName('cloud_reset')
            button.setStyleSheet(report_styles.CLOUD_REPORTS_WIDGET_BUTTON)
            button.clicked.connect(lambda _checked, value=mode: self._set_user_table_mode(value))
            title_row.addWidget(button)
        self.user_overview_button.setChecked(True)
        heading.insertLayout(0, title_row)
        self._expanded_user_printers = {'all'}
        self.users_table = PrinterUsageTable(fit_content_height=False, shared_model=True, dark_header=True)
        self.users_table._row_h = 34
        self.users_table._frozen_min_width = 180
        self.users_table._frozen_max_width = 240
        self.users_table._cloud_text_columns = frozenset((0,))
        for table in (self.users_table._left, self.users_table._right):
            table.verticalHeader().setDefaultSectionSize(self.users_table._row_h)
            table.setWordWrap(False)
            table.setTextElideMode(Qt.TextElideMode.ElideNone)
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.users_table.setMinimumHeight(240)
        self.users_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.users_table._left.itemSelectionChanged.connect(self._select_user_row)
        self.users_table.printer_toggled.connect(self._toggle_user_printer)
        self._users_table_layout = table_layout
        self.user_visual_button = QPushButton(tr('กราฟ · ทดลอง', 'Chart · Pilot'))
        self.user_visual_button.setCheckable(True)
        self.user_visual_button.setObjectName('cloud_reset')
        self.user_visual_button.clicked.connect(lambda: self._set_user_table_mode('visual'))
        title_row.addWidget(self.user_visual_button)
        table_layout.addWidget(self.users_table, 1)
        layout.addWidget(table_panel, 1)
        return page

    def _localize_user_grouping(self) -> None:
        self.user_grouping.setAccessibleName(tr("การจัดกลุ่มผู้ใช้", "Group users"))
        self.user_grouping.setItemText(0, tr("รวมตามชื่อ User", "By exact user name"))
        self.user_grouping.setItemText(1, tr("แยกตามเครื่อง", "By printer and ID"))
        self.user_grouping.setToolTip(tr("รวมชื่อที่สะกดตรงกัน หรือแยกหนึ่งแถวต่อเครื่องและรหัส",
                                        "Match exact names or show one row per printer and ID"))

    def user_grouping_mode(self) -> str:
        return self._user_grouping

    def _change_user_grouping(self, _index: int) -> None:
        self._user_grouping = self.user_grouping.currentData()
        self._selected_user = None
        self._build_user_rows()
        self._render_users_table()

    def _set_public_users_visible(self, checked: bool) -> None:
        self._show_public_users = checked
        if self._selected_user and not any(
            row["key"] == self._selected_user for row in self._visible_user_rows()
        ):
            self._selected_user = None
        self._render_users_table()

    def _visible_user_rows(self):
        if not self._show_public_users:
            return self._user_rows
        return (*self._public_user_rows, *self._user_rows)

    def _update_public_user_checkbox(self) -> None:
        checkbox = self.public_user_checkbox
        checkbox.setText(tr("รวมยอดเป็น Public User", "Group as Public User"))
        hint = tr("รวมยอดของเครื่องที่ไม่มีข้อมูลแยกผู้ใช้หรือบัญชีเป็น Public User แถวเดียว",
                  "Combine usage without per-user or account data into one Public User row")
        if not self._public_user_rows:
            hint += "\n" + tr("ไม่มีเครื่องที่ต้องรวมยอดในช่วงวันที่เลือก",
                              "No printers to include in the selected period")
        checkbox.setToolTip(hint)
        checkbox.setEnabled(bool(self._public_user_rows))

    def _set_user_table_mode(self, mode: str) -> None:
        self._user_table_mode = mode
        self.user_overview_button.setChecked(mode == 'overview')
        self.user_printers_button.setChecked(mode == 'printers')
        self.user_visual_button.setChecked(mode == 'visual')
        if mode == 'visual' and not hasattr(self, 'user_visualization'):
            from ui.users_visualization import UsersVisualization
            self.user_visualization = UsersVisualization(self._users_visual_ready, self)
            self.user_visualization.detail_requested.connect(self._visual_user_details)
            self.user_visualization.export_state_changed.connect(self._update_loading_visibility)
            self._users_table_layout.addWidget(self.user_visualization, 1)
        self.users_table.setVisible(mode != 'visual')
        self.users_evidence_note.setVisible(mode != 'visual')
        if hasattr(self, 'user_visualization'):
            self.user_visualization.setVisible(mode == 'visual')
        self._render_users_table()
        self._update_loading_visibility()

    def _users_visual_ready(self) -> bool:
        return (not self._total_unverified and self._user_table_mode == 'visual'
                and self.tabs.currentIndex() == 1 and self._can_render_tab(1)
                and 1 not in self._context_rendering and not self._loading
                and 1 not in self._tab_loading and self.error_label.isHidden()
                and self._period is not None and self._period == self.current_period()
                and getattr(self, 'user_scope_current', lambda: False)())

    def _visual_user_details(self, key: str) -> None:
        if self._users_visual_ready():
            self._selected_user = key
            self._set_user_table_mode('printers')

    def _build_printers(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(12)
        self._add_period_toolbar(layout)
        charts = QGridLayout()
        trend, trend_layout = _panel("แนวโน้มการใช้งาน", "14 วันล่าสุดในช่วงรายงาน · เปรียบเทียบยอดสีและขาวดำของทุกเครื่อง")
        self.printer_trend = self._chart_view()
        trend_layout.addWidget(self.printer_trend)
        self.printer_trend_legend = FlowWidget()
        trend_layout.addWidget(self.printer_trend_legend)
        charts.addWidget(trend, 0, 0)
        mix, mix_layout = _panel(
            "พิมพ์ / ถ่ายเอกสาร / สแกน", "A4 สีเข้ม · A3 สีอ่อน"
        )
        self.printer_mix = self._chart_view()
        mix_layout.addWidget(self.printer_mix)
        self.printer_mix_legend = FlowWidget()
        mix_layout.addWidget(self.printer_mix_legend)
        charts.addWidget(mix, 0, 1)
        # Fill the shared grid row even when the legends have different heights.
        # Keep each panel's contents top-aligned so both plots start together.
        for panel in (trend, mix):
            panel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        trend_layout.addStretch(1)
        mix_layout.addStretch(1)
        self._responsive_grids.append((charts, (trend, mix), 410, 2))
        layout.addLayout(charts)
        bottom = QVBoxLayout()
        list_panel, list_layout = _panel("เครื่องพิมพ์", "ยอดรายเครื่องในช่วงที่เลือก")
        self.printers_table = _table(
            ("เครื่องพิมพ์", "สถานะ", "Print Color", "Print B&W", "Copy Color", "Copy B&W", "Scan", "รวม", "ค่าใช้จ่าย"),
            text_columns=(0, 1),
        )
        self.printers_table.setFixedHeight(240)
        self.printers_table.setWordWrap(True)
        self.printers_table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.printers_table.horizontalHeader().setStretchLastSection(False)
        list_layout.addWidget(self.printers_table)
        bottom.addWidget(list_panel)
        layout.addLayout(bottom)
        # Keep spare viewport height below the report. Otherwise the chart
        # panels' legend-alignment stretches expand and push the table down.
        layout.addStretch(1)
        return page

    def _build_usage(self) -> QWidget:
        """Show recorded usage at daily, monthly, or yearly level."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(12)
        self._add_period_toolbar(layout)
        panel = QFrame()
        panel.setObjectName("cloud_report_panel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(16, 14, 16, 14)
        panel_layout.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        heading = QLabel("Usage")
        heading.setObjectName("cloud_panel_title")
        head.addWidget(heading)
        head.addStretch()
        self.usage_waste_checkbox = VisibleCheckBox("คิดราคาตามจำนวนหน้าหลังหักกระดาษเสีย")
        self.usage_waste_checkbox.setChecked(True)
        self.usage_waste_checkbox.setAccessibleName(
            "คิดราคาตามจำนวนหน้าหลังหักกระดาษเสีย"
        )
        self.usage_waste_checkbox.setToolTip(self._waste_adjustment_help())
        self.usage_waste_checkbox.toggled.connect(self._set_waste_adjustment)
        head.addWidget(self.usage_waste_checkbox)
        panel_layout.addLayout(head)
        # แยกปุ่มเลือกช่วงเวลาเพื่อให้ชื่อปุ่มภาษาไทยแสดงครบเมื่อหน้าต่างแคบ
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addStretch()
        view_label = QLabel("มุมมอง")
        view_label.setObjectName("cloud_panel_subtitle")
        head.addWidget(view_label)
        self.usage_granularity = "M"
        self.usage_granularity_buttons: dict[str, QPushButton] = {}
        for code, tooltip in (("D", "รายวัน"), ("M", "รายเดือน"), ("Y", "รายปี")):
            button = QPushButton(tooltip)
            button.setObjectName("cloud_granularity")
            button.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            button.setCheckable(True)
            button.setToolTip(tooltip)
            button.setChecked(code == self.usage_granularity)
            button.clicked.connect(lambda checked, value=code: self._set_usage_granularity(value, checked))
            head.addWidget(button)
            self.usage_granularity_buttons[code] = button
        panel_layout.addLayout(head)
        self.usage_filter_title = QLabel(tr("เครื่องพิมพ์ที่แสดง", "Displayed printers"))
        self.usage_filter_title.setObjectName("cloud_panel_subtitle")
        self.usage_device_filter_container = QWidget()
        self.usage_device_filter_container.setMinimumWidth(0)
        self.usage_device_filter_container.installEventFilter(self)
        self.usage_device_filter_layout = FlowLayout(self.usage_device_filter_container, spacing=16)
        self.usage_device_filter_layout.addWidget(self.usage_filter_title)
        panel_layout.addWidget(self.usage_device_filter_container)
        self.usage_tabs = QTabWidget()
        self.usage_tabs.setObjectName("cloud_usage_tabs")
        self.usage_tabs.tabBar().setExpanding(False)

        all_devices_page = QWidget()
        all_devices_layout = QVBoxLayout(all_devices_page)
        all_devices_layout.setContentsMargins(0, 0, 0, 0)
        self.usage_monthly_table = UsageTable()
        self.usage_monthly_table.setColumnCount(1 + len(USAGE_METRICS))
        self.usage_monthly_table.setHorizontalHeaderLabels(
            (tr("เดือน", "Month"), *(label for _field, label, _availability in USAGE_METRICS))
        )
        self.usage_monthly_table._cloud_text_columns = frozenset((0,))
        for table in (
            self.usage_monthly_table._left,
            self.usage_monthly_table._right,
        ):
            table.setAlternatingRowColors(False)
            table.setWordWrap(False)
            table.setTextElideMode(Qt.TextElideMode.ElideNone)
            table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.usage_monthly_table.setColumnWidth(0, 108)
        for column, (_field, _label, availability) in enumerate(USAGE_METRICS, start=1):
            self.usage_monthly_table.setColumnWidth(
                column, 190 if availability == "cost" else 128
            )
        self.usage_monthly_table.setGroupedHeader(
            tr("เดือน", "Month"),
            self._usage_group_headers(),
            self._compact_usage_labels(),
        )
        self.usage_monthly_table.setGroupSeparators(
            (5, 10, 11, 12),
            color="#CBD5E1",
            width=1,
        )
        all_devices_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        all_devices_layout.addWidget(self.usage_monthly_table)
        self.usage_tabs.addTab(all_devices_page, "ทุกเครื่อง")

        per_printer_page = QWidget()
        self.usage_printer_layout = QVBoxLayout(per_printer_page)
        self.usage_printer_layout.setContentsMargins(0, 0, 0, 0)
        self.usage_printer_layout.setSpacing(10)
        self.usage_printer_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._expanded_usage_printers = set()
        self._usage_comparison_data = None
        self.usage_printer_table = PrinterUsageTable()
        self.usage_printer_table.printer_toggled.connect(self._toggle_usage_printer)
        self.usage_printer_layout.addWidget(self.usage_printer_table)
        self.usage_tabs.addTab(per_printer_page, "ตามเครื่อง")

        panel_layout.addWidget(self.usage_tabs)
        layout.addWidget(panel, 1)
        return page

    @staticmethod
    def _usage_group_headers():
        # Only these authored operation groups are translated, never device data.
        return tuple((translate_text(label), span, color) for label, span, color in USAGE_GROUPS)

    @staticmethod
    def _compact_usage_labels():
        paper = (tr('A3 สี', 'A3 Color'), tr('A3 ข/ด', 'A3 B&W'),
                 tr('A4 สี', 'A4 Color'), tr('A4 ข/ด', 'A4 B&W'), tr('อื่น ๆ', 'Other'))
        return paper * 2 + (tr('หน้า', 'Pages'), tr('หน้า', 'Pages'), tr('บาท', 'THB'))

    def _build_legacy_raw(self) -> QWidget:
        """Review absolute source values, then inspect a selected period."""

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(8)
        self._add_period_toolbar(layout)
        self.legacy_period_toolbar = layout.itemAt(0).widget()

        content = QWidget()
        content.setStyleSheet(report_styles.LEGACY_FILTER_INPUTS)
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(10, 9, 10, 9)
        content_layout.setSpacing(8)
        self.legacy_controls = QHBoxLayout()
        self.legacy_controls.setSpacing(8)
        self.legacy_view = ChevronComboBox()
        self.legacy_view.setProperty("i18n_data", True)
        self.legacy_view.setSizeAdjustPolicy(ChevronComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.legacy_view.setMinimumContentsLength(13)
        self.legacy_controls.addWidget(self.legacy_view, 0, Qt.AlignmentFlag.AlignLeft)

        self.legacy_latest = LegacyReadingsPanel()
        self.legacy_evidence = LegacyReadingsPanel(history=True)
        self.legacy_filters = QStackedWidget()
        self.legacy_filters.addWidget(self.legacy_latest.filter_bar)
        self.legacy_filters.addWidget(self.legacy_evidence.filter_bar)
        self.legacy_controls.addWidget(self.legacy_filters, 1)
        content_layout.addLayout(self.legacy_controls)

        self.legacy_pages = QStackedWidget()
        self.legacy_machine_table = self._raw_table()
        self.legacy_user_table = self._raw_table()
        self.legacy_daily_table = self._raw_table()
        for view in (self.legacy_latest, self.legacy_evidence, self.legacy_machine_table,
                     self.legacy_user_table, self.legacy_daily_table):
            self.legacy_pages.addWidget(view)
        content_layout.addWidget(self.legacy_pages, 1)
        layout.addWidget(content, 1)
        self._legacy_summary_dirty = False
        self._label_legacy_views()
        self.legacy_view.currentIndexChanged.connect(self._select_legacy_view)
        self._select_legacy_view(0)
        return page

    def _label_legacy_views(self):
        name = tr("มุมมองรายงาน", "Report view")
        self.legacy_view.setAccessibleName(name)
        self.legacy_view.setToolTip(name)
        labels = (("ค่าที่อ่านล่าสุด", "Latest readings"), ("ประวัติ Counter", "Counter history"),
                  ("สรุปรายเครื่อง", "Totals by printer"), ("สรุปรายผู้ใช้", "Totals by user"),
                  ("สรุปรายวัน", "Daily totals"))
        with QSignalBlocker(self.legacy_view):
            self.legacy_view.clear()
            self.legacy_view.addItems([tr(*label) for label in labels])
            self.legacy_view.setCurrentIndex(self.legacy_pages.currentIndex())

    def _select_legacy_view(self, index):
        self.legacy_pages.setCurrentIndex(index)
        self.legacy_period_toolbar.setVisible(index != 0)
        self.legacy_filters.setVisible(index < 2)
        if index < 2:
            self.legacy_filters.setCurrentIndex(index)
        self._render_legacy_summary()

    @staticmethod
    def _raw_table() -> QTableWidget:
        table = QTableWidget()
        table.setStyleSheet(report_styles.LEGACY_READINGS_TABLE)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setAlternatingRowColors(True)
        table.setWordWrap(False)
        table.setTextElideMode(Qt.TextElideMode.ElideRight)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(29)
        table.horizontalHeader().setMinimumSectionSize(110)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        return table

    def _add_period_toolbar(self, layout: QVBoxLayout) -> None:
        """Add synchronized start/end date fields inside a period-based tab."""
        toolbar = QFrame()
        toolbar.setObjectName("cloud_report_toolbar")
        toolbar_layout = QGridLayout(toolbar)
        toolbar_layout.setContentsMargins(12, 8, 12, 8)
        toolbar_layout.setSpacing(8)

        title = QLabel(tr('ช่วงรายงาน · สูงสุด 12 เดือน', 'Report period · up to 12 months'))
        title.setWordWrap(True)
        title.setStyleSheet(text_styles.label('#25364A', font_weight='750'))
        toolbar_layout.addWidget(title, 0, 0)

        start_label = QLabel("วันที่เริ่มต้น")
        start_label.setObjectName("cloud_period_label")
        start_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        toolbar_layout.addWidget(start_label, 0, 1)
        start_edit = self._period_date_edit("วันที่เริ่มต้นของรายงาน")
        start_label.setBuddy(start_edit)
        start_control = self._calendar_control(start_edit)
        toolbar_layout.addWidget(start_control, 0, 2)

        end_label = QLabel("วันที่สิ้นสุด")
        end_label.setObjectName("cloud_period_label")
        end_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        toolbar_layout.addWidget(end_label, 0, 3)
        end_edit = self._period_date_edit("วันที่สิ้นสุดของรายงาน")
        end_label.setBuddy(end_edit)
        end_control = self._calendar_control(end_edit)
        toolbar_layout.addWidget(end_control, 0, 4)
        freshness = QLabel("ตัวเลขทั้งหมดในแท็บนี้ใช้ช่วงเวลาเดียวกัน")
        freshness.setObjectName("cloud_subtitle")
        freshness.setWordWrap(True)
        # The date range remains visible; the explanatory note is available on hover.
        toolbar.setToolTip(freshness.text())
        freshness.hide()
        toolbar_layout.addWidget(freshness, 1, 0, 1, 7)
        toolbar_layout.setColumnStretch(6, 1)

        start_edit.dateChanged.connect(
            lambda _value, start=start_edit, end=end_edit: self._period_dates_changed(
                start, end, changed="start"
            )
        )
        end_edit.dateChanged.connect(
            lambda _value, start=start_edit, end=end_edit: self._period_dates_changed(
                start, end, changed="end"
            )
        )
        self.period_edit_pairs.append((start_edit, end_edit))
        if len(self.period_edit_pairs) == 1:
            self.period_start_edit = start_edit
            self.period_end_edit = end_edit
        self._period_toolbars.append((toolbar_layout, (title, start_label, start_control, end_label, end_control, freshness)))
        layout.addWidget(toolbar)

    @staticmethod
    def _calendar_control(editor: CalendarDateEdit) -> QWidget:
        host = QWidget()
        host.setObjectName("cloud_calendar_control")
        host.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(host)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(editor)
        button = QPushButton("📅")
        button.setObjectName("cloud_calendar_button")
        button.setProperty("uiButtonRole", "compact-icon")
        button.setFixedSize(24, 24)
        button.setAccessibleName(f"เปิดปฏิทิน {editor.accessibleName()}")
        button.setToolTip("คลิกเพื่อเลือกวันที่จากปฏิทิน")
        button.clicked.connect(editor.open_calendar)
        row.addWidget(button)
        return host

    @staticmethod
    def _period_date_edit(accessible_name: str) -> QDateEdit:
        control = CalendarDateEdit()
        control.setObjectName("cloud_period_date")
        control.setAccessibleName(accessible_name)
        control.setCalendarPopup(True)
        control.setDisplayFormat("dd/MM/yyyy")
        control.lineEdit().setReadOnly(True)
        control.setMinimumWidth(142)
        control.setMaximumWidth(156)
        calendar = control.calendarWidget()
        calendar.setGridVisible(True)
        calendar.setStyleSheet(
            report_styles.PERIOD_CALENDAR
        )
        return control

    @staticmethod
    def _chart_view() -> QChartView:
        view = QChartView()
        view.setRenderHint(QPainter.RenderHint.Antialiasing)
        view.setFixedHeight(240)
        view.setStyleSheet(report_styles.CLOUD_REPORTS_WIDGET_CHART_VIEW)
        return view


    def set_periods(
        self,
        periods: Iterable[tuple[str, str]],
        selected: tuple[str, str] | None,
    ) -> None:
        selected = selected or current_preview_period()

        # Available history must not disable historical calendar dates.
        # A selected range without records is an empty report.
        start_value = QDate.fromString(selected[0], "yyyy-MM-dd")
        end_value = QDate.fromString(selected[1], "yyyy-MM-dd")
        self._period = selected
        for start_edit, end_edit in self.period_edit_pairs:
            start_edit.blockSignals(True)
            end_edit.blockSignals(True)
            start_edit.setDate(start_value)
            end_edit.setDate(end_value)
            start_edit.blockSignals(False)
            end_edit.blockSignals(False)
        self.show_preview_period_limit(selected)

    def show_preview_period_limit(self, selected: tuple[str, str]) -> bool:
        """Keep both date editors usable, but never show old totals for a rejected range."""
        try:
            validate_preview_period(selected)
        except ReportPeriodLimitError:
            self._preview_blocked_period = selected
            self._cancel_render_tail()
            self._tab_loading.clear()
            self.error_label.hide()
            self.set_loading(False)
            start, end = map(date.fromisoformat, selected)
            self.preview_limit_label.setText(tr(
                'ช่วง {start}–{end} เกิน 12 เดือน จึงยังไม่โหลด Preview\n'
                'เลือกช่วงไม่เกิน 12 เดือนจากปีใดก็ได้ หรือ Export Excel ได้สูงสุด 5 ปีต่อไฟล์',
                'The selected period {start}–{end} exceeds 12 months. Preview has not been loaded.\n'
                'Choose up to 12 months from any year, or export up to 5 years per Excel file.'
            ).format(start=start.strftime('%d/%m/%Y'), end=end.strftime('%d/%m/%Y')))
        else:
            self._preview_blocked_period = None
        blocked = self._preview_blocked_period is not None
        self.preview_limit_panel.setVisible(blocked)
        self._update_context_visibility()
        self._update_loading_visibility()
        return not blocked

    def current_period(self) -> tuple[str, str] | None:
        if self._period is None or not self.period_edit_pairs:
            return self._period
        start_edit, end_edit = self.period_edit_pairs[0]
        return (
            start_edit.date().toString("yyyy-MM-dd"),
            end_edit.date().toString("yyyy-MM-dd"),
        )

    def _period_dates_changed(
        self,
        start_edit: QDateEdit,
        end_edit: QDateEdit,
        *,
        changed: str,
    ) -> None:
        start_value = start_edit.date()
        end_value = end_edit.date()
        if start_value > end_value:
            if changed == "start":
                end_value = start_value
            else:
                start_value = end_value

        selected = (
            start_value.toString("yyyy-MM-dd"),
            end_value.toString("yyyy-MM-dd"),
        )
        self.set_periods((), selected)
        self.period_changed.emit(selected)

    def show_unverified_total(self, message: str) -> None:
        # เมื่อโหลดครั้งแรกไม่ผ่าน ให้แสดงช่วงที่ขอแทนวันที่เริ่มต้นของ Qt
        if self._period is None:
            self.set_periods((), current_preview_period())
        self._total_unverified = True
        self._context_pending.update(range(5))
        self._context_rendering.clear()
        self._cancel_render_tail()
        self._update_context_visibility()
        self.show_error(message)
        self._set_loading_message('รอข้อมูลมิเตอร์', 'Waiting for meter data')

    def show_error(self, message: str) -> None:
        self._cancel_render_tail()
        self._tab_loading.clear()
        self.set_loading(False)
        self.error_label.setText(message)
        self.error_label.show()
        self._set_loading_message("โหลดรายงานไม่สำเร็จ", "Report loading failed")
        if self._staged and self.has_data:
            self._set_loading_message("โหลดไม่สำเร็จ · แสดงข้อมูลเดิม", "Load failed · Previous data shown")
        self._update_loading_visibility()
        if self._staged:
            return
        for card in self.overview_kpis.values():
            card.set_metric("—", "")

    def set_data(
        self,
        *,
        records: Iterable,
        daily_records: Iterable,
        usage_daily_records: Iterable | None = None,
        chart_daily_records: Iterable | None = None,
        monthly_records: Iterable | None = None,
        subjects: Iterable,
        devices: Iterable,
        legacy_history: Iterable | None = None,
        raw_counter_records: Iterable | None = None,
        category_costs: Iterable = (),
        category_costs_gross: Iterable = (),
        period: tuple[str, str] | None,
        last_sync_at: str | None,
        usage_meter_baselines: Iterable | None = None,
        tab_index: int | None = None,
        prepared_models=None,
        snapshot_token=None,
    ) -> bool:
        if period is not None:
            validate_preview_period(period)
            if self._period != period or self._preview_blocked_period is not None:
                self.set_periods((), period)
        if tab_index is not None and tab_index not in range(5):
            raise ValueError("Report tab index must be between 0 and 4")
        self._total_unverified = False
        self._data_tab = tab_index
        self._prepared_models = prepared_models or {}
        self._snapshot_token = (snapshot_token, get_language(), self.include_waste_adjustment()) if snapshot_token is not None else None
        loaded_index = self.tabs.currentIndex() if tab_index is None else tab_index
        if loaded_index in self._context_pending:
            self._context_rendering.add(loaded_index)
        self._context_pending.discard(loaded_index)
        self._update_context_visibility()
        self._loaded_tabs.add(loaded_index)
        self._tab_loading.discard(loaded_index)
        self.error_label.hide()
        self._has_data = True
        self.set_loading(False)
        self._records = tuple(records)
        self._daily_records = tuple(daily_records)
        self._usage_daily_records = (
            tuple(usage_daily_records) if usage_daily_records is not None else self._daily_records
        )
        self._chart_daily_records = tuple(chart_daily_records) if chart_daily_records is not None else self._usage_daily_records
        self._selected_chart_days = tuple(r for r in self._chart_daily_records
            if period is None or (str(r.period_start) <= period[1] and str(r.period_end) >= period[0]))
        self._monthly_records = tuple(monthly_records) if monthly_records is not None else self._records
        self._subjects = tuple(subjects)
        self._devices = tuple(devices)
        self._legacy_history = tuple(legacy_history or ())
        self._raw_counter_records = tuple(raw_counter_records or ())
        self._category_costs = tuple(category_costs)
        self._category_costs_gross = tuple(category_costs_gross)
        self._usage_meter_baselines = tuple(usage_meter_baselines or ())
        self._legacy_usage_records = (
            build_legacy_usage_intervals(self._legacy_history) if not self._staged or tab_index in (None, 3) else ()
        )
        self._period = period
        self._last_sync_at = last_sync_at
        self._sync_usage_device_filters()
        self.updated_label.setText(
            f'{tr("ข้อมูลล่าสุด", "Last update")} {format_report_timestamp(last_sync_at)}'
            if last_sync_at else tr("ยังไม่มีเวลาซิงก์ล่าสุด", "No last sync yet")
        )
        self._data_revision += 1
        if self._snapshot_token is not None and self._rendered_tokens.get(loaded_index) == self._snapshot_token:
            if loaded_index in (0, 1):
                self._build_user_rows()
            if loaded_index in (0, 2):
                self._build_printer_rows()
            self._finish_context_render(loaded_index)
            return False
        if not self._staged:
            self._build_user_rows()
            self._build_printer_rows()
        self._render_selected_tab(self.tabs.currentIndex())
        if self._pending_render_tail is None:
            self._finish_context_render(loaded_index)
        return True

    def _finish_context_render(self, index: int) -> None:
        self._context_rendering.discard(index)
        self._update_context_visibility()
        self._update_loading_visibility()

    def _render_selected_tab(self, index: int) -> None:
        self._cancel_render_tail()
        if not 0 <= index < 5:
            return
        self.ensure_tab(index)
        self._update_loading_visibility()
        if self._preview_blocked_period is not None:
            return
        if self._staged and not self._can_render_tab(index):
            return
        if self._staged:
            if index in (0, 1) and self._row_revisions["users"] != self._data_revision:
                self._build_user_rows()
                self._row_revisions["users"] = self._data_revision
            if index in (0, 2) and self._row_revisions["printers"] != self._data_revision:
                self._build_printer_rows()
                self._row_revisions["printers"] = self._data_revision
        renderers = (
            self._render_overview,
            self._render_users,
            self._render_printers,
            self._render_usage,
            self._render_legacy_raw,
        )
        if 0 <= index < len(renderers):
            renderers[index]()
            if self._pending_render_tail is None and self._snapshot_token is not None:
                self._rendered_tokens[index] = self._snapshot_token
            self._layout_timer.start(0)

    def _cancel_render_tail(self) -> None:
        self._render_generation += 1
        self._pending_render_tail = None
        self._render_tail_timer.stop()

    def _schedule_render_tail(self, index: int, tables, charts=None) -> None:
        if not self._staged:
            tables()
            if charts is not None:
                charts()
            return
        self._cancel_render_tail()
        self._pending_render_tail = (
            self._data_revision, self._render_generation, index, tables, charts,
        )
        self._update_loading_visibility()
        self._set_loading_message("กำลังเตรียมตาราง…", "Preparing tables…")
        self._render_tail_timer.start(0)

    def _run_render_tail(self) -> None:
        pending = self._pending_render_tail
        self._pending_render_tail = None
        if pending is None:
            return
        revision, generation, index, tables, charts = pending
        if (revision != self._data_revision or generation != self._render_generation
                or index != self.tabs.currentIndex() or not self._can_render_tab(index)):
            return
        if tables is not None:
            tables()
            if revision != self._data_revision or generation != self._render_generation:
                return
            if charts is not None:
                # Let completed tables paint before chart construction.
                self._pending_render_tail = (revision, generation, index, None, charts)
                self._set_loading_message("กำลังวาดกราฟ…", "Drawing charts…")
                self._render_tail_timer.start(0)
                return
        elif charts is not None:
            charts()
        if self._snapshot_token is not None:
            self._rendered_tokens[index] = self._snapshot_token
        self._finish_context_render(index)
        self._layout_timer.start(0)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._cancel_render_tail()
        super().closeEvent(event)

    def _sync_usage_device_filters(self) -> None:
        if not hasattr(self, "usage_device_filter_layout") or (self._staged and not self._can_render_tab(3)):
            return
        devices_by_slot = {int(device.slot): device for device in self._devices}
        records_by_slot = {
            int(getattr(record, "device_slot", 0)): record
            for record in (
                *self._monthly_records,
                *self._usage_daily_records,
                *self._legacy_usage_records,
            )
        }
        slots = tuple(
            sorted(
                set(devices_by_slot)
                | {int(getattr(record, "device_slot", 0)) for record in self._monthly_records}
                | {int(getattr(record, "device_slot", 0)) for record in self._usage_daily_records}
                | {int(getattr(record, "device_slot", 0)) for record in self._legacy_usage_records}
                | {int(getattr(record, "device_slot", 0)) for record in self._usage_meter_baselines}
            )
        )
        for slot in slots:
            label = self._slot_label(slot, devices_by_slot, records_by_slot.get(slot))
            checkbox = self.usage_device_filters.get(slot)
            if checkbox is None:
                checkbox = VisibleCheckBox(label)
                checkbox.setProperty("i18n_data", True)
                checkbox.setAccessibleName(tr("แสดงข้อมูล ", "Show data ") + label)
                checkbox.setChecked(True)
                checkbox.toggled.connect(
                    lambda checked, selected_slot=slot: self._set_usage_slot_selected(
                        selected_slot, checked
                    )
                )
                self.usage_device_filters[slot] = checkbox
                self._usage_selected_slots.add(slot)
                checkbox.setParent(self.usage_device_filter_container)
                checkbox.show()
            else:
                checkbox.setText(label)
                checkbox.show()
        for slot, checkbox in self.usage_device_filters.items():
            if slot not in slots:
                checkbox.hide()
                self._usage_selected_slots.discard(slot)
        self._usage_filter_slots = slots
        self._layout_usage_device_filters()

    def _layout_usage_device_filters(self):
        if not hasattr(self, 'usage_device_filter_container'):
            return
        boxes = tuple(self.usage_device_filters[slot] for slot in getattr(self, '_usage_filter_slots', ()))
        flow = self.usage_device_filter_layout
        current = tuple(flow.itemAt(i).widget() for i in range(flow.count()))
        if current != (self.usage_filter_title, *boxes):
            while flow.count():
                flow.takeAt(0)
            for widget in (self.usage_filter_title, *boxes):
                flow.addWidget(widget)
        flow.invalidate()

    def _set_usage_slot_selected(self, slot: int, checked: bool) -> None:
        if checked:
            self._usage_selected_slots.add(slot)
        else:
            self._usage_selected_slots.discard(slot)
        self._render_usage()


    @staticmethod
    def _configure_raw_table(
        table: QTableWidget,
        headers: tuple[str, ...],
        rows: tuple[tuple[str, ...], ...],
        *,
        empty: str,
        text_columns: tuple[int, ...] = (0,),
        stretch_counter: bool = False,
    ) -> None:
        table.clearSpans()
        table.clear()
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setRowCount(max(1, len(rows)))
        header = table.horizontalHeader()
        if headers:
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            for column, title in enumerate(headers):
                table.horizontalHeaderItem(column).setToolTip(title)
            for column in range(1, len(headers)):
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
                table.setColumnWidth(column, 216 if stretch_counter else 245)
            if stretch_counter and len(headers) > 1:
                header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        if not rows:
            if headers:
                if len(headers) > 1:
                    table.setSpan(0, 0, 1, len(headers))
                item = QTableWidgetItem(empty)
                item.setData(ITEM_TRANSLATABLE_ROLE, True)
                item.setToolTip(translate_text(empty))
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                table.setItem(0, 0, item)
                apply_language(table)
            return
        for row_no, row in enumerate(rows):
            for column, value in enumerate(row):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                item.setTextAlignment(
                    (
                        Qt.AlignmentFlag.AlignLeft
                        if column in text_columns
                        else Qt.AlignmentFlag.AlignRight
                    )
                    | Qt.AlignmentFlag.AlignVCenter
                )
                table.setItem(row_no, column, item)

    def _render_legacy_raw(self) -> None:
        if self._staged and not self._can_render_tab(4):
            return
        latest = self._prepared_models.get("legacy_latest", LatestReadings())
        self.legacy_latest.set_readings(latest.values, self._devices, failed_sources=latest.failed_sources)
        self.legacy_evidence.set_readings(self._raw_counter_records, self._devices, message=self._legacy_history_message())
        self._legacy_summary_dirty = True
        self._render_legacy_summary()

    def _legacy_history_message(self) -> str:
        if self._prepared_models.get("legacy_unverified"):
            return tr("ข้อมูลช่วงนี้มีแหล่งที่ขัดกัน กรุณาเลือกช่วงอื่นเพื่อดูประวัติ",
                      "Sources conflict in this period. Choose another period to review history.")
        return ""

    def _render_legacy_summary(self) -> None:
        if not self._legacy_summary_dirty or self.legacy_pages.currentIndex() < 2:
            return
        self._legacy_summary_dirty = False
        history_message = self._legacy_history_message()
        models = self._prepared_models.get("legacy_raw")
        if models is None:
            models = build_legacy_raw_tables(self._raw_counter_records, self._devices)
        def display(value):
            if value is None:
                return "—"
            if isinstance(value, RawCell):
                if value.account_windows:
                    from services.roaming_report import window_label
                    return window_label(value.account_windows, english=get_language() == ENGLISH)
                suffix = " · " + tr("ข้อมูลมิเตอร์ไม่ครบ", "Incomplete meter data") if value.needs_review else ""
                return _number(value.total) + suffix
            return value
        for table, model, empty, text_columns in zip(
            (self.legacy_machine_table, self.legacy_user_table, self.legacy_daily_table), models,
            ("ยังไม่มี Raw Counter ในช่วงวันที่เลือก", "ยังไม่มี Raw Counter แยกผู้ใช้ / Account ในช่วงวันที่เลือก", "ยังไม่มี Raw Counter รายวันในช่วงวันที่เลือก"),
            ((0, 1), (0,), (0,)), strict=True,
        ):
            self._configure_raw_table(table, model.headers,
                tuple(tuple(display(value) for value in row) for row in model.rows),
                empty=history_message or empty, text_columns=text_columns,
                stretch_counter=table is self.legacy_machine_table)

    def _build_user_rows(self) -> None:
        net = self.include_waste_adjustment()
        separate = self._user_grouping == "device" and self.tabs.currentIndex() == 1
        base = "users_device" if separate and "users_device" in self._prepared_models else "users"
        prepared = self._prepared_models.get(base if net else base + "_gross")
        if not net and prepared is None and "users" in self._prepared_models:
            # Older prepared payloads have no gross proof. Retain observed
            # identities/pages, but do not relabel their net money as gross.
            prepared = tuple(dict(row, by_slot={slot: dict(values, cost=0.0,
                cost_available=values['total'] == 0 and values['cost_available'])
                for slot, values in row['by_slot'].items()})
                for row in self._prepared_models["users"])
        costs = getattr(self, "_category_costs" if net else "_category_costs_gross", ())
        if prepared is None:
            from services.report_subject_names import build_subject_name_index
            names = build_subject_name_index(self._subjects, self._raw_counter_records)
            prepared = build_user_rows(self._subjects, self._raw_counter_records, category_costs=costs,
                                       name_index=names.by_printer() if separate else names)
        self._user_rows = list(prepared)
        public_rows = self._prepared_models.get("public_users")
        if public_rows is None:
            # A prepared user model may arrive without its source subjects.
            # Its printer totals still establish attribution for this period.
            attributed_slots = {slot for row in self._user_rows for slot in row["by_slot"]} if not self._subjects else set()
            selected_days = tuple(record for record in self._daily_records if self._period is None or
                                  self._period[0] <= record.period_start.isoformat() <= self._period[1])
            selected_days = tuple(record for record in selected_days if record.device_slot not in attributed_slots)
            public_rows = build_public_user_rows(selected_days, self._devices, subjects=self._subjects)
        self._public_user_rows = tuple(public_rows)
        if self._selected_user and not any(row["key"] == self._selected_user for row in self._visible_user_rows()):
            self._selected_user = None

    def _build_printer_rows(self) -> None:
        prepared = self._prepared_models.get("printers")
        if prepared is None:
            prepared = build_printer_rows(self._records, self._devices)
        field = self._cost_field()
        self._printer_rows = [dict(row, cost=row[field]) for row in prepared]

    def _render_overview_totals(self, records) -> None:
        recorded = any(record.day_count for record in records)
        provisional = [record for record in records if record.provisional_days]
        usage_incomplete = any(record.held_days or record.incomplete_days for record in records)
        partial = tr("ยอดบางส่วน · ข้อมูลไม่ครบ", "Partial total · Incomplete data")
        pending = tr("ข้อมูลไม่ครบ", "Incomplete data")
        pages = sum(row["total"] for row in self._printer_rows)
        usage_available = recorded or bool(provisional)
        usage_detail = tr("ช่วงรายงานที่เลือก", "Selected period")
        if usage_incomplete:
            usage_detail = partial if usage_available else pending
        self.overview_kpis["total_usage"].set_metric(
            _number(pages) if usage_available else "—", usage_detail,
        )

        field = self._cost_field()
        recorded_cost = sum(getattr(record, field) for record in records)
        estimated_cost = sum(getattr(record, f"provisional_{field}") for record in provisional)
        # An aggregate can contain priced estimates as well as days with no price.
        priced_estimates = bool(estimated_cost) or any(record.provisional_cost_available for record in provisional)
        details = []
        if recorded:
            details.append(f"{tr('บันทึกแล้ว', 'Recorded')} ฿{_money(recorded_cost)}")
        if priced_estimates:
            details.append(f"{tr('ประมาณการ', 'Estimated')} ฿{_money(estimated_cost)}")
        if usage_incomplete or any(not record.provisional_cost_available for record in provisional):
            details.append(tr("ยอดไม่ครบ", "Partial total") if details else pending)
        self.overview_kpis["total_cost"].set_metric(
            f"฿{_money(recorded_cost + estimated_cost)}" if recorded or priced_estimates else "—",
            " · ".join(details),
        )

    def _render_overview(self) -> None:
        if self._staged and not self._can_render_tab(0):
            return
        records = self._records
        print_available = any(bool(getattr(record, "print_available", False)) for record in records)
        copy_available = any(bool(getattr(record, "copy_available", False)) for record in records)

        def counter_total(name: str) -> float:
            return sum(_combined(record, name) for record in records)

        def a3_a4_detail(a3_name: str, a4_name: str) -> str:
            return f"A3 {_number(counter_total(a3_name))}  |  A4 {_number(counter_total(a4_name))}"

        self.overview_kpis["color_print"].set_metric(
            _number(counter_total("print_color")),
            a3_a4_detail("print_a3_color", "print_a4_color"),
            available=print_available,
        )
        self.overview_kpis["bw_print"].set_metric(
            _number(counter_total("print_bw")),
            a3_a4_detail("print_a3_bw", "print_a4_bw"),
            available=print_available,
        )
        self.overview_kpis["color_copy"].set_metric(
            _number(counter_total("copy_color")),
            a3_a4_detail("copy_a3_color", "copy_a4_color"),
            available=copy_available,
        )
        self.overview_kpis["bw_copy"].set_metric(
            _number(counter_total("copy_bw")),
            a3_a4_detail("copy_a3_bw", "copy_a4_bw"),
            available=copy_available,
        )
        if records:
            self._render_overview_totals(records)
        else:
            for card in self.overview_kpis.values():
                card.set_metric("—", tr("ไม่มีข้อมูลในช่วงนี้ · ลองเปลี่ยนวันที่", "No data in this period. Try another date."))
        self._schedule_render_tail(0, self._render_overview_tables, self._render_overview_charts)

    def _render_overview_tables(self) -> None:
        from services.roaming_report import verified_zero, window_label

        def usage_label(row):
            windows = row.get("account_windows")
            if not windows:
                return _number(row["usage"])
            if not row["usage"] and not verified_zero(windows):
                return window_label(windows, english=get_language() == ENGLISH)
            return _number(row["usage"]) + tr(" · ข้อมูลไม่ครบ", " · Incomplete")

        self._fill_table(
            self.overview_users,
            [
                (row["name"], " / ".join(reported_subject_ids(s[3] for s in row.get("source_accounts", ()))) or "—",
                 "User" if row["type"] == "user" else "Account Track", usage_label(row))
                for row in self._user_rows[:10]
            ],
            empty="ยังไม่มีข้อมูล User / Account ในช่วงนี้",
        )
        self._fill_table(
            self.overview_printers,
            [
                (
                    row["name"],
                    _number(row["print"]) if row["print_available"] else "—",
                    _number(row["copy"]) if row["copy_available"] else "—",
                    _number(row["scan"]),
                    _number(row["total"]),
                )
                for row in self._printer_rows[:10]
            ],
            empty="ยังไม่มีข้อมูลเครื่องพิมพ์ในช่วงนี้",
        )

    def _render_overview_charts(self) -> None:
        replace_chart(self.overview_mix, self._paper_mix_chart())
        replace_chart(self.overview_trend, self._timeline_chart(None))
        self._set_legend(self.overview_trend_legend, self._paper_legend_entries())
        self._set_legend(self.overview_mix_legend, self._paper_legend_entries(scan=True))
        # Staged pages are localised before the chart pass. Legend labels
        # carry formatted data and require no second traversal of every tab.
        if not self._staged:
            apply_language(self)

    @staticmethod
    def _set_legend(host, entries):
        flow = host.layout()
        while flow.count():
            item = flow.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        for text in entries:
            label = FlowLabel(text)
            label.setObjectName('cloud_chart_legend')
            label.setProperty('i18n_data', True)
            label.setWordWrap(True)
            label.setMinimumWidth(0)
            flow.addWidget(label)
        host.updateGeometry()
        host.refresh_height()
        host.setVisible(bool(entries))

    @staticmethod
    def _paper_legend_entries(*, scan=False):
        return paper_legend_entries(scan=scan)

    def _paper_mix_chart(self):
        model = self._prepared_models.get('charts', {}).get('paper_mix')
        if model is None:
            model = build_paper_mix(self._records)
        return render_chart(model)

    def _render_users(self) -> None:
        if self._staged and not self._can_render_tab(1):
            return
        self._schedule_render_tail(1, self._render_users_table)

    def refresh_synced_print(self) -> None:
        self._rendered_tokens.pop(1, None)
        if self.isVisible() and self.tabs.currentIndex() == 1:
            self._render_users()

    def _users_evidence_text(self) -> str:
        cost = (tr('ค่าใช้จ่ายสุทธิ (บาท)', 'Net cost (THB)') if self.include_waste_adjustment()
                else tr('ค่าใช้จ่ายก่อนหักกระดาษเสีย (บาท)', 'Cost before waste adjustment (THB)'))
        notes = [
            tr('หน้าใช้งาน ไม่ใช่หน้าคิดเงิน', 'Usage pages, not billable pages') + ' · ' + cost,
            tr('ค่าใช้จ่ายจัดสรรตามยอดรายวัน · 0 = ยอดเป็นศูนย์ · — = ข้อมูลไม่พอ · ⚠ = ข้อมูลช่วงนี้ยังไม่ครบ',
               'Costs are allocated from daily usage · 0 = zero · — = insufficient data · ⚠ = incomplete period'),
        ]
        if getattr(self, "_shows_print_total", False) and self._user_table_mode == "overview":
            notes[0] += tr(" · Total = Print สะสม ณ รอบที่อ่าน · รวม = หน้าที่ใช้ในช่วงที่เลือก",
                           " · Total = cumulative Print at the reading · Period total = pages used in the selected dates")
        if any(row.get("gap_intervals") for row in self._user_rows):
            notes.append(tr("ยอดช่วงขาดการอ่านไม่รวมในยอดรายวัน ดูจำนวนและช่วงเวลาที่ชื่อบัญชี",
                            "Reading-gap usage is excluded from daily usage. See the account name for the amount and interval."))
        if self._show_public_users and self._public_user_rows:
            names = sorted({name for row in self._public_user_rows for name in row.get("source_names", ())})
            if names:
                notes.append(tr("Public User รวมยอดที่แยกบัญชีไม่ได้จาก ", "Public User includes unattributed usage from ") + ", ".join(names))
        if self._period is not None:
            slots_with_history = {record.device_slot for record in self._subjects}
            missing = [device.name for device in self._devices
                       if device.enabled and device.slot not in slots_with_history]
            if missing:
                notes.append(tr('ยังไม่มีประวัติรายผู้ใช้/บัญชีในช่วงนี้', 'No user/account history in this period')
                             + ' · ' + ', '.join(missing))
        return '\n'.join(notes)

    def _annotate_user_quantity(self, item, row) -> None:
        # This is an explicit canonical evidence flag, never inferred from a
        # zero count, a missing account, its name or a current device setting.
        if row.get('quantity_verified') is False and not row.get('virtual'):
            warning = tr('ข้อมูลของบัญชีนี้ยังไม่ครบตลอดช่วงที่เลือก จำนวนหน้าที่แสดงเป็นยอดที่อ่านได้ '
                         'ยังยืนยันยอดรวมทั้งช่วงไม่ได้',
                         'This account has incomplete evidence for the selected period. Page counts show '
                         'observed usage; the full-period total is not verified.')
            if row.get("review_intervals"):
                warning += "\n" + "\n".join(row["review_intervals"])
            for start, end, pages, serial in sorted(row.get("gap_intervals", ())):
                warning += "\n" + tr("ยอดช่วงขาดการอ่าน", "Usage during reading gap") + (
                    f": {_number(pages)} · {format_report_timestamp(start)}–{format_report_timestamp(end)}"
                    + (f" · {serial}" if serial else ""))
            item.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxWarning))
            item.setToolTip(item.text() + '\n' + warning)
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, warning)

    def _render_users_table(self) -> None:
        self._update_public_user_checkbox()
        user_rows = self._visible_user_rows()
        self.user_recovery_button.setVisible(not user_rows)
        if self._user_table_mode == 'visual':
            self.users_evidence_note.setText(self._users_evidence_text())
            from services.users_visualization import account_snapshot
            if self._period is not None:
                self.user_visualization.set_snapshot(account_snapshot(user_rows, self._period))
            self.user_visualization.set_available(self._users_visual_ready())
            return
        slots = tuple(
            sorted(
                {int(device.slot) for device in self._devices}
                | {
                    int(slot)
                    for row in user_rows
                    for slot in row["by_slot"]
                }
            )
        )
        devices_by_slot = {int(device.slot): device for device in self._devices}
        table = self.users_table
        vertical = table._vsb.value()
        horizontal = table._right.horizontalScrollBar().value()
        top_row = table._left.rowAt(0)
        top_item = table.item(top_row, 0) if top_row >= 0 else None
        top_key = top_item.data(Qt.ItemDataRole.UserRole) if top_item is not None else None
        top_offset = table._left.rowViewportPosition(top_row) if top_key is not None else 0
        overview = self._user_table_mode == 'overview'
        groups = (("all", tr("ทุกเครื่อง", "All printers"), "all" in self._expanded_user_printers),) if overview else tuple(
            (f'slot:{slot}', self._slot_label(slot, devices_by_slot),
             f'slot:{slot}' in self._expanded_user_printers) for slot in slots)
        detail_fields = tuple(field for field, _, _ in USAGE_METRICS)
        detail_labels = self._compact_usage_labels()
        blockers = [QSignalBlocker(target) for target in (table, table._left, table._right)]
        kinds = {row["type"] for row in user_rows if not row.get("virtual")}
        id_heading = ("User ID" if kinds == {"user"} else "Account ID" if kinds and kinds <= {"account", "track"}
                      else "User ID / Account ID")
        from services.report_account_print import print_columns
        by_device = self._user_grouping == "device"
        table._has_source_column = by_device
        columns = self._prepared_models.get("account_print_columns_device" if by_device else "account_print_columns")
        if columns is None and by_device:
            columns = self._prepared_models.get("account_print_columns")
        if columns is None:
            columns = print_columns(self._devices, user_rows, self._period)
        self._shows_print_total = bool(columns) and overview
        self.users_evidence_note.setText(self._users_evidence_text())
        if columns and not kinds:
            id_heading = "Account ID"
        elif columns and kinds == {"user"}:
            id_heading = "User ID / Account ID"
        print_label = tr("Print สะสม", "Cumulative Print")
        labels = [id_heading]
        if by_device:
            labels.append(tr("เครื่องพิมพ์", "Printer"))
        print_start = len(labels) + 1
        if columns:
            if overview:
                labels.append(TOTAL_CUMULATIVE_PRINT)
            else:
                labels.extend(f"{col.printer}\n{print_label}" for col in columns)
        table.set_printers('User / Account', groups, detail_labels, include_total=True, leading_labels=labels)
        self._localize_matrix_headers(table, "User / Account", include_total=True)
        if overview and columns:
            sources = [f"{col.printer} · {format_report_timestamp(col.observed_at)}" for col in columns]
            table.groupedHeaderItem(0, print_start).setToolTip("\n".join([
                tr("รวมยอด Print สะสมของบัญชีที่จับคู่ได้จากผลอ่านด้านล่าง ดูยอดแยกเครื่องและรายการที่ยังจับคู่ไม่ได้ในมุมมองรายเครื่อง",
                   "Cumulative Print total for accounts matched in the readings below. See By printer for individual readings and unmatched entries."),
                *sources,
            ]))
        else:
            for index, col in enumerate(columns, start=print_start):
                table.groupedHeaderItem(0, index).setToolTip(
                    tr("ยอดสะสมที่เครื่องรายงานเมื่อ ", "Cumulative counter observed ") + format_report_timestamp(col.observed_at))
        rows = []
        for row in user_rows:
            ids = reported_subject_ids(s[3] for s in row.get("source_accounts", ()))
            values = [row["name"], " / ".join(ids) or "—"]
            if by_device:
                sources = sorted({s[:2] for s in row.get("source_accounts", ())})
                values.append(" / ".join(
                    self._slot_label(slot, devices_by_slot) if identity == f"slot:{slot}"
                    or identity == f"serial:{getattr(devices_by_slot.get(slot), 'serial', '')}" else identity
                    for slot, identity in sources) or "—")
            print_counts = [col.by_key.get(row["key"]) for col in columns]
            if overview:
                if columns:
                    known_counts = [count for count in print_counts if count is not None]
                    values.append(_number(sum(known_counts)) if known_counts else "—")
                members = tuple(row['by_slot'].values())
                combined = {field: sum(member.get(field, 0.0) for member in members) for field in detail_fields}
                for flag in ('print_available', 'copy_available', 'scan_available', 'cost_available'):
                    combined[flag] = bool(members) and all(member.get(flag, False) for member in members)
                combined['available_fields'] = set.intersection(*(set(member.get('available_fields', ())) for member in members)) if members else set()
                displayed = (combined,)
            else:
                values.extend(_number(count) if count is not None else "—" for count in print_counts)
                displayed = tuple(row['by_slot'].get(slot, {}) for slot in slots)
            for (_, _, expanded), slot_row in zip(groups, displayed, strict=True):
                fields = detail_fields if expanded else ('print', 'copy', 'scan', 'total', 'cost')
                windows = (row if overview else slot_row).get('account_windows')
                if windows:
                    from services.roaming_report import window_label
                    # แสดงช่วงในช่องรวมเท่านั้น ไม่ใส่ยอดแยกประเภทหรือราคาที่หลักฐานยังไม่ครบ
                    usage = row["usage"] if overview else slot_row["total"]
                    label = _number(usage) if usage else window_label(windows, english=get_language() == ENGLISH)
                    values.extend(label if field == 'total' else '—' for field in fields)
                    continue
                for field in fields:
                    available = bool(slot_row)
                    if field in ('print', 'copy', 'scan', 'cost'):
                        available = bool(slot_row.get(field + '_available'))
                    elif field.startswith(('print_', 'copy_')):
                        available = field in slot_row.get('available_fields', ())
                    if field in ('print', 'copy'):
                        count = sum(slot_row.get(f'{field}_{paper}_{color}', 0.0)
                                    for paper in ('a3', 'a4') for color in ('color', 'bw'))
                        count += slot_row.get(f'{field}_other', 0.0)
                    else:
                        count = slot_row.get(field, 0.0)
                    values.append(self._usage_value_text(field, float(count), available=available))
            rows.append(tuple(values))
        if not overview:
            # Keep unmatched observations tied to the printer that reported them.
            for index, col in enumerate(columns, start=print_start):
                for name, sid, count in col.unmatched:
                    values = [name or "—", sid or "—"] + ["—"] * (table.columnCount() - 2)
                    if by_device:
                        values[2] = col.printer
                    values[index] = _number(count)
                    rows.append(tuple(values))
        table.setRowCount(0)
        cost_columns = {start + count - 1 for start, count in table.printer_columns.values()}
        self._fill_table(
            table, rows, empty="ยังไม่มีข้อมูล User / Account ในช่วงนี้",
            centered_columns=frozenset(range(1, table.columnCount())) - cost_columns,
        )
        for index, row in enumerate(user_rows):
            table.item(index, 0).setData(Qt.ItemDataRole.UserRole, row["key"])
            name_tip = table.item(index, 0).text()
            if row.get('type') == 'public':
                name_tip += "\n" + tr("รวมทุกเครื่องที่ไม่มีข้อมูลแยกผู้ใช้ในช่วงนี้ · ดูยอดแต่ละเครื่องในมุมมองรายเครื่อง",
                                      "Combined usage without per-user data · See each printer's totals in the By printer view")
            table.item(index, 0).setToolTip(name_tip)
            self._annotate_user_quantity(table.item(index, 0), row)
            for column in cost_columns:
                cell = table.item(index, column)
                cell.setToolTip(tr('ยอดรวมของเครื่องไม่มีหลักฐานระบุบัญชี จึงแสดงค่าใช้จ่ายในมุมมองรายเครื่อง',
                    'These printer totals have no account attribution. See printer usage for their cost.') if row.get('virtual') else
                    tr('ข้อมูลยอดแยกประเภทหรือค่าใช้จ่ายรายวันไม่ครบ จึงยังคำนวณค่าใช้จ่ายรวมของผู้ใช้นี้ไม่ได้',
                    'Incomplete category usage or daily cost evidence; a complete user cost cannot be calculated.') if cell.text() == '—' else
                    tr('ค่าใช้จ่ายจัดสรรจากสัดส่วนการใช้ A3/A4 สี/ขาวดำของแต่ละเครื่องในแต่ละวัน ไม่ใช่ใบแจ้งหนี้',
                       'Allocated from daily A3/A4 color and B&W usage per printer; not an invoice.'))
            if row['key'] == self._selected_user:
                table.setCurrentCell(index, 0)
            if row['key'] == top_key:
                vertical = table.verticalHeader().sectionPosition(index) - top_offset
        table.fit_columns()
        # Restoring the selection may scroll to an account outside the viewport.
        # Restore the row being read, including its offset, after fitting the columns.
        table._refresh_viewport_alignment()
        table._vsb.setValue(vertical)
        table._right.horizontalScrollBar().setValue(horizontal)
        del blockers
        self.user_recovery_button.setVisible(not rows)
        apply_language(self)

    def _toggle_user_printer(self, identity: str) -> None:
        if identity in self._expanded_user_printers:
            self._expanded_user_printers.remove(identity)
        else:
            self._expanded_user_printers.add(identity)
        self._render_users_table()
        button = self.users_table.toggle_buttons.get(identity)
        if button is not None:
            button.setFocus(Qt.FocusReason.OtherFocusReason)

    def _render_printers(self) -> None:
        if self._staged and not self._can_render_tab(2):
            return
        self._schedule_render_tail(2, self._render_printers_tables, self._render_printers_charts)

    def _render_printers_tables(self) -> None:
        rows = self._printer_rows
        classified = self._printer_classified_totals()
        table_rows = []
        row_details = []
        for row in rows:
            device = row["device"]
            serial = str(getattr(device, "serial", "") or "").strip()
            current_key = f"serial:{serial}" if serial else f"slot:{row['slot']}"
            current = row["key"].casefold() == current_key.casefold() or row["key"] == f"slot:{row['slot']}"
            last_error = getattr(device, "last_error", "") if current else ""
            identity_warning = serial_warning(last_error)
            warning = identity_warning or web_warning(web_error_code(last_error))
            if not current:
                status = tr("เครื่องเดิม · ข้อมูลไม่ครบ", "Previous printer · Incomplete") if row["review"] else tr("เครื่องเดิม", "Previous printer")
            else:
                status = tr("ข้อมูลไม่ครบ", "Incomplete") if row["review"] else (
                    "Online" if str(getattr(device, "connection_status", "")).casefold() == "online" else "ค่าล่าสุด"
                )
            if identity_warning:
                status += tr("\nตรวจ Serial", "\nCheck serial")
            elif warning:
                status += tr("\nตรวจ Web", "\nCheck Web")
            table_rows.append(
                (
                    row["name"],
                    status,
                    *(_number(classified[row['key']][index])
                      if row[f'{operation}_available'] else '—'
                      for index, operation in enumerate(('print', 'print', 'copy', 'copy'))),
                    _number(row["scan"]),
                    _number(row["total"]),
                    _money(row["cost"]) if row.get('cost_available', True) else '—',
                )
            )
            row_details.append((row['key'], row['slot'], row['name'], warning))
        # Usage records are not the device roster: a newly configured printer
        # can have a successful meter reading but no report interval yet.
        # Keep it visible without inventing zero usage or adding to chart totals.
        for device in sorted(self._devices, key=lambda item: int(item.slot)):
            if not getattr(device, 'enabled', True):
                continue
            slot = int(device.slot)
            serial = str(getattr(device, 'serial', '') or '').strip()
            key = f'serial:{serial}' if serial else f'slot:{slot}'
            if any(row['key'].casefold() == key.casefold()
                   or (row['slot'] == slot and (not serial or row['key'] == f'slot:{slot}'))
                   for row in rows):
                continue
            detail = tr(
                'ไม่พบรายการยอดใช้งานของเครื่องนี้ในช่วงวันที่เลือก · — หมายถึงยังไม่มีข้อมูลสำหรับรายงาน ไม่ใช่ยอด 0',
                'No usage entries for this printer in the selected period. — means report data is unavailable, not zero usage.')
            detail += '\n' + tr('สถานะการเชื่อมต่อล่าสุด: ', 'Latest connection status: ') + str(getattr(device, 'connection_status', '—'))
            last_error = getattr(device, "last_error", "")
            if warning := serial_warning(last_error) or web_warning(web_error_code(last_error)):
                detail += "\n" + warning
            table_rows.append((device.name, tr('ไม่มีรายการในช่วงนี้', 'No entries in this period'), *('—',) * 7))
            row_details.append((key, slot, device.name, detail))
        printers_signal_blocker = QSignalBlocker(self.printers_table)
        self._fill_table(self.printers_table, table_rows, empty="ยังไม่มีข้อมูลเครื่องพิมพ์ในช่วงนี้")
        for index, (key, slot, name, detail) in enumerate(row_details):
            item = self.printers_table.item(index, 0)
            label = f'Slot {slot + 1} · {name}'
            item.setText(label)
            item.setToolTip(label + ('\n' + detail if detail else ''))
            item.setData(Qt.ItemDataRole.UserRole, key)
            if detail:
                for column in range(1, self.printers_table.columnCount()):
                    self.printers_table.item(index, column).setToolTip(detail)
        self._size_printers_table()
        del printers_signal_blocker

    def _size_printers_table(self):
        table = self.printers_table
        table.resizeRowsToContents()
        row_height = table.verticalHeader().defaultSectionSize()
        height = table.horizontalHeader().height() + table.frameWidth() * 2
        height += sum(table.rowHeight(row) if row < table.rowCount() else row_height for row in range(3))
        table.setFixedHeight(height)

    @staticmethod
    def _classified_record(record) -> tuple[float, float, float, float, float]:
        return tuple(
            sum(_combined(record, f'{operation}_{paper}_{color}') for paper in ('a3', 'a4'))
            for operation in ('print', 'copy') for color in ('color', 'bw')
        ) + (_combined(record, 'scan'),)

    def _printer_classified_totals(self) -> dict[str, list[float]]:
        classified = defaultdict(lambda: [0.0] * 5)
        for record in self._records:
            values = self._classified_record(record)
            target = classified[_record_identity(record)]
            for index, value in enumerate(values):
                target[index] += value
        return classified

    def _render_printers_charts(self) -> None:
        rows = self._printer_rows
        replace_chart(self.printer_mix, self._paper_mix_chart())
        replace_chart(self.printer_trend, self._printer_timeline_chart(rows))
        devices = {int(device.slot): device for device in self._devices}
        entries = []
        for index, slot in enumerate(sorted({row['slot'] for row in rows})):
            color = QColor(DEVICE_COLORS[index % len(DEVICE_COLORS)])
            entries.append(f'<span style="color:{color.name()}">■</span><span style="color:{color.lighter(155).name()}">■</span> '
                           f'C | BW {escape(self._slot_label(slot, devices))}')
        self._set_legend(self.printer_trend_legend, entries)
        self._set_legend(self.printer_mix_legend, self._paper_legend_entries(scan=True))
        apply_language(self)

    @staticmethod
    def _usage_period(record, granularity: str) -> tuple[str, str]:
        period_start = str(getattr(record, "period_start", "") or "")
        try:
            parsed = date.fromisoformat(period_start[:10])
        except ValueError:
            return period_start or "—", period_start
        if granularity == "D":
            return parsed.strftime("%d/%m/%Y"), parsed.isoformat()
        if granularity == "Y":
            return str(parsed.year), str(parsed.year)
        billing_month = str(getattr(record, "billing_month", "") or "")
        if len(billing_month) == 7:
            return f"{billing_month[5:7]}/{billing_month[:4]}", billing_month
        return parsed.strftime("%m/%Y"), parsed.strftime("%Y-%m")

    @staticmethod
    def _waste_adjustment_help() -> str:
        return tr("ลดจำนวนหน้าที่คิดเงินแยกตามประเภทต่อเครื่องต่อวัน แล้วปัดเป็นจำนวนเต็มก่อนคูณราคา เช่น 1 หน้า × 2 บาท ที่ 2% คิด 2.00 บาท", "Billable pages are reduced per category, printer and day, then rounded before pricing. One page at THB 2 with 2% waste costs THB 2.00.") + "\n" + tr(
            "เอาเครื่องหมายออกเพื่อดูราคาก่อนหักกระดาษเสีย จำนวนหน้าที่อ่านได้ยังแสดงตามมิเตอร์",
            "Clear to see the cost before the adjustment. Usage counts still show meter readings.")

    def include_waste_adjustment(self) -> bool:
        """Return the report-wide cost view selected by the user."""

        return self.usage_waste_checkbox.isChecked() if hasattr(self, "usage_waste_checkbox") else True

    def _cost_field(self) -> str:
        return "net_cost" if self.include_waste_adjustment() else "gross_cost"

    def _record_cost(self, record) -> float:
        return _combined(record, self._cost_field())

    def _usage_values(self, record) -> dict[str, float]:
        return {
            "print_a3_color": _combined(record, "print_a3_color"),
            "print_a3_bw": _combined(record, "print_a3_bw"),
            "print_a4_color": _combined(record, "print_a4_color"),
            "print_a4_bw": _combined(record, "print_a4_bw"),
            "print_other": _combined(record, "print_other"),
            "copy_a3_color": _combined(record, "copy_a3_color"),
            "copy_a3_bw": _combined(record, "copy_a3_bw"),
            "copy_a4_color": _combined(record, "copy_a4_color"),
            "copy_a4_bw": _combined(record, "copy_a4_bw"),
            "copy_other": _combined(record, "copy_other"),
            "scan": _combined(record, "scan"),
            "total": _record_total(record),
            "cost": self._record_cost(record),
        }

    def _usage_baselines_by_slot(self) -> dict[int, tuple[date, dict]]:
        """Merge V4.6 and V5 absolute openings without creating usage rows."""

        candidates: dict[int, tuple[date, dict]] = {}

        def add(slot: int, observed_on: date, total: object, values=None) -> None:
            if isinstance(total, bool):
                return
            try:
                value = float(total)
            except (TypeError, ValueError):
                return
            if value < 0:
                return
            current = candidates.get(slot)
            if current is None or observed_on < current[0]:
                candidates[slot] = (observed_on, dict(values or {}, total=value))

        for baseline in self._usage_meter_baselines:
            observed = getattr(baseline, "observed_on", None)
            if not isinstance(observed, date):
                try:
                    observed = date.fromisoformat(str(observed)[:10])
                except ValueError:
                    continue
            add(
                int(getattr(baseline, "device_slot", 0)),
                observed,
                getattr(baseline, "total_meter", None),
                baseline.usage_values(),
            )
        for snapshot in self._legacy_history:
            try:
                observed = date.fromisoformat(str(snapshot.read_date)[:10])
            except ValueError:
                continue
            add(int(snapshot.slot), observed, snapshot.total)
        return candidates

    @staticmethod
    def _baseline_values(values: dict, fields: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(_number(values[field]) if field != "cost" and values.get(field) is not None else "—"
                     for field in fields)

    @staticmethod
    def _baseline_label(baselines) -> str:
        days = sorted({day for day, _values in baselines})
        stamp = days[0].strftime("%d/%m/%Y") if len(days) == 1 else tr("หลายวัน", "Multiple dates")
        return tr("มิเตอร์เริ่มต้น", "Opening meter") + "\n" + stamp

    @staticmethod
    def _style_baseline_row(table: FrozenLeftTable) -> None:
        row = table.rowCount() - 1
        heading = table.item(row, 0) if row >= 0 else None
        if heading is None:
            return
        tooltip = tr(
            "ค่าเริ่มต้นที่ใช้เป็นข้อมูลอ้างอิง ยอดใช้งาน กราฟ และค่าใช้จ่ายไม่นับรวมแถวนี้",
            "Opening meter for reference. Usage totals, charts and costs exclude this row.",
        ) + "\n" + heading.text()
        heading.setText(heading.text().split("\n", 1)[0])
        for column in range(table.columnCount()):
            item = table.item(row, column)
            if item is None:
                continue
            item.setBackground(QColor("#EEF6F9"))
            item.setForeground(QColor(NAVY))
            item.setToolTip(tooltip)

    def _render_usage(self) -> None:
        if self._staged and not self._can_render_tab(3):
            return
        granularity = self.usage_granularity
        period_label = {"D": tr("วัน", "Day"), "M": tr("เดือน", "Month"), "Y": tr("ปี", "Year")}[granularity]
        period_description = {"D": "รายวัน", "M": "รายเดือน", "Y": "รายปี"}[granularity]
        source_records = self._usage_records(granularity)
        devices_by_slot = {int(device.slot): device for device in self._devices}
        totals_by_period: dict[str, dict] = {}
        period_labels: dict[str, str] = {}
        by_period_and_printer: dict[tuple[str, str], dict] = {}
        printers: dict[str, tuple[int, str]] = {}
        all_baselines_by_slot = self._usage_baselines_by_slot()
        aggregate_baselines_by_slot = {
            slot: value
            for slot, value in all_baselines_by_slot.items()
            if slot in self._usage_selected_slots
        }
        for record in source_records:
            value_label, period_key = self._usage_period(record, granularity)
            period_labels[period_key] = value_label
            values = self._usage_values(record)
            slot = int(getattr(record, "device_slot", 0))
            if slot in self._usage_selected_slots:
                total_row = totals_by_period.setdefault(
                    period_key,
                    {
                        "period": value_label,
                        "cost_available": True,
                        "print_available": False,
                        "copy_available": False,
                        **{name: 0.0 for name in values},
                    },
                )
                for name, value in values.items():
                    total_row[name] += value
                total_row["cost_available"] = (
                    total_row["cost_available"] and self._cost_available(record)
                )
                total_row["print_available"] = (
                    total_row["print_available"] or _operation_available(record, "print")
                )
                total_row["copy_available"] = (
                    total_row["copy_available"] or _operation_available(record, "copy")
                )
            identity = f"slot:{slot}"
            printers.setdefault(
                identity,
                (slot, self._slot_label(slot, devices_by_slot, record)),
            )
            printer_row = by_period_and_printer.setdefault(
                (period_key, identity),
                {
                    "cost_available": True,
                    "print_available": False,
                    "copy_available": False,
                    **{name: 0.0 for name in values},
                },
            )
            for name, value in values.items():
                printer_row[name] += value
            printer_row["cost_available"] = (
                printer_row["cost_available"] and self._cost_available(record)
            )
            printer_row["print_available"] = (
                printer_row["print_available"] or _operation_available(record, "print")
            )
            printer_row["copy_available"] = (
                printer_row["copy_available"] or _operation_available(record, "copy")
            )

        for device in self._devices:
            slot = int(device.slot)
            identity = f"slot:{slot}"
            printers.setdefault(identity, (slot, self._slot_label(slot, devices_by_slot)))

        for slot in all_baselines_by_slot:
            identity = f"slot:{slot}"
            printers.setdefault(identity, (slot, self._slot_label(slot, devices_by_slot)))

        usage_fields = tuple(field for field, _label, _availability in USAGE_METRICS)

        def available(field: str, row: dict) -> bool:
            availability = next(
                requirement
                for metric, _label, requirement in USAGE_METRICS
                if metric == field
            )
            if availability == "print":
                return bool(row.get("print_available"))
            if availability == "copy":
                return bool(row.get("copy_available"))
            if availability == "cost":
                return bool(row.get("cost_available", True))
            return True

        aggregate_rows = [
            (
                row["period"],
                *(
                    self._usage_value_text(
                        name,
                        row[name],
                        available=available(name, row),
                    )
                    for name in usage_fields
                ),
            )
            for _period, row in sorted(totals_by_period.items(), reverse=True)
        ]
        if aggregate_baselines_by_slot:
            openings = tuple(aggregate_baselines_by_slot.values())
            # Never turn a missing member/category into a zero in the aggregate.
            complete = len(openings) == len(self._usage_selected_slots)
            values = {field: sum(values[field] for _day, values in openings)
                      if complete and field != "cost" and all(values.get(field) is not None for _day, values in openings)
                      else None for field in usage_fields}
            aggregate_rows.append((self._baseline_label(openings), *self._baseline_values(values, usage_fields)))
        self.usage_monthly_table.horizontalHeaderItem(0).setText(period_label)
        self.usage_monthly_table.groupedHeaderItem(0, 0).setText(period_label)
        self._fill_table(
            self.usage_monthly_table,
            aggregate_rows,
            empty=f"ยังไม่มีข้อมูลการใช้งาน{period_description}",
        )
        if aggregate_baselines_by_slot:
            self._style_baseline_row(self.usage_monthly_table)
        printer_groups = tuple(
            (identity, name)
            for identity, (_slot, name) in sorted(
                printers.items(), key=lambda item: (item[1][0], item[1][1].casefold())
            )
        )
        self._usage_comparison_data = (
            period_label, printer_groups, printers, period_labels,
            by_period_and_printer, all_baselines_by_slot,
        )
        self._render_usage_comparison()
        self.usage_monthly_table.setGroupedHeader(period_label, self._usage_group_headers(), self._compact_usage_labels())
        self.usage_monthly_table.fit_rows()
        apply_language(self)

    def _toggle_usage_printer(self, identity):
        if identity in self._expanded_usage_printers:
            self._expanded_usage_printers.remove(identity)
        else:
            self._expanded_usage_printers.add(identity)
        self._render_usage_comparison()
        button = self.usage_printer_table.toggle_buttons.get(identity)
        if button is not None:
            button.setFocus(Qt.FocusReason.OtherFocusReason)

    def _render_usage_comparison(self):
        if self._usage_comparison_data is None:
            return
        period_label, printer_groups, printers, period_labels, data, baselines = self._usage_comparison_data
        groups = tuple((identity, name, identity in self._expanded_usage_printers)
                       for identity, name in printer_groups
                       if printers[identity][0] in self._usage_selected_slots)
        table = self.usage_printer_table
        vertical = table._vsb.value()
        horizontal = table._right.horizontalScrollBar().value()
        detail_fields = tuple(field for field, _, _ in USAGE_METRICS if field != 'total')
        detail_labels = self._compact_usage_labels()[:11] + (tr('บาท', 'THB'),)
        table.set_printers(period_label, groups, detail_labels)
        self._localize_matrix_headers(table, period_label, include_total=False)

        def fields(expanded):
            return detail_fields if expanded else ('print', 'copy', 'scan', 'cost')

        def value(row, field, *, opening=False):
            if row is None or (opening and field == 'cost'):
                return '—'
            if field in ('print', 'copy'):
                parts = [row.get(key) for key in detail_fields if key.startswith(field + '_')]
                known = all(part is not None for part in parts)
                amount = sum(part for part in parts if part is not None)
                known = known and (opening or bool(row.get(field + '_available')))
            else:
                amount = row.get(field)
                family = next((kind for kind in ('print', 'copy') if field.startswith(kind + '_')), None)
                known = amount is not None
                if not opening:
                    known = known and (bool(row.get(family + '_available')) if family else
                                       bool(row.get('cost_available', True)) if field == 'cost' else True)
            return self._usage_value_text(field, amount or 0, available=known)

        rows = []
        selected = {identity for identity, _, _ in groups}
        periods = {period for period, identity in data if identity in selected}
        for period in sorted(periods, reverse=True):
            rows.append((period_labels[period], *(value(data.get((period, identity)), field)
                         for identity, _, expanded in groups for field in fields(expanded))))
        openings = [baselines[printers[identity][0]] for identity, _, _ in groups
                    if printers[identity][0] in baselines]
        if openings:
            rows.append((self._baseline_label(openings),
                         *(value(baselines.get(printers[identity][0], (None, None))[1], field, opening=True)
                           for identity, _, expanded in groups for field in fields(expanded))))
        # Clear old cells as well as spans; empty filters must not leave stale values.
        table.setRowCount(0)
        self._fill_table(table, rows, empty=tr('ไม่มีข้อมูล', 'No data'))
        if openings:
            self._style_baseline_row(table)
            for identity, _, _ in groups:
                baseline = baselines.get(printers[identity][0])
                if baseline:
                    start, count = table.printer_columns[identity]
                    for col in range(start, start + count):
                        item = table.item(table.rowCount() - 1, col)
                        item.setToolTip(item.toolTip() + '\n' + self._baseline_label((baseline,)))
        table.fit_columns()
        table._refresh_viewport_alignment()
        table._vsb.setValue(vertical)
        table._right.horizontalScrollBar().setValue(horizontal)

    @staticmethod
    def _usage_value_text(field: str, value: float, *, available: bool = True) -> str:
        if not available:
            return "—"
        return _money(value) if field == "cost" else _number(value)

    def _usage_records(self, granularity: str, *, graph=False) -> tuple:
        daily = self._chart_daily_records if graph else self._usage_daily_records
        v5_records = daily if granularity == "D" else self._monthly_records
        if self._period is not None:
            start, end = map(date.fromisoformat, self._period)
            def in_period(record):
                return start <= record.period_start <= record.period_end <= end

            v5_records = tuple(record for record in v5_records if in_period(record))
            if granularity != 'D':
                # Keep posted totals for complete billing periods. At the two
                # edges, use only selected daily rows, never a whole overlapping
                # month or a prorated amount. Match physical printer identities.
                covered = defaultdict(list)
                for record in v5_records:
                    covered[(record.device_slot, _record_identity(record))].append(
                        (record.period_start, record.period_end))
                v5_records += tuple(record for record in daily if in_period(record) and not any(
                    first <= record.period_start and record.period_end <= last
                    for first, last in covered[(record.device_slot, _record_identity(record))]))
        cutoff_records = self._usage_daily_records or self._monthly_records
        first_v5_by_slot: dict[int, date] = {}
        for record in cutoff_records:
            try:
                start = date.fromisoformat(str(getattr(record, "period_start", ""))[:10])
            except ValueError:
                continue
            slot = int(getattr(record, "device_slot", 0))
            first_v5_by_slot[slot] = min(start, first_v5_by_slot.get(slot, start))
        legacy_records = tuple(
            record
            for record in self._legacy_usage_records
            if (record.device_slot not in first_v5_by_slot
                or record.period_end < first_v5_by_slot[record.device_slot])
            and (self._period is None or in_period(record))
        )
        return legacy_records + tuple(v5_records)

    @staticmethod
    def _cost_available(record) -> bool:
        return bool(
            getattr(
                record,
                "cost_available",
                getattr(record, "provisional_cost_available", True),
            )
        )

    @staticmethod
    def _slot_label(slot: int, devices_by_slot: dict[int, object], record=None) -> str:
        return slot_label(slot, devices_by_slot, record)

    def _set_usage_granularity(self, granularity: str, checked: bool) -> None:
        if not checked:
            self.usage_granularity_buttons[granularity].setChecked(True)
            return
        self.usage_granularity = granularity
        for code, button in self.usage_granularity_buttons.items():
            button.blockSignals(True)
            button.setChecked(code == granularity)
            button.blockSignals(False)
        self._render_usage()

    def _set_waste_adjustment(self, _checked: bool) -> None:
        """Refresh cost presentation without recalculating stored ledger history."""

        if not hasattr(self, "overview_kpis"):
            return
        caption = (
            "ค่าใช้จ่ายสุทธิ"
            if self.include_waste_adjustment()
            else "ค่าใช้จ่ายก่อนส่วนลด"
        )
        self.overview_kpis["total_cost"].lbl_title.setText(caption)
        cost_cards = [self.overview_kpis["total_cost"]]
        for card in cost_cards:
            card._full_title = caption
            card.refresh_elision()
        self._build_printer_rows()
        self._render_overview()
        self._render_printers()
        if self.users_page is not None:
            self._build_user_rows()
            self._render_users()
        self._render_usage()

    def _timeline_chart(self, identity: str | None) -> QChart:
        model = self._prepared_models.get('charts', {}).get('overview_timeline') if identity is None else None
        if model is None:
            model = build_overview_timeline(self._selected_chart_days, identity=identity)
        return render_chart(model)

    def _printer_timeline_chart(self, rows: list[dict]) -> QChart:
        model = self._prepared_models.get('charts', {}).get('printer_timeline')
        if model is None:
            model = build_printer_timeline(self._selected_chart_days, (int(row['slot']) for row in rows), self._devices)
        return render_chart(model)

    @staticmethod
    def _fill_table(table: QTableWidget, rows: Iterable[Iterable[str]], empty: str = "",
                    *, centered_columns: frozenset[int] = frozenset()) -> None:
        materialized = [tuple(str(value).strip() for value in row) for row in rows]
        if hasattr(table, "clearSpans"):
            table.clearSpans()
        if not materialized and empty:
            # FrozenLeftTable has no spanning empty row: its numeric half must
            # discard the previous successful period rather than show stale data.
            table.setRowCount(0)
            table.setRowCount(1)
            item = QTableWidgetItem(empty)
            item.setData(ITEM_TRANSLATABLE_ROLE, True)
            item.setToolTip(translate_text(empty))
            item.setForeground(QColor(MUTED))
            table.setItem(0, 0, item)
            if not isinstance(table, FrozenLeftTable):
                if table.columnCount() > 1:
                    table.setSpan(0, 0, 1, table.columnCount())
            apply_language(table)
            return
        table.setRowCount(len(materialized))
        for row_index, row in enumerate(materialized):
            for column, value in enumerate(row):
                item = QTableWidgetItem(value)
                if column in centered_columns:
                    alignment = Qt.AlignmentFlag.AlignHCenter
                else:
                    alignment = (Qt.AlignmentFlag.AlignLeft if column in table._cloud_text_columns
                                 else Qt.AlignmentFlag.AlignRight)
                item.setTextAlignment(alignment | Qt.AlignmentFlag.AlignVCenter)
                table.setItem(row_index, column, item)

    def _select_user_row(self, row: int | None = None, _column: int = 0) -> None:
        """Remember the selected account across report views."""
        if row is None:
            selected = self.users_table._left.selectionModel().selectedRows()
            row = selected[0].row() if selected else -1
        item = self.users_table.item(row, 0) if row >= 0 else None
        self._selected_user = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
