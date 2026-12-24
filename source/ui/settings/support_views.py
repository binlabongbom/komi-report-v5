"""เก็บภาพเฉพาะส่วนที่รู้จักของหน้าที่เปิดแล้ว โดยไม่เรียก navigation หรือ refresh."""
from datetime import datetime

from PyQt6.QtCore import QBuffer, QIODevice
from PyQt6.QtWidgets import QAbstractScrollArea, QFrame, QLabel, QPushButton, QWidget

from services.support_evidence import redact


def _existing(widget, key):
    # ห้าม getattr ที่ทำให้ cached_property สร้างหน้ารายงานหรือดึงข้อมูลใหม่
    return vars(widget).get(key) if isinstance(widget, QWidget) else None


def _safe_png(widget):
    from ui.pages.devices import _PulsingStatusIndicator
    # ไม่จับหน้าต่าง/dialog, ช่องกรอก, ตารางผู้ใช้ หรือหน้าจออื่นซึ่งอาจซ้อนทับ
    if widget.isWindow() or widget.width() < 32 or widget.height() < 12:
        return None
    if widget.width() * widget.height() * widget.devicePixelRatioF()**2 > 4_000_000:
        return None
    for child in widget.findChildren(QWidget):
        if (child.isWindow() or isinstance(child, QAbstractScrollArea)
                or not isinstance(child, (QLabel, QFrame, QPushButton, _PulsingStatusIndicator))):
            return None
        if isinstance(child, (QLabel, QPushButton)):
            text = child.text().strip()
            if redact(text) != text:
                return None
    buffer = QBuffer()
    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly):
        return None
    try:
        if widget.grab().save(buffer, "PNG"):
            return bytes(buffer.data())
    finally:
        buffer.close()


def capture(settings, identifiers):
    root = settings.window()
    report = _existing(_existing(root, "pg_history"), "report_center")
    widgets = [
        ("overview", _existing(_existing(root, "pg_overview"), "summary_strip"), "overview_kpi_panel"),
        ("reports", _existing(report, "overview_kpi_panel"), "cloud_overview_kpi_panel"),
        ("settings", _existing(settings, "_support_actions"), "support_actions"),
    ]
    if identifiers:
        cards = _existing(_existing(root, "pg_import"), "_device_cards") or []
        for i, card in enumerate(cards[:3], 1):
            widgets.append((f"device-{i}", card.findChild(QWidget, "device_card_header"), "device_card_header"))
    images, skipped = [], []
    for name, widget, expected in widgets:
        try:
            if (widget is not None and widget.window() == root and widget.objectName() == expected
                    and (png := _safe_png(widget))):
                images.append((name, png, datetime.now().astimezone()))
            else:
                skipped.append(name + "_unavailable")
        except RuntimeError:
            skipped.append(name + "_unavailable")
    return tuple(images), tuple(skipped)
