"""Canonical runtime version authority for new KOMI Report builds."""
import re

APP_VERSION = "5.3.10"
RELEASE_LINE = "5.3"

# Display only. Release checks and update filenames use the numeric version.
BUILD_LABEL = f"{APP_VERSION}-fix6" if APP_VERSION == "5.3.6" else APP_VERSION


def require_current_release(version: str = APP_VERSION) -> str:
    """New builds must use the current semantic major/minor release line."""
    if not isinstance(version, str) or not re.fullmatch(re.escape(RELEASE_LINE) + r"\.(?:0|[1-9][0-9]{0,3})", version):
        raise RuntimeError(f"new KOMI Report builds require version {RELEASE_LINE}.x")
    return version
