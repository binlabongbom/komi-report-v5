import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtWidgets import QApplication, QLabel, QWidget
from PyQt6.QtTest import QTest

from i18n import set_language, tr
from ui.pages import overview as overview_page
from pages import PageOverview
from ui.styles.tokens import C_CARD, F_XL
from ui.styles.typography import configure_application_font


@pytest.fixture(scope="module", autouse=True)
def desktop_font():
    app = QApplication.instance() or QApplication([])
    previous = app.font()
    configure_application_font(app)
    yield
    app.setFont(previous)


def _refresh(page):
    page.refresh()
    for _ in range(400):
        if not page.summary_reader.busy:
            break
        QTest.qWait(5)
    assert not page.summary_reader.busy
    # งานอ่านเสร็จก่อน Qt จัดตำแหน่งป้ายข้อความที่เพิ่งเปลี่ยน
    QApplication.processEvents()


def _assert_text_fits(page):
    for card in page._summary_cards:
        assert page.summary_strip.rect().contains(card.geometry())
        assert not card.lbl_title.geometry().intersects(card.lbl_val.geometry())
        assert card.lbl_val.font().pointSize() >= F_XL
        for label in (card.lbl_title, card.lbl_val, card.lbl_diff):
            assert label.isVisible() and card.rect().contains(label.geometry())
            if label.wordWrap():
                assert label.heightForWidth(label.width()) <= label.height()
                for word in label.text().split():
                    assert label.fontMetrics().horizontalAdvance(word) <= label.contentsRect().width()
            elif label.textFormat() == Qt.TextFormat.RichText:
                assert label.sizeHint().width() <= label.width()
            else:
                assert label.fontMetrics().horizontalAdvance(label.text()) <= label.contentsRect().width(), label.text()


def _summary(
    *,
    source: str = "billing_ledger",
    held: int = 0,
    incomplete: int = 0,
    provisional: int = 0,
) -> dict:
    return {
        "trend": {
            "granularity": "day", "slots": [0], "machine_names": ["QA Printer"], "available": True,
            "buckets": {"2026-07-27": {"machines": [30], "provisional_machines": [provisional]}},
        },
        "all_monthly": {
            "2026-07": {
                "total": 30,
                "cost": 98.0,
                "display_total": 30 + provisional,
                "display_cost": 98.0 + provisional * 2,
            }
        },
        "filtered_months": [],
        "current_billing_month": "2026-07",
        "metrics": {
            "total": 30,
            "total_color": 10,
            "total_bw": 20,
            "cost": 98.0,
            "provisional_total": provisional,
            "provisional_color": provisional,
            "provisional_bw": 0,
            "provisional_cost": provisional * 2,
            "display_total": 30 + provisional,
            "display_color": 10 + provisional,
            "display_bw": 20,
            "display_cost": 98.0 + provisional * 2,
            "machines": [30],
        },
        "machine_names": ["QA Printer"],
        "machine_values": [30],
        "type_values": [5, 10, 5, 10, 0, 0],
        "top_users": [],
        "devices": [
            {
                "slot": 0,
                "name": "QA Printer",
                "model": "KM bizhub C450i",
                "status": "online",
                "last_success_at": "2026-07-27T16:00:00+07:00",
                "confirmed_total": 30,
                "provisional_total": provisional,
                "display_total": 30 + provisional,
                "display_cost": 98.0 + provisional * 2,
                "provisional_cost_available": True,
                "held_days": held,
            }
        ],
        "source": source,
        "quality": {
            "held_days": held,
            "incomplete_days": incomplete,
            "provisional_days": int(provisional > 0),
            "provisional_cost_available": True,
            "last_sync_at": "2026-07-27T16:00:00+07:00",
            "status_counts": {"online": 1},
        },
    }


@pytest.mark.parametrize("language", ["th", "en"])
def test_overview_keeps_amounts_and_pending_digits_after_resize_and_refresh(language):
    set_language(language)
    page = PageOverview(lambda: None)
    page.resize(900, 680)
    page.show()
    for pending in (12, 1234, 12345678, 12):
        summary = _summary(provisional=pending)
        base = 123456789 if pending > 1234 else 30
        cost = 123456789.99 if pending > 1234 else 98
        summary["metrics"].update(
            total=base, display_total=base + pending, cost=cost, display_cost=cost + 2 * pending,
            print_available=True, copy_available=True, display_print_color=base + pending,
            display_print_a3_color=base - 29, display_print_a4_color=29 + pending,
        )
        page._apply_summary(summary)
        for width, height in ((900, 680), (914, 680), (971, 680), (1280, 800), (1920, 1080),
                              (824, 510), (794, 560), (899, 679), (900, 680)):
            page.resize(width, height)
            QApplication.processEvents()
            assert page.width() == width
            assert page.card_total_usage.lbl_val.text() == f"{base + pending:,}"
            assert page.card_total_usage.lbl_diff.text().endswith(f"+{pending:,}")
            assert page.card_total_cost.lbl_val.text() == f"฿{cost + 2 * pending:,.2f}"
            assert page.card_total_cost.lbl_diff.text().endswith(f"฿{2 * pending:,.2f}")
            _assert_text_fits(page)
    page.close()


