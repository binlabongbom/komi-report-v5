"""Build-time runtime profile, retaining legacy offline compatibility.

Only the packaging pipeline replaces ``BUILD_EDITION`` in the staged payload.
The normal profile is used by the unified installer: Online registration is the
default, with explicit verified Emergency activation handled by the runtime.
The legacy offline profile is retained for installed-package compatibility.

No environment variable or customer setting can switch editions at runtime.
"""
BUILD_EDITION = "normal"
EMERGENCY_TRUST_BUNDLE_SHA256 = ""


def is_offline_edition() -> bool:
    if BUILD_EDITION not in {"normal", "offline"}:
        raise RuntimeError("Invalid KOMI build edition")
    return BUILD_EDITION == "offline"
