"""Page UI; owns its widgets and their lifecycle."""
from __future__ import annotations

from functools import cached_property

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QStackedWidget, QVBoxLayout, QWidget

from i18n import apply_language, tr
from ui.components.notices import show_compact_information
from ui.page_tabs import PageHeading
from ui.page_tabs import PageTabs as QTabWidget
from ui.pages.activity import PagePipelineLog
from ui.settings.advanced import AdvancedTools
from ui.settings.billing_audit import PageBillingAudit
from ui.settings.fleet import PageFleetSettings
from ui.styles import settings as settings_styles
from ui.styles import text as text_styles
from ui.styles.tokens import F_2XL
from ui.styles.typography import windows_settings_font_family
from widgets import btn, fnt


class PageSettingsV5(QWidget):
    changed = pyqtSignal()
    sync_requested = pyqtSignal()
    parser_read_requested = pyqtSignal(int)

    def __init__(
        self,
        legacy_settings,
        parent=None,
        *,
        polling=None,
        registration_runtime=None,
        release_checks=None,
        read_action_available=None,
        offline_license_public_keys: dict[str, str] | None = None,
    ) -> None:
        super().__init__(parent)
        if family := windows_settings_font_family():
            self.setStyleSheet(settings_styles.settings_font(family))
        self.stack = QStackedWidget()
        self.fleet_content = PageFleetSettings(
            defer_editors=True,
            registration_runtime=registration_runtime,
            offline_license_public_keys=offline_license_public_keys,
        )
        self._polling = polling
        self._read_action_available = read_action_available
        self._legacy_factory = legacy_settings
        self._release_checks = release_checks
        self._audit_host = None
        general = self.fleet_content.layout()
        general.insertWidget(general.indexOf(self.fleet_content.billing_editor.parentWidget()) + 1,
                             self.fleet_content.autostart_program_card)
        general.addWidget(self.fleet_content.registration_summary.parentWidget())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.stack)
        self.fleet_content.changed.connect(self.changed)
        self.fleet_content.activity_requested.connect(self.show_activity)
        self.fleet_content.billing_audit_requested.connect(self.show_audit)
        self.fleet_content.advanced_tools_requested.connect(self.show_advanced)
        self._build_section_tabs(layout)

    @property
    def loaded_activity(self):
        return self.__dict__.get("activity")

    @cached_property
    def activity(self):
        page = PagePipelineLog(read_action_available=self._read_action_available)
        page.polling = self._polling
        page.page_title.hide()
        page.page_note.hide()
        page.layout().setContentsMargins(12, 12, 12, 12)
        page.sync_requested.connect(self.sync_requested)
        page.settings_requested.connect(self.show_schedule)
        timeline = page.timeline_scroll.takeWidget()
        timeline.layout().setContentsMargins(0, 0, 0, 0)
        self.schedule_page.widget().layout().insertWidget(0, timeline)
        page.timeline_scroll.deleteLater()
        self._mount(2, page)
        return page

    @cached_property
    def reader_members(self):
        from ui.reader_members import ReaderMembersPanel
        panel = ReaderMembersPanel()
        if self._polling is not None:
            panel.bind_runtime(self._polling)
        self.schedule_page.widget().layout().insertWidget(1, panel)
        return panel

    @cached_property
    def audit(self):
        panel = PageBillingAudit(embedded=True)
        self._audit_host = self._detail_page("ตรวจสอบรอบบิล", "", panel)
        self.stack.addWidget(self._audit_host)
        return panel

    @cached_property
    def legacy_content(self):
        factory = self._legacy_factory
        legacy = factory() if callable(factory) else factory
        legacy._read_action_available = self._read_action_available
        if hasattr(legacy, "changed"):
            legacy.changed.connect(self.changed)
        if hasattr(legacy, "parser_read_requested"):
            legacy.parser_read_requested.connect(self.parser_read_requested)
        return legacy

    @property
    def legacy(self):
        return self.legacy_content

    @cached_property
    def updates(self):
        from ui.update_panel import UpdatePanel
        panel = UpdatePanel(registration=self.fleet_content.registration_runtime, checks=self._release_checks)
        panel.title.hide()
        return panel

    @cached_property
    def archive_settings(self):
        from ui.archive_settings import ArchiveSettingsPanel
        panel = ArchiveSettingsPanel()
        panel.title.hide()
        return panel

    @cached_property
    def advanced_tools(self):
        embed = getattr(self.legacy_content, "set_v5_embed_mode", None)
        panels = embed() if callable(embed) else None
        tools = AdvancedTools({
            **(panels or {"database": self.legacy_content}),
            "archive": self.archive_settings, "updates": self.updates,
        })
        if panels:
            self.legacy_content.layout().addWidget(tools, 1)
            tools.selector.currentIndexChanged.connect(self._refresh_advanced_history)
        self._mount(4, self.legacy_content if panels else tools)
        return tools

    @cached_property
    def error_list_page(self):
        from ui.error_list import ErrorListPanel
        panel = ErrorListPanel()
        self._mount(5, panel)
        return panel

    def _mount(self, index, page):
        self.section_tabs.widget(index).layout().addWidget(page)
        page.show()

    def _prepare_section(self, index):
        # Materialize only the cached panels shown on this tab. The schedule
        # preview and activity log share one data reader.
        panels = {
            1: ("activity", "reader_members"),
            2: ("activity",),
            4: ("advanced_tools",),
            5: ("error_list_page",),
        }
        for name in panels.get(index, ()):
            getattr(self, name)
        if index in self._unmounted_sections:
            self._mount(index, self._unmounted_sections.pop(index))

    def _build_section_tabs(self, layout: QVBoxLayout) -> None:
        """Reuse the existing forms and handlers inside one page-tab shell."""
        content = self.fleet_content
        content.layout().itemAt(0).widget().hide()
        content.layout().setContentsMargins(14, 14, 14, 18)
        self.section_tabs = QTabWidget()
        self.section_tabs.setAccessibleName(tr("หมวดการตั้งค่า", "Settings sections"))
        self._section_index = 0

        def section(card: QWidget) -> QScrollArea:
            host = QWidget()
            body = QVBoxLayout(host)
            body.setContentsMargins(14, 14, 14, 18)
            body.setSpacing(12)
            body.addWidget(card)
            body.addStretch()
            return self._scroll_page(host)

        # Moving cards removes their old layout items without duplicating state.
        schedule_card = content.schedule_task_editor.parentWidget()
        content.support_task_editor.parentWidget().hide()
        self.schedule_page = section(schedule_card)
        self.network_page = section(content.web_program_card)
        for key in ("billing", "schedule", "web", "support"):
            content._task_buttons[key].hide()
            editor = content._task_editors[key]
            editor.setStyleSheet(settings_styles.transparent_editor(editor.objectName()))
            editor.layout().setContentsMargins(0, 8, 0, 0)

        # Attach each subtree only after its final parent is known. Building
        # the legacy stack first polished all forms, then reparented/polished
        # them again while the user waited on the first Settings visit.
        self.fleet = self._scroll_page(content)
        self._unmounted_sections = {}
        for index, (page, title) in enumerate((
            (self.fleet, "ทั่วไป"), (self.schedule_page, "การทำงานอัตโนมัติ"),
            (None, "สถานะและประวัติ"), (self.network_page, "การตั้งค่าเครือข่าย"),
            (None, "ขั้นสูง"), (None, "รหัสข้อผิดพลาด"),
        )):
            if index == 0:
                self.section_tabs.addTab(page, title)
                continue
            # Mount only the selected subtree into the styled main window.
            # Hidden forms keep their state, but do not all incur stylesheet
            # polish/layout in the first General navigation callback.
            host = QWidget()
            QVBoxLayout(host).setContentsMargins(0, 0, 0, 0)
            if page is not None:
                page.hide()
                self.destroyed.connect(page.deleteLater)
                self._unmounted_sections[index] = page
            self.section_tabs.addTab(host, title)
        self.stack.addWidget(self.section_tabs)
        self.stack.setCurrentWidget(self.section_tabs)

        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        self.heading = PageHeading("ตั้งค่า", "จัดการเครื่องพิมพ์ รอบบิล การอ่านข้อมูล และการทำงานของโปรแกรม")
        layout.insertWidget(0, self.heading)
        content._section_editor = "billing"
        content._set_active_editor("billing", force=True)
        self.section_tabs.currentChanged.connect(self._section_changed)
        self.section_tabs.tabBarClicked.connect(self._section_clicked)
        content.changed.connect(self._refresh_schedule_preview)
        apply_language(self)

    def _apply_i18n_visibility(self, _language):
        if "updates" in self.__dict__:
            self.updates._apply_i18n_visibility(_language)
        content = self.fleet_content
        content.autostart_section.apply_language()
        if content.network_section is not None:
            content.network_section.apply_language()
        if getattr(self, "_summary_language", None) != _language:
            self._summary_language = _language
            content._refresh_device_summary()
            content._refresh_task_summaries()
            content._refresh_web_access_status()
            if self._section_index == 1:
                self.activity.refresh_timeline()
        if content.schedule_section is not None:
            content.schedule_section.refresh_summary()
        content.registration_section.emergency_button.setProperty('i18n_data', True)
        content.registration_section.emergency_button.setText(tr('ขอใช้โหมดฉุกเฉิน…', 'Request Emergency mode…'))
        content.registration_section.emergency_button.setAccessibleName(tr('เปิดขั้นตอนขอใช้โหมดฉุกเฉิน', 'Open the Emergency mode request steps'))

    def _section_clicked(self, index: int) -> None:
        # currentChanged does not fire when re-clicking the active tab.
        if index == 2 and self._section_index == index:
            self.activity.show_audit_timeline()

    def _section_changed(self, index: int) -> None:
        content = self.fleet_content
        target = {0: "billing", 1: "schedule", 2: None, 3: "web", 4: "support", 5: None}[index]
        # Do not let navigation or a refresh discard edits, including the
        # Auto-start form nested in Advanced Settings.
        if index != self._section_index and content.has_unsaved_changes():
            self.section_tabs.blockSignals(True)
            self.section_tabs.setCurrentIndex(self._section_index)
            self.section_tabs.blockSignals(False)
            show_compact_information(
                self, tr("ยังไม่ได้บันทึก", "Unsaved changes"),
                tr("กรุณาบันทึกหรือยกเลิกการแก้ไขก่อนเปลี่ยนแท็บ", "Save or cancel your changes before switching tabs."),
            )
            return
        content._section_editor = target
        content.prepare_editor(target, self._polling)
        self._prepare_section(index)
        content._set_active_editor(target, force=True)
        self._section_index = index
        if index == 1:
            self.activity.refresh_timeline()
        elif index == 2:
            self.activity.show_audit_timeline()
        elif index == 4:
            self._refresh_advanced_history()
        apply_language(self)

    def _select_section(self, index: int) -> bool:
        self.section_tabs.setCurrentIndex(index)
        if self.section_tabs.currentIndex() != index:
            return False
        self.stack.setCurrentWidget(self.section_tabs)
        return True

    def _refresh_advanced_history(self, *_):
        if self.advanced_tools.selector.currentData() == "history":
            self.legacy_content._refresh_log()

    def _refresh_schedule_preview(self) -> None:
        if self._section_index == 1:
            self.activity.refresh_timeline()

    def show_schedule(self) -> None:
        if not self._select_section(1):
            return
        self.fleet_content.advanced_schedule_button.setChecked(True)
        QTimer.singleShot(0, lambda: self.schedule_page.ensureWidgetVisible(
            self.fleet_content.schedule_editor, 0, 16,
        ))

    def show_reader_members(self) -> None:
        if self._select_section(1):
            self.reader_members.schedule_refresh()
            QTimer.singleShot(0, lambda: self.schedule_page.verticalScrollBar().setValue(0))

    @staticmethod
    def _scroll_page(page: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidget(page)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        return scroll

    def _detail_page(
        self,
        title: str,
        description: str,
        content: QWidget,
        *,
        warning: bool = False,
    ) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        top = QHBoxLayout()
        back = btn("← กลับไปการตั้งค่า", "outline")
        back.setAccessibleName("กลับไปหน้าการตั้งค่าหลัก")
        back.clicked.connect(self.show_main)
        top.addWidget(back, 0, Qt.AlignmentFlag.AlignTop)
        copy = QVBoxLayout()
        heading = QLabel(title)
        heading.setFont(fnt(F_2XL, True))
        heading.setStyleSheet(text_styles.label('#102A43', border='none'))
        detail = QLabel(description)
        detail.setVisible(bool(description))
        detail.setWordWrap(True)
        detail.setStyleSheet(
            settings_styles.detail_warning(bool(warning))
        )
        copy.addWidget(heading)
        copy.addWidget(detail)
        top.addLayout(copy, 1)
        layout.addLayout(top)
        layout.addWidget(content, 1)
        return page

    def ensure_unlocked(self) -> bool:
        self.fleet_content.refresh_from_config()
        return True

    def has_unsaved_changes(self) -> bool:
        return self.fleet_content.has_unsaved_changes()

    def discard_unsaved_changes(self) -> None:
        self.fleet_content.discard_unsaved_changes()

    def show_main(self) -> None:
        if not self._select_section(0):
            return
        self.fleet_content.refresh_from_config()
        self.fleet_content._set_active_editor("billing", force=True)
        apply_language(self)

    def show_activity(self) -> None:
        already_active = self.section_tabs.currentIndex() == 2
        if self._select_section(2) and already_active:
            self.activity.show_audit_timeline()

    def show_audit(self) -> None:
        if not self._select_section(0):
            return
        self.audit.refresh()
        self.stack.setCurrentWidget(self._audit_host)
        apply_language(self._audit_host)

    def show_updates(self) -> None:
        if not self._select_section(4):
            return
        self.advanced_tools.select("updates")

    def show_advanced(self) -> None:
        if not self._select_section(4):
            return
        self.fleet_content._set_active_editor("support", force=True)
        refresh = getattr(self.legacy_content, "_refresh_ui", None)
        if callable(refresh):
            refresh()
        apply_language(self)

    def refresh(self) -> None:
        current = self.currentWidget()
        if current is self.loaded_activity:
            self.activity.refresh()
        elif current is self.__dict__.get("audit"):
            self.audit.refresh()
        else:
            self.fleet_content.refresh_from_config()

    @property
    def _authenticated(self):
        return True

    @_authenticated.setter
    def _authenticated(self, value):
        if hasattr(self.legacy_content, "_authenticated"):
            self.legacy_content._authenticated = True
        show_protected = getattr(self.legacy_content, "_set_protected_visible", None)
        if callable(show_protected):
            show_protected(True)

    def setCurrentWidget(self, widget: QWidget) -> None:
        if widget is self.__dict__.get("legacy_content"):
            self.show_advanced()
            return
        if widget is self.loaded_activity:
            self.show_activity()
        elif widget is self.__dict__.get("audit"):
            self.show_audit()
        else:
            self.show_main()

    def currentWidget(self) -> QWidget:
        if self.stack.currentWidget() is self._audit_host:
            return self.audit
        if self.section_tabs.currentIndex() == 2:
            return self.activity
        return self.fleet

    def widget(self, index: int) -> QWidget:
        return getattr(self, ("fleet", "activity", "audit", "legacy")[index])

    def count(self) -> int:
        return 4
