"""Dismissible line above the card grid for results the user did not ask for.

Tells what a background scan found and offers the undo of a batch action,
without interrupting like a message box.
"""

from collections.abc import Callable

from PyQt6.QtWidgets import QHBoxLayout, QWidget

from mediavault.gui.widgets import button, hint_label


class NoticeBar(QWidget):
    """One message with an optional action button and a close button."""

    def __init__(self, parent: QWidget | None = None) -> None:
        """Build the bar hidden; :meth:`show_notice` makes it appear."""
        super().__init__(parent)
        self.setObjectName("ActionBar")
        self._slot: Callable[[], object] | None = None
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(10)
        self.label = hint_label()
        row.addWidget(self.label, 1)
        self.btn_action = button("", "secondary", self._run)
        row.addWidget(self.btn_action)
        btn_close = button("×", "ghost", self.hide, tooltip="Hinweis schließen")
        btn_close.setAccessibleName("Hinweis schließen")
        btn_close.setFixedWidth(34)
        row.addWidget(btn_close)
        self.hide()

    def show_notice(
        self, text: str, action: str = "", slot: Callable[[], object] | None = None
    ) -> None:
        """Replace the message; ``slot`` runs once when ``action`` is clicked."""
        self.label.setText(text)
        self._slot = slot
        self.btn_action.setText(action)
        self.btn_action.setVisible(slot is not None)
        self.show()

    def _run(self) -> None:
        """Hide the bar and run the action."""
        slot, self._slot = self._slot, None
        self.hide()
        if slot is not None:
            slot()
