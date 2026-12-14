"""Legacy file-license visibility; Emergency mode has a signed device-grant import."""
from __future__ import annotations

from i18n import tr
from services.emergency_activation import EmergencyActivationError, issuer_keys


def issuer_available() -> bool:
    try:
        return bool(issuer_keys())
    except EmergencyActivationError:
        return False


def unavailable_issuer_message() -> str:
    return tr(
        "ชุดติดตั้งนี้ยังตรวจไฟล์อนุมัติออฟไลน์ไม่ได้ กรุณาลงทะเบียนออนไลน์หรือติดต่อผู้ดูแล",
        "This installation cannot verify offline authorizations. Register online or contact your administrator.",
    )


def configure_emergency_button(button, *, active: bool = False) -> None:
    ready = issuer_available()
    button.setEnabled(ready and not active)
    button.setText(tr("โหมดฉุกเฉิน", "Emergency mode") if ready else tr(
        "โหมดฉุกเฉินยังไม่พร้อม", "Emergency mode unavailable"
    ))
    button.setToolTip("" if ready else unavailable_issuer_message())
    button.setAccessibleDescription(button.toolTip())


# Retain file-license compatibility without exposing its former customer flow.
# The unified installer offers Online registration and explicit Emergency mode.
OFFLINE_ACTIVATION_ENABLED = False
