from datetime import date, timedelta

from PyQt6.QtCharts import QHorizontalBarSeries
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtWidgets import QApplication, QLabel, QScrollArea, QWidget

from i18n import tr
from ui.pages.overview import PageOverviewV2
from ui.styles.tokens import PAGE_OVERVIEW_MARGIN_B


def test_overview_fits_six_metrics_and_switches_detail_panels_on_narrow_windows():
    app = QApplication.instance() or QApplication([])
    page = PageOverviewV2(lambda: None)
    devices = [
        {"slot": slot, "name": name, "status": "online", "toner": {"C": 61, "Y": 78, "M": 42, "K": 100},
         "snmp_total": 213471 if slot == 0 else None, "paper_status": "attention", "paper_trays": ("Tray 2",),
         "paper_tray_issues": (("Tray 1", "low"), ("Tray 2", "empty"),
                               ("Tray 3", "empty"), ("Tray 4", "empty"), ("Bypass Tray", "empty"))}
        for slot, name in enumerate(("C368", "C458", "C450i"))
    ]
    buckets = {
        (date(2026, 12, 1) + timedelta(days=index)).isoformat(): {"machines": [index, index + 4, 0]}
        for index in range(14)
    }
    summary = {
        "devices": devices,
        "trend": {"available": True, "granularity": "day", "buckets": buckets,
                  "machine_names": [device["name"] for device in devices]},
        "metrics": {"total": 850000, "cost": 1234567.89, "provisional_total": 1614,
                    "print_available": True, "copy_available": True},
    }
    page._apply_summary(summary)
    assert tr("วันนี้", "Today") in page.card_total_usage.lbl_diff.text()
    page._ov_filter = "month"
    page._apply_summary(summary)
    assert tr("ยอดชั่วคราว +1,614", "Provisional +1,614") in page.card_total_usage.lbl_diff.text()
    assert tr("วันนี้", "Today") not in page.card_total_usage.lbl_diff.text()

    def fits(widget):
        return widget.isVisible() and page.rect().contains(widget.mapTo(page, QPoint())) and (
            page.rect().contains(widget.mapTo(page, widget.rect().bottomRight()))
        )

    page.resize(1212, 800)
    page.show()
    app.processEvents()
    assert not page.findChildren(QScrollArea)
    assert not page.overview_tabs.isVisible()
    assert len(page._summary_cards) == 6 and all(fits(card) for card in page._summary_cards)
    assert fits(page.printer_card) and fits(page.trend_card) and fits(page.view_bar)
    assert page.printer_card.geometry().right() < page.trend_card.geometry().left()
    assert page.printer_card.height() == page.trend_card.height()
    assert page.rect().bottom() - page.trend_card.geometry().bottom() == PAGE_OVERVIEW_MARGIN_B
    roomy_heights = [card.height() for card in page._summary_cards]
    assert min(roomy_heights) >= 68
    wide_chart_height = page.trend_card.height()
    rows = [page.printer_list_layout.itemAt(index).widget()
            for index in range(page.printer_list_layout.count())]
    assert len(rows) == 3
    readings = [row.findChild(QWidget, "overview_printer_readings") for row in rows]
    assert all(fits(reading) for reading in readings)
    assert readings[0].findChild(QLabel, "overview_printer_meter").text() == "213,471"
    assert readings[1].findChild(QLabel, "overview_printer_meter").text() == "—"
    paper = readings[0].findChild(QLabel, "overview_printer_paper")
    empty, low = paper.text().splitlines()
    assert "Tray 2, Tray 3, Tray 4, Bypass Tray" in empty
    assert "Tray 1" in low
    assert [series.count() for series in page.view_bar.chart().series()] == [14, 14, 14]

    page.resize(1212, 510)
    app.processEvents()
    assert all(fits(card) and 54 <= card.height() < roomy
               for card, roomy in zip(page._summary_cards, roomy_heights, strict=True))
    assert fits(page.printer_card) and fits(page.trend_card)
    assert all(reading.isHidden() for reading in readings)
    assert all(fits(bar) for row in rows for bar in row.findChildren(QWidget, "overview_toner_bar"))
    assert page.trend_card.height() < wide_chart_height
    assert page.rect().bottom() - page.trend_card.geometry().bottom() == PAGE_OVERVIEW_MARGIN_B

    page.resize(824, 510)
    app.processEvents()
    assert page.overview_tabs.isVisible(), [
        (child.objectName(), child.minimumSizeHint(), child.minimumSize(), child.size())
        for child in (page, page.summary_strip, page.printer_card, page.trend_card, page.view_bar, page._overview_actions)
    ]
    assert all(fits(card) for card in page._summary_cards)
    assert fits(page.printer_card) and not page.trend_card.isVisible()
    assert all(reading.isHidden() for reading in readings)
    page.overview_tabs.setCurrentIndex(1)
    app.processEvents()
    assert fits(page.trend_card) and fits(page.view_bar) and not page.printer_card.isVisible()

    page.resize(1212, 800)
    app.processEvents()
    assert fits(page.printer_card) and fits(page.trend_card)
    assert all(fits(reading) for reading in readings)
    page.close()


