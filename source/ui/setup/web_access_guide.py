"""Setup-only help. This dialog never contacts the printer or changes its policy."""
from pathlib import Path
import sys

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from i18n import tr
from services.support_diagnostics import diagnose
from widgets import btn


MANUAL = ("https://manuals.konicaminolta.eu/bizhub-C554e-C454e-C364e-C284e-C224e/"
          "EN/contents/id08-_101380052.html")
I_SERIES = "https://manuals.konicaminolta.eu/bizhub-C268i/EN/contents/UT_08_03.html"


def admin_advice():
    return tr("ก่อนเชื่อมต่อเครื่องพิมพ์ โปรดออกจากระบบ Administrator Mode ที่หน้าจอเครื่องและ "
              "Web Connection หากมีการเข้าสู่ระบบค้างอยู่ จากนั้นกด ตรวจสอบอีกครั้ง",
              "Before connecting, sign out of Administrator Mode on the printer panel and in "
              "Web Connection if a session is still open. Then select Check again.")


def needs_guide(result):
    total = result.get("total")
    return (result.get("snmp_ok") is True and type(total) in (int, float) and total >= 0
            and not result.get("identity_changed") and not result.get("serial_missing")
            and (result.get("web_ok") is False or result.get("web_auth_state") == "public_fallback"))


def advice(result):
    if result.get("session_busy"):
        return tr("Web Connection กำลังถูกใช้งาน ให้รอจนเครื่องว่าง",
                  "Web Connection is busy. Wait for the printer to become available.")
    code = diagnose(str(result.get("error") or "").rpartition("\n\nKOMI Diagnostic v1\n")[-1]).code
    if code == "password_rejected":
        return tr("เครื่องปฏิเสธรหัสผ่าน ตรวจสอบรหัสก่อนลองใหม่",
                  "The printer rejected the password. Check it before retrying.")
    if code in {"auth_rejected", "admin_required", "credentials_missing"} or result.get("web_auth_state") == "public_fallback":
        return tr("ยังเข้าโหมดผู้ดูแลไม่ได้ ตรวจสอบสิทธิ์และรหัสสำหรับเครื่องนี้",
                  "Administrator access failed. Check your permissions and credentials for this printer.")
    if code in {"connection_timeout", "network_unreachable"}:
        return tr("การเชื่อมต่อไม่ตอบสนอง ตรวจสอบเครือข่ายและพอร์ต HTTPS",
                  "No response. Check the network and HTTPS port.")
    if code in {"dns_failed", "certificate_name"}:
        return tr("ตรวจชื่อโฮสต์และที่อยู่ให้ตรงกับเครื่องและใบรับรอง",
                  "Check that the host name and address match the printer and its certificate.")
    if code == "tls_certificate" or code.startswith("certificate_"):
        return tr("ตรวจสอบใบรับรอง อายุ และวันที่ของเครื่องกับผู้ดูแลระบบ",
                  "Ask your administrator to check the certificate, its validity and the printer clock.")
    if code in {"tls_protocol", "tls_handshake"}:
        return tr("เจรจา TLS ไม่สำเร็จ ให้ผู้ดูแลตรวจโหมดและรุ่น TLS ที่รองรับ",
                  "TLS negotiation failed. Ask the administrator to check the supported mode and versions.")
    return tr("ตรวจสอบที่อยู่เครื่อง พอร์ต HTTPS และสิทธิ์เข้า Web Connection",
              "Check the printer address, HTTPS port and Web Connection permissions.")


class WebAccessGuide(QDialog):
    def __init__(self, parent, failed):
        super().__init__(parent)
        self.setWindowTitle(tr("วิธีตรวจ Web Connection", "Check Web Connection"))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 15, 18, 15)
        outer.setSpacing(10)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(2, 0, 8, 4)

        def line(text, style=""):
            label = QLabel()
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setText(text)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            if style:
                label.setStyleSheet(style)
            layout.addWidget(label)
            return label

        line(tr("อ่านมิเตอร์ผ่าน SNMP ได้ แต่ Web Connection ยังไม่พร้อม",
                "SNMP meter read succeeded. Web Connection needs attention."),
             "font-size:17px;font-weight:600;color:#174B77")
        for name, result in failed:
            line(f"{name} · {advice(result)}")
        line(admin_advice(), "background:#FFF5DB;color:#78420A;padding:9px;border-radius:6px")
        line(tr("หากยังเชื่อมต่อ HTTPS ไม่ได้ ให้ผู้ดูแลตรวจเมนูต่อไปนี้ตามรุ่นเครื่อง",
                "If HTTPS still fails, ask your administrator to check these settings for your model."))
        line("Security → PKI Settings → SSL Setting / Enable SSL Version\n"
             "Mode using SSL/TLS → Admin. Mode and User Mode",
             "color:#154C7A;background:#EEF5FD;padding:8px;font-weight:600")
        line(tr("ภาพตัวอย่างจากคู่มือ Konica Minolta bizhub C554e ใช้ดูตำแหน่งเมนูเท่านั้น "
                "อย่าคัดลอกค่ารุ่นเก่า ลดระดับ TLS หรือปิดการตรวจใบรับรอง",
                "Konica Minolta bizhub C554e manual. Menu location only. Do not copy legacy settings, "
                "downgrade TLS or disable certificate checks."))
        root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3]))
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setPixmap(QPixmap(str(root / "docs" / "web-connection-ssl-setting-c554e.png")))
        layout.addWidget(self.image)
        links = QLabel(f'<a href="{MANUAL}">bizhub C554e</a>　·　<a href="{I_SERIES}">bizhub C268i (i-Series)</a>')
        links.setOpenExternalLinks(True)
        layout.addWidget(links)
        scroll.setWidget(body)
        outer.addWidget(scroll)
        actions = QHBoxLayout()
        actions.addStretch()
        self.close_button = btn(tr("ปิด", "Close"), "outline")
        self.retry = btn(tr("ตรวจสอบอีกครั้ง", "Check again"))
        self.close_button.clicked.connect(self.reject)
        self.retry.clicked.connect(self.accept)
        for button in (self.close_button, self.retry):
            button.setAutoDefault(False)
            actions.addWidget(button)
        outer.addLayout(actions)
        screen = self.screen().availableGeometry()
        self.resize(min(screen.width()-32, 640), min(screen.height()-64, 820))
