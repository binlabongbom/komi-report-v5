"""Apply the desktop palette through Qt without loading the application or its data."""

from ui.styles import tokens


def configure_desktop_appearance(app):
    """Keep native Windows controls and unstyled viewports on KOMI's light palette."""
    if not tokens.IS_WINDOWS:
        return
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QColor, QPalette

    # The QSS uses dark foregrounds on light surfaces. QScrollArea also paints
    # its content widget from Window, even with a transparent viewport.
    hints = app.styleHints()
    if hasattr(hints, "setColorScheme"):
        hints.setColorScheme(Qt.ColorScheme.Light)
    palette = app.palette()
    role = QPalette.ColorRole
    for key, color in {
        role.Window: tokens.C_CARD,
        role.WindowText: tokens.C_TEXT,
        role.Base: tokens.C_CARD,
        role.AlternateBase: tokens.C_TABLE_ALT,
        role.Text: tokens.C_TEXT,
        role.Button: tokens.C_BG,
        role.ButtonText: tokens.C_TEXT,
        role.Highlight: tokens.C_TABLE_SELECTED,
        role.HighlightedText: tokens.C_SIDEBAR,
        role.PlaceholderText: tokens.C_TEXT3,
        role.ToolTipBase: tokens.C_SIDEBAR,
        role.ToolTipText: tokens.C_CARD,
        role.Link: "#0B5E93",
        role.LinkVisited: "#59468B",
    }.items():
        palette.setColor(key, QColor(color))
    for key in (role.WindowText, role.Text, role.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, key, QColor(tokens.C_TEXT3))
    app.setPalette(palette)
