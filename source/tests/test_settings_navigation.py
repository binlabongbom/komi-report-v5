"""Exercise the shared tab shell and the forms it hosts."""

import pytest
from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication, QAbstractButton

import database
from ui.settings import fleet as fleet_page
from ui.settings import page as settings_page
from i18n import apply_language, set_language
from pages import PageSettings
from test_settings_v5 import _WebServiceDouble
from ui.cloud_reports import CloudReportsWidget
from ui.page_tabs import PageTabs
from v5_pages import PageSettingsV5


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
    expected = ["ทั่วไป", "การทำงานอัตโนมัติ", "สถานะและประวัติ", "การตั้งค่าเครือข่าย", "ขั้นสูง", "Error list"] if language == "th" else [
        "General", "Automation", "Status and history", "Network settings", "Advanced", "Error list",
    ]
    assert [settings.section_tabs.tabText(i) for i in range(6)] == expected
    assert isinstance(settings.section_tabs, PageTabs)
    assert settings.section_tabs.tabBar().tabRect(0).left() == 0
    assert settings.fleet_content.billing_editor.isVisibleTo(settings)
    settings.section_tabs.setCurrentIndex(1)
    QApplication.processEvents()
    assert settings.activity.timeline_page.isVisibleTo(settings)
    assert settings.fleet_content.schedule_task_editor.isVisibleTo(settings)
    assert settings.activity.tabs.count() == 4
    assert not settings.fleet_content.billing_editor.isVisibleTo(settings)
    settings.section_tabs.setCurrentIndex(2)
    assert settings.activity.isVisibleTo(settings)
    settings.activity.tabs.setCurrentWidget(settings.activity.counter_review_page)
    assert settings.activity.counter_reviews.isVisibleTo(settings)
    settings.section_tabs.setCurrentIndex(3)
    assert settings.fleet_content.web_task_editor.isVisibleTo(settings)
    assert not settings.fleet_content.support_task_editor.isVisibleTo(settings)
    settings.section_tabs.setCurrentIndex(4)
    assert settings.fleet_content.support_task_editor.isVisibleTo(settings)


def test_schedule_shortcut_opens_editor_in_the_same_settings_window(settings):
    settings.show_activity()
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
    for tab in (settings.section_tabs, settings.activity.tabs, reports.tabs, reports.usage_tabs):
        assert isinstance(tab, PageTabs)
        assert tab.tabPosition() == tab.TabPosition.North
        assert not tab.tabBar().expanding()
        assert tab.tabBar().mapTo(tab, QPoint(0, 0)).x() <= 2
        assert tab.tabBar().tabRect(0).left() == 0
    reports.close()



def test_windows_settings_use_thai_font_without_changing_the_rest_of_the_app(monkeypatch, tmp_path):
    from PyQt6.QtGui import QFontDatabase, QFontInfo
    from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

    from ui.styles import tokens, typography
    from ui.styles.application import build_qss

    app = QApplication.instance() or QApplication([])
    thai_fonts = QFontDatabase.families(QFontDatabase.WritingSystem.Thai)
    family = next((font for font in ("Prompt", "Leelawadee UI", "Noto Sans Thai", "Tahoma") if font in thai_fonts), None)
    if not family:
        pytest.skip("No supported Thai UI font installed on this runner")
    monkeypatch.setattr(tokens, "IS_WINDOWS", True)
    monkeypatch.setattr(fleet_page, "web_service_manager", lambda: _WebServiceDouble(tmp_path))
    monkeypatch.setattr(fleet_page, "configure_autostart", lambda *a, **kw: tmp_path / "autostart")

    host = QWidget()
    host.setStyleSheet(build_qss())
    layout = QVBoxLayout(host)
    outside = QLabel("ข้อมูลทั่วไป")
    layout.addWidget(outside)
    outside.ensurePolished()
    original = outside.font()

    page = PageSettingsV5(PageSettings(), host)
    layout.addWidget(page)
    host.resize(1060, 900)
    host.show()

    content = page.fleet_content
    app.processEvents()
    for widget in (content.autostart, content.autostart_status, page.section_tabs.tabBar()):
        assert widget.font().family() == family
        assert QFontInfo(widget.font()).family() == family
    assert outside.font() == original
    assert typography.windows_settings_font_family() == family

    # Tabs mounted lazily still receive the font, including labels with
    # stacked combining marks, without changing translation or text.
    page.section_tabs.setCurrentIndex(3)
    app.processEvents()
    label = QLabel("พื้นที่ ตั้งค่า ผู้ใช้", page.network_page.widget())
    label.ensurePolished()
    assert label.font().family() == family
    assert label.text() == "พื้นที่ ตั้งค่า ผู้ใช้"
    assert label.sizeHint().height() >= label.fontMetrics().height()
    host.close()
    app.processEvents()
