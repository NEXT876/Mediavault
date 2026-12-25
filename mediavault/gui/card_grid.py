"""Scrollable card grid: layout, selection and background preview loading.

:class:`CardGrid` is the central view of the images and videos pages. It
shows one :class:`MediaCard` per entry in a responsive grid (the column count
follows the viewport width), owns the multi-selection (click toggles,
Shift+click selects a range, dragging draws a rubber band via
:class:`RubberBandSelector`) and loads previews in a background
:class:`Worker` so scrolling never waits for disk or video decoding.
"""

import logging
from collections import OrderedDict
from collections.abc import Iterable

from PyQt6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPropertyAnimation,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import QImage, QKeyEvent, QPixmap, QResizeEvent, QWheelEvent
from PyQt6.QtWidgets import QApplication, QGridLayout, QLabel, QScrollArea, QWidget

from mediavault.gui.selection import RubberBandSelector
from mediavault.gui.thumbnails import load_thumbnails
from mediavault.gui.widgets import (
    CARD_HEIGHT,
    CARD_WIDTH,
    DETAIL_IMAGE_SIZE,
    IMAGE_SIZE,
    MediaCard,
)
from mediavault.gui.worker import Worker
from mediavault.models import MediaItem

logger = logging.getLogger(__name__)

_SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def _display_pixmap(image: QImage) -> QPixmap:
    """Shrink a preview to the largest size a card or the detail view shows."""
    long_edge = max(image.width(), image.height())
    short_edge = min(image.width(), image.height())
    if long_edge and short_edge:
        # Cards crop to the short edge, the detail view fits the long one.
        scale = max(DETAIL_IMAGE_SIZE / long_edge, IMAGE_SIZE / short_edge)
        if scale < 1:
            image = image.scaled(
                round(image.width() * scale),
                round(image.height() * scale),
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
    return QPixmap.fromImage(image)


class LoadingLabel(QLabel):
    """Animated "loading previews" hint.

    Shows a braille spinner next to "Lade Vorschauen …" while
    :meth:`set_running` is True.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        """Create the hidden label and its animation timer."""
        super().__init__(parent)
        self.setObjectName("HintLabel")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hide()
        self._frame = 0
        self._timer = QTimer(self)
        self._timer.setInterval(90)
        self._timer.timeout.connect(self._spin)

    def set_running(self, running: bool) -> None:
        """Show and animate the label, or hide it."""
        self.setVisible(running)
        if running:
            self._spin()
            self._timer.start()
        else:
            self._timer.stop()

    def _spin(self) -> None:
        """Advance the spinner animation by one frame."""
        self._frame = (self._frame + 1) % len(_SPINNER_FRAMES)
        self.setText(f"{_SPINNER_FRAMES[self._frame]}  Lade Vorschauen …")


class CardGrid(QScrollArea):
    """Show entries as cards and own their selection and preview cache.

    The most recently used previews are cached in memory by media path; one that
    could not be built is not retried until :meth:`forget_missing` is called.
    At most one preview worker runs at a time and loads one batch; follow-up
    workers load the rest.

    Signals:
        selection_changed: The selection changed (action bar updates).
        open_requested(MediaItem): A card was double-clicked.
        loading_changed(bool): Preview loading started or finished.

    Attributes:
        cards: Card widgets in grid order.
        selected: Currently selected entries.
    """

    GRID_SPACING = 12
    SCROLLBAR_RESERVE = 12
    PREVIEW_BATCH = 32
    PREVIEW_CACHE = 500

    selection_changed = pyqtSignal()
    open_requested = pyqtSignal(object)
    loading_changed = pyqtSignal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        """Build the empty grid and the rubber-band selector."""
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setObjectName("CardScroll")
        container = QWidget()
        container.setObjectName("GridContainer")
        self._layout = QGridLayout(container)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(self.GRID_SPACING)
        self._layout.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
        )
        self.setWidget(container)
        # Qt scrolls singleStep * wheelScrollLines per notch: one notch = one card row.
        self.verticalScrollBar().setSingleStep(
            (CARD_HEIGHT + self.GRID_SPACING) // max(1, QApplication.wheelScrollLines())
        )
        # A jump of one row looks like the images change, so notches glide instead.
        self._wheel_anim = QPropertyAnimation(self.verticalScrollBar(), b"value", self)
        self._wheel_anim.setDuration(150)
        self._wheel_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.viewport().setObjectName("GridViewport")
        self.viewport().installEventFilter(self)

        self.cards: list[MediaCard] = []
        self.selected: set[MediaItem] = set()
        self._cols = 1
        self._anchor: MediaItem | None = None
        # Card the keyboard acts on; None until an arrow key is used.
        self._current: MediaItem | None = None
        # Selection before the last press, so a double click or Esc can undo it.
        self._press_snapshot: set[MediaItem] = set()
        self._rubber = RubberBandSelector(self, lambda: self.cards, self.set_selection)

        self._pixmaps: OrderedDict[str, QPixmap] = OrderedDict()
        self._failed: set[str] = set()
        self._thumb_worker: Worker | None = None
        # Library (root, scope) the running preview worker loads for.
        self._thumb_library = ("", "")
        self._root = ""
        self._scope = ""

    # --- Content ---
    @property
    def entries(self) -> list[MediaItem]:
        """Return the entries of the visible cards in grid order."""
        return [card.entry for card in self.cards]

    @property
    def is_loading(self) -> bool:
        """Return True while previews load in the background."""
        return self._thumb_worker is not None

    def show_entries(self, entries: Iterable[MediaItem], root: str, scope: str) -> None:
        """Replace the cards, keep the still visible selection and load previews.

        Args:
            entries: Entries to show, already filtered and sorted.
            root: Volume root to resolve relative paths.
            scope: Library identity for the disk cache (the config's volume UUID).
        """
        self.cancel_drag()
        self._root, self._scope = root, scope
        focused = QApplication.focusWidget()
        if focused is not None and self.widget().isAncestorOf(focused):
            # Hiding a focused card hands the focus to the next card, and the
            # scroll area scrolls to it, often to the very bottom.
            self.setFocus()
        old = {card.entry: card for card in self.cards}
        # Adding cards to a visible container gets quadratically slower.
        self.widget().hide()
        self.cards = []
        for entry in entries:
            card = old.pop(entry, None)
            if card is None:
                card = self._make_card(entry)
            else:
                card.refresh()
            self._apply_preview(card)
            self.cards.append(card)
        for card in old.values():
            card.hide()
            # No setParent(None): unparenting many cards one by one is quadratic.
            card.deleteLater()

        visible = set(self.entries)
        if self._anchor not in visible:
            self._anchor = None
        if self._current not in visible:
            self._current = None
        self._update_columns(force=True)
        self.set_selection(self.selected & visible)
        self.widget().show()
        self._start_thumbnail_load()

    def _make_card(self, entry: MediaItem) -> MediaCard:
        """Create one card, wired to the selection."""
        card = MediaCard(entry, None)
        card.clicked.connect(self._on_card_clicked)
        card.double_clicked.connect(self._on_card_double_clicked)
        card.drag_pressed.connect(self._on_drag_pressed)
        card.drag_moved.connect(self._rubber.move)
        card.drag_finished.connect(self.cancel_drag)
        return card

    # --- Layout ---
    def resizeEvent(self, event: QResizeEvent) -> None:
        """Recalculate the column count when the grid is resized."""
        super().resizeEvent(event)
        self._update_columns()

    def wheelEvent(self, event: QWheelEvent) -> None:
        """Animate mouse wheel notches; touchpad pixel scrolling stays direct."""
        notches = event.angleDelta().y() / 120
        if (
            not notches
            # Wayland mouse wheels can carry a pixelDelta and a TouchPad device;
            # only real touchpads send a scroll phase.
            or event.phase() != Qt.ScrollPhase.NoScrollPhase
            or event.modifiers() != Qt.KeyboardModifier.NoModifier
        ):
            super().wheelEvent(event)
            return
        bar = self.verticalScrollBar()
        running = self._wheel_anim.state() == QAbstractAnimation.State.Running
        # Further notches during the glide add to its target instead of restarting short.
        start = self._wheel_anim.endValue() if running else bar.value()
        step = bar.singleStep() * QApplication.wheelScrollLines()
        target = max(bar.minimum(), min(bar.maximum(), round(start - notches * step)))
        self._wheel_anim.stop()
        self._wheel_anim.setStartValue(bar.value())
        self._wheel_anim.setEndValue(target)
        self._wheel_anim.start()
        event.accept()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        """Recalculate the column count when the scroll viewport changes width."""
        if obj is self.viewport() and event.type() == QEvent.Type.Resize:
            self._update_columns()
        return super().eventFilter(obj, event)

    def _update_columns(self, force: bool = False) -> None:
        """Compute the column count from the viewport width and re-lay the cards.

        Cards are only moved when the count changed, unless ``force`` is set.
        """
        available = self.viewport().width() - self.SCROLLBAR_RESERVE
        cols = max(
            1, (available + self.GRID_SPACING) // (CARD_WIDTH + self.GRID_SPACING)
        )
        # Spread the leftover width between the columns instead of at the right edge.
        gaps = max(1, cols - 1)
        spare = (available - cols * CARD_WIDTH) // gaps
        self._layout.setHorizontalSpacing(
            min(max(spare, self.GRID_SPACING), 4 * self.GRID_SPACING)
        )
        if cols == self._cols and not force:
            return
        self._cols = cols
        while self._layout.count():
            self._layout.takeAt(self._layout.count() - 1)
        for index, card in enumerate(self.cards):
            row, col = divmod(index, cols)
            self._layout.addWidget(card, row, col)

    # --- Keyboard ---
    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Move between cards with the arrows, Home and End; Enter opens, Space selects.

        Without a current card, the arrows start at the last clicked card, else at
        the first one in view.
        """
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if modifiers != Qt.KeyboardModifier.NoModifier or not self.cards:
            super().keyPressEvent(event)
            return
        key, entries, last = event.key(), self.entries, len(self.cards) - 1
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            entry = self._current
            if entry is None and self._anchor in self.selected:
                entry = self._anchor
            if entry is None:
                super().keyPressEvent(event)
            elif key == Qt.Key.Key_Space:
                self._on_card_clicked(entry, modifiers)
            else:
                self.open_requested.emit(entry)
            return
        start = self._current or self._anchor
        index = entries.index(start) if start in entries else None
        if key == Qt.Key.Key_Home:
            index = 0
        elif key == Qt.Key.Key_End:
            index = last
        elif key not in (
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
            Qt.Key.Key_Up,
            Qt.Key.Key_Down,
        ):
            super().keyPressEvent(event)
            return
        elif index is None:
            top = self.verticalScrollBar().value()
            index = next((i for i, c in enumerate(self.cards) if c.y() >= top), last)
        elif key == Qt.Key.Key_Left:
            index = max(index - 1, 0)
        elif key == Qt.Key.Key_Right:
            index = min(index + 1, last)
        elif key == Qt.Key.Key_Up:
            index = index - self._cols if index >= self._cols else index
        elif index // self._cols < last // self._cols:
            index = min(index + self._cols, last)
        self.set_current(entries[index])

    def set_current(self, entry: MediaItem | None) -> None:
        """Outline the card of ``entry`` and scroll to it; None removes the outline."""
        self._current = None
        for card in self.cards:
            current = card.entry is entry
            if current:
                self._current = entry
                self._wheel_anim.stop()  # a running glide would scroll away again
                self.ensureWidgetVisible(card, 0, self.GRID_SPACING)
            if current or card.property("current") == "true":
                card.set_current(current)

    # --- Selection ---
    def set_selection(self, entries: Iterable[MediaItem]) -> None:
        """Replace the selection, update the highlights, emit ``selection_changed``."""
        self.selected = set(entries)
        for card in self.cards:
            card.set_selected(card.entry in self.selected)
        self.selection_changed.emit()

    def select_all(self) -> None:
        """Select every visible card."""
        self.set_selection(self.entries)

    def clear_selection(self) -> None:
        """Cancel a drag and clear the selection."""
        self.cancel_drag()
        self.set_selection(set())

    def reset_selection(self) -> None:
        """Clear the selection and forget the Shift+click anchor."""
        self.clear_selection()
        self._anchor = None

    def escape(self) -> None:
        """Abort a drag and restore the previous selection, else clear it."""
        if self._rubber.active:
            self.cancel_drag()
            self.set_selection(self._press_snapshot)
        else:
            self.clear_selection()

    def cancel_drag(self) -> None:
        """Hide the selection rectangle and stop auto-scrolling."""
        self._rubber.cancel()

    def _on_card_clicked(
        self, entry: MediaItem, modifiers: Qt.KeyboardModifier
    ) -> None:
        """Toggle a card, or select a range from the last clicked card with Shift.

        Remembers the selection before the click, so a following double click can
        fully undo the toggle caused by its first click.
        """
        # The press started a rubber band; a click without dragging ends it, so
        # Escape clears the selection instead of undoing this click.
        self.cancel_drag()
        # Snapshot before changing anything: a following double click can then
        # fully undo the toggle caused by the first click.
        self._press_snapshot = set(self.selected)
        entries = self.entries
        shift = modifiers & Qt.KeyboardModifier.ShiftModifier
        if shift and self._anchor in entries and entry in entries:
            lo, hi = sorted((entries.index(self._anchor), entries.index(entry)))
            self.set_selection(self.selected | set(entries[lo : hi + 1]))
            return
        self.set_selection(self.selected ^ {entry})
        self._anchor = entry

    def _on_card_double_clicked(self, entry: MediaItem) -> None:
        """Undo the first click's toggle and ask to open the entry."""
        self.cancel_drag()
        self.set_selection(self._press_snapshot)
        self.open_requested.emit(entry)

    def _on_drag_pressed(self, _entry: MediaItem, global_pos: QPoint) -> None:
        """Remember the selection and start a rubber-band drag on top of it."""
        self.set_current(None)  # the mouse takes over from the keyboard
        self._press_snapshot = set(self.selected)
        self._rubber.press(global_pos, self.selected)

    # --- Previews ---
    def pixmap(self, entry: MediaItem) -> QPixmap | None:
        """Return an entry's preview, loading it synchronously if needed.

        Used by the detail dialog, which needs the preview right away.

        Returns:
            The preview, or None if it cannot be built.
        """
        key = entry.media_path
        if key not in self._pixmaps and key not in self._failed:
            self._store(load_thumbnails([entry], self._root, self._scope))
        return self._pixmaps.get(key)

    def forget(self, entries: Iterable[MediaItem]) -> None:
        """Drop the cached previews of entries whose files changed."""
        forgotten = set(entries)
        for entry in forgotten:
            self._pixmaps.pop(entry.media_path, None)
            self._failed.discard(entry.media_path)
        self._reset_cards(forgotten)

    def forget_all(self) -> None:
        """Drop every cached preview, for example after a library switch."""
        self._pixmaps.clear()
        self._failed.clear()
        self._reset_cards(set(self.entries))

    def forget_missing(self) -> None:
        """Retry previews that failed, for example after a volume came back."""
        self._failed.clear()

    def _reset_cards(self, entries: set[MediaItem]) -> None:
        """Put the placeholder back on the cards of ``entries``."""
        for card in self.cards:
            if card.entry in entries:
                card.set_pixmap(None)
                card.preview_key = None

    def _store(self, previews: dict[str, QImage | None]) -> None:
        """Cache loaded previews and drop the least recently used ones."""
        for path, image in previews.items():
            if image is None:
                self._failed.add(path)
                continue
            self._pixmaps[path] = _display_pixmap(image)
            self._pixmaps.move_to_end(path)
        while len(self._pixmaps) > self.PREVIEW_CACHE:
            self._pixmaps.popitem(last=False)

    def _apply_preview(self, card: MediaCard) -> None:
        """Give a card the cached preview of its entry, unless it shows it already.

        A card keeps its own copy, so a preview dropped from the cache is not
        loaded again for it.
        """
        key = card.entry.media_path
        if card.preview_key == key:
            return
        pixmap = self._pixmaps.get(key)
        if pixmap is not None:
            self._pixmaps.move_to_end(key)
            card.set_pixmap(pixmap)
            card.preview_key = key
        elif card.preview_key is not None:  # the entry points at another file now
            card.set_pixmap(None)
            card.preview_key = None

    def wait_for_previews(self, msecs: int) -> bool:
        """Wait up to ``msecs`` for the preview worker, e.g. before closing.

        Returns:
            True when no worker is running anymore.
        """
        worker = self._thumb_worker
        if worker is not None and not worker.wait(msecs):
            return False
        self._thumb_worker = None
        return True

    def _start_thumbnail_load(self) -> None:
        """Load the next batch of missing previews in a background worker."""
        if self._thumb_worker is not None:
            return
        missing = [
            card.entry
            for card in self.cards
            if card.preview_key != card.entry.media_path
            and card.entry.media_path not in self._pixmaps
            and card.entry.media_path not in self._failed
        ][: self.PREVIEW_BATCH]
        if not missing:
            return
        worker = Worker(
            self, load_thumbnails, entries=missing, root=self._root, scope=self._scope
        )
        self._thumb_library = (self._root, self._scope)
        worker.finished.connect(self._finish_thumbnail_load)
        self._thumb_worker = worker
        self.loading_changed.emit(True)
        worker.start()

    def _finish_thumbnail_load(self) -> None:
        """Publish the loaded previews to the cards and load what is still missing.

        Results are discarded when the library changed while the worker ran,
        because the same relative path then names another file.
        """
        worker = self._thumb_worker
        self._thumb_worker = None
        if worker is None:
            return
        worker.deleteLater()
        if worker.error is not None:
            logger.debug("Previews not loaded", exc_info=worker.error)
        elif self._thumb_library != (self._root, self._scope):
            # Loaded for another library: the same relative path is another file.
            self._start_thumbnail_load()
        else:
            self._store(worker.result)
            for card in self.cards:
                self._apply_preview(card)
            # The next batch, and entries a refresh added while loading.
            self._start_thumbnail_load()
        self.loading_changed.emit(self.is_loading)