@pytest.mark.parametrize("language", ["th", "en"])
def test_overview_does_not_render_billing_quality_banner(monkeypatch, language):
    set_language(language)
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(
        overview_page,
        "build_overview_summary",
        lambda _filter: _summary(held=2, incomplete=1),
    )
    page = PageOverview(lambda: [None, None, None])
    page.show()
    app.processEvents()
    _refresh(page)

    assert not hasattr(page, "overview_quality")
    assert tr("ออนไลน์ 1/1 เครื่อง", "Online 1/1 printers") in page.overview_status.text()
    assert "27/07/2026" in page.overview_status.text()
    page.close()
    app.processEvents()


def test_overview_reflows_bottom_cards_at_desktop_minimum_width(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(overview_page, "build_overview_summary", lambda _filter: _summary())
    page = PageOverview(lambda: [None, None, None])
    page.resize(794, 1400)
    page.show()
    app.processEvents()

    assert page.width() == 794
    assert page.minimumSizeHint().width() <= 794
    _refresh(page)
    assert page.overview_tabs.isVisible()
    assert page.printer_card.isVisible() and not page.trend_card.isVisible()
    QTest.mouseClick(page.overview_tabs, Qt.MouseButton.LeftButton,
                     pos=page.overview_tabs.tabRect(1).center())
    app.processEvents()
    assert page.trend_card.isVisible() and not page.printer_card.isVisible()
    assert page._summary_grid.itemAtPosition(0, 0).widget() is page.card_color_print
    assert page._summary_grid.itemAtPosition(0, 1).widget() is page.card_bw_print
    assert page._summary_grid.itemAtPosition(1, 0).widget() is page.card_total_usage
    assert page._summary_grid.itemAtPosition(1, 1).widget() is page.card_color_copy
    assert page._summary_grid.itemAtPosition(2, 0).widget() is page.card_bw_copy
    assert page._summary_grid.itemAtPosition(2, 1).widget() is page.card_total_cost
    _assert_text_fits(page)

    page.resize(1210, 1400)
    app.processEvents()
    assert not page.overview_tabs.isVisible()
    assert page.printer_card.isVisible() and page.trend_card.isVisible()
    assert page.printer_card.geometry().right() < page.trend_card.geometry().left()
    _assert_text_fits(page)
    assert page._summary_grid.itemAtPosition(0, 0).widget() is page.card_color_print
    assert page._summary_grid.itemAtPosition(0, 1).widget() is page.card_bw_print
    assert page._summary_grid.itemAtPosition(0, 2).widget() is page.card_total_usage
    assert page._summary_grid.itemAtPosition(1, 0).widget() is page.card_color_copy
    assert page._summary_grid.itemAtPosition(1, 1).widget() is page.card_bw_copy
    assert page._summary_grid.itemAtPosition(1, 2).widget() is page.card_total_cost
    page.close()
    app.processEvents()


def test_overview_metric_cards_are_compact_and_style_a3_a4_details(monkeypatch):
    app = QApplication.instance() or QApplication([])
    summary = _summary()
    summary["metrics"].update(
        {
            "print_available": True,
            "display_print_color": 48,
            "display_print_a3_color": 1,
            "display_print_a4_color": 47,
        }
    )
    monkeypatch.setattr(overview_page, "build_overview_summary", lambda _filter: summary)
    page = PageOverview(lambda: [None, None, None])
    page.resize(1210, 1400)
    page.show()
    app.processEvents()
    _refresh(page)

    card = page.card_color_print
    roomy_height = card.height()
    assert card.lbl_val.text() == "48"
    _assert_text_fits(page)
    assert card.findChild(QLabel, "overview_metric_title") is card.lbl_title
    assert card.findChild(QLabel, "overview_metric_detail") is card.lbl_diff
    assert card.lbl_title.parentWidget() is card
    assert card.lbl_val.font().pointSize() >= F_XL
    assert card.lbl_val.alignment() & Qt.AlignmentFlag.AlignVCenter
    card_image = card.grab().toImage()
    assert card_image.pixelColor(card.width() // 2, card.height() // 2).name().lower() == C_CARD.lower()
    assert card.lbl_diff.textFormat() == Qt.TextFormat.RichText
    assert "color:#64748B'>A3" in card.lbl_diff.text()
    assert "color:#111827'>1" in card.lbl_diff.text()
    assert "color:#64748B'>A4" in card.lbl_diff.text()
    assert "color:#111827'>47" in card.lbl_diff.text()
    page.resize(824, 560)
    app.processEvents()
    assert card.height() < roomy_height
    _assert_text_fits(page)
    page.close()
    app.processEvents()


def test_overview_marks_current_cache_as_provisional_and_exposes_actions(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(
        overview_page,
        "build_overview_summary",
        lambda _filter: _summary(provisional=12),
    )
    page = PageOverview(lambda: [None, None, None])
    page.show()
    app.processEvents()
    _refresh(page)

    assert not hasattr(page, "overview_quality")
    assert page.stat_cards[0].lbl_val.text() == "42"
    assert page.card_total_usage.lbl_diff.text() == "บันทึกแล้ว 30 · วันนี้รอตรวจ +12"
    assert page.card_total_cost.lbl_val.text() == "฿122.00"
    assert page.card_total_cost.lbl_diff.text() == "บันทึกแล้ว ฿98.00 · ประมาณการ ฿24.00"
    assert page.printer_list_layout.count() == 1

    emitted = {"reports": 0, "log": 0, "sync": 0}
    page.reports_requested.connect(
        lambda: emitted.__setitem__("reports", emitted["reports"] + 1)
    )
    page.sync_log_requested.connect(
        lambda: emitted.__setitem__("log", emitted["log"] + 1)
    )
    page.sync_requested.connect(
        lambda: emitted.__setitem__("sync", emitted["sync"] + 1)
    )
    page.btn_open_reports.click()
    QTest.mouseClick(page.btn_open_sync_log, Qt.MouseButton.LeftButton)
    QTest.mouseClick(page.btn_sync_now, Qt.MouseButton.LeftButton)
    QTest.mouseClick(page.btn_sync_now, Qt.MouseButton.LeftButton)
    assert page.btn_sync_now.isVisibleTo(page)
    assert page.btn_open_sync_log.isVisibleTo(page)
    assert emitted == {"reports": 1, "log": 1, "sync": 1}
    assert not page.btn_sync_now.isEnabled()
    page.close()
    app.processEvents()


@pytest.mark.parametrize("previous", [True, False])
def test_overview_printer_rows_keep_status_and_all_toner_colours_visible(monkeypatch, previous):
    app = QApplication.instance() or QApplication([])
    summary = _summary()
    device = summary["devices"][0]
    summary["quality"]["status_counts"] = {"pending": 1}
    if not previous:
        summary["quality"]["last_sync_at"] = device["last_success_at"] = None
    device.update(
        {
            "name": "KM bizhub C450i พร้อมชื่อที่ยาวขึ้น",
            "serial": "QA-PRINTER",
            "host": "192.0.2.10",
            "status": "pending",
            "toner": {"C": 31, "Y": 67, "M": 41, "K": 59},
        }
    )
    monkeypatch.setattr(overview_page, "build_overview_summary", lambda _filter: summary)
    page = PageOverview(lambda: [None, None, None])
    page.resize(794, 1400)
    page.show()
    app.processEvents()
    _refresh(page)
    app.processEvents()

    row = page.printer_list_layout.itemAt(0).widget()
    bars = row.findChildren(overview_page._OverviewTonerBar)
    labels = [label.text() for label in row.findChildren(QLabel)]
    toner_group = row.findChild(QWidget, "overview_toner_group")

    assert [bar.property("tonerKey") for bar in bars] == ["C", "Y", "M", "K"]
    assert all(bar.width() >= 46 for bar in bars)
    assert toner_group is not None
    toner_point = toner_group.mapTo(row, QPoint(toner_group.width() - 5, 3))
    row_image = row.grab().toImage()
    assert row_image.pixelColor(toner_point).name().lower() == C_CARD.lower()
    assert "● รอตรวจสอบ" in labels
    assert "ออนไลน์ 0/1" in page.overview_status.text()
    assert ("ยังไม่มีการอ่านข้อมูลที่สำเร็จ" in labels) == (not previous)
    assert any("ซิงค์ล่าสุด" in text and "27/07/2026" in text for text in labels) == previous
    assert "รอตรวจสอบ" in row.accessibleDescription()
    page.close()
    app.processEvents()
