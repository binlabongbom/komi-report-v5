"""Controls UI; owns its widgets and their lifecycle."""
from __future__ import annotations

from PyQt6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem

from widgets import ChevronComboBox as WizardComboBox

__all__ = ["SetupDeviceStatusDelegate", "WizardComboBox"]


class SetupDeviceStatusDelegate(QStyledItemDelegate):
    """Preserve the row's explicit status colour when Qt marks it selected."""

    def paint(self, painter, option, index) -> None:
        paint_option = QStyleOptionViewItem(option)
        paint_option.state &= ~QStyle.StateFlag.State_Selected
        super().paint(painter, paint_option, index)
