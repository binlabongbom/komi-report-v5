"""Change the actual Desktop language selector without reloading a report."""
from dataclasses import replace
from types import MethodType

import pytest
from PyQt6.QtWidgets import QComboBox, QStackedWidget, QVBoxLayout, QWidget

import app as desktop
from excel_export_fixture import report_for
from i18n import set_language
from test_report_ui_states import deliver
from ui.cloud_reports import CloudReportsWidget


@pytest.fixture
def language_shell(monkeypatch):
    # Use the real language handler and clean-page refresh decision. A QWidget
    # shell isolates unrelated registration/polling/tray and performs no network IO.
    shell = QWidget()
    shell._quitting = False
    shell._dirty_pages = set()
    shell.stack = QStackedWidget(shell)
    shell.language_combo = QComboBox(shell)
    shell.language_combo.addItem("ไทย", "th")
    shell.language_combo.addItem("English", "en")
    shell._refresh_visible_page = MethodType(desktop.MainWindow._refresh_visible_page, shell)
    shell._language_changed = MethodType(desktop.MainWindow._language_changed, shell)
    monkeypatch.setattr(desktop.MainWindow, "_refresh_sidebar_role", lambda self: None)
    shell.language_combo.currentIndexChanged.connect(shell._language_changed)
    layout = QVBoxLayout(shell)
    layout.addWidget(shell.language_combo)
    layout.addWidget(shell.stack)
    yield shell
    shell.close()


@pytest.mark.parametrize("initial", ["th", "en"])
@pytest.mark.parametrize("state", ["summary", "empty", "loading", "slow", "error"])
def test_same_widget_language_switch_relabels_authored_usage_without_data_reload(language_shell, monkeypatch, initial, state):
    set_language(initial)
    shell = language_shell
    shell.language_combo.blockSignals(True)
    shell.language_combo.setCurrentIndex(0 if initial == "th" else 1)
    shell.language_combo.blockSignals(False)
    report = report_for(users=1, days=1, printers=1)
    report = replace(report, devices=(replace(report.devices[0], name="เม.ย."),),
                     subjects=tuple(replace(row, subject_name="พร้อมใช้งาน") for row in report.subjects))
    widget = CloudReportsWidget(staged=True)
    shell.stack.addWidget(widget)
    shell._page_widgets = [widget]
    deliver(widget, report, 3, empty=state == "empty")
    if state in ("loading", "slow"):
        widget.set_loading(True)
        if state == "slow":
            widget._show_slow_loading()
    if state == "error":
        widget.show_error("Synthetic source error: เม.ย.")
    table = widget.usage_monthly_table
    saved_items = tuple(table.item(0, column) for column in range(table.columnCount()))
    saved_text = tuple(item.text() if item else None for item in saved_items)
    revision = widget._data_revision

    def forbidden(*args, **kwargs):
        pytest.fail("Switching language must not reload or re-aggregate a clean report")

    monkeypatch.setattr(widget, "set_data", forbidden)
    monkeypatch.setattr(widget, "_render_usage", forbidden)
    monkeypatch.setattr(widget, "_build_user_rows", forbidden)
    for language in (("en", "th") if initial == "th" else ("th", "en")):
        shell.language_combo.setCurrentIndex(0 if language == "th" else 1)
        assert table.groupedHeaderItem(0, 0).text() == ("เดือน" if language == "th" else "Month")
        assert table.groupedHeaderItem(0, 12).text() == ("รวม" if language == "th" else "Total")
        assert table.groupedHeaderItem(0, 13).text() == ("ค่าใช้จ่าย" if language == "th" else "Cost")
        assert table.groupedHeaderItem(1, 1).text() == ("A3 สี" if language == "th" else "A3 Color")
        assert widget.usage_device_filters[0].text() == "Slot 1 · เม.ย."
        assert widget.usage_filter_title.text() == ("เครื่องพิมพ์ที่แสดง" if language == "th" else "Displayed printers")
        assert all(controls[0].text() == ("ช่วงรายงาน · สูงสุด 12 เดือน" if language == "th" else
                                        "Report period · up to 12 months") for _layout, controls in widget._period_toolbars)
        assert all((start.text(), end.text()) == ("01/07/2026", "01/07/2026") for start, end in widget.period_edit_pairs)
        assert widget._data_revision == revision
        assert tuple(table.item(0, c) for c in range(table.columnCount())) == saved_items
        assert tuple(table.item(0, c).text() if table.item(0, c) else None
                     for c in range(1, table.columnCount())) == saved_text[1:]
        if state == "empty":
            message = "ยังไม่มีข้อมูลการใช้งานรายเดือน" if language == "th" else "No monthly usage data"
            assert table.item(0, 0).text() == table.item(0, 0).toolTip() == message
        else:
            assert table.item(0, 0).text() == "07/2026"
        if state == "error":
            assert widget.error_label.text() == "Synthetic source error: เม.ย."
            assert widget.loading_label.text() == ("โหลดไม่สำเร็จ · แสดงข้อมูลเดิม" if language == "th"
                                                  else "Load failed · Previous data shown")
        elif state in ("loading", "slow"):
            messages = (("ใช้เวลานานกว่าปกติ · ยังโหลดอยู่", "Taking longer · Still loading") if state == "slow"
                        else ("กำลังอัปเดตรายงาน…", "Updating reports…"))
            assert widget.loading_label.text() == messages[0 if language == "th" else 1]


