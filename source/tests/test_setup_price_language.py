"""ตรวจราคาตามเครื่องผ่านปุ่มเปลี่ยนภาษาและหน้าราคาของตัวช่วยจริง"""

from dataclasses import replace

from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtWidgets import QApplication

import database
from i18n import get_language, set_language
from test_setup_wizard_v5 import _add_selected_device, _visible_thai_ui_texts, _wizard_database
from ui.setup.wizard import SetupWizardV5


def test_per_printer_headings_follow_language_without_changing_names_or_prices(tmp_path):
    old_db = _wizard_database(tmp_path)
    app = QApplication.instance() or QApplication([])
    previous = get_language()
    wizard = None
    try:
        set_language("th")
        wizard = SetupWizardV5(legacy_source_paths=[])
        for i in range(3):
            _add_selected_device(wizard, f"Lab {i + 1}", f"192.0.2.{i + 1}")
        wizard.show()
        wizard.english_language_button.click()
        wizard._enter_price_step()
        wizard.per_device_price_mode.click()
        app.processEvents()
        assert len(wizard._configs()) == 3
        for slot, (card, label) in enumerate(wizard.device_price_cards):
            assert card.isVisible()
            assert label.text() == f"Lab {slot + 1} · Printer-specific prices"
            wizard.price_rows[slot]["a4_color"].setValue(slot + 1.25)
        assert _visible_thai_ui_texts(wizard) == []
        before = wizard.pricing_step.selection()
        for button, suffix in (
            (wizard.thai_language_button, "ราคาเฉพาะเครื่อง"),
            (wizard.english_language_button, "Printer-specific prices"),
        ):
            button.click()
            app.processEvents()
            assert wizard.pricing_step.selection() == before
            for slot, (_, label) in enumerate(wizard.device_price_cards):
                assert label.text() == f"Lab {slot + 1} · {suffix}"
        # ชื่อเป็นข้อมูลผู้ใช้ แม้จะสะกดเหมือนข้อความในโปรแกรมก็ต้องคงไว้ตามตัวอักษร
        names = ("ตั้งค่า", "<b>Office</b> & A", "ABC · ราคาเฉพาะเครื่อง")
        devices = [replace(d, name=names[d.slot]) for d in wizard._configs()]
        wizard.pricing_step.set_devices(devices)
        wizard.resize(720, 520)
        app.processEvents()
        for slot, (_, label) in enumerate(wizard.device_price_cards):
            assert label.text() == f"{names[slot]} · Printer-specific prices"
            assert label.textFormat() == Qt.TextFormat.PlainText
        assert wizard.price_scroll.horizontalScrollBar().maximum() == 0
        assert wizard.pricing_step.selection() == before
        # เปลี่ยนเครื่องระหว่างตั้งค่า ต้องไม่แสดงชื่อเดิมหรือเขียนทับตัวเลขในแบบร่าง
        replacement = replace(devices[1], name="A" * 160)
        wizard.pricing_step.set_devices([replacement])
        wizard.thai_language_button.click()
        app.processEvents()
        for slot, (card, label) in enumerate(wizard.device_price_cards):
            assert card.isVisible() == (slot == replacement.slot)
            expected = f"{replacement.name} · ราคาเฉพาะเครื่อง" if slot == replacement.slot else ""
            assert label.text() == expected
        assert wizard.price_scroll.horizontalScrollBar().maximum() == 0
        title = wizard.device_price_cards[replacement.slot][1]
        assert title.heightForWidth(title.width()) > 2 * title.fontMetrics().lineSpacing()
        assert title.height() >= title.heightForWidth(title.width())
        assert not title.grab().isNull()
        assert wizard.pricing_step.selection() == before
    finally:
        if wizard is not None:
            wizard.close()
            wizard.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        set_language(previous)
        database.set_db_path(old_db)
