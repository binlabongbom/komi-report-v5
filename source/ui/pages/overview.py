"""Overview UI; owns its widgets and their lifecycle."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from PyQt6.QtCharts import (
    QBarCategoryAxis,
    QBarSet,
    QCategoryAxis,
    QChart,
    QChartView,
    QHorizontalBarSeries,
    QLineSeries,
    QValueAxis,
)
from PyQt6.QtCore import QMargins, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QPainter, QPen
from PyQt6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QSizePolicy,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from i18n import apply_language, tr
from services import collector_activation
from services.reader_status import display_time
from services.summary_service import build_overview_summary
from ui.chart_lifecycle import replace_chart
from ui.common_dialogs import pinned_counter_label
from ui.components.metric_card import MetricCard
from ui.components.toner_bar import TonerBar
from ui.styles import devices as devices_styles
from ui.styles import text as text_styles
from ui.styles.overview import build_overview_qss
from ui.styles.tokens import (
    C_ACCENT,
    C_CARD,
    C_GREEN,
    C_ORANGE,
    C_STATUS_OFFLINE,
    C_STATUS_ONLINE,
    C_STATUS_PENDING,
    C_TABLE_BORDER,
    C_TEXT,
    C_TEXT2,
    C_TEXT3,
    C_TONER_C,
    C_TONER_K,
    C_TONER_M,
    C_TONER_Y,
    F_2XL,
    F_LG,
    F_MD,
    F_SM,
    F_XL,
    F_XS,
    PAGE_OVERVIEW_MARGIN_B,
    PAGE_OVERVIEW_MARGIN_L,
    PAGE_OVERVIEW_MARGIN_R,
    PAGE_OVERVIEW_MARGIN_T,
    SLOT_COLORS,
)
from ui.web_read_status import serial_warning, web_error_code, web_warning
from widgets import btn, fmt_baht, fn, fnt, sec_title, sub_title


class _OverviewMetricCard(MetricCard):
    """One compact cell in the Overview KPI matrix."""

    def __init__(self, title: str, *, accent: str = C_ACCENT, parent=None):
        super().__init__(title, object_prefix="overview_metric", accent=accent, parent=parent)
        # Preserve the existing public attribute used by overview refreshes.
        self.lbl_diff = self.lbl_detail
        self.setFixedHeight(54)
        layout = QGridLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setHorizontalSpacing(6)
        layout.setVerticalSpacing(0)
        self.lbl_title.setFont(fnt(F_MD, True))
        self.lbl_diff.setFont(fnt(F_XS))
        self.lbl_diff.setWordWrap(False)
        self.lbl_diff.setStyleSheet(text_styles.label(C_TEXT2))
        layout.addWidget(self.lbl_title, 0, 0)
        layout.addWidget(self.lbl_val, 0, 1)
        layout.addWidget(self.lbl_diff, 1, 0, 1, 2)
        layout.setColumnStretch(0, 1)


    def _heading_width(self) -> int:
        return self.lbl_title.sizeHint().width() + self.layout().horizontalSpacing() + self.lbl_val.sizeHint().width()

    def required_width(self) -> int:
        # วัดหลังแปลข้อความและเลือกฟอนต์แล้ว รวมกรอบ ระยะขอบ และช่องว่างระหว่างป้าย
        self.ensurePolished()
        self.lbl_diff.setWordWrap(False)
        return max(self._heading_width(), self.lbl_diff.sizeHint().width()) + self._insets() + 2

    def _insets(self) -> int:
        margins = self.layout().contentsMargins()
        return margins.left() + margins.right() + 2 * self.frameWidth()

    def fit_height(self, width: int, roomy: bool) -> int:
        # ถ้าจำนวนเงินยาว ให้ย้ายทั้งจำนวนลงบรรทัดใหม่ ไม่หั่นเลขหรือลดขนาดตัวอักษร
        grid = self.layout()
        available = max(1, width - self._insets())
        stacked = self._heading_width() > available
        if stacked != (grid.getItemPosition(grid.indexOf(self.lbl_val))[0] == 1):
            grid.addWidget(self.lbl_title, 0, 0, 1, 2 if stacked else 1)
            grid.addWidget(self.lbl_val, 1 if stacked else 0, 0 if stacked else 1, 1, 2 if stacked else 1)
            grid.addWidget(self.lbl_diff, 2 if stacked else 1, 0, 1, 2)
        if self.lbl_diff.sizeHint().width() > available:
            self.lbl_diff.setWordWrap(True)
        border = 2 * self.frameWidth()
        height = grid.heightForWidth(width - border) if grid.hasHeightForWidth() else grid.sizeHint().height()
        return max(68 if roomy else 54, height + border)

    def set_metric(self, value: object, detail: str = "", *, available: bool = True) -> None:
        self.lbl_val.setText(fn(value) if available else "—")
        self._set_detail(detail if available else tr("ไม่มี Counter แยกประเภท", "No counter breakdown"))


class _OverviewTonerBar(TonerBar):
    """Overview geometry and compatibility name for the shared toner track."""

    def __init__(self, key: str, value: object, color: str, *, height: int):
        super().__init__(
            key, value, color,
            object_name="overview_toner_bar", height=height,
            minimum_width=52, preferred_width=74,
            background=C_CARD,
        )


class _OverviewPrinterRow(QFrame):
    """Keep live status and toner readable before fitting optional detail rows."""

    def __init__(self):
        super().__init__()
        self.setObjectName("overview_printer_row_v2")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.grid = QGridLayout(self)
        self.grid.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.grid.setContentsMargins(10, 5, 10, 6)
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(4)
        self.grid.setColumnStretch(0, 1)
        self._inline = False

    def set_content(self, name, status, toner, readings, pinned):
        self.name_label, self.status_label = name, status
        self.toner, self.readings, self.pinned = toner, readings, pinned
        self.grid.addWidget(name, 0, 0)
        self.grid.addWidget(status, 0, 1)
        self.grid.addWidget(toner, 1, 0, 1, 2)
        self.grid.addWidget(readings, 2, 0, 1, 2)
        if pinned:
            self.grid.addWidget(pinned, 3, 0, 1, 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_details()

    def fit_details(self):
        if not hasattr(self, "readings"):
            return
        inset = 1 if self.height() < 62 else 5
        self.grid.setContentsMargins(10, inset, 10, inset + 1)
        area = self.contentsRect().marginsRemoved(self.grid.contentsMargins())
        gap = self.grid.verticalSpacing()
        top = max(self.name_label.sizeHint().height(), self.status_label.sizeHint().height())
        available = area.height() - top - self.toner.sizeHint().height() - gap
        inline = area.width() >= 480 and available < 0
        if inline != self._inline:
            self._inline = inline
            if inline:
                self.grid.addWidget(self.status_label, 0, 2)
                self.grid.addWidget(self.toner, 0, 1)
            else:
                self.grid.addWidget(self.status_label, 0, 1)
                self.grid.addWidget(self.toner, 1, 0, 1, 2)
            self.grid.setColumnStretch(1, 2 if inline else 0)
        if self.pinned:
            needed = self.pinned.sizeHint().height() + gap
            self.pinned.setVisible(available >= needed)
            available -= needed
        required = self.readings.layout().heightForWidth(area.width())
        self.readings.setVisible(self.allow_readings and available >= required + gap)
        self.grid.activate()


class PageOverviewV2(QWidget):
    reports_requested = pyqtSignal()
    sync_log_requested = pyqtSignal()
    sync_requested = pyqtSignal()

    PERIODS = (
        ("วันนี้", "day"),
        ("รายเดือน", "month"),
        ("รายปี", "year"),
        ("ทั้งหมด", "all"),
    )

    def __init__(self, get_data=None, parent=None, *, read_action_available: Callable[[], bool] | None = None):
        super().__init__(parent)
        self.get_data = get_data
        self._read_action_available = read_action_available
        self._ov_filter = "day"
        self._trend: dict = {}
        self._overview_columns = 0
        self._roomy_overview = False
        self._show_printer_readings = False
        self._selected_counter_by_slot = {}
        from ui.background_read import LatestRead
        self.summary_reader = LatestRead(self)
        self.summary_reader.ready.connect(self._apply_summary)
        self.summary_reader.failed.connect(self._summary_failed)
        self.setStyleSheet(build_overview_qss())
        self.setAccessibleName("ภาพรวมการใช้งานและสถานะเครื่องพิมพ์")
        self._build()


    def _period_combo(self) -> QComboBox:
        combo = QComboBox()
        combo.setProperty("i18n_items", True)
        combo.setObjectName("overview_period_combo")
        combo.setAccessibleName("ตัวกรองช่วงเวลา")
        for label, key in self.PERIODS:
            combo.addItem(label, key)
        combo.setCurrentIndex(combo.findData(self._ov_filter))
        combo.setFixedSize(132, 36)
        combo.currentIndexChanged.connect(
            lambda _index: self._set_ov_filter(str(combo.currentData()))
        )
        return combo

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        # Let the page reach its compact breakpoint even while both panels are visible.
        layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        layout.setContentsMargins(
            PAGE_OVERVIEW_MARGIN_L, PAGE_OVERVIEW_MARGIN_T,
            PAGE_OVERVIEW_MARGIN_R, PAGE_OVERVIEW_MARGIN_B,
        )
        layout.setSpacing(8)

        self._overview_header = QGridLayout()
        self._overview_header.setHorizontalSpacing(8)
        self._overview_header.setVerticalSpacing(4)
        self._overview_title = sec_title("ภาพรวม")
        self._overview_title.setFont(fnt(F_2XL, True))
        self._overview_header.addWidget(self._overview_title, 0, 0)
        self._overview_header.setColumnStretch(0, 1)
        self.period_combo = self._period_combo()
        self._overview_header.addWidget(self.period_combo, 0, 1)
        layout.addLayout(self._overview_header)

        status_row = QHBoxLayout()
        status_row.setSpacing(8)
        self.overview_status = QLabel("")
        self.overview_status.setObjectName("overview_status_line")
        self.overview_status.setWordWrap(True)
        status_row.addWidget(self.overview_status, 1)
        self.overview_retry = btn(tr("ลองโหลดอีกครั้ง", "Retry loading"), "outline")
        self.overview_retry.clicked.connect(self.refresh)
        self.overview_retry.hide()
        status_row.addWidget(self.overview_retry)

        self._overview_actions = QWidget()
        recovery_actions = QHBoxLayout(self._overview_actions)
        recovery_actions.setContentsMargins(0, 0, 0, 0)
        recovery_actions.setSpacing(8)
        self.btn_sync_now = btn("อ่านข้อมูลล่าสุด", "primary", self)
        self.btn_sync_now.setAccessibleName("อ่านข้อมูลล่าสุดจากเครื่องพิมพ์ทุกเครื่อง")
        self.btn_open_sync_log = btn("ดูสถานะการอ่าน", "outline", self)
        self.btn_open_sync_log.setAccessibleName("ดูสถานะและประวัติการอ่านข้อมูล")
        self.btn_sync_now.clicked.connect(self._request_sync)
        self.btn_open_sync_log.clicked.connect(self.sync_log_requested.emit)
        recovery_actions.addWidget(self.btn_sync_now)
        recovery_actions.addWidget(self.btn_open_sync_log)
        self._overview_header.addWidget(self._overview_actions, 0, 2)

        self.read_feedback = QLabel('')
        self.read_feedback.setWordWrap(True)
        self.read_feedback.setFont(fnt(F_XS))
        self.read_feedback.setStyleSheet(text_styles.label('#245268'))
        self.read_feedback.hide()
        status_row.addWidget(self.read_feedback, 1)
        layout.addLayout(status_row)

        self.summary_strip = QFrame()
        self.summary_strip.setObjectName("overview_kpi_panel")
        kpi = QGridLayout(self.summary_strip)
        kpi.setContentsMargins(8, 8, 8, 8)
        kpi.setHorizontalSpacing(8)
        kpi.setVerticalSpacing(6)
        self.card_color_print = _OverviewMetricCard("พิมพ์สี", accent=C_ACCENT)
        self.card_bw_print = _OverviewMetricCard("พิมพ์ขาวดำ", accent=C_TEXT)
        self.card_color_copy = _OverviewMetricCard("สำเนาสี", accent=C_ORANGE)
        self.card_bw_copy = _OverviewMetricCard("สำเนาขาวดำ", accent=C_TEXT2)
        self.card_total_usage = _OverviewMetricCard("ยอดใช้งานรวม", accent=C_ACCENT)
        self.card_total_cost = _OverviewMetricCard("ค่าใช้จ่ายรวม", accent=C_GREEN)
        self._summary_grid = kpi
        self._summary_cards = (
            self.card_color_print, self.card_bw_print, self.card_total_usage,
            self.card_color_copy, self.card_bw_copy, self.card_total_cost,
        )
        self.stat_cards = [
            self.card_total_usage, self.card_color_print,
            self.card_bw_print, self.card_total_cost,
        ]
        layout.addWidget(self.summary_strip)

        self.printer_card = QFrame()
        self.printer_card.setObjectName("overview_printer_panel")
        printer_outer = QVBoxLayout(self.printer_card)
        printer_outer.setContentsMargins(10, 8, 10, 8)
        printer_outer.setSpacing(6)
        printer_outer.addWidget(sub_title("สถานะเครื่องพิมพ์"))
        self.printer_list = QWidget()
        self.printer_list.setObjectName("overview_printer_list")
        self.printer_list_layout = QVBoxLayout(self.printer_list)
        self.printer_list_layout.setContentsMargins(0, 0, 0, 0)
        self.printer_list_layout.setSpacing(6)
        printer_outer.addWidget(self.printer_list)

        chart_header = QHBoxLayout()
        self._trend_title = sub_title("แนวโน้มการใช้งาน")
        self._trend_title.setWordWrap(True)
        chart_header.addWidget(self._trend_title, 1)

        self.trend_card = QFrame()
        self.trend_card.setObjectName("overview_chart_panel")
        trend_layout = QVBoxLayout(self.trend_card)
        trend_layout.setContentsMargins(12, 10, 12, 10)
        trend_layout.setSpacing(4)
        trend_layout.addLayout(chart_header)
        self.view_bar = QChartView()
        self.view_bar.setAccessibleName("กราฟแนวโน้มการใช้งานแยกตามเครื่อง")
        self.view_bar.setMinimumSize(0, 130)
        self.view_bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.view_bar.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.view_bar.setStyleSheet(devices_styles.overview_v2_view_bar())
        trend_layout.addWidget(self.view_bar)
        self.overview_tabs = QTabBar()
        self.overview_tabs.setObjectName("overview_detail_tabs")
        self.overview_tabs.setAccessibleName(tr("รายละเอียดภาพรวม", "Overview details"))
        self.overview_tabs.setExpanding(False)
        self.overview_tabs.addTab(tr("เครื่องพิมพ์", "Printers"))
        self.overview_tabs.addTab(tr("แนวโน้ม", "Trend"))
        self.overview_tabs.currentChanged.connect(self._show_overview_details)
        layout.addWidget(self.overview_tabs)

        details_row = QHBoxLayout()
        details_row.setContentsMargins(0, 0, 0, 0)
        details_row.setSpacing(10)
        details_row.addWidget(self.printer_card, 4)
        details_row.addWidget(self.trend_card, 6)
        layout.addLayout(details_row, 1)

        # Reports remains available as a programmatic shortcut used by cards
        # and automated checks. The two recovery actions above stay visible so
        # an empty or stale Overview never becomes a dead end.
        self.btn_open_reports = btn("ดูรายงานฉบับเต็ม", "outline", self)
        self.btn_open_reports.clicked.connect(self.reports_requested.emit)
        self.btn_open_reports.hide()
        self.lbl_time = QLabel("", self)
        self.lbl_time.hide()
        self.top_users_card = QFrame(self)
        self.top_users_card.hide()
        self._reflow_overview(self.width(), self.height())
        self._refresh_read_action()

    def _can_request_sync(self) -> bool:
        if self._read_action_available is not None:
            return self._read_action_available()
        return collector_activation.desktop_collection_permitted()

    def _refresh_read_action(self) -> None:
        self.btn_sync_now.setText(tr("อ่านจากเครื่อง", "Read from printers"))
        available = self._can_request_sync()
        self.btn_sync_now.setEnabled(available)
        self.btn_sync_now.setToolTip("" if available else tr(
            "ยังเริ่มอ่านรอบใหม่ไม่ได้ · ดูเหตุผลและสถานะการบันทึกที่สถานะการอ่าน",
            "A new read is unavailable. Check reading status for the reason and save status.",
        ))

    def _request_sync(self) -> None:
        if not self._can_request_sync():
            self._refresh_read_action()
            return
        if collector_activation.desktop_collection_permitted():
            self.btn_sync_now.setText(tr("กำลังอ่านข้อมูล…", "Reading…"))
        self.btn_sync_now.setEnabled(False)
        self.sync_requested.emit()

    def _set_ov_filter(self, key: str) -> None:
        if key != self._ov_filter:
            # A slow or failed request must not leave the previous period's amounts
            # under the newly selected label.
            for card in self._summary_cards:
                card.lbl_val.setText("—")
                card.lbl_diff.clear()
                card.setToolTip("")
            self._trend = {}
            self._trend_title.setText(tr("แนวโน้มการใช้งาน", "Usage trend"))
            self._redraw_bar()
        self._ov_filter = key
        if hasattr(self, "period_combo") and self.period_combo.currentData() != key:
            self.period_combo.blockSignals(True)
            self.period_combo.setCurrentIndex(self.period_combo.findData(key))
            self.period_combo.blockSignals(False)
        self.refresh()

    def _layout_metrics(self, width: int, roomy: bool) -> None:
        grid = self._summary_grid
        margins = grid.contentsMargins()
        available = width - PAGE_OVERVIEW_MARGIN_L - PAGE_OVERVIEW_MARGIN_R
        available -= margins.left() + margins.right() + 2 * self.summary_strip.frameWidth()
        spacing = grid.horizontalSpacing()
        size = F_2XL - (3 if roomy else 6) if width >= 900 else F_XL
        for card in self._summary_cards:
            card.lbl_title.setFont(fnt(F_LG if roomy else F_MD, True))
            card.lbl_detail.setFont(fnt(F_SM if roomy else F_XS))
            card.lbl_val.setFont(fnt(size, True))

        # ยืมพื้นที่จากคอลัมน์ที่มีข้อความสั้นก่อนลดเหลือสองคอลัมน์
        required = [card.required_width() for card in self._summary_cards]
        minima = [max(required[i], required[i + 3]) for i in range(3)]
        columns = 3 if width >= 900 and sum(minima) + 2 * spacing <= available else 2
        for i in range(3):
            grid.setColumnMinimumWidth(i, minima[i] if columns == 3 else 0)
            grid.setColumnStretch(i, int(i < columns))
        if columns != self._overview_columns:
            self._overview_columns = columns
            for i, card in enumerate(self._summary_cards):
                grid.addWidget(card, *divmod(i, columns))

        for start in range(0, len(required), columns):
            row = self._summary_cards[start:start + columns]
            height = max(card.fit_height(minima[i] if columns == 3 else (available - spacing) // 2, roomy)
                         for i, card in enumerate(row))
            for card in row:
                card.setFixedHeight(height)
        grid.invalidate()
        self.summary_strip.setFixedHeight(grid.sizeHint().height() + 2 * self.summary_strip.frameWidth())

    def _reflow_overview(self, width: int, height: int) -> None:
        wide = width >= 900
        compact = height < 560
        self.layout().setContentsMargins(
            PAGE_OVERVIEW_MARGIN_L, 6 if compact else PAGE_OVERVIEW_MARGIN_T,
            PAGE_OVERVIEW_MARGIN_R, PAGE_OVERVIEW_MARGIN_B,
        )
        self.layout().setSpacing(4 if compact else 8)
        inset = 3 if compact else 8
        self.printer_card.layout().setContentsMargins(10, inset, 10, inset)
        self.view_bar.setMinimumHeight(80 if compact and not wide else 130)
        self._layout_metrics(width, height >= 680)
        if self._roomy_overview != (height >= 680):
            self._roomy_overview = height >= 680
            for bar in self.printer_list.findChildren(_OverviewTonerBar):
                bar.setFixedHeight(32 if self._roomy_overview else 24)
        action_row = 0 if width >= 670 else 1
        action_position = self._overview_header.indexOf(self._overview_actions)
        if self._overview_header.getItemPosition(action_position)[0] != action_row:
            self._overview_header.addWidget(self._overview_actions, action_row,
                                            2 if action_row == 0 else 0, 1,
                                            1 if action_row == 0 else 2,
                                            Qt.AlignmentFlag.AlignRight)
        self.overview_tabs.setVisible(not wide)
        self._show_printer_readings = width >= 1060 and height >= 680
        self._show_overview_details(self.overview_tabs.currentIndex())

    def _show_overview_details(self, index: int) -> None:
        wide = self.overview_tabs.isHidden()
        self.printer_card.setVisible(wide or index == 0)
        self.trend_card.setVisible(wide or index == 1)
        for row in self.printer_list.findChildren(_OverviewPrinterRow):
            row.allow_readings = self._show_printer_readings
            row.fit_details()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._reflow_overview(event.size().width(), event.size().height())

    @staticmethod
    def _period_label(period: str, daily: bool, *, short: bool = False) -> str:
        try:
            stamp = datetime.strptime(period, "%Y-%m-%d" if daily else "%Y-%m")
        except ValueError:
            return period
        return stamp.strftime(("%d/%m" if short else "%d/%m/%Y") if daily else "%m/%Y")

    @staticmethod
    def _chart_value(item, column: int) -> float | None:
        confirmed = item.get("machines", ())
        provisional = item.get("provisional_machines", ())
        value = confirmed[column] if column < len(confirmed) else None
        pending = provisional[column] if column < len(provisional) else None
        if value is None and pending is None:
            return None
        return float(value or 0.0) + float(pending or 0.0)

    @staticmethod
    def _style_value_axis(axis: QValueAxis) -> None:
        axis.setLabelFormat("%.0f")
        axis.setLabelsFont(fnt(F_XS))
        axis.setTitleFont(fnt(F_XS))
        axis.setLabelsColor(QColor(C_TEXT2))
        axis.setGridLineColor(QColor(C_TABLE_BORDER))
        axis.setTitleText(tr("แผ่น", "Sheets"))

    def _show_period_comparison(self, chart: QChart, period: str, measured: list[tuple[str, float]]) -> None:
        self._trend_title.setText(tr("การใช้งานแยกตามเครื่อง", "Usage by printer") + f" · {period}")
        # Qt draws the first horizontal category at the bottom.
        values = [value for _name, value in reversed(measured)]
        bar_set = QBarSet(tr("แผ่น", "Sheets"))
        bar_set.setColor(QColor(C_ACCENT))
        bar_set.setBorderColor(QColor(Qt.GlobalColor.transparent))
        bar_set.append(values)
        series = QHorizontalBarSeries()
        series.append(bar_set)
        series.setBarWidth(0.34)
        chart.addSeries(series)

        axis_y = QBarCategoryAxis()
        axis_y.append([f"{name} · {fn(value)}" for name, value in reversed(measured)])
        axis_y.setGridLineVisible(False)
        axis_y.setLabelsFont(fnt(F_SM))
        chart.addAxis(axis_y, Qt.AlignmentFlag.AlignLeft)
        series.attachAxis(axis_y)
        axis_x = QValueAxis()
        self._style_value_axis(axis_x)
        axis_x.setRange(0.0, max(1.0, max(values) * 1.22))
        axis_x.applyNiceNumbers()
        chart.addAxis(axis_x, Qt.AlignmentFlag.AlignBottom)
        series.attachAxis(axis_x)
        chart.legend().hide()
        replace_chart(self.view_bar, chart)

    def _redraw_bar(self) -> None:
        chart = QChart()
        chart.setBackgroundBrush(QColor(C_CARD))
        chart.setDropShadowEnabled(False)
        chart.setMargins(QMargins(6, 6, 6, 2))
        buckets = self._trend.get('buckets') or {}
        periods = sorted(buckets)
        names = self._trend.get('machine_names') or []
        if not periods or not self._trend.get('available', False):
            chart.setTitle(tr("ยังไม่มีข้อมูลในช่วงนี้", "No data in this period"))
            chart.legend().hide()
            replace_chart(self.view_bar, chart)
            return

        slot_count = max(
            (len(buckets[period].get("machines", [])) for period in periods),
            default=0,
        )
        slots = self._trend.get('slots') or list(range(slot_count))
        labels = [names[column] if column < len(names) else tr("เครื่อง", "Printer") + f" {slots[column] + 1}"
                  for column in range(slot_count)]
        short_labels = [
            name.partition(" (")[0] if " · หลายเครื่อง (" in name
            else name.rsplit(" (", 1)[0] if name.endswith(")") else name
            for name in labels
        ]
        labels = [short if short_labels.count(short) == 1 else f"{short} · {slots[column] + 1}"
                  for column, short in enumerate(short_labels)]
        daily = self._trend.get('granularity') == 'day'
        values_by_period = {
            period: [self._chart_value(buckets[period], column) for column in range(slot_count)]
            for period in periods
        }
        observed_periods = [period for period in periods
                            if any(value is not None for value in values_by_period[period])]
        if len(observed_periods) == 1:
            period = observed_periods[0]
            measured = [(name, value) for name, value in zip(labels, values_by_period[period], strict=False)
                        if value is not None]
            self._show_period_comparison(chart, self._period_label(period, daily), measured)
            return

        series_items = []
        legend_series = []
        maximum = 0.0
        for column in range(slot_count):
            slot = slots[column]
            line = None
            first_segment = True
            for index, period in enumerate(periods):
                value = values_by_period[period][column]
                if value is None:
                    # Missing readings must not become zero points or a line
                    # bridging an unknown day. Start another segment afterward.
                    line = None
                    continue
                if line is None:
                    line = QLineSeries()
                    line.setName(labels[column])
                    line.setColor(QColor(SLOT_COLORS[slot % len(SLOT_COLORS)]))
                    line.setPen(QPen(line.color(), 2.5))
                    line.setPointsVisible(True)
                    chart.addSeries(line)
                    series_items.append(line)
                    if first_segment:
                        legend_series.append(line)
                        first_segment = False
                maximum = max(maximum, value)
                line.append(float(index), value)

        axis_x = QCategoryAxis()
        axis_x.setStartValue(-0.5)
        axis_x.setLabelsPosition(QCategoryAxis.AxisLabelsPosition.AxisLabelsPositionOnValue)
        tick_indexes = (range(len(periods)) if len(periods) <= 7
                        else (round(tick * (len(periods) - 1) / 6) for tick in range(7)))
        for index in tick_indexes:
            axis_x.append(self._period_label(periods[index], daily, short=True), index)
        axis_x.setRange(-0.5, len(periods) - 0.5)
        axis_x.setLabelsFont(fnt(F_XS))
        axis_x.setLabelsColor(QColor(C_TEXT2))
        axis_x.setGridLineColor(QColor(C_TABLE_BORDER))
        chart.addAxis(axis_x, Qt.AlignmentFlag.AlignBottom)
        axis_y = QValueAxis()
        self._style_value_axis(axis_y)
        axis_y.setRange(0.0, max(1.0, maximum * 1.12))
        chart.addAxis(axis_y, Qt.AlignmentFlag.AlignLeft)
        for line in series_items:
            line.attachAxis(axis_x)
            line.attachAxis(axis_y)
        chart.legend().setVisible(bool(series_items))
        chart.legend().setAlignment(Qt.AlignmentFlag.AlignTop)
        chart.legend().setFont(fnt(F_XS))
        chart.legend().setShowToolTips(True)
        for line in series_items:
            for marker in chart.legend().markers(line):
                marker.setVisible(line in legend_series)
                marker.setBrush(QBrush(line.color()))
                marker.setPen(QPen(line.color(), 1.0))
        chart.setAnimationOptions(QChart.AnimationOption.NoAnimation)
        replace_chart(self.view_bar, chart)

    @staticmethod
    def _detail(a3: float, a4: float) -> str:
        return f"A3 {fn(a3)}  |  A4 {fn(a4)}"

    def _printer_readings(self, row: QFrame, device: dict, last_read: str) -> QWidget:
        readings = QWidget(row)
        readings.setObjectName("overview_printer_readings")
        grid = QGridLayout(readings)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(3)
        grid.setColumnStretch(2, 1)

        meter_heading = QLabel(tr("มิเตอร์ SNMP สะสม", "Cumulative SNMP meter"))
        meter_heading.setFont(fnt(F_XS))
        meter = device.get("snmp_total")
        meter_value = QLabel(fn(meter) if meter is not None else "—")
        meter_value.setObjectName("overview_printer_meter")
        meter_value.setFont(fnt(F_MD, True))
        meter_value.setAccessibleName(meter_heading.text())

        paper_states = {
            "available": (tr("มีถาดพร้อมใช้", "Paper available"), C_GREEN),
            "attention": (tr("เครื่องแจ้งปัญหากระดาษโดยไม่ระบุถาด", "Paper alert without a tray name"), "#9A6700"),
            "empty": (tr("เครื่องแจ้งกระดาษหมดโดยไม่ระบุถาด", "Out of paper, tray unspecified"), C_STATUS_OFFLINE),
            "unknown": (tr("ยังไม่มีสถานะถาด", "Tray status unavailable"), C_TEXT3),
        }
        tray_issues = device.get("paper_tray_issues", ())
        issue_labels = (
            ("empty", tr("ถาดกระดาษว่าง", "Empty paper trays")),
            ("low", tr("ถาดกระดาษเหลือน้อย", "Low paper")),
            ("unavailable", tr("ถาดไม่พร้อมใช้งาน", "Trays unavailable")),
        )
        lines = []
        for state, label in issue_labels:
            trays = [name for name, issue in tray_issues if issue == state]
            if trays:
                lines.append(f"{label} · {', '.join(trays)}")
        text, color = ("\n".join(lines), "#9A6700") if lines else paper_states.get(
            device.get("paper_status"), paper_states["unknown"],
        )
        paper_value = QLabel(text)
        paper_value.setObjectName("overview_printer_paper")
        paper_value.setTextFormat(Qt.TextFormat.PlainText)
        paper_value.setFont(fnt(F_SM, True))
        paper_value.setStyleSheet(text_styles.label(color, background='transparent'))
        paper_value.setWordWrap(True)
        paper_value.setToolTip(text if lines else ", ".join(device.get("paper_trays") or ()))
        if lines:
            row.setToolTip(text)
        paper_value.setAccessibleName(tr("ถาดกระดาษ", "Paper trays"))

        stamp = device.get("last_snmp_read_at")
        freshness = QLabel(
            tr("อ่าน SNMP ล่าสุด {time}", "Last SNMP read {time}").format(time=display_time(stamp))
            if stamp else last_read
        )
        freshness.setObjectName("overview_printer_sync")
        freshness.setFont(fnt(F_XS))
        freshness.setStyleSheet(text_styles.label(C_TEXT2, background='transparent'))
        freshness.setWordWrap(True)
        freshness.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(meter_heading, 0, 0)
        grid.addWidget(meter_value, 0, 1)
        grid.addWidget(freshness, 0, 2)
        grid.addWidget(paper_value, 1, 0, 1, 3)
        readings.setVisible(self._show_printer_readings)
        return readings

    def _pinned_reading(self, device):
        values = device["pinned_readings"]
        slot = device["slot"]
        panel = QWidget()
        panel.setObjectName("overview_pinned_reading")
        line = QHBoxLayout(panel)
        line.setContentsMargins(0, 0, 0, 0)
        number = QLabel()
        number.setFont(fnt(F_SM, True))
        number.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        def show_value(key):
            self._selected_counter_by_slot[slot] = key
            value = values[key]
            number.setText("—" if value is None else f"{value:,.0f}")
            number.setToolTip(tr("รอผลอ่านตัวนับนี้", "Awaiting this counter") if value is None else key)
            number.setAccessibleName(f"{key} · {number.text()}")

        if len(values) == 1:
            key = next(iter(values))
            title = QLabel(pinned_counter_label(key))
            title.setMinimumWidth(0)
            title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            title.setToolTip(key)
            line.addWidget(title, 1)
            show_value(key)
        else:
            chooser = QComboBox()
            chooser.setObjectName("overview_pinned_counter")
            chooser.setAccessibleName(tr("ตัวนับที่เลือกบนหน้าภาพรวม", "Counters selected for Overview"))
            chooser.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            chooser.setMinimumWidth(0)
            for key in values:
                chooser.addItem(pinned_counter_label(key), key)
                chooser.setItemData(chooser.count() - 1, key, Qt.ItemDataRole.ToolTipRole)
            chooser.setCurrentIndex(max(0, chooser.findData(self._selected_counter_by_slot.get(slot))))
            chooser.currentIndexChanged.connect(lambda _: show_value(chooser.currentData()))
            line.addWidget(chooser, 1)
            show_value(chooser.currentData())
        line.addWidget(number)
        return panel

    def refresh(self) -> None:
        self.overview_status.setText(tr("กำลังโหลดภาพรวม…", "Loading overview…"))
        self.overview_retry.hide()
        self.summary_reader.request(build_overview_summary, self._ov_filter)

    def _summary_failed(self, error) -> None:
        self.overview_status.setText(tr(
            "โหลดภาพรวมไม่สำเร็จ · กดรีเฟรชเพื่อลองใหม่", "Overview could not be loaded. Refresh to retry."))
        self.overview_status.setToolTip(error)
        self.overview_retry.show()

    def closeEvent(self, event) -> None:
        self.summary_reader.cancel()
        super().closeEvent(event)

    def _apply_summary(self, summary) -> None:
        self.overview_status.setToolTip("")
        self.overview_tabs.setTabText(0, tr("เครื่องพิมพ์", "Printers"))
        self.overview_tabs.setTabText(1, tr("แนวโน้ม", "Trend"))
        self._trend = summary.get('trend') or {}
        metrics = summary.get("metrics") or {}
        metrics_available = summary.get('metrics_available', True)
        quality = summary.get("quality") or {}
        devices = summary.get("devices") or []
        scope = {
            'day': tr('14 วันล่าสุด รวมวันนี้', 'Last 14 days, including today'),
            'month': tr('6 เดือนล่าสุด', 'Last 6 months'),
            'year': tr('12 เดือนล่าสุด', 'Last 12 months'),
        }.get(self._ov_filter, tr('รายเดือนทั้งหมด', 'All months'))
        self._trend_title.setText(tr('แนวโน้มการใช้งาน', 'Usage trend') + ' · ' + scope)

        display_total = float(metrics.get("display_total", metrics.get("total", 0)) or 0)
        display_cost = float(metrics.get("display_cost", metrics.get("cost", 0)) or 0)
        provisional_total = float(metrics.get("provisional_total", 0) or 0)
        online = int((quality.get("status_counts") or {}).get("online") or 0)
        last_sync = quality.get("last_sync_at")
        last_sync_text = display_time(last_sync) if last_sync else tr("ยังไม่มีข้อมูลล่าสุด", "No successful sync yet")
        self.overview_status.setText(tr(
            "ออนไลน์ {online}/{total} เครื่อง · ข้อมูลล่าสุด {time}",
            "Online {online}/{total} printers · Last sync {time}",
        ).format(online=online, total=len(devices), time=last_sync_text))

        print_available = bool(metrics.get("print_available"))
        copy_available = bool(metrics.get("copy_available"))
        self.card_color_print.set_metric(
            metrics.get("display_print_color", 0),
            self._detail(metrics.get("display_print_a3_color", 0), metrics.get("display_print_a4_color", 0)),
            available=print_available,
        )
        self.card_bw_print.set_metric(
            metrics.get("display_print_bw", 0),
            self._detail(metrics.get("display_print_a3_bw", 0), metrics.get("display_print_a4_bw", 0)),
            available=print_available,
        )
        self.card_color_copy.set_metric(
            metrics.get("display_copy_color", 0),
            self._detail(metrics.get("display_copy_a3_color", 0), metrics.get("display_copy_a4_color", 0)),
            available=copy_available,
        )
        self.card_bw_copy.set_metric(
            metrics.get("display_copy_bw", 0),
            self._detail(metrics.get("display_copy_a3_bw", 0), metrics.get("display_copy_a4_bw", 0)),
            available=copy_available,
        )
        unavailable = tr('ยังไม่มีข้อมูลการใช้งานในช่วงที่เลือก', 'No usage data for the selected period')
        self.card_total_usage.lbl_val.setText(fn(display_total) if metrics_available else '—')
        usage_detail = (
            tr("บันทึกแล้ว {confirmed} · วันนี้ชั่วคราว +{pending}", "Recorded {confirmed} · Provisional today +{pending}")
            if self._ov_filter == "day"
            else tr("บันทึกแล้ว {confirmed} · ยอดชั่วคราว +{pending}", "Recorded {confirmed} · Provisional +{pending}")
        )
        if not metrics_available:
            self.card_total_usage.lbl_diff.setText(unavailable)
        elif provisional_total:
            self.card_total_usage.lbl_diff.setText(
                usage_detail.format(confirmed=fn(metrics.get("total", 0)), pending=fn(provisional_total)))
        else:
            self.card_total_usage.lbl_diff.setText(tr("บันทึกแล้ว", "Recorded"))
        if metrics_available and quality.get("provisional_cost_available", True):
            self.card_total_cost.lbl_val.setText(fmt_baht(display_cost))
        else:
            self.card_total_cost.lbl_val.setText("—")
        recorded_cost = fmt_baht(metrics.get("cost", 0))
        estimated_cost = fmt_baht(metrics.get("provisional_cost", 0))
        cost_breakdown = tr(
            "บันทึกแล้ว {recorded} · ประมาณการ {estimated}",
            "Recorded {recorded} · Estimated {estimated}",
        ).format(recorded=recorded_cost, estimated=estimated_cost)
        self.card_total_cost.lbl_diff.setText(cost_breakdown if provisional_total else tr("บันทึกแล้ว · THB", "Recorded · THB"))
        self.card_total_cost.setToolTip(cost_breakdown)
        if not metrics_available:
            self.card_total_cost.lbl_diff.setText(unavailable)
            self.card_total_cost.setToolTip('')
        elif not quality.get("provisional_cost_available", True):
            incomplete = tr("ข้อมูลค่าใช้จ่ายยังไม่ครบ", "Cost data is incomplete")
            self.card_total_cost.lbl_diff.setText(incomplete)
            self.card_total_cost.setToolTip(incomplete)

        while self.printer_list_layout.count():
            item = self.printer_list_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        toner_colors = {"C": C_TONER_C, "Y": C_TONER_Y, "M": C_TONER_M, "K": C_TONER_K}
        # Indicator colours work well as large dots, but need more contrast as text.
        pending_text = QColor(C_STATUS_PENDING).darker(195).name()
        state_labels = {
            "online": (tr("ออนไลน์", "Online"), QColor(C_STATUS_ONLINE).darker(145).name(),
                       tr("เชื่อมต่อและอ่านข้อมูลได้", "Connected and reading successfully")),
            "offline": (tr("ไม่เชื่อมต่อ", "Offline"), C_STATUS_OFFLINE,
                        tr("ตรวจสอบเครือข่ายหรือดูสถานะการอ่านใน Settings", "Check the network or reading status in Settings")),
            "stale": (tr("ข้อมูลล่าช้า", "Overdue"), pending_text,
                      tr("รอการอ่านข้อมูลรอบถัดไป", "Waiting for the next scheduled read")),
            "syncing": (tr("กำลัง Sync", "Syncing"), C_ACCENT,
                        tr("กำลังอ่านข้อมูลจากเครื่องพิมพ์", "Reading from the printer")),
            "pending": (tr("รอข้อมูล", "Awaiting data"), pending_text,
                        tr("ยังไม่มีการอ่านข้อมูลที่สำเร็จ", "No successful reading yet")),
        }
        for device in devices:
            row = _OverviewPrinterRow()
            row.allow_readings = self._show_printer_readings
            raw_state = str(device.get("status") or "pending").casefold()
            state_text, state_color, fallback_detail = state_labels.get(
                raw_state, state_labels["pending"]
            )
            error = web_error_code(device.get("last_error"))
            identity = serial_warning(device.get("last_error"))
            if identity:
                state_text = tr("ตรวจ Serial", "Check serial")
                state_color = pending_text
            elif error:
                state_text += tr(" · ตรวจ Web", " · Check Web")
                if raw_state == "online":
                    state_color = pending_text
            name = QLabel(str(device.get("name") or f"เครื่อง {int(device.get('slot', 0)) + 1}"))
            name.setFont(fnt(F_MD, True))
            name.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            name.setTextFormat(Qt.TextFormat.PlainText)
            name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            name.setMinimumWidth(0)
            host_value = str(device.get("host") or "")
            name.setToolTip(f"{name.text()}\nSerial: {device.get('serial') or '—'} · IP: {host_value or '—'}")

            status = QLabel(f"● {state_text}")
            status.setFont(fnt(F_SM, True))
            status.setStyleSheet(
                text_styles.label(state_color, background='transparent', border='none')
            )
            status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            sync_at = device.get("last_success_at")
            snmp_at = device.get("last_snmp_read_at")
            if identity or error:
                detail = (identity or web_warning(error)) + "\n" + (
                    tr("อ่าน Web สำเร็จล่าสุด {time}", "Last successful Web read {time}").format(time=display_time(sync_at))
                    if sync_at else tr("ยังไม่มีผลอ่าน Web ที่สำเร็จ", "No successful Web read yet")
                )
            elif sync_at:
                detail = tr("ซิงค์ล่าสุด {time}", "Last sync {time}").format(time=display_time(sync_at))
            elif snmp_at:
                detail = tr("อ่านสถานะล่าสุด {time}", "Last status read {time}").format(time=display_time(snmp_at))
            else:
                detail = fallback_detail
            status.setToolTip(detail)

            toner = device.get("toner") if isinstance(device.get("toner"), dict) else {}
            toner_panel = QWidget()
            toner_panel.setObjectName("overview_toner_group")
            toner_panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            toner_panel.setAccessibleName(tr("ระดับหมึก", "Toner levels"))
            toner_bars = QHBoxLayout(toner_panel)
            toner_bars.setContentsMargins(0, 0, 0, 0)
            toner_bars.setSpacing(4)
            for key in ("C", "Y", "M", "K"):
                toner_bars.addWidget(_OverviewTonerBar(
                    key, toner.get(key), toner_colors[key], height=32 if self._roomy_overview else 24,
                ), 1)

            pinned = self._pinned_reading(device) if device.get("pinned_readings") else None
            row.set_content(name, status, toner_panel, self._printer_readings(row, device, detail), pinned)
            row.setAccessibleDescription(
                f"{name.text()}; {state_text}; {detail}; "
                f"Serial {device.get('serial') or '—'}; IP {host_value or '—'}"
            )
            self.printer_list_layout.addWidget(row, 1)
        if not devices:
            no_device = QLabel("ยังไม่ได้ตั้งค่าเครื่องพิมพ์")
            no_device.setAlignment(Qt.AlignmentFlag.AlignCenter)
            no_device.setStyleSheet(text_styles.label(C_TEXT3, padding='18px'))
            self.printer_list_layout.addWidget(no_device)

        self._redraw_bar()
        self._refresh_read_action()
        self.lbl_time.setText(datetime.now().strftime("%H:%M:%S"))
        apply_language(self)
        self._layout_metrics(self.width(), self.height() >= 680)


PageOverview = PageOverviewV2
