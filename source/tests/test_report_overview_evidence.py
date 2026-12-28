from datetime import date, timedelta

from PyQt6.QtGui import QFontMetrics
from PyQt6.QtWidgets import QApplication

from i18n import tr
from services.device_config import DeviceConfig
from services.monthly_history import MonthlyUsage
from services.raw_counter_history import UsageMeterBaseline
from services.report_chart_models import build_overview_timeline
from ui.cloud_reports import CloudReportsWidget


def usage(day, **values):
    fields = dict(device_slot=0, period_start=day, period_end=day, total=0,
                  a3_color=0, a3_bw=0, a4_color=0, a4_bw=0, scan=0, gross_cost=0,
                  net_cost=0, day_count=0, incomplete_days=0)
    return MonthlyUsage(**(fields | values))


def set_report_data(report, records, day, **kwargs):
    report.set_data(records=records, daily_records=records, subjects=(),
                    period=(day.isoformat(), day.isoformat()), last_sync_at=None, **kwargs)


def test_overview_cost_displays_recorded_and_estimated_amounts_in_both_cost_views():
    app = QApplication.instance() or QApplication([])
    day = date(2026, 12, 11)
    period = (usage(day, total=10, day_count=1, net_cost=15, gross_cost=16,
                    provisional_days=1, provisional_total=2,
                    provisional_net_cost=2422, provisional_gross_cost=2480),)
    report = CloudReportsWidget()
    report.resize(960, 720)
    report.show()
    set_report_data(report, period, day, devices=())
    app.processEvents()
    card = report.overview_kpis["total_cost"]
    assert card.lbl_val.text() == "฿2,437.00"
    recorded = tr("บันทึกแล้ว", "Recorded")
    estimated = tr("ประมาณการ", "Estimated")
    assert card.lbl_detail.text() == f"{recorded} ฿15.00 · {estimated} ฿2,422.00"
    assert card.lbl_detail.height() >= card.lbl_detail.heightForWidth(card.lbl_detail.width())
    cells = report.overview_kpi_panel.layout()
    for row in range(cells.rowCount()):
        cards = [item.widget() for column in range(cells.columnCount())
                 if (item := cells.itemAtPosition(row, column)) is not None]
        assert len({(item.y(), item.height()) for item in cards}) <= 1

    report.ensure_tab(3)
    report.usage_waste_checkbox.setChecked(False)
    assert card.lbl_val.text() == "฿2,496.00"
    assert card.lbl_detail.text() == f"{recorded} ฿16.00 · {estimated} ฿2,480.00"
    report.close()


def test_overview_distinguishes_held_missing_price_and_confirmed_zero():
    app = QApplication.instance() or QApplication([])
    day = date(2026, 12, 11)
    report = CloudReportsWidget()
    report.resize(1120, 720)
    report.show()
    held = usage(day, held_days=1, incomplete_days=1)
    recorded = usage(day, device_slot=1, day_count=1, total=4, net_cost=6)
    missing_price = usage(day, device_slot=2, provisional_days=1,
                          provisional_total=2, provisional_cost_available=False)
    pages = report.overview_kpis["total_usage"]
    cost = report.overview_kpis["total_cost"]
    pending = tr("ข้อมูลไม่ครบ", "Incomplete data")

    set_report_data(report, (held,), day, devices=())
    app.processEvents()
    assert pages.lbl_val.text() == cost.lbl_val.text() == "—"
    assert pages.lbl_detail.toolTip() == cost.lbl_detail.text() == pending

    set_report_data(report, (held, recorded, missing_price), day, devices=())
    assert pages.lbl_val.text() == "6"
    assert pending in pages.lbl_detail.toolTip()
    assert cost.lbl_val.text() == "฿6.00"
    assert cost.lbl_detail.text().endswith(tr("ยอดไม่ครบ", "Partial total"))

    set_report_data(report, (usage(day, day_count=1),), day, devices=())
    assert pages.lbl_val.text() == "0"
    assert cost.lbl_val.text() == "฿0.00"
    assert pending not in cost.lbl_detail.text()
    report.close()


def test_overview_timeline_marks_only_visible_days_with_estimated_averages():
    first = date(2026, 12, 1)
    remark = ("ค่าเฉลี่ยประมาณการเฉพาะวันที่ไม่มีข้อมูล Web",)
    records = tuple(usage(first + timedelta(days=index), print_a4_color=1,
                          remarks=remark if index in {0, 14} else ()) for index in range(16))
    model = build_overview_timeline(records)
    assert model.estimated
    assert model.day_labels[-2:] == ("15/12*", "16/12")
    assert model.categories[-4:] == ("15/12* P", "15/12* C", "16/12 P", "16/12 C")
    assert sum(model.series[0].values) == 14
    assert not build_overview_timeline(records[:-2] + (records[-1],)).estimated


def test_opening_meter_label_and_date_fit_in_both_usage_tables():
    app = QApplication.instance() or QApplication([])
    day = date(2026, 12, 11)
    report = CloudReportsWidget()
    report.resize(1160, 720)
    report.show()
    report.tabs.setCurrentIndex(3)
    set_report_data(report, (usage(day, total=2, day_count=1),), day,
                    devices=(DeviceConfig(0, "C368", "192.0.2.10"),),
                    usage_meter_baselines=(UsageMeterBaseline(0, day, 478501),))
    app.processEvents()
    for table in (report.usage_monthly_table, report.usage_printer_table):
        opening_row = table.rowCount() - 1
        item = table.item(opening_row, 0)
        assert item.text() == tr("มิเตอร์เริ่มต้น", "Opening meter")
        assert "11/12/2026" in item.toolTip()
        fm = QFontMetrics(table._left.font())
        assert table.columnWidth(0) >= fm.horizontalAdvance(item.text()) + 8
        assert table.item(opening_row, table.columnCount() - 1).text() == "—"
    assert report.usage_monthly_table.item(0, 12).text() == "2"
    report.close()
