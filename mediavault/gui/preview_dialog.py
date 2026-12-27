"""Preview of fetched plugin posts: a thumbnail grid with checkboxes.

The tiles grow with the window in both directions, and more columns appear
when it gets wider.

All posts start checked; the user picks which ones go to the download queue.
Clicking a thumbnail opens the full image or video with the system's default
application, so videos can be watched before they are imported.
"""

from PyQt6.QtCore import QEvent, QObject, QRectF, Qt
from PyQt6.QtGui import QPainter, QPaintEvent, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from mediavault.gui.file_dialogs import open_file
from mediavault.gui.widgets import button, hint_label
from mediavault.models import RemotePost

GAP = 12
MIN_THUMB = 160
MAX_THUMB = 320  # previews are small files; larger only gets blurry


def tile_layout(width: int, height: int) -> tuple[int, int]:
    """Return ``(columns, thumbnail size)`` that fill a viewport of this size.

    Aims at three rows per screen, so a taller window gets taller tiles.
    """
    target = min(MAX_THUMB, max(MIN_THUMB, height // 3 - 50))
    columns = max(1, (width + GAP) // (target + GAP))
    return columns, max(MIN_THUMB, (width - (columns - 1) * GAP) // columns)


class _ThumbButton(QPushButton):
    """Button that draws its preview scaled to its current size."""

    def __init__(self, data: bytes | None) -> None:
        """Decode the preview; without one the button shows a placeholder text."""
        super().__init__()
        self._pixmap = QPixmap()
        if not (data and self._pixmap.loadFromData(data)):
            self.setText("keine Vorschau")

    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw the button, then the preview fitted into it."""
        super().paintEvent(event)
        if self._pixmap.isNull():
            return
        area = self.rect().adjusted(4, 4, -4, -4)
        ratio = self.devicePixelRatioF()
        scaled = self._pixmap.scaled(
            area.size() * ratio,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        target = QRectF(0, 0, scaled.width() / ratio, scaled.height() / ratio)
        target.moveCenter(QRectF(area).center())
        QPainter(self).drawPixmap(target, scaled, QRectF(scaled.rect()))


class PreviewDialog(QDialog):
    """Show fetched posts and let the user pick which ones to download.

    Each post is a thumbnail (or "keine Vorschau") with a checkbox labelled
    with its ID; the tooltip shows its title or group. Clicking the
    thumbnail opens the full file.
    """

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        posts: list[RemotePost],
        previews: dict[str, bytes],
    ) -> None:
        """Initialize the preview grid from fetched posts and thumbnails.

        Args:
            parent: Parent window.
            title: Plugin name, shown in the window title.
            posts: Fetched posts, newest first.
            previews: Thumbnail bytes by post ID; missing posts show a placeholder.
        """
        super().__init__(parent)
        self.setWindowTitle(f"{title} – Posts auswählen")
        self.resize(900, 700)
        self._boxes: dict[str, QCheckBox] = {}
        self._items: list[QWidget] = []
        self._thumbs: list[_ThumbButton] = []
        self._columns = 0
        self._build_ui(posts, previews)

    def _build_ui(self, posts: list[RemotePost], previews: dict[str, bytes]) -> None:
        """Build the selection toolbar, image grid and dialog buttons."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)

        toolbar = QHBoxLayout()
        btn_all = QPushButton("Alle auswählen")
        btn_none = QPushButton("Auswahl aufheben")
        btn_all.clicked.connect(lambda: self._set_all(True))
        btn_none.clicked.connect(lambda: self._set_all(False))
        toolbar.addWidget(btn_all)
        toolbar.addWidget(btn_none)
        toolbar.addWidget(
            hint_label("Häkchen = wird importiert · Klick aufs Bild = groß ansehen"), 1
        )
        layout.addLayout(toolbar)

        scroll = self._scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.verticalScrollBar().setSingleStep(30)
        # Always there, so the tile size cannot flip-flop with the scroll bar.
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        content = QWidget()
        self._grid = QGridLayout(content)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(GAP)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._items = [self._item(post, previews.get(post.id)) for post in posts]
        scroll.setWidget(content)
        scroll.viewport().installEventFilter(self)
        self._fit_tiles()
        layout.addWidget(scroll)

        buttons = QHBoxLayout()
        buttons.addStretch()
        btn_cancel = button("Abbrechen", "ghost", self.reject)
        self._btn_start = button("", "primary", self.accept)
        buttons.addWidget(btn_cancel)
        buttons.addWidget(self._btn_start)
        layout.addLayout(buttons)
        self._update_count()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        """Fit the tiles whenever the visible area changes its size."""
        if event.type() == QEvent.Type.Resize and obj is self._scroll.viewport():
            self._fit_tiles()
        return super().eventFilter(obj, event)

    def _fit_tiles(self) -> None:
        """Resize all tiles and re-lay them when the column count changed."""
        viewport = self._scroll.viewport()
        columns, size = tile_layout(viewport.width(), viewport.height())
        for thumb in self._thumbs:
            thumb.setFixedSize(size, size)
        if columns != self._columns:
            self._columns = columns
            for index, item in enumerate(self._items):
                self._grid.addWidget(item, index // columns, index % columns)

    def _update_count(self) -> None:
        """Show on the import button how many posts are checked, or "reject all"."""
        count = len(self.selected_ids())
        self._btn_start.setText(f"{count} importieren" if count else "Alle ablehnen")

    def _item(self, post: RemotePost, data: bytes | None) -> QWidget:
        """Build one thumbnail with its selection checkbox, checked by default."""
        thumb = _ThumbButton(data)
        self._thumbs.append(thumb)
        thumb.setCursor(Qt.CursorShape.PointingHandCursor)
        thumb.setToolTip("Klicken: in voller Größe öffnen")
        thumb.clicked.connect(lambda: open_file(post.page_url or post.file_url))

        box = QCheckBox(f"#{post.id}")
        box.setChecked(True)
        box.toggled.connect(self._update_count)
        box.setToolTip(post.title or post.group)
        self._boxes[post.id] = box

        item = QWidget()
        column = QVBoxLayout(item)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(thumb)
        column.addWidget(box)
        return item

    def _set_all(self, checked: bool) -> None:
        """Check or uncheck every post."""
        for box in self._boxes.values():
            box.setChecked(checked)

    def selected_ids(self) -> set[str]:
        """Return the IDs of the checked posts."""
        return {post_id for post_id, box in self._boxes.items() if box.isChecked()}
