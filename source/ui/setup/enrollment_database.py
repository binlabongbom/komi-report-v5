"""จัดการทางเลือกที่หน้าองค์กรเมื่อฐานเดิมมีข้อมูลที่ต้องเก็บรักษา"""

import sqlite3
from os import environ
from pathlib import Path

from database import get_db_path
from i18n import tr
from product_namespace import ENV_PREFIX
from services.error_codes import ERROR_CODES
from services.peer_reinstallation import enrollment_return_path
from services.support_diagnostics import diagnostic_report
from widgets import btn


def _open_database_choice(wizard, previous=None):
    from ui.peer_reinstallation import PeerReinstallationDialog

    dialog = PeerReinstallationDialog(wizard, enrollment_config=wizard.runtime_config_path, return_to=previous)
    wizard._open_wizard_child(dialog)


def offer_previous_database(wizard):
    from services.peer_enrollment import check_enrollment_database

    current = Path(get_db_path()).resolve()
    try:
        previous = enrollment_return_path(current, wizard.runtime_config_path)
        if previous is None:
            return
        check_enrollment_database(current)
    except (OSError, ValueError, sqlite3.Error):
        return
    button = btn(tr("กลับไปใช้ฐานเดิม", "Return to the previous database"), "outline")
    button.setObjectName("enrollment_return")
    button.clicked.connect(lambda: _open_database_choice(wizard, previous))
    wizard.company_scroll.widget().layout().insertWidget(0, button)


def show_existing_database(wizard, error):
    reasons = {
        "pending": tr(
            "บันทึกสมาชิกแล้ว แต่ยังรอการยืนยันจากเครื่องต้นทาง",
            "Membership is saved locally and awaits confirmation from the source.",
        ),
        "group": tr("ฐานนี้มีข้อมูลสมาชิกกลุ่มเดิมอยู่แล้ว", "This database already has a group membership."),
        "history": tr("ฐานนี้มีการตั้งค่าหรือประวัติการใช้งานอยู่แล้ว", "This database already contains settings or usage history."),
        "devices": tr("ฐานนี้มีข้อมูลเครื่องพิมพ์อยู่แล้ว", "This database already has printer settings."),
    }
    title = tr("เก็บข้อมูลเดิมไว้แล้ว", "Existing data preserved")
    reason = reasons[error.reason]
    wizard.secondary_join_status.setText(reason)
    code = ERROR_CODES[error.diagnostic_code]
    lines = [reason, tr("หยุดการเข้ากลุ่มเพื่อป้องกันข้อมูลเดิมถูกเขียนทับ", "Enrollment stopped to protect existing data.")]
    if error.reason in {"group", "pending"}:
        lines.append(
            tr(
                "ถ้าเป็นกลุ่มเดิม ให้เปิดเครื่องต้นทาง แล้วไปที่ ตั้งค่า → การตั้งค่าเครือข่าย → "
                "สถานะการเชื่อมต่อและการรับส่งข้อมูล → ค้นหาและเชื่อมต่อสมาชิกเดิมอีกครั้ง "
                "หากยังเข้าหน้าตั้งค่าไม่ได้ ให้แจ้งผู้ดูแลพร้อมรหัสด้านล่าง",
                "For the same group, bring the source online. Open Settings → Network settings → "
                "Connection and transfer status → Find and reconnect existing members. "
                "If Settings is unavailable, contact support with the code below.",
            )
        )
    if error.reason != "pending":
        lines.append(
            tr(
                "หากต้องการเข้ากลุ่มอื่น ให้ใช้ฐานว่างแยก ประวัติเดิมจะอยู่ในฐานเดิมและจะไม่ถูกรวมอัตโนมัติ",
                "To join another group, use a separate empty database. History stays in the original database.",
            )
        )
    lines.append(f"Error Code: {code}")
    separate = None
    # ไม่สลับฐานเมื่อยังรอยืนยันสมาชิก หรือมีนโยบายกำหนดฐานไว้จากภายนอก
    if (
        error.reason != "pending"
        and not wizard.lab_mode
        and not wizard.edit_mode
        and not environ.get(ENV_PREFIX + "DB_PATH", "").strip()
    ):
        separate = btn(tr("เริ่มสมาชิกใหม่ในฐานแยก", "Start a separate membership"), "outline")
        separate.setObjectName("enrollment_separate")
        separate.setAutoDefault(False)
    dialog = wizard._build_wizard_message(
        title,
        "\n\n".join(lines),
        notice_details=diagnostic_report(error, stage=title),
        extra_action=separate,
    )
    if separate is not None:
        # ปุ่มปิดและการกด Enter ต้องไม่สร้างฐานหรือเปลี่ยนสมาชิก

        def open_separate():
            dialog.reject()
            _open_database_choice(wizard)

        separate.clicked.connect(open_separate)
    wizard._open_wizard_child(dialog)