@pytest.mark.parametrize("initial", ["th", "en"])
@pytest.mark.parametrize("tab", [1, 3])
def test_same_widget_matrix_headers_retranslate_without_changing_source_names_or_numbers(language_shell, monkeypatch, initial, tab):
    from PyQt6.QtWidgets import QLabel

    set_language(initial)
    shell = language_shell
    shell.language_combo.blockSignals(True)
    shell.language_combo.setCurrentIndex(0 if initial == "th" else 1)
    shell.language_combo.blockSignals(False)
    report = report_for(users=1, days=1, printers=2)
    report = replace(report, devices=tuple(replace(device, name="เม.ย.") for device in report.devices),
                     subjects=tuple(replace(row, subject_name="พร้อมใช้งาน") for row in report.subjects))
    widget = CloudReportsWidget(staged=True)
    shell.stack.addWidget(widget)
    shell._page_widgets = [widget]
    deliver(widget, report, tab)
    if tab == 1:
        table = widget.users_table
    else:
        widget.usage_tabs.setCurrentIndex(1)
        widget._toggle_usage_printer("slot:0")
        table = widget.usage_printer_table
    saved = tuple(table.item(0, c) for c in range(table.columnCount()))
    text = tuple(item.text() if item else None for item in saved)
    monkeypatch.setattr(widget, "set_data", lambda *a, **kw: pytest.fail("Locale change reloaded data"))
    for language in (("en", "th") if initial == "th" else ("th", "en")):
        shell.language_combo.setCurrentIndex(0 if language == "th" else 1)
        assert tuple(table.item(0, c) for c in range(table.columnCount())) == saved
        assert tuple(item.text() if item else None for item in saved) == text
        if tab == 1:
            assert table.item(0, 0).text() == "พร้อมใช้งาน"
        for identity, source_name, expanded in table._printer_groups:
            start, count = table.printer_columns[identity]
            header = table._group_right.cellWidget(0, start - 1).findChild(QLabel).text()
            assert header == (("ทุกเครื่อง" if language == "th" else "All printers") if identity == "all" else source_name)
            last_row = table._group_right.rowCount() - 1 if expanded else 1
            assert table.groupedHeaderItem(1 if expanded else last_row, start + count - 1).text() == ("ค่าใช้จ่าย" if language == "th" else "Cost")
            expected_action = (("ยุบรายละเอียด" if language == "th" else "Collapse details") if expanded else
                               ("ขยายรายละเอียด" if language == "th" else "Expand details"))
            assert table.toggle_buttons[identity].toolTip() == expected_action + " " + header
