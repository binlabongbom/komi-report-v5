"""Activity UI; owns its widgets and their lifecycle."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from database import _open, get_cfg, get_db_path
from i18n import ITEM_TRANSLATABLE_ROLE, apply_language, tr
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.pipeline_log import PipelineEvent, pipeline_log
from services.runtime_snapshots import runtime_snapshots
from services.sync_schedule import DailyTimelineEntry, build_daily_timeline, schedule_mode_at, schedule_policy
from ui.styles import settings as settings_styles
from ui.styles import text as text_styles
from ui.styles.reports import LEGACY_FILTER_INPUTS
from ui.styles.tokens import C_GREEN, C_RED, C_TEXT2, F_2XL, F_MD, F_SM
from ui.web_read_status import web_error_code, web_warning
from widgets import ChevronComboBox, btn, fnt


class PagePipelineLog(QWidget):
    """Live observability for SNMP → Web → RAM cache → daily database."""

    sync_requested = pyqtSignal()
    settings_requested = pyqtSignal()
    STAGES = (
        ("ทุกขั้นตอน", None),
        ("ตรวจสถานะ (SNMP)", "SNMP"),
        ("อ่าน Meter (Web)", "WEB"),
        ("เก็บข้อมูล (RAM / DB)", "RAM_DB"),
        ("ผลอ่านร่วม (Sync)", "SYNC"),
        ("กฎระบบ", "POLICY"),
    )

    def __init__(
        self,
        repository: DeviceConfigRepository | None = None,
        cache: DailyCacheStore | None = None,
        parent=None,
        *, read_action_available=None,
    ) -> None:
        super().__init__(parent)
        self.polling = None
        self._read_action_available = read_action_available
        self.repository = repository or DeviceConfigRepository()
        self.cache = cache or DailyCacheStore()
        self._last_live_signature: tuple[object, ...] | None = None
        self._visible_events: list[PipelineEvent] = []
        self._build()
        self.timer = QTimer(self)
        self.timer.setInterval(15_000)
        self.timer.timeout.connect(self._refresh_if_visible)
        self.timer.start()
        self.refresh()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(14)
        self.page_title = QLabel("สถานะและประวัติการอ่าน")
        self.page_title.setFont(fnt(F_2XL, True))
        root.addWidget(self.page_title)
        self.page_note = QLabel(
            "เช็กว่าเครื่องใดอ่าน Meter สำเร็จ มีอะไรต้องทำหรือไม่ แล้วค่อยเปิดรายละเอียดเมื่อจำเป็น "
            "· Live Log เก็บเฉพาะรอบที่เปิดโปรแกรมนี้ สูงสุด 5,000 เหตุการณ์"
        )
        self.page_note.setWordWrap(True)
        self.page_note.setStyleSheet(text_styles.label(C_TEXT2))
        root.addWidget(self.page_note)

        toolbar = QHBoxLayout()
        self.view_mode = ChevronComboBox()
        self.view_mode.setStyleSheet(LEGACY_FILTER_INPUTS)
        self.view_mode.setMinimumWidth(215)
        self.view_mode.setAccessibleName("มุมมองสถานะและประวัติ")
        toolbar.addWidget(self.view_mode)
        toolbar.addStretch()
        root.addLayout(toolbar)
        self.views = QStackedWidget()
        def scrollable(content):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidget(content)
            return scroll
        self.timeline_scroll = self._timeline_tab()
        from ui.counter_review import CounterReviewPanel
        self.counter_reviews = CounterReviewPanel(self.repository, self.cache)
        self.counter_review_page = scrollable(self.counter_reviews)
        from ui.pages.reading_timeline import ReadingTimeline
        self.audit = ReadingTimeline()
        toolbar.addWidget(self.audit.filters)
        self.audit.filters.hide()
        for page, label in (
            (scrollable(self._status_tab()), "สถานะการอ่าน"),
            (scrollable(self._live_tab()), "ประวัติการอ่าน"),
            (scrollable(self._cache_tab()), "ข้อมูลวันนี้"),
            (self.counter_review_page, "ตรวจสอบมิเตอร์"),
            (self.audit, "ตรวจสอบ Timeline"),
        ):
            self.views.addWidget(page)
            self.view_mode.addItem(label)
        self.view_mode.currentIndexChanged.connect(self.views.setCurrentIndex)
        self.views.currentChanged.connect(lambda _index: self.refresh())
        root.addWidget(self.views, 1)

    def _apply_i18n_visibility(self, _language):
        for index, label in enumerate((
            tr("สถานะการอ่าน", "Reading status"), tr("ประวัติการอ่าน", "Reading history"),
            tr("ข้อมูลวันนี้", "Today's readings"), tr("ตรวจสอบมิเตอร์", "Meter review"),
            tr("ตรวจสอบ Timeline", "Timeline"),
        )):
            self.view_mode.setItemText(index, label)

    def _status_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(12)
        top = QHBoxLayout()
        self.status_banner = QLabel()
        self.status_banner.setWordWrap(True)
        top.addWidget(self.status_banner, 1)
        self.sync_button = btn("อ่านจากเครื่อง", "primary")
        self.sync_button.clicked.connect(self._request_sync)
        top.addWidget(self.sync_button)
        refresh_button = btn("รีเฟรช", "outline")
        refresh_button.clicked.connect(self.refresh_status)
        top.addWidget(refresh_button)
        layout.addLayout(top)

        schedule_row = QHBoxLayout()
        self.status_schedule = QLabel()
        self.status_schedule.setWordWrap(True)
        self.status_schedule.setStyleSheet(text_styles.label(C_TEXT2, padding='2px 4px'))
        schedule_row.addWidget(self.status_schedule, 1)
        settings_button = btn("ตั้งเวลาอ่านข้อมูล", "outline")
        settings_button.clicked.connect(self.settings_requested.emit)
        schedule_row.addWidget(settings_button)
        layout.addLayout(schedule_row)

        self.status_rows = QVBoxLayout()
        self.status_rows.setSpacing(10)
        layout.addLayout(self.status_rows)
        layout.addStretch()
        return page

    def _timeline_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        self.timeline_page = page
        scroll.setWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.timeline_status = QLabel("")
        self.timeline_status.setWordWrap(True)
        self.timeline_status.setStyleSheet(text_styles.label('#245268', background='#EEF6F9', padding='10px', font_weight='700'))
        top.addWidget(self.timeline_status, 1)
        refresh_button = btn("รีเฟรช", "outline")
        refresh_button.clicked.connect(self.refresh_timeline)
        top.addWidget(refresh_button)
        layout.addLayout(top)

        schedule_card = QFrame()
        schedule_card.setStyleSheet(
            settings_styles.PIPELINE_LOG_SCHEDULE_CARD
        )
        schedule_card.setObjectName("schedule_timeline_card")
        schedule_layout = QVBoxLayout(schedule_card)
        schedule_layout.setContentsMargins(14, 12, 14, 12)
        schedule_layout.setSpacing(8)
        schedule_heading = QLabel("แผนการอ่านข้อมูลวันนี้")
        schedule_heading.setFont(fnt(F_MD, True))
        schedule_layout.addWidget(schedule_heading)
        self.schedule_summary = QLabel()
        self.schedule_summary.setWordWrap(True)
        self.schedule_summary.setStyleSheet(text_styles.label('#475569'))
        schedule_layout.addWidget(self.schedule_summary)
        self.schedule_band = QFrame()
        self.schedule_band.setObjectName("schedule_timeline_band")
        self.schedule_band.setStyleSheet(settings_styles.PIPELINE_LOG_SCHEDULE_BAND)
        self.schedule_band_layout = QGridLayout(self.schedule_band)
        self.schedule_band_layout.setContentsMargins(0, 0, 0, 0)
        self.schedule_band_layout.setSpacing(3)
        schedule_layout.addWidget(self.schedule_band)
        self.schedule_notice = QLabel("เป็นแผนที่ตั้งไว้ · ผลการอ่านจริงดูได้จากแท็บ ประวัติการอ่าน")
        self.schedule_notice.setWordWrap(True)
        self.schedule_notice.setStyleSheet(text_styles.label('#64748B', font_size='12px'))
        schedule_layout.addWidget(self.schedule_notice)
        schedule_actions = QHBoxLayout()
        schedule_actions.addStretch()
        schedule_settings_button = btn("ตั้งเวลาอ่านข้อมูล", "outline")
        schedule_settings_button.clicked.connect(self.settings_requested.emit)
        schedule_actions.addWidget(schedule_settings_button)
        schedule_layout.addLayout(schedule_actions)
        layout.addWidget(schedule_card)

        self.next_poll_label = QLabel("")
        self.next_poll_label.setWordWrap(True)
        self.next_poll_label.setStyleSheet(text_styles.label(C_TEXT2, padding='2px 4px 8px'))
        layout.insertWidget(0, self.next_poll_label)

        self.timeline_detail_toggle = QCheckBox("แสดงตารางรายละเอียดตามช่วงเวลา")
        self.timeline_detail_toggle.toggled.connect(self._toggle_timeline_detail)
        layout.addWidget(self.timeline_detail_toggle)
        self.timeline_table = QTableWidget(0, 7)
        self.timeline_table.setHorizontalHeaderLabels(
            ["เวลา", "โหมด", "SNMP", "Web Connection", "RAM / Daily Cache", "Database", "หมายเหตุ"]
        )
        self.timeline_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.timeline_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.timeline_table.verticalHeader().setVisible(False)
        self.timeline_table.horizontalHeader().setStretchLastSection(True)
        self._stabilize_table(self.timeline_table)
        for column, width in enumerate((125, 110, 210, 230, 330, 260, 260)):
            self.timeline_table.setColumnWidth(column, width)
        layout.addWidget(self.timeline_table)
        self.timeline_table.setVisible(False)
        self.timeline_technical = self._technical_rules_section()
        layout.addWidget(self.timeline_technical)
        self.timeline_technical.hide()
        layout.addStretch()
        return scroll

    def _live_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(10)
        controls = QHBoxLayout()
        controls.setSpacing(10)
        self.device_filter = ChevronComboBox()
        self.device_filter.setStyleSheet(LEGACY_FILTER_INPUTS)
        self.device_filter.addItem("ทุกเครื่อง", None)
        for device in self.repository.list(enabled_only=True):
            self.device_filter.addItem(f"{device.name} ({device.host})", device.slot)
        self.device_filter.currentIndexChanged.connect(self.refresh_live)
        controls.addWidget(self.device_filter)
        self.stage_filter = ChevronComboBox()
        self.stage_filter.setStyleSheet(LEGACY_FILTER_INPUTS)
        self.stage_filter.setProperty("i18n_items", True)
        for label, stage in self.STAGES:
            self.stage_filter.addItem(label, stage)
        self.stage_filter.currentIndexChanged.connect(self.refresh_live)
        controls.addWidget(self.stage_filter)
        self.search = QLineEdit()
        self.search.setPlaceholderText("ค้นหาเหตุผล, counter หรือข้อความในเหตุการณ์...")
        self.search.textChanged.connect(self.refresh_live)
        controls.addWidget(self.search, 1)
        refresh_button = btn("รีเฟรช", "outline")
        refresh_button.clicked.connect(self.refresh_live)
        controls.addWidget(refresh_button)
        copy_button = btn("คัดลอก", "outline")
        copy_button.clicked.connect(self._copy_live)
        controls.addWidget(copy_button)
        clear_button = btn("ล้าง Live Log", "outline")
        clear_button.clicked.connect(self._clear_live)
        controls.addWidget(clear_button)
        layout.addLayout(controls)

        self.live_count = QLabel("")
        self.live_count.setStyleSheet(text_styles.label(C_TEXT2))
        layout.addWidget(self.live_count)
        self.live_table = QTableWidget(0, 5)
        self.live_table.setHorizontalHeaderLabels(
            [tr("เวลา", "Time"), tr("เครื่องพิมพ์", "Printer"),
             tr("อ่านโดย", "Read by"), tr("ผลลัพธ์", "Result"), tr("รายละเอียด", "Details")]
        )
        self.live_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.live_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.live_table.verticalHeader().setVisible(False)
        self.live_table.horizontalHeader().setStretchLastSection(True)
        self._stabilize_table(self.live_table)
        for column, width in enumerate((187, 174, 155, 95, 255)):
            self.live_table.setColumnWidth(column, width)
        layout.addWidget(self.live_table, 1)
        self.live_detail = QPlainTextEdit()
        self.live_detail.setReadOnly(True)
        self.live_detail.setPlaceholderText("คลิกเหตุการณ์เพื่อดู Stage, endpoint และรายละเอียดเชิงเทคนิค")
        self.live_detail.setMinimumHeight(92)
        self.live_detail.setMaximumHeight(132)
        self.live_detail.setStyleSheet(
            settings_styles.PIPELINE_LOG_LIVE_DETAIL
        )
        self.live_table.cellClicked.connect(self._show_live_detail)
        self.live_table.itemActivated.connect(
            lambda item: self._show_live_detail(item.row(), item.column())
        )
        layout.addWidget(self.live_detail)
        return page

    def _cache_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(10)
        hint = QLabel(tr(
            "เปรียบเทียบมิเตอร์เปิดวันกับค่าล่าสุด · ยอดที่ตรวจสอบได้บันทึกเมื่ออ่านสำเร็จ "
            "· คลิกแถวเพื่อดูรายละเอียดการอ่าน",
            "Compare opening and latest meters. Verified usage is saved after a successful read. "
            "Select a row for reading details.",
        ))
        hint.setWordWrap(True)
        hint.setStyleSheet(text_styles.label('#245268', background='#EEF6F9', padding='10px'))
        layout.addWidget(hint)
        refresh_button = btn("รีเฟรชข้อมูลวันนี้", "outline")
        refresh_button.clicked.connect(self.refresh_cache)
        layout.addWidget(refresh_button, 0, Qt.AlignmentFlag.AlignRight)
        self.cache_table = QTableWidget(0, 7)
        self.cache_table.setHorizontalHeaderLabels(
            ["เครื่อง / IP", "วันที่", "รอบ SNMP", "รอบ Web", "มิเตอร์เปิดวัน", "มิเตอร์ล่าสุด", "ยอดเพิ่ม"]
        )
        self.cache_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.cache_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.cache_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.cache_table.verticalHeader().setVisible(False)
        self._stabilize_table(self.cache_table)
        header = self.cache_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in enumerate((124, 106, 106, 128, 128, 106), start=1):
            self.cache_table.setColumnWidth(column, width)
        self.cache_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        layout.addWidget(self.cache_table, 1)
        self.cache_details = QPlainTextEdit()
        self.cache_details.setReadOnly(True)
        self.cache_details.setMinimumHeight(112)
        self.cache_details.setMaximumHeight(180)
        self.cache_details.setPlaceholderText(tr("เลือกเครื่องเพื่อดูรายละเอียดการอ่าน", "Select a printer to see reading details"))
        self.cache_table.itemSelectionChanged.connect(self._show_cache_details)
        self._cache_details_rows: list[str] = []
        layout.addWidget(self.cache_details)
        return page

    def _technical_rules_section(self) -> QFrame:
        section = QFrame()
        section.setObjectName("sync_technical_section")
        section.setStyleSheet(
            settings_styles.PIPELINE_LOG_SECTION
        )
        layout = QVBoxLayout(section)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(8)
        title = QLabel("รายละเอียดทางเทคนิค")
        title.setFont(fnt(F_MD, True))
        layout.addWidget(title)
        note = QLabel("กฎที่ใช้อยู่จริงสำหรับ Scheduler, Web Meter, Cache และการปิดข้อมูลรายวัน")
        note.setWordWrap(True)
        note.setStyleSheet(text_styles.label('#64748B'))
        layout.addWidget(note)
        self.rules_table = QTableWidget(0, 3)
        self.rules_table.setHorizontalHeaderLabels(["ขั้นตอน", "ค่าปัจจุบัน", "เงื่อนไข / ผลลัพธ์"])
        self.rules_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.rules_table.verticalHeader().setVisible(False)
        self.rules_table.horizontalHeader().setStretchLastSection(True)
        self._stabilize_table(self.rules_table)
        self.rules_table.setColumnWidth(0, 220)
        self.rules_table.setColumnWidth(1, 260)
        layout.addWidget(self.rules_table)
        return section

    @staticmethod
    def _stabilize_table(table: QTableWidget) -> None:
        """Keep every row on the same text origin and avoid Qt alternate-state jitter."""
        table.setAlternatingRowColors(False)
        table.setWordWrap(False)
        table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        table.verticalHeader().setDefaultSectionSize(34)
        table.horizontalHeader().setFixedHeight(40)

    @staticmethod
    def _align_log_item(item: QTableWidgetItem, row: int, *, centered: bool = False) -> None:
        alignment = Qt.AlignmentFlag.AlignCenter if centered else Qt.AlignmentFlag.AlignLeft
        item.setTextAlignment(alignment | Qt.AlignmentFlag.AlignVCenter)
        if row % 2:
            item.setBackground(QColor("#F7F8FA"))

    def _refresh_if_visible(self) -> None:
        if self.isVisible():
            self.refresh()
        elif self.timeline_page.isVisible():
            self.refresh_timeline()

    def show_audit_timeline(self):
        index = self.views.indexOf(self.audit)
        if self.view_mode.currentIndex() == index:
            self.refresh()
        else:
            self.view_mode.setCurrentIndex(index)

    def refresh(self) -> None:
        self.audit.filters.setVisible(self.views.currentWidget() is self.audit)
        if self.views.currentWidget() is self.counter_review_page:
            self.counter_reviews.refresh()
        elif self.views.currentIndex() == 0:
            self.refresh_status()
        elif self.views.currentIndex() == 1:
            self.refresh_live()
        elif self.views.currentIndex() == 2:
            self.refresh_cache()
        elif self.views.currentWidget() is self.audit:
            self.audit.refresh()

    @staticmethod
    def _display_time(value: str | None) -> str:
        if not value:
            return tr("ยังไม่มีข้อมูล", "No data yet")
        try:
            local = datetime.fromisoformat(value).astimezone().strftime("%d/%m/%Y %H:%M:%S")
            return tr("{time} น.", "{time}").format(time=local)
        except ValueError:
            return value.replace("T", " ")

    def _next_poll_for_device(self, device: DeviceConfig, now: datetime, interval: timedelta | None) -> str:
        if interval is None:
            return tr('ช่วงนี้ไม่มีรอบอ่านอัตโนมัติ', 'No automatic reading in this window')
        start_actions = {"เริ่มรอบตาม Schedule", "เริ่มรอบอ่านทันที"}
        latest = next(
            (
                event
                for event in pipeline_log.snapshot(limit=2_000)
                if event.device_slot == device.slot and event.action in start_actions
            ),
            None,
        )
        if latest is None:
            if device.last_checked_at or device.last_success_at:
                return tr("ระบบจะตรวจ SNMP ตามรอบที่กำหนด", "SNMP checks follow the configured schedule")
            return tr("รอ Scheduler เริ่มรอบแรก หรือกดอ่านจากเครื่อง", "Wait for the first scheduled read or select Read now")
        try:
            due = datetime.fromisoformat(latest.at) + interval
        except ValueError:
            return tr("รอ Scheduler รอบถัดไป", "Waiting for the next scheduled read")
        if due <= now:
            return tr("ถึงเวลาตรวจแล้ว · กำลังรอ Timer/คิว", "Check due · Waiting in the queue")
        return tr("SNMP รอบถัดไปประมาณ {time} น.", "Next SNMP check around {time}").format(time=due.strftime("%H:%M"))

    @staticmethod
    def _plain_error(value: str) -> str:
        from services.support_diagnostics import diagnose, safe_text
        diagnostic = diagnose(value)
        if diagnostic.code == 'operation_failed':
            return safe_text(value) or diagnostic.summary
        return f'{diagnostic.summary} [{diagnostic.error_code} / {diagnostic.code}]'

    @staticmethod
    def _clear_layout(layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _open_device_events(self, slot: int) -> None:
        self.view_mode.setCurrentIndex(1)
        index = self.device_filter.findData(slot)
        if index >= 0:
            self.device_filter.setCurrentIndex(index)
        self.refresh_live()

    def _status_for_device(
        self,
        device: DeviceConfig,
        state: dict | None,
        events: list[PipelineEvent],
        now: datetime,
        interval: timedelta | None,
    ) -> tuple[str, str, str, str, str]:
        latest_success = device.last_success_at or (state or {}).get("last_success")

        def unresolved(event: PipelineEvent) -> bool:
            if event.device_slot != device.slot or event.status != "error":
                return False
            # หลังแก้สิทธิ์สำเร็จให้คงเหตุการณ์เก่าในประวัติเท่านั้น
            # ไม่ใช้เวลา SNMP หรือผลอ่านที่อาจมาจากสมาชิกอื่นล้างคำเตือนที่ยังอยู่
            if event.stage == "WEB" and not device.last_error and device.last_success_at and web_error_code(event.value):
                try:
                    return datetime.fromisoformat(event.at) >= datetime.fromisoformat(device.last_success_at)
                except (TypeError, ValueError):
                    pass
            return True

        error_event = next(
            (event for event in events if unresolved(event)),
            None,
        )
        review_event = next(
            (
                event
                for event in events
                if event.device_slot == device.slot
                and event.status == "warning"
                and ("review" in event.action.lower() or "reconciliation" in event.action.lower())
            ),
            None,
        )
        status = (device.connection_status or "pending").lower()
        if status == "offline" or device.last_error or error_event:
            raw_reason = device.last_error or (error_event.value if error_event else "")
            from services.support_diagnostics import diagnose
            diagnostic = diagnose(raw_reason)
            web_failure = web_error_code(raw_reason)
            return (
                "อ่าน Web ไม่สำเร็จ" if web_failure else "เชื่อมต่อไม่ได้",
                web_warning(web_failure) if web_failure and diagnostic.code == "operation_failed" else self._plain_error(raw_reason),
                "#B42318",
                diagnostic.action,
                latest_success or "",
            )
        if review_event:
            return (
                "ต้องตรวจสอบ",
                "ข้อมูล Meter ต้องตรวจสอบก่อนนำไปใช้คิดค่าใช้จ่าย",
                "#B54708",
                "เปิดประวัติการอ่านและข้อมูลวันนี้เพื่อตรวจรายละเอียด",
                latest_success or "",
            )
        from services.collector_activation import desktop_collection_permitted
        if not desktop_collection_permitted():
            return (
                tr("ผลอ่านเดิม", "Previous reading") if latest_success else tr("ยังไม่มีผลอ่าน", "No reading yet"),
                tr("ผลอ่านที่บันทึกไว้ {at} · ไม่ใช่ผลอ่านรอบใหม่", "Saved reading {at} · Not a new reading").format(
                    at=self._display_time(latest_success)) if latest_success else
                    tr("ยังไม่มีผลอ่านที่สำเร็จให้แสดง", "No successful reading is available"),
                "#64748B",
                tr("ให้ผู้ดูแลตรวจความพร้อมก่อนเปิดการอ่านอัตโนมัติ", "Ask an administrator to review readiness before enabling automatic collection"),
                latest_success or "",
            )
        if status == "syncing":
            return ("กำลังอ่านข้อมูล", "ระบบกำลังอ่าน Meter ของเครื่องนี้", "#1769AA", "รอผลการอ่าน", latest_success or "")
        if not latest_success:
            return (
                "รอรอบแรก",
                "ยังไม่มีการอ่าน Web Meter ที่สำเร็จในรอบนี้",
                "#64748B",
                self._next_poll_for_device(device, now, interval),
                "",
            )
        return (
            "ปกติ",
            f"Web Meter ล่าสุด {self._display_time(latest_success)}",
            C_GREEN,
            self._next_poll_for_device(device, now, interval),
            latest_success,
        )

    def _can_request_sync(self) -> bool:
        from services.collector_activation import desktop_collection_permitted
        if self._read_action_available is not None:
            return self._read_action_available()
        return desktop_collection_permitted()

    def _request_sync(self) -> None:
        if self._can_request_sync():
            self.sync_requested.emit()
        else:
            self.refresh_status()

    def refresh_status(self) -> None:
        from services.collector_activation import desktop_collection_permitted
        permitted = desktop_collection_permitted()
        action_available = self._can_request_sync()
        self.sync_button.setEnabled(action_available)
        self.sync_button.setText(tr("อ่านจากเครื่อง", "Read from printers"))
        now = datetime.now().astimezone()
        snmp_minutes = max(1, int(get_cfg("snmp_interval_minutes", "5") or 5))
        policy = self._policy()
        mode = schedule_mode_at(now, policy)
        interval = policy.snmp_interval_at(now, timedelta(minutes=snmp_minutes))
        devices = self.repository.list(enabled_only=True)
        events = pipeline_log.snapshot(limit=2_000)
        rows: list[tuple[DeviceConfig, tuple[str, str, str, str, str]]] = []
        for device in devices:
            rows.append((device, self._status_for_device(device, self.cache.load(device.slot, date.today()), events, now, interval)))
        issues = sum(
            status in {"เชื่อมต่อไม่ได้", "อ่าน Web ไม่สำเร็จ", "ต้องตรวจสอบ"}
            for _device, (status, *_rest) in rows
        )
        waiting = sum(
            status in {"รอรอบแรก", "กำลังอ่านข้อมูล"}
            for _device, (status, *_rest) in rows
        )
        if not devices:
            headline = "ยังไม่มีเครื่องที่เปิดใช้งาน · ไปที่ตั้งค่าเพื่อเพิ่มเครื่องพิมพ์"
            style = settings_styles.REFRESH_STATUS_STYLE
        elif not permitted:
            headline = tr("พักการอ่านอัตโนมัติ · คลิกขวาบนการ์ดเครื่องที่หน้าอุปกรณ์เพื่อดูประวัติยอด Print",
                          "Automatic collection is paused. Right-click a printer card in Devices to view Print history.")
            style = settings_styles.REFRESH_STATUS_STYLE_INACTIVE
        elif not action_available:
            headline = tr("ยังเริ่มอ่านรอบใหม่ไม่ได้ · ตรวจสถานะการอ่านและสิทธิ์ที่แถบสถานะ",
                "A new read is unavailable. Check reading and access status in the sidebar.")
            style = settings_styles.REFRESH_STATUS_STYLE_INACTIVE
        elif issues:
            headline = tr("ต้องตรวจสอบ {issues}/{total} เครื่อง · ดูคำแนะนำในแต่ละรายการด้านล่าง",
                "Needs attention on {issues}/{total} printers · Follow each printer’s guidance below").format(
                    issues=issues, total=len(devices))
            style = settings_styles.REFRESH_STATUS_STYLE
        elif waiting:
            headline = f"กำลังเริ่มต้นการอ่าน · {waiting}/{len(devices)} เครื่องรอ Scheduler หรือกำลังอ่าน Meter"
            style = settings_styles.REFRESH_STATUS_STYLE_INACTIVE
        else:
            headline = f"ทุกเครื่องปกติ · {len(devices)} เครื่อง · Web Meter ล่าสุดตามรายการด้านล่าง"
            style = settings_styles.REFRESH_STATUS_STYLE_SUCCESS
        self.status_banner.setText(headline)
        self.status_banner.setStyleSheet(style)
        self.status_schedule.setText(
            f"{tr('ช่วงปกติ', 'Normal') if mode == 'Normal' else tr('ช่วงเร่งด่วน', 'Peak') if mode == 'Peak' else mode}"
            f" · SNMP ทุก {interval.total_seconds() / 60:g} นาที"
            if interval else tr("ช่วงนี้ไม่มีรอบอ่านอัตโนมัติ", "No automatic reading in this window")
        )
        if not permitted:
            self.status_schedule.setText(tr("แผนเวลาเป็นการตั้งค่าเท่านั้น · ยังไม่ยืนยันว่าจะมีการอ่านรอบถัดไป",
                "The schedule is a configuration only · A next reading is not confirmed"))
        self._clear_layout(self.status_rows)
        from services.computer_names import snapshot_readers
        readers = snapshot_readers(get_db_path(), {d.slot: snapshot for d in devices
            if (snapshot := runtime_snapshots.get(d.slot)) is not None and snapshot.serial == d.serial})
        for device, (status, description, colour, next_action, _latest_success) in rows:
            card = QFrame()
            card.setStyleSheet(
                settings_styles.PIPELINE_LOG_REFRESH_STATUS
            )
            body = QHBoxLayout(card)
            body.setContentsMargins(15, 12, 14, 12)
            body.setSpacing(12)
            copy = QVBoxLayout()
            name = QLabel(f"{device.name}  ·  {device.host}")
            name.setFont(fnt(F_MD, True))
            copy.addWidget(name)
            detail = QLabel(description)
            detail.setWordWrap(True)
            detail.setStyleSheet(text_styles.label('#475569'))
            copy.addWidget(detail)
            provenance = readers.get(device.slot)
            text = (tr("ผล Web ที่แสดง อ่านโดย {name} · {at}", "Displayed Web reading by {name} · {at}").format(
                name=provenance['name'], at=self._display_time(provenance['at'])) if provenance else
                tr("ผู้อ่าน: ยังไม่มีหลักฐานระบุคอมต้นทาง", "Reader: source computer is not yet available"))
            reader_label = QLabel(text)
            reader_label.setTextFormat(Qt.TextFormat.PlainText)
            reader_label.setProperty('i18n_data', True)
            reader_label.setWordWrap(True)
            reader_label.setStyleSheet(text_styles.label('#475569'))
            if provenance:
                reader_label.setToolTip(provenance['origin'])
            copy.addWidget(reader_label)
            action = QLabel(next_action)
            action.setWordWrap(True)
            action.setStyleSheet(text_styles.label('#64748B'))
            copy.addWidget(action)
            body.addLayout(copy, 1)
            marker = QLabel(status)
            marker.setAlignment(Qt.AlignmentFlag.AlignCenter)
            marker.setMinimumWidth(106)
            marker.setStyleSheet(text_styles.label(colour, font_weight='700', padding='7px 8px'))
            body.addWidget(marker)
            details_button = btn("ดูรายละเอียด", "outline")
            details_button.clicked.connect(lambda _checked=False, slot=device.slot: self._open_device_events(slot))
            body.addWidget(details_button)
            self.status_rows.addWidget(card)
        apply_language(self)

    def _policy(self):
        return schedule_policy(get_cfg)

    def refresh_timeline(self) -> None:
        now = datetime.now().astimezone()
        policy = self._policy()
        snmp_minutes = max(1, int(get_cfg("snmp_interval_minutes", "5") or 5))
        rows = build_daily_timeline(policy, snmp_minutes=snmp_minutes, now=now)
        from services.collector_activation import desktop_collection_permitted
        permitted = desktop_collection_permitted()
        self.timeline_status.setProperty('i18n_data', True)
        self.next_poll_label.setProperty('i18n_data', True)
        self.timeline_status.setText(tr('แผนเวลาวันที่ {day} · ดูความถี่ของแต่ละช่วงด้านล่าง',
            'Plan for {day} · Reading intervals are shown for each window').format(day=now.strftime('%d/%m/%Y')))
        self._render_schedule_band(rows, now)
        interval = policy.snmp_interval_at(now, timedelta(minutes=snmp_minutes))
        polling = self.polling
        if not permitted or (polling is not None and polling.is_paused):
            note = tr('พักการอ่านอัตโนมัติ', 'Automatic reading is paused')
        elif polling is None or not polling.timer.isActive():
            note = tr('ตัวอ่านอัตโนมัติยังไม่เริ่ม', 'Automatic reader is inactive')
        elif interval is None:
            note = tr('ตัวอ่านเปิดอยู่ · ช่วงนี้ไม่มีรอบอ่าน', 'Reader enabled · No scheduled readings now')
        else:
            devices = polling.collectable_devices()
            due = min((polling.last_poll.get(device.slot, now - interval) + interval
                       for device in devices), default=None)
            end = next((row.end_minute for row in rows[1:]
                        if row.start_minute <= now.hour * 60 + now.minute < row.end_minute), 0)
            if due is None:
                note = tr('ตัวอ่านเปิดอยู่ · ยังไม่มีเครื่องในคิว', 'Reader enabled · No printers queued')
            elif due <= now:
                note = tr('ตัวอ่านเปิดอยู่ · ถึงรอบตรวจ SNMP', 'Reader enabled · SNMP check due')
            elif due.date() == now.date() and due.hour * 60 + due.minute < end:
                note = tr('ตัวอ่านเปิดอยู่ · ตรวจ SNMP รอบถัดไปประมาณ {at}',
                          'Reader enabled · Next SNMP check around {at}').format(at=due.strftime('%H:%M'))
            else:
                note = tr('ตัวอ่านเปิดอยู่ · รอบถัดไปตามช่วงเวลาในแผน',
                          'Reader enabled · Next check follows the schedule')
        self.next_poll_label.setText(note)
        self.timeline_table.setRowCount(len(rows))
        current_clock = now.hour * 60 + now.minute
        for row, entry in enumerate(rows):
            values = (
                entry.time_range,
                self._timeline_mode(entry),
                entry.snmp,
                entry.web,
                entry.ram,
                entry.database,
                entry.note,
            )
            active = entry.start_minute <= current_clock < entry.end_minute
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if active:
                    item.setBackground(QColor("#E8F7F0"))
                    if column in (0, 1):
                        item.setForeground(QColor(C_GREEN))
                elif row % 2:
                    item.setBackground(QColor("#F7F8FA"))
                item.setTextAlignment(
                    (Qt.AlignmentFlag.AlignCenter if column in (0, 1) else Qt.AlignmentFlag.AlignLeft)
                    | Qt.AlignmentFlag.AlignVCenter
                )
                item.setData(ITEM_TRANSLATABLE_ROLE, True)
                self.timeline_table.setItem(row, column, item)
        self.refresh_rules()
        apply_language(self)
        # Settings mounts the schedule in Automation, outside this widget tree.
        if not self.isAncestorOf(self.timeline_table):
            apply_language(self.timeline_table.parentWidget())

    def _toggle_timeline_detail(self, visible: bool) -> None:
        self.timeline_table.setVisible(visible)
        self.timeline_technical.setVisible(visible)

    @staticmethod
    def _timeline_mode(entry: DailyTimelineEntry) -> str:
        return {
            "Normal": tr("ช่วงปกติ", "Normal"),
            "Peak": tr("ช่วงเร่งด่วน", "Peak"),
            "Daily rollover": tr("เปลี่ยนวัน", "Day rollover"),
        }.get(entry.mode, entry.mode)

    def _render_schedule_band(self, rows: tuple[DailyTimelineEntry, ...], now: datetime) -> None:
        while self.schedule_band_layout.count():
            item = self.schedule_band_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        current_clock = now.hour * 60 + now.minute
        self.schedule_summary.setProperty('i18n_data', True)
        self.schedule_summary.setText(tr('ความถี่ของแผนที่แสดง · สีเน้นหมายถึงเวลาขณะนี้ ไม่ยืนยันผลอ่านสำเร็จ',
            'Intervals in the displayed plan. Highlighting marks the current time, not a successful reading.'))
        for index, entry in enumerate(rows[1:]):
            active = entry.start_minute <= current_clock < entry.end_minute
            title = self._timeline_mode(entry)
            background, border = ("#E8F0FE", "#B7CAE8") if entry.mode == "Peak" else ("#F1F5F9", "#CBD5E1")
            if active:
                border = C_GREEN
            segment = QFrame()
            segment.setStyleSheet(
                settings_styles.pipeline_log_segment(background, border)
            )
            segment_layout = QVBoxLayout(segment)
            segment_layout.setContentsMargins(6, 6, 6, 6)
            segment_layout.setSpacing(2)
            span = QLabel(entry.time_range)
            span.setAlignment(Qt.AlignmentFlag.AlignCenter)
            span.setStyleSheet(text_styles.label('#475569', font_size='11px'))
            segment_layout.addWidget(span)
            name = QLabel(title)
            name.setProperty('i18n_data', True)
            name.setTextFormat(Qt.TextFormat.PlainText)
            name.setAlignment(Qt.AlignmentFlag.AlignCenter)
            name.setWordWrap(True)
            name.setFont(fnt(F_SM, True))
            segment_layout.addWidget(name)
            web = QLabel(f'{entry.snmp}\n{entry.web}' if entry.snmp != '—' else '')
            web.setAlignment(Qt.AlignmentFlag.AlignCenter)
            web.setWordWrap(True)
            web.setStyleSheet(text_styles.label('#475569', font_size='11px'))
            segment_layout.addWidget(web)
            self.schedule_band_layout.addWidget(segment, index // 5, index % 5)
            self.schedule_band_layout.setColumnStretch(index % 5, 1)

    @staticmethod
    def _event_text(event: PipelineEvent) -> str:
        return " ".join(
            (event.device_name, event.host, event.stage, event.action, event.target, event.value, event.detail, event.status,
             event.computer_name, event.reader_name)
        ).lower()

    def refresh_live(self) -> None:
        selected_slot = self.device_filter.currentData()
        selected_stage = self.stage_filter.currentData()
        search = self.search.text().strip().lower()
        events = pipeline_log.snapshot(limit=2_000)
        signature = (
            len(events),
            events[0].sequence if events else 0,
            selected_slot,
            selected_stage,
            search,
        )
        if signature == self._last_live_signature:
            return
        self._last_live_signature = signature
        filtered = [
            event
            for event in events
            if (selected_slot is None or event.device_slot == selected_slot)
            and (
                selected_stage is None
                or (selected_stage == "RAM_DB" and event.stage in {"RAM", "DB"})
                or event.stage == selected_stage
            )
            and (not search or search in self._event_text(event))
        ][:750]
        self._visible_events = filtered
        self.live_table.setRowCount(len(filtered))
        for row, event in enumerate(filtered):
            try:
                display_time = datetime.fromisoformat(event.at).astimezone().strftime("%d/%m/%Y %H:%M:%S")
            except ValueError:
                display_time = event.at.replace("T", " ")
            values = (
                display_time,
                event.device_name or "ระบบ",
                event.reader_name or '—',
                self._event_result(event),
                self._event_summary(event),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if column == 3:
                    item.setForeground(QColor(self._event_colour(event)))
                self._align_log_item(item, row, centered=column == 3)
                self.live_table.setItem(row, column, item)
        self.live_count.setText(
            f"แสดง {len(filtered):,} / {len(events):,} เหตุการณ์ล่าสุด · แถวใหม่อยู่ด้านบน · "
            "คลิกแถวเพื่อดูรายละเอียดเทคนิค"
        )
        if not filtered:
            self.live_detail.clear()
        apply_language(self)

    @staticmethod
    def _event_result(event: PipelineEvent) -> str:
        labels = {
            "ok": "สำเร็จ",
            "error": "ไม่สำเร็จ",
            "warning": "ต้องตรวจสอบ",
            "request": "กำลังอ่าน",
            "skip": "ข้ามรอบ",
        }
        return labels.get(event.status, "ข้อมูลระบบ")

    @staticmethod
    def _event_colour(event: PipelineEvent) -> str:
        return {
            "ok": C_GREEN,
            "error": C_RED,
            "warning": "#B54708",
            "request": "#1769AA",
            "skip": C_TEXT2,
        }.get(event.status, C_TEXT2)

    @staticmethod
    def _event_summary(event: PipelineEvent) -> str:
        if event.diagnostic:
            from services.support_diagnostics import diagnose
            diagnostic = diagnose(event.diagnostic)
            return f'{event.action} · {diagnostic.summary} [{diagnostic.error_code} / {diagnostic.code}]'
        summary = event.action
        if event.value and event.value not in {"—", "None"}:
            summary += f" · {event.value}"
        elif event.detail:
            summary += f" · {event.detail}"
        return summary

    def _show_live_detail(self, row: int, _column: int) -> None:
        if not 0 <= row < len(self._visible_events):
            return
        event = self._visible_events[row]
        self.live_detail.setPlainText(
            "\n".join(
                (
                    f"เวลา: {event.at}",
                    f"เครื่อง: {event.device_name or 'ระบบ'} {event.host}".strip(),
                    f"คอมที่ทำรายการ: {event.computer_name or '—'}",
                    f"อ่านโดย: {event.reader_name or '—'}",
                    f"Stage: {event.stage}",
                    f"Action: {event.action}",
                    f"Target: {event.target or '—'}",
                    f"Value: {event.value or '—'}",
                    f"Detail: {event.detail or '—'}",
                    event.diagnostic,
                )
            )
        )

    def _copy_live(self) -> None:
        # A copied failure includes the same full evidence as its detail pane.
        from services.support_diagnostics import safe_text
        rows = ["เวลา\tเครื่องพิมพ์\tคอมที่ทำรายการ\tอ่านโดย\tผลลัพธ์\tรายละเอียด"]
        for event in self._visible_events:
            try:
                stamp = datetime.fromisoformat(event.at).astimezone().strftime("%d/%m/%Y %H:%M:%S")
            except ValueError:
                stamp = event.at.replace("T", " ")
            rows.append(
                "\t".join((stamp, event.device_name or "ระบบ", event.computer_name or '—', event.reader_name or '—',
                           self._event_result(event), self._event_summary(event)))
            )
            rows.append(safe_text(f'Stage: {event.stage}\nTarget: {event.target}\nValue: {event.value}\nDetail: {event.detail}'))
            if event.diagnostic:
                rows.append(event.diagnostic)
        QApplication.clipboard().setText("\n".join(rows))

    def _clear_live(self) -> None:
        choice = QMessageBox.question(
            self,
            "ล้าง Live Log",
            "ล้างเฉพาะเหตุการณ์ของรอบที่เปิดโปรแกรมนี้\nไม่กระทบ Meter, Cache หรือ Billing",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if choice != QMessageBox.StandardButton.Yes:
            return
        pipeline_log.clear()
        pipeline_log.append(stage="POLICY", action="ล้าง Live Log", target="RAM ring buffer", status="info")
        self._last_live_signature = None
        self.refresh_live()

    @staticmethod
    def _total(payload: dict | None, section: str) -> object:
        values = (payload or {}).get(section, {})
        return values.get("counter.total.total", values.get("counter.total.print_page_total", "—"))

    def refresh_cache(self) -> None:
        devices = self.repository.list(enabled_only=True)
        today = date.today()
        selected_row = self.cache_table.currentRow() if self.cache_table.selectedItems() else -1
        selected_item = self.cache_table.item(selected_row, 0)
        selected_slot = selected_item.data(Qt.ItemDataRole.UserRole) if selected_item else None
        self.cache_table.blockSignals(True)
        self.cache_table.clearSelection()
        self.cache_table.setRowCount(len(devices))
        self._cache_details_rows.clear()
        with _open(commit=False) as conn:
            latest_rows = {
                device.slot: conn.execute(
                    """SELECT record_date,sample_count,error_count,incomplete,last_success
                       FROM daily_meter_records WHERE device_slot=?
                       ORDER BY record_date DESC LIMIT 1""",
                    (device.slot,),
                ).fetchone()
                for device in devices
            }
        for row, device in enumerate(devices):
            state = self.cache.load(device.slot, today)
            db_row = latest_rows.get(device.slot)
            if state:
                first_last = f"{self._display_time(state.get('first_success'))} / {self._display_time(state.get('last_success'))}"
                cache_status = f"{state.get('last_status', 'pending')} · RAM+disk"
                record_date = state.get("record_date", today.isoformat())
                heartbeat_count = state.get("heartbeat_count", 0)
                sample_count = state.get("sample_count", 0)
                error_count = state.get("error_count", 0)
            else:
                first_last = "—"
                cache_status = "ยังไม่มี Cache วันนี้"
                record_date = today.isoformat()
                heartbeat_count = sample_count = error_count = 0
            if db_row:
                db_last = f"{db_row[0]} · {db_row[1]} Web"
                db_state = "Packed วันนี้" if db_row[0] == today.isoformat() else (
                    "วันนี้ยังพักใน Cache (ปกติ)" if state else "รอข้อมูลวันนี้"
                )
                if db_row[3]:
                    db_state += " · incomplete"
            else:
                db_last = "ยังไม่มี Daily Record"
                db_state = "วันนี้ยังพักใน Cache" if state else "รอการอ่านสำเร็จ"
            values = (
                f"{device.name}\n{device.host}",
                date.fromisoformat(record_date).strftime("%d/%m/%Y"),
                str(heartbeat_count),
                str(sample_count),
                str(self._total(state, "opening")),
                str(self._total(state, "latest")),
                str(self._total(state, "delta")),
                get_cfg(f"snmp_total_oid_{device.slot}", "ยังไม่ Calibrate") or "ยังไม่ Calibrate",
                str(error_count),
                first_last,
                cache_status,
                db_last,
                db_state,
            )
            for column, value in enumerate(values[:7]):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, device.slot)
                self._align_log_item(item, row, centered=column > 0)
                self.cache_table.setItem(row, column, item)
            detail_labels = ("SNMP Total OID", "ข้อผิดพลาด", "อ่านสำเร็จครั้งแรก / ล่าสุด",
                             "สถานะข้อมูลที่อ่าน", "สรุปรายวันล่าสุด", "สถานะสรุปรายวัน")
            self._cache_details_rows.append(f"{device.name} · {device.host}\n" + "\n".join(
                f"{label} · {value}" for label, value in zip(detail_labels, values[7:], strict=True)
            ))
            if device.slot == selected_slot:
                self.cache_table.selectRow(row)
        self.cache_table.blockSignals(False)
        self.cache_table.resizeRowsToContents()
        self._show_cache_details()
        apply_language(self)

    def _show_cache_details(self) -> None:
        row = self.cache_table.currentRow()
        text = self._cache_details_rows[row] if self.cache_table.selectedItems() else ""
        self.cache_details.setPlainText(text)

    def refresh_rules(self) -> None:
        work_start = get_cfg("work_start", "08:00") or "08:00"
        work_end = get_cfg("work_end", "17:00") or "17:00"
        rules = (
            ("SNMP heartbeat", f"ทุก {get_cfg('snmp_interval_minutes', '5')} นาที", "อ่าน Total/Model/Serial และเพิ่ม heartbeat_count"),
            ("SNMP Total OID", "Auto-calibrate แยกรุ่น/เครื่อง", "เทียบ SNMP candidates กับ Web counter.total.total; ตรงกันแล้วจึงจำ OID"),
            ("Web ตามเวลา", "ขึ้นกับตัวเลือกของช่วง", "อ่านเมื่อถึงรอบหรือตรวจพบมิเตอร์เปลี่ยนตามแผน"),
            ("Total เพิ่ม", f"Web throttle {get_cfg('web_interval_minutes', '15')} นาที", "อ่าน Full Counter แล้วเพิ่ม sample_count"),
            ("Peak window", f"{work_start} / {work_end} ±30 นาที", f"ลด Web throttle เหลือ {get_cfg('peak_web_interval_minutes', '5')} นาที"),
            ("SNMP ไม่ตอบ", "Web fallback 5 ครั้ง", "ห่างครั้งละ 5 นาที แล้วเป็น Offline"),
            ("Offline", "ตรวจ SNMP ตามแผน", "จำกัด Web probe ซ้ำประมาณ 1 ชั่วโมง"),
            ("RAM / Daily Cache", "atomic JSON แยกเครื่อง/วัน", "เก็บ opening, latest, delta, counts และ errors"),
            ("เปลี่ยนวัน", "1 Daily Record / เครื่อง / วัน", "commit DB สำเร็จแล้วจึงลบ Cache วันเก่า"),
            ("ปิดโปรแกรม/เครื่องก่อนจบวัน", "ใช้ค่าล่าสุด", "Daily Record ระบุ incomplete; ไม่ประมาณค่าที่หาย"),
        )
        self.rules_table.setRowCount(len(rules))
        for row, values in enumerate(rules):
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                self._align_log_item(item, row)
                self.rules_table.setItem(row, column, item)
