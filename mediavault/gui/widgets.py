"""Card widget for the media grid and small widget factories for the dialogs.

The factories (:func:`button`, :func:`hint_label`, :func:`field_label`) set
the object names and ``variant`` properties the stylesheet in
:mod:`mediavault.gui.theme` targets, so every dialog looks consistent
without repeating style code. :class:`MediaCard` is one tile of the card
grid.
"""

from collections.abc import Callable

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPixmap,
    QResizeEvent,
)
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mediavault.gui.theme import repolish
from mediavault.models import MediaItem

CARD_WIDTH = 200
CARD_HEIGHT = 270
IMAGE_SIZE = 176
BADGE_GAP = 4  # between score and group
SMART_ALIGN = "padding-top: 0; padding-bottom: 7px;"  # for buttons with a ⚖
IMAGE_RADIUS = 10
DETAIL_IMAGE_SIZE = 320  # long edge of the previews the grid keeps in memory
DETAIL_IMAGE_MIN = 160
FORM_WIDTH = 760  # forms stay this narrow and centered in a maximized window


def button(
    text: str,
    variant: str,
    slot: Callable[[], object] | None = None,
    *,
    tooltip: str = "",
    cursor: bool = False,
) -> QPushButton:
    """Create a styled push button.

    Args:
        text: Button text.
        variant: Stylesheet variant, e.g. "primary", "ghost" or "danger".
        slot: Called on click without the ``checked`` flag Qt would pass.
        tooltip: Optional tooltip.
        cursor: True for a pointing-hand cursor.
    """
    btn = QPushButton(text)
    # Enter in a text field must press the main button, not the first one.
    btn.setDefault(variant == "primary")
    btn.setProperty("variant", variant)
    btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    if tooltip:
        btn.setToolTip(tooltip)
    if cursor:
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
    if slot is not None:
        btn.clicked.connect(lambda _=False: slot())
    return btn


def hint_label(text: str = "", name: str = "HintLabel") -> QLabel:
    """Create a word-wrapped, muted info label (object name HintLabel or MutedLabel)."""
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    return label


def field_label(text: str) -> QLabel:
    """Create a muted form label used by the dialogs."""
    label = QLabel(text)
    label.setObjectName("FieldLabel")
    return label


def plural(number: int, one: str, many: str) -> str:
    """Return ``number`` with the matching word, e.g. "1 Bild" or "3 Bilder"."""
    return f"{number} {one if number == 1 else many}"


def form_layout(dialog: QDialog, spacing: int) -> QVBoxLayout:
    """Give a dialog a form column that stays centered instead of stretching wide."""
    outer = QHBoxLayout(dialog)
    outer.setContentsMargins(24, 24, 24, 24)
    form = QWidget()
    form.setMaximumWidth(FORM_WIDTH)
    outer.addWidget(form)
    layout = QVBoxLayout(form)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    return layout


def score_tier(score: int) -> str:
    """Map a score to its badge tier: high >= 75, mid >= 50, low >= 25, else bad."""
    if score >= 75:
        return "high"
    if score >= 50:
        return "mid"
    if score >= 25:
        return "low"
    return "bad"


def rounded_pixmap(
    pixmap: QPixmap,
    size: int = IMAGE_SIZE,
    radius: int = IMAGE_RADIUS,
    fill: bool = False,
) -> QPixmap:
    """Scale a pixmap into a centered square with rounded corners.

    With ``fill`` the image covers the whole square and its edges are cropped,
    as on the grid cards; otherwise it fits inside, as in the detail view.
    """
    scaled = pixmap.scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding
        if fill
        else Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    canvas = QPixmap(size, size)
    canvas.fill(Qt.GlobalColor.transparent)

    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
    painter.setClipPath(path)
    x = (size - scaled.width()) / 2
    y = (size - scaled.height()) / 2
    painter.drawPixmap(QPointF(x, y), scaled)
    painter.end()
    return canvas


