"""Tests for closing a dialog with a click on its parent window."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PyQt6.QtCore import QEvent, QPointF, Qt, QTimer  # noqa: E402
from PyQt6.QtGui import QMouseEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication, QDialog, QPushButton, QWidget  # noqa: E402

from mediavault.gui.dialogs import exec_closable  # noqa: E402

app = QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def no_double_click():
    """Let a test click at once, without the wait for a second press."""
    before = app.doubleClickInterval()
    app.setDoubleClickInterval(0)
    yield
    app.setDoubleClickInterval(before)


def _press(widget):
    event = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(5, 5),
        QPointF(widget.mapToGlobal(widget.rect().topLeft())),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    return QApplication.sendEvent(widget, event)


def _window():
    parent = QWidget()
    card = QPushButton("card", parent)
    parent.show()
    return parent, card


def test_click_on_the_parent_window_closes_and_is_swallowed():
    parent, card = _window()
    dialog = QDialog(parent)
    clicked = []
    card.pressed.connect(lambda: clicked.append(True))
    QTimer.singleShot(50, lambda: _press(card))
    QTimer.singleShot(2000, dialog.accept)  # safety net, must not be needed

    assert exec_closable(dialog) == QDialog.DialogCode.Rejected
    assert clicked == []


def test_clicks_in_the_dialog_and_its_own_popups_keep_it_open():
    parent, _card = _window()
    dialog = QDialog(parent)
    inner = QPushButton("rate", dialog)
    popup = QDialog(dialog)  # e.g. a message box opened by the dialog
    popup_button = QPushButton("ok", popup)

    def clicks():
        popup.show()
        _press(inner)
        _press(popup_button)
        QTimer.singleShot(50, dialog.accept)

    QTimer.singleShot(50, clicks)

    assert exec_closable(dialog) == QDialog.DialogCode.Accepted


def test_the_second_press_of_a_double_click_is_dropped():
    app.setDoubleClickInterval(1000)
    parent, card = _window()
    dialog = QDialog(parent)
    inner = QPushButton("rate", dialog)
    rated = []
    inner.pressed.connect(lambda: rated.append(True))

    def clicks():
        _press(card)
        _press(inner)
        QTimer.singleShot(50, dialog.accept)

    QTimer.singleShot(50, clicks)

    assert exec_closable(dialog) == QDialog.DialogCode.Accepted
    assert rated == []
