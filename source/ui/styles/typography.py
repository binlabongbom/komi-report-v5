"""Qt font construction using the shared platform-aware tokens."""

import logging
import sys
from pathlib import Path

from PyQt6.QtGui import QFont, QFontDatabase

from . import tokens


def configure_application_font(app) -> None:
    """Register the offline UI fonts privately for this process."""
    directory = Path(__file__).resolve().parents[3] / "web" / "public" / "fonts"
    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        directory = Path(sys.executable).parent.parent / "Resources/web/public/fonts"
    for name in ("Prompt-Regular.ttf", "Prompt-Bold.ttf"):
        if QFontDatabase.addApplicationFont(str(directory / name)) < 0:
            logging.getLogger(__name__).warning("Could not load bundled UI font %s", name)
    app.setFont(fnt(tokens.DEFAULT_FONT_SIZE))


def fnt(size: int = tokens.F_LG, bold: bool = False, mono: bool = False) -> QFont:
    """
    สร้าง QFont — cross-platform (Windows/macOS/Linux)
    mono=True ใช้ฟอนต์ตระกูล monospace สำหรับตัวเลข
    """
    family = tokens.MONO_FONT_FAMILY if mono else tokens.UI_FONT_FAMILY
    f = QFont(family, size)
    if not mono:
        f.setFamilies([tokens.UI_FONT_FAMILY, tokens.SYSTEM_UI_FONT_FAMILY])
    if bold:
        f.setBold(True)
    return f


def windows_settings_font_family() -> str | None:
    """Prefer one installed Thai UI font for whole Settings text runs on Windows."""
    if not tokens.IS_WINDOWS:
        return None
    installed = {name.casefold() for name in QFontDatabase.families(QFontDatabase.WritingSystem.Thai)}
    return next(
        (family for family in (tokens.UI_FONT_FAMILY, "Leelawadee UI", "Noto Sans Thai", "Tahoma") if family.casefold() in installed),
        None,
    )
