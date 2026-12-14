import pytest
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox

import database
import i18n
from ui.background_read import LatestRead
from ui.settings.legacy import PageSettings
from ui.settings.page import PageSettingsV5
from ui.styles.application import build_qss


@pytest.fixture
def advanced(tmp_path):
    qt = QApplication.instance() or QApplication([])
    original, language = database.get_db_path(), i18n.get_language()
    database.set_db_path(tmp_path / "advanced.db")
    database.init_db()
    page = PageSettingsV5(PageSettings())
    page.setStyleSheet(build_qss() + page.styleSheet())
    page.resize(1280, 720)
    page.show()
    page.section_tabs.setCurrentIndex(4)
    qt.processEvents()
    try:
        yield qt, page, page.advanced_tools
    finally:
        page.hide()
        for reader in page.findChildren(LatestRead):
            reader.shutdown()
        if page.loaded_activity is not None:
            page.loaded_activity.audit.reader.shutdown()
        page.deleteLater()
        qt.sendPostedEvents(page, QEvent.Type.DeferredDelete)
        database.set_db_path(original)
        i18n.set_language(language)


def test_general_cancel_keeps_other_unsaved_form_and_legacy_defaults(advanced):
    qt, page, _ = advanced
    page.section_tabs.setCurrentIndex(0)
    qt.processEvents()
    form = page.fleet_content
    assert form.billing_day.value() == database.get_billing_day()
    assert form.waste.value() == database.get_waste_paper_pct()
    original = form.autostart.isChecked()
    day = form.billing_day.value()
    draft = 12 if day != 12 else 13
    form.autostart.click()
    form.billing_day.setValue(draft)
    form._cancel_section("billing")
    assert form.autostart.isChecked() != original
    assert form.billing_day.value() == day
    assert form._dirty_sections == {"autostart"}
    form.billing_day.setValue(draft)
    form._cancel_section("autostart")
    assert form.autostart.isChecked() == original
    assert form.billing_day.value() == draft
    assert form._dirty_sections == {"billing"}


def test_network_controls_fit_compact_window_in_both_languages(advanced):
    qt, page, _ = advanced
    page.resize(800, 650)
    page.section_tabs.setCurrentIndex(3)
    for language in (i18n.THAI, i18n.ENGLISH):
        i18n.set_language(language)
        i18n.apply_language(page)
        qt.processEvents()
        assert page.network_page.isVisible()
        assert page.network_page.horizontalScrollBar().maximum() == 0


def test_advanced_navigation_fits_each_form_and_keeps_selection(advanced):
    qt, page, tools = advanced
    legacy = page.legacy
    panels = {"database": legacy.database_card, "history": legacy.config_log_card,
              "archive": page.archive_settings, "updates": page.updates,
              "parser": legacy._parser_card, "logs": legacy._runtime_card,
              "reset": legacy._maintenance_card}
    assert set(tools.keys) == set(panels)
    assert tools.menu.isVisible() and tools.selector.isHidden()
    assert legacy.database_card.isVisible() and "advanced.db" in legacy.db_summary.text()
    assert not legacy._btn_reset_db.isVisible()
    for lang in (i18n.THAI, i18n.ENGLISH):
        i18n.set_language(lang)
        i18n.apply_language(page)
        for index, key in enumerate(tools.keys):
            button = tools.buttons.button(index)
            assert button.isVisible() and not button.icon().isNull()
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            qt.processEvents()
            assert tools.selector.currentData() == key
            assert [k for k, panel in panels.items() if panel.isVisible()] == [key]
            assert tools.details.currentWidget().horizontalScrollBar().maximum() == 0, (lang, key)
    page.show_updates()
    assert page.updates.isVisible()
    # The offscreen platform can enforce a wide minimum for the outer tabs.
    # Constrain both dimensions to exercise the compact selector there too.
    page.resize(630, 390)
    qt.processEvents()
    assert tools.menu.isHidden() and tools.selector.isVisible()
    assert page.updates.isVisible()
    tools.selector.setCurrentIndex(tools.keys.index("logs"))
    legacy.log_retention_days.setValue(42)
    qt.processEvents()
    assert tools.details.currentWidget().horizontalScrollBar().maximum() == 0
    page.resize(1280, 720)
    qt.processEvents()
    assert tools.buttons.checkedId() == tools.keys.index("logs")
    assert legacy.log_retention_days.isVisible() and legacy.log_retention_days.value() == 42


