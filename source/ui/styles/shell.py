"""Scoped shell presentation rules. Builders receive values, never widgets."""

from . import tokens


def splash_screen_card() -> str:
    return f"\n            QFrame {{\n                background: {tokens.C_SIDEBAR};\n                border-radius: 20px;\n            }}\n        "


SPLASH_SCREEN_ACTIVITY = (
    "QProgressBar { background: #334155; border: none; border-radius: 2px; "
    "}QProgressBar::chunk { background: #38BDF8; border-radius: 2px; }"
)


def main_window_sidebar_logo_title(font_size) -> str:
    return (
        f"color:#FFFFFF;background:transparent;border:none;letter-spacing:0.4px;font-size:{font_size}pt;font-weight:bold;"
    )


MAIN_WINDOW_LOGO = "background: transparent; border: none;"


SIDEBAR_UPDATE = """
QToolButton#sidebar_update {
    background: #17486D; color: #FFFFFF; border: 1px solid #36759F;
    border-radius: 7px; padding: 4px 8px; font-size: 10pt; font-weight: 600;
}
QToolButton#sidebar_update:hover { background: #205C87; }
QToolButton#sidebar_update:focus { border: 1px solid #91DAFF; }
QToolButton#sidebar_update:pressed { background: #153D5E; }
"""


MAIN_WINDOW_LOGO_TITLE = "color:#FFFFFF;background:transparent;border:none;letter-spacing:0.4px;"


def main_window_stack() -> str:
    return f"QStackedWidget#main_content_stack {{ background: {tokens.C_BG}; }}"
