import pytest
from PyQt6.QtWidgets import QLabel

from i18n import apply_language, set_language
from ui.cloud_reports import CloudReportsWidget


@pytest.mark.parametrize("staged", [False, True])
def test_report_headings_and_tabs_switch_thai_english_and_back(staged):
    widget = CloudReportsWidget(staged=staged)
    try:
        def labels():
            return {label.text() for label in widget.overview_page.findChildren(QLabel)
                    if label.objectName() == "cloud_panel_title"}

        for language, title, tabs, graph in (
            ("th", "รายงาน", ["ภาพรวม", "ผู้ใช้", "เครื่องพิมพ์", "การใช้งาน", "ค่าที่อ่านจากเครื่อง"],
             "แนวโน้มการพิมพ์และถ่ายเอกสาร"),
            ("en", "Reports", ["Overview", "Users", "Printers", "Usage", "Printer readings"],
             "Print / Copy timeline"),
            ("th", "รายงาน", ["ภาพรวม", "ผู้ใช้", "เครื่องพิมพ์", "การใช้งาน", "ค่าที่อ่านจากเครื่อง"],
             "แนวโน้มการพิมพ์และถ่ายเอกสาร"),
        ):
            set_language(language)
            apply_language(widget)
            assert widget._header_title.title.text() == title
            assert [widget.tabs.tabText(i) for i in range(widget.tabs.count())] == tabs
            assert graph in labels()
            assert widget.tabs.currentIndex() == 0
    finally:
        widget.close()
