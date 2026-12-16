"""Exercise the shared tab shell and the forms it hosts."""

import pytest
from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QAbstractButton, QApplication
from test_settings_v5 import _WebServiceDouble

import database
from i18n import apply_language, set_language
from pages import PageSettings
from ui.cloud_reports import CloudReportsWidget
from ui.page_tabs import PageTabs
from ui.settings import fleet as fleet_page
from ui.settings import page as settings_page
from v5_pages import PageSettingsV5


@pytest.mark.parametrize("background,foreground", [("#171717", "#eeeeee"), ("#ffffff", "#171717")])
def test_windows_automation_contrast(request, monkeypatch, background, foreground):
    from PyQt6.QtGui import QColor, QPalette

    from ui.styles import tokens
    from ui.styles.application import build_qss, configure_desktop_appearance

    app = QApplication.instance() or QApplication([])
    original = app.palette()
    scheme = app.styleHints().colorScheme()
    monkeypatch.setattr(tokens, "IS_WINDOWS", True)
    role = QPalette.ColorRole
    try:
        simulated = QPalette(original)
        for key in (role.Window, role.Base, role.Button):
            simulated.setColor(key, QColor(background))
        for key in (role.WindowText, role.Text, role.ButtonText):
            simulated.setColor(key, QColor(foreground))
        app.setPalette(simulated)
        configure_desktop_appearance(app)
        page = request.getfixturevalue("settings")
        page.setStyleSheet(build_qss() + page.styleSheet())
        page.section_tabs.setCurrentIndex(1)
        app.processEvents()
        host = page.schedule_page.widget()
        panel = page.reader_members
        assert host.isVisible() and panel.isVisible()
        for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
            assert host.palette().color(group, role.Window).lightness() > 215
            assert panel.note.palette().color(group, role.WindowText).lightness() < 100
            assert panel.table.palette().color(group, role.Base).lightness() > 215
            assert panel.table.palette().color(group, role.Text).lightness() < 100
        # Also render the area behind the member panel, where Windows previously
        # painted a black rectangle behind the heading and checkbox.
        assert host.grab().toImage().pixelColor(4, panel.y() + 4).lightness() > 215
    finally:
        if hasattr(app.styleHints(), "setColorScheme"):
            app.styleHints().setColorScheme(scheme)
        app.setPalette(original)