def test_settings_language_switch_preserves_open_controls_and_filtered_error(advanced):
    qt, page, _tools = advanced
    page.section_tabs.setCurrentIndex(3)
    content = page.fleet_content
    content.web_advanced_toggle.setChecked(True)
    for language, caption in (("en", "Port settings"), ("th", "ตั้งค่าพอร์ต")):
        i18n.set_language(language)
        i18n.apply_language(page)
        qt.processEvents()
        assert content.web_advanced_toggle.text() == caption
        assert content.web_advanced_panel.isVisible()
        assert page.section_tabs.currentIndex() == 3

    page.section_tabs.setCurrentIndex(5)
    errors = page.error_list_page
    errors.search.setText("revocation")
    assert 0 < errors.table.rowCount() < len(errors.entries)
    errors.table.selectRow(0)
    code = errors.table.item(0, 0).text()
    count = errors.table.rowCount()
    for language in ("en", "th", "en"):
        i18n.set_language(language)
        i18n.apply_language(page)
        qt.processEvents()
        assert errors.table.rowCount() == count and errors.search.text() == "revocation"
        assert errors.table.item(errors.table.currentRow(), 0).text() == code
        assert errors.details.toPlainText().startswith(code) and errors.copy_button.isEnabled()
        assert all(any("ก" <= c <= "๙" for c in entry.problem + entry.check + entry.action)
                   == (language == "th") for entry in errors.entries)
        assert errors.count_label.text() == i18n.tr(f"แสดง {count} / {len(errors.entries)} รหัส",
                                                    f"{count} / {len(errors.entries)} codes")


def test_history_reloads_and_cancelled_reset_preserves_data(advanced, monkeypatch):
    qt, page, tools = advanced
    with database._open() as db:
        db.execute("INSERT INTO config_log (config_key, old_value, new_value, changed_at) "
                   "VALUES ('billing_day', '28', '31', '2026-12-11 10:20:00')")
    tools.select("history")
    qt.processEvents()
    table = page.legacy.log_table
    assert table.item(0, 2).text() == "28" and table.item(0, 3).text() == "31"
    tools.select("reset")
    prompts = []
    def decline_second(*args):
        prompts.append(args[1])
        return QMessageBox.StandardButton.Yes if len(prompts) == 1 else QMessageBox.StandardButton.No
    monkeypatch.setattr(QMessageBox, "question", decline_second)
    monkeypatch.setattr(page.legacy, "_automatic_database_backup", lambda *_: pytest.fail("cancelled"))
    page.legacy._btn_reset_db.click()
    assert len(prompts) == 2
    assert database.get_config_log(1)[0]["new_value"] == "31"


def test_general_settings_defers_other_panels_and_builds_advanced_once(tmp_path):
    qt = QApplication.instance() or QApplication([])
    original = database.get_db_path()
    database.set_db_path(tmp_path / "lazy_settings.db")
    database.init_db()
    made = []

    def factory():
        made.append(PageSettings())
        return made[-1]

    page = PageSettingsV5(factory)
    try:
        page.show()
        qt.processEvents()
        assert page.section_tabs.currentIndex() == 0
        assert page.loaded_activity is None and not made
        assert page.fleet_content.schedule_section is None
        assert page.fleet_content.network_section is None
        assert not {"advanced_tools", "updates", "error_list_page", "audit"} & vars(page).keys()
        for index in (4, 0, 4):
            page.section_tabs.setCurrentIndex(index)
            qt.processEvents()
        assert made == [page.legacy_content]
        assert page.advanced_tools.isVisible()
        page.section_tabs.setCurrentIndex(1)
        qt.processEvents()
        activity = page.loaded_activity
        assert activity is not None
        page.section_tabs.setCurrentIndex(2)
        qt.processEvents()
        assert page.loaded_activity is activity and activity.isVisible()
    finally:
        page.hide()
        for reader in page.findChildren(LatestRead):
            reader.shutdown()
        if page.loaded_activity is not None:
            page.loaded_activity.audit.reader.shutdown()
        page.deleteLater()
        qt.sendPostedEvents(page, QEvent.Type.DeferredDelete)
        database.set_db_path(original)