class FitImage(QLabel):
    """Image that always fills the space it gets, keeping its aspect ratio.

    Starts with the small preview; the original ``source`` file is loaded once
    the image is shown larger than the preview.
    """

    def __init__(self, pixmap: QPixmap, source: str = "") -> None:
        """Show ``pixmap``; ``source`` is the original image path or empty."""
        super().__init__()
        self._image = pixmap
        self._source = source
        self.setMinimumSize(DETAIL_IMAGE_MIN, DETAIL_IMAGE_MIN)

    def _target(self) -> QRectF:
        """Return the centered rectangle the image is drawn into."""
        size = self._image.size().scaled(
            self.size(), Qt.AspectRatioMode.KeepAspectRatio
        )
        return QRectF(
            (self.width() - size.width()) / 2,
            (self.height() - size.height()) / 2,
            size.width(),
            size.height(),
        )

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Switch to the original file when the preview gets too small."""
        super().resizeEvent(event)
        if self._source and self._target().width() > self._image.width():
            # shortcut: loads in the GUI thread, use a worker if big files stutter.
            original = QPixmap(self._source)
            self._source = ""
            if not original.isNull():
                self._image = original

    def paintEvent(self, _event: QPaintEvent) -> None:
        """Draw the scaled image with rounded corners."""
        target = self._target()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(target, 12, 12)
        painter.setClipPath(path)
        ratio = self.devicePixelRatioF()
        scaled = self._image.scaled(
            (target.size() * ratio).toSize(),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        painter.drawPixmap(target, scaled, QRectF(scaled.rect()))


class MediaCard(QFrame):
    """Grid card with preview, title, score, group and selection state.

    The card only reports mouse input; the grid decides what it means for the
    selection.

    Attributes:
        preview_key: Media path of the preview shown, None for the placeholder.

    Signals:
        clicked(MediaItem, KeyboardModifiers): Released without dragging.
        double_clicked(MediaItem): Double-clicked with the left button.
        drag_pressed(MediaItem, QPoint): Left button pressed (global position);
            sent before any selection change.
        drag_moved(QPoint): Pointer moved past the drag threshold.
        drag_finished: Rubber-band drag ended.
    """

    clicked = pyqtSignal(object, object)
    double_clicked = pyqtSignal(object)
    drag_pressed = pyqtSignal(object, object)
    drag_moved = pyqtSignal(object)
    drag_finished = pyqtSignal()

    def __init__(self, entry: MediaItem, pixmap: QPixmap | None) -> None:
        """Create the card for an entry with an optional preview image."""
        super().__init__()
        self.entry = entry
        self._selected = False
        self._press_global = None
        self._dragging = False
        self._suppress_release = False

        self.setObjectName("MediaCard")
        self.setFixedSize(CARD_WIDTH, CARD_HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # Tab reaches the grid as a whole; the arrow keys move between cards.
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setProperty("selected", "false")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)

        self.img_lbl = QLabel()
        self.img_lbl.setObjectName("CardImage")
        self.img_lbl.setFixedSize(IMAGE_SIZE, IMAGE_SIZE)
        self.img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.preview_key: str | None = None
        self.set_pixmap(pixmap)
        layout.addWidget(self.img_lbl, alignment=Qt.AlignmentFlag.AlignHCenter)

        self.title_lbl = QLabel()
        self.title_lbl.setObjectName("CardTitle")
        self.title_lbl.setFixedSize(IMAGE_SIZE, 20)
        self.title_lbl.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        layout.addWidget(self.title_lbl)

        bottom = QHBoxLayout()
        bottom.setSpacing(BADGE_GAP)

        self.score_lbl = QLabel()
        self.score_lbl.setObjectName("ScoreBadge")
        self.score_lbl.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        bottom.addWidget(self.score_lbl)

        bottom.addStretch()

        self.group_lbl = QLabel()
        self.group_lbl.setObjectName("CardGroup")
        self.group_lbl.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        bottom.addWidget(self.group_lbl)
        layout.addLayout(bottom)

        layout.addStretch()

        self.selection_badge = QLabel("✓", self)
        self.selection_badge.setObjectName("SelectionBadge")
        self.selection_badge.setFixedSize(22, 22)
        self.selection_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.selection_badge.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self.selection_badge.move(12, 12)
        self.selection_badge.hide()
        self.selection_badge.raise_()

        self._shown: tuple[str, int, str] | None = None
        self.refresh()

    def refresh(self) -> None:
        """Show the entry's title, score and group, which may change in place."""
        entry = self.entry
        state = (entry.title, entry.score, entry.group)
        if state == self._shown:
            return
        self._shown = state
        self.setToolTip(entry.title)
        self.title_lbl.setText(
            self.title_lbl.fontMetrics().elidedText(
                entry.title, Qt.TextElideMode.ElideRight, IMAGE_SIZE
            )
        )
        self.title_lbl.setToolTip(entry.title)
        self.score_lbl.setText(f"Score {entry.score}")
        self.score_lbl.setProperty("tier", score_tier(entry.score))
        repolish(self.score_lbl)
        group_text = entry.group or "Ohne Gruppe"
        self.group_lbl.ensurePolished()
        room = IMAGE_SIZE - self.score_lbl.sizeHint().width() - BADGE_GAP
        self.group_lbl.setText(
            self.group_lbl.fontMetrics().elidedText(
                group_text, Qt.TextElideMode.ElideRight, room
            )
        )
        self.group_lbl.setToolTip(group_text)
        self.setAccessibleName(f"{entry.title}, Score {entry.score}, {group_text}")

    def set_pixmap(self, pixmap: QPixmap | None) -> None:
        """Show a preview, or the "Kein Vorschaubild" placeholder when there is none."""
        if pixmap and not pixmap.isNull():
            self.img_lbl.setPixmap(rounded_pixmap(pixmap, fill=True))
        else:
            self.img_lbl.setText("Kein Vorschaubild")

    def set_selected(self, selected: bool) -> None:
        """Highlight the card and show the check badge when it is selected."""
        selected = bool(selected)
        if self._selected == selected:
            return
        self._selected = selected
        self.setProperty("selected", "true" if selected else "false")
        self.selection_badge.setVisible(selected)
        repolish(self)
        self._update_glow()

    def set_current(self, current: bool) -> None:
        """Outline the card the keyboard acts on."""
        self.setProperty("current", "true" if current else "false")
        repolish(self)

    def _update_glow(self, hovered: bool | None = None) -> None:
        """Let the card glow in themes with a glow color, when hovered or selected.

        Only these few cards get the effect, because every effect renders its
        widget into an extra image on each repaint.
        """
        color = QApplication.instance().property("glow")
        hovered = self.underMouse() if hovered is None else hovered
        if not color or not (self._selected or hovered):
            self.setGraphicsEffect(None)
            return
        effect = self.graphicsEffect()
        if not isinstance(effect, QGraphicsDropShadowEffect):
            effect = QGraphicsDropShadowEffect(self)
            effect.setOffset(0, 0)
            effect.setBlurRadius(40)
            self.setGraphicsEffect(effect)
        effect.setColor(QColor(color))

    def enterEvent(self, event: QEvent) -> None:
        """Start the hover glow."""
        self._update_glow(hovered=True)
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        """End the hover glow unless the card is selected."""
        self._update_glow(hovered=False)
        super().leaveEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        """Follow theme switches, which arrive as style changes."""
        if event.type() == QEvent.Type.StyleChange:
            self._update_glow()
        super().changeEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Remember the press position and report it before the selection changes."""
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus()
            self._press_global = event.globalPosition().toPoint()
            self._dragging = False
            self._suppress_release = False
            self.drag_pressed.emit(self.entry, self._press_global)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Report drag moves once the system drag threshold is exceeded."""
        if self._press_global is not None and (
            event.buttons() & Qt.MouseButton.LeftButton
        ):
            current = event.globalPosition().toPoint()
            distance = (current - self._press_global).manhattanLength()
            if not self._dragging and distance >= QApplication.startDragDistance():
                self._dragging = True
            if self._dragging:
                self.drag_moved.emit(current)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """Emit a click, or finish the rubber-band selection after a drag.

        The release that follows a double click is swallowed, so it does not toggle
        the selection again.
        """
        if event.button() == Qt.MouseButton.LeftButton:
            # No press seen (it was swallowed, e.g. by the click that closed the
            # detail dialog) or the release after a double click: no click.
            if self._suppress_release or self._press_global is None:
                self._suppress_release = False
                self._reset_press()
                event.accept()
                return

            if self._dragging:
                self.drag_moved.emit(event.globalPosition().toPoint())
                self.drag_finished.emit()
            else:
                self.clicked.emit(self.entry, event.modifiers())

            self._reset_press()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """Request the detail view and swallow the following release event."""
        if event.button() == Qt.MouseButton.LeftButton:
            self._suppress_release = True
            self._dragging = False
            self._press_global = None
            self.double_clicked.emit(self.entry)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _reset_press(self) -> None:
        """Forget the press position and drag state."""
        self._press_global = None
        self._dragging = False