@pytest.fixture
def settings(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    set_language("th")
    monkeypatch.setattr(fleet_page, "web_service_manager", lambda: _WebServiceDouble(tmp_path))
    monkeypatch.setattr(fleet_page, "configure_autostart", lambda *a, **kw: tmp_path / "autostart")
    monkeypatch.setattr(fleet_page, "confirm_shared_settings", lambda *_: True)
    from services.device_config import DeviceConfig, DeviceConfigRepository
    database.set_cfg("company_name", "Synthetic settings company")
    DeviceConfigRepository().replace_all([DeviceConfig(0, "Synthetic Printer", "192.0.2.10")])
    page = PageSettingsV5(PageSettings())
    page.resize(824, 768)
    page.show()
    app.processEvents()
    yield page
    page.close()
    app.processEvents()
    set_language("th")


@pytest.mark.parametrize("language", ["th", "en"])
def test_sections_use_one_tab_shell_and_share_the_schedule(settings, language):
    set_language(language)
    apply_language(settings)
    expected = ["ทั่วไป", "การทำงานอัตโนมัติ", "สถานะและประวัติ", "การตั้งค่าเครือข่าย", "ขั้นสูง", "รหัสข้อผิดพลาด"] if language == "th" else [
        "General", "Automation", "Status and history", "Network settings", "Advanced", "Error codes",
    ]
    assert [settings.section_tabs.tabText(i) for i in range(6)] == expected
    assert isinstance(settings.section_tabs, PageTabs)
    assert settings.section_tabs.tabBar().tabRect(0).left() == 0
    assert settings.fleet_content.billing_editor.isVisibleTo(settings)
    settings.section_tabs.setCurrentIndex(1)
    QApplication.processEvents()
    assert settings.activity.timeline_page.isVisibleTo(settings)
    assert settings.fleet_content.schedule_task_editor.isVisibleTo(settings)
    assert settings.activity.views.count() == settings.activity.view_mode.count() == 5
    assert not settings.fleet_content.billing_editor.isVisibleTo(settings)
    settings.section_tabs.setCurrentIndex(2)
    assert settings.activity.isVisibleTo(settings)
    settings.activity.view_mode.setCurrentIndex(settings.activity.views.indexOf(settings.activity.counter_review_page))
    assert settings.activity.counter_reviews.isVisibleTo(settings)
    settings.section_tabs.setCurrentIndex(3)
    assert settings.fleet_content.web_task_editor.isVisibleTo(settings)
    assert not settings.fleet_content.support_task_editor.isVisibleTo(settings)
    settings.section_tabs.setCurrentIndex(4)
    assert settings.advanced_tools.isVisibleTo(settings)
    assert not settings.fleet_content.support_task_editor.isVisibleTo(settings)


def test_schedule_shortcut_opens_editor_in_the_same_settings_window(settings):
    settings.show_activity()
    settings.activity.view_mode.setCurrentIndex(0)
    button = next(button for button in settings.activity.findChildren(QAbstractButton)
                  if button.text() == "ตั้งเวลาอ่านข้อมูล" and button.isVisibleTo(settings))
    button.click()
    QApplication.processEvents()
    assert settings.section_tabs.currentIndex() == 1
    assert settings.fleet_content.schedule_editor.isVisibleTo(settings)
    assert settings.schedule_page.verticalScrollBar().value() > 0


def test_tab_switch_preserves_unsaved_values_then_save_keeps_form_open(settings, monkeypatch):
    notices = []
    monkeypatch.setattr(settings_page, "show_compact_information", lambda *args: notices.append(args))
    field = settings.fleet_content.billing_day
    field.setValue(17)
    settings.section_tabs.setCurrentIndex(1)
    assert notices
    assert settings.section_tabs.currentIndex() == 0
    assert field.value() == 17
    settings.fleet_content.billing_save_button.click()
    assert database.get_cfg("billing_day") == "17"
    assert settings.fleet_content.billing_editor.isVisibleTo(settings)
    settings.section_tabs.setCurrentIndex(1)
    assert settings.section_tabs.currentIndex() == 1
    settings.fleet_content._schedule_row_controls[0][0].setText("Edited window")
    settings.fleet_content._cancel_section("schedule")
    assert settings.fleet_content.schedule_task_editor.isVisibleTo(settings)
    assert settings.fleet_content._schedule_row_controls[0][0].text() != "Edited window"


def test_embedded_plan_still_refreshes_when_status_tab_is_hidden(settings, monkeypatch):
    calls = []
    monkeypatch.setattr(settings.activity, "refresh_timeline", lambda: calls.append(True))
    settings.section_tabs.setCurrentIndex(1)
    calls.clear()
    assert not settings.activity.isVisible()
    settings.activity._refresh_if_visible()
    assert calls == [True]


def test_unchanged_refresh_preserves_schedule_controls_and_cancel_restores_edits(settings):
    settings.section_tabs.setCurrentIndex(1)
    content = settings.fleet_content
    original_controls = tuple(content._schedule_row_controls)
    original_name = original_controls[0][0].text()
    content.refresh_from_config()
    assert tuple(content._schedule_row_controls) == original_controls
    original_controls[0][0].setText('Unsaved schedule edit')
    content._cancel_section('schedule')
    assert content._schedule_row_controls[0][0].text() == original_name
    assert content._schedule_row_controls[0][0] is not original_controls[0][0]


@pytest.mark.parametrize("width", [824, 1080, 1205])
def test_settings_and_report_tabs_start_at_the_left_edge(settings, width):
    settings.resize(width, 768)
    reports = CloudReportsWidget()
    reports.resize(width, 768)
    reports.show()
    QApplication.processEvents()
    for tab in (settings.section_tabs, reports.tabs, reports.usage_tabs):
        assert isinstance(tab, PageTabs)
        assert tab.tabPosition() == tab.TabPosition.North
        assert not tab.tabBar().expanding()
        assert tab.tabBar().mapTo(tab, QPoint(0, 0)).x() <= 2
        assert tab.tabBar().tabRect(0).left() == 0
    reports.close()
