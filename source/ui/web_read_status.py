"""แยกผลอ่าน Web ออกจากสถานะเข้าถึงเครื่อง โดยไม่ส่งข้อความวินิจฉัยดิบให้หน้าจอ"""

from services.error_codes import CODE_KEYS, ERROR_CODES
from services.support_diagnostics import diagnose
from services.web_recovery import is_web_diagnostic


def web_error_code(error: str | None) -> str:
    if not error:
        return ""
    # บางรอบมีรายงาน SNMP ต่อท้าย ให้ดูเฉพาะรายงานแรกของ Web
    report = error.replace("\r\n", "\n").partition("\n\nKOMI Diagnostic")[0].strip()
    code = ERROR_CODES.get(report) or (report if report in CODE_KEYS else diagnose(report).error_code)
    if is_web_diagnostic(report):
        return code
    if report.startswith("KOMI Diagnostic v1"):
        return ""
    # ข้อมูลรุ่นเดิมอาจมีเฉพาะรหัสที่ระบุการอ่าน Web ได้
    if code.startswith(("KOMI-AUTH-", "KOMI-HTTP-", "KOMI-TLS-")) and code != ERROR_CODES["host_tls_handshake"]:
        return code
    return ""


def web_warning(code: str) -> str:
    from i18n import tr

    if not code:
        return ""
    message = (
        tr("Web ปฏิเสธการเข้าสู่ระบบ", "Web sign-in rejected")
        if code == ERROR_CODES["auth_rejected"]
        else tr("อ่าน Web ไม่สำเร็จ", "Web read failed")
    )
    return f"{message} [{code}]"


def read_tooltip(error: str | None) -> str:
    if not error or error in {"SNMP timeout", "Web read unavailable"}:
        return error or ""
    return web_warning(web_error_code(error)) or diagnose(error).error_code
