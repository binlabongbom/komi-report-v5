"""เก็บผล Web แยกจากการตอบ SNMP ในขอบเขตเครื่องพิมพ์เดิม"""

from dataclasses import dataclass
from datetime import datetime

from services.support_diagnostics import diagnose

AUTH_HOLD = frozenset({
    "auth_rejected", "password_rejected", "admin_required", "credentials_missing",
    "factory_credentials_rejected", "http_forbidden", "proxy_auth",
})
TRANSIENT = frozenset({
    "connection_timeout", "connection_refused", "connection_reset",
    "network_unreachable", "dns_failed", "session_busy",
})


class WebRetryDeferred(Exception):
    """งานกลุ่มถูกส่งต่อระหว่างทำ SNMP แต่เครื่องนี้ยังไม่ควรเริ่ม Web"""


def is_web_diagnostic(value: str) -> bool:
    lines = (value or "").splitlines()
    return len(lines) >= 6 and lines[0] == "KOMI Diagnostic v1" and lines[5] == "ขั้นตอน: WEB / Meter"


def fallback_rejection(warnings):
    # ใช้รหัสจากรายงานของตัวอ่านเท่านั้น ไม่ตีความคำเตือนทั่วไปว่าเป็นรหัสผ่านผิด
    for warning in warnings:
        diagnostic = diagnose(warning)
        if ("ขั้นตอน: WEB / Administrator fallback" in warning.splitlines()
                and diagnostic.code in AUTH_HOLD):
            return diagnostic
    return None


@dataclass(frozen=True)
class WebRecovery:
    code: str
    after: datetime
    total: int | None
    retry: bool

    @classmethod
    def restore(cls, device, now, interval):
        # เก็บเวลาเกิดเหตุไว้ในรายงานเดิม เพราะ last_checked_at เลื่อนได้ทุกครั้งที่ SNMP ตอบ
        if not is_web_diagnostic(device.last_error):
            return None
        lines = device.last_error.splitlines()
        try:
            at = datetime.fromisoformat(lines[2].removeprefix("Time: "))
            if at.tzinfo is None or at > now:
                at = now
        except (ValueError, TypeError):
            at = now
        # การเริ่มโปรแกรมใหม่ไม่เพิ่มจำนวนครั้งที่ลองอัตโนมัติ
        return cls(diagnose(device.last_error).code, at + interval, device.last_total, False)

    @classmethod
    def failed(cls, error, now, interval, state):
        code = diagnose(error).code
        old = state.web_recovery
        if old and old.code in AUTH_HOLD and code not in AUTH_HOLD:
            return old
        retry = code in TRANSIENT and (old is None or old.total != state.last_snmp_total)
        return cls(code, now + interval, state.last_snmp_total, retry)

    def permits(self, now, *, manual, total, periodic):
        # ผู้ใช้ลองเองได้เมื่อพ้นช่วงพัก ห้ามให้รอบอัตโนมัติลองบัญชีที่ถูกปฏิเสธซ้ำ
        if self.code in AUTH_HOLD:
            return manual and now >= self.after
        if manual:
            return True
        if now < self.after:
            return False
        if self.code in TRANSIENT:
            return self.retry or self.total != total or periodic
        return True

    def verification_due(self, now, policy):
        # ผู้รับไม่ทำรอบตามตารางเอง จึงต้องให้คำขอหลักฐานที่ผ่านสิทธิ์เข้า
        # คิว Web ได้หลังพัก เฉพาะเหตุเครือข่ายชั่วคราว เมื่อใช้สิทธิ์ลองซ้ำ
        # ไปแล้ว ให้เว้นช่วงเดียวกับการตรวจเครื่องออฟไลน์ตามนโยบายเดิม
        if self.code not in TRANSIENT or now < self.after:
            return False
        return self.retry or now - self.after >= policy.offline_web_probe - policy.retry_interval