def test_overview_single_observed_period_compares_recorded_values_without_inventing_zeros():
    _qt_app = QApplication.instance() or QApplication([])
    page = PageOverviewV2(lambda: None)
    page._apply_summary({
        "trend": {
            "available": True,
            "granularity": "month",
            "machine_names": ["C368 (SERIAL1)", "C458 (SERIAL2)", "C450i (SERIAL3)"],
            "buckets": {
                "2026-11": {"machines": [None, None, None]},
                "2026-12": {"machines": [500, None, 0], "provisional_machines": [25, None, 0]},
            },
        },
    })
    chart = page.view_bar.chart()
    series, = chart.series()
    assert isinstance(series, QHorizontalBarSeries)
    values, = series.barSets()
    assert [values.at(index) for index in range(values.count())] == [0, 525]
    axis, = chart.axes(Qt.Orientation.Vertical)
    assert axis.categories() == ["C450i · 0", "C368 · 525"]
    assert page._trend_title.text().endswith("12/2026")
    page.close()


def test_overview_pinned_readings_fit_and_failed_filter_clears_old_amounts(monkeypatch):
    app = QApplication.instance() or QApplication([])
    page = PageOverviewV2()
    devices = [
        {"slot": i, "name": f"Printer {i}", "status": "online",
         "pinned_readings": {"counter.total.total": 123, "counter.total.copy": 25},
         "paper_tray_issues": (("Tray 1", "empty"), ("Tray 2", "low"), ("Tray 3", "unavailable"))}
        for i in range(3)
    ]
    page._apply_summary({
        "devices": devices, "metrics": {"total": 1234, "provisional_total": 2},
        "quality": {"provisional_cost_available": False},
    })
    assert page.card_total_cost.lbl_val.text() == "—"
    assert "0.00" not in page.card_total_cost.toolTip()
    page.resize(795, 490)
    page.show()
    app.processEvents()
    for index in range(3):
        row = page.printer_list_layout.itemAt(index).widget()
        assert row.findChild(QWidget, "overview_pinned_reading").isHidden()
        for bar in row.findChildren(QWidget, "overview_toner_bar"):
            assert bar.visibleRegion().boundingRect().height() == bar.height()
    page.resize(1500, 930)
    app.processEvents()
    assert all(panel.isVisible() for panel in page.findChildren(QWidget, "overview_pinned_reading"))
    monkeypatch.setattr(page.summary_reader, "request", lambda *_: page._summary_failed("test failure"))
    page._set_ov_filter("month")
    assert page.overview_retry.isVisible()
    assert all(card.lbl_val.text() == "—" for card in page._summary_cards)
    page.close()
