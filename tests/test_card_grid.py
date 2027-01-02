"""Tests for selection handling in the card grid."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from mediavault.gui.card_grid import CardGrid  # noqa: E402
from mediavault.gui.widgets import CARD_HEIGHT  # noqa: E402
from mediavault.models import MediaItem  # noqa: E402

CTRL = Qt.KeyboardModifier.ControlModifier
NONE = Qt.KeyboardModifier.NoModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def grid(app):
    # Entries without files: preview loading finds nothing and stays harmless.
    grid = CardGrid()
    entries = [MediaItem(name) for name in "abcde"]
    grid.show_entries(entries, root="", scope="")
    yield grid, entries
    grid.wait_for_previews(2000)


def test_ctrl_click_toggles_and_shift_click_selects_a_range(grid):
    grid, entries = grid
    grid._on_card_clicked(entries[1], CTRL)
    grid._on_card_clicked(entries[3], SHIFT)
    assert grid.selected == set(entries[1:4])

    grid._on_card_clicked(entries[2], CTRL)
    assert grid.selected == {entries[1], entries[3]}


def test_a_click_opens_and_the_check_badge_selects(grid):
    from PyQt6.QtTest import QTest

    grid, entries = grid
    opened = []
    grid.open_requested.connect(opened.append)
    card, left = grid.cards[0], Qt.MouseButton.LeftButton

    QTest.mouseClick(card, left, pos=card.rect().center())
    assert (opened, grid.selected) == ([entries[0]], set())

    QTest.mouseClick(card, left, pos=card.selection_badge.geometry().center())
    assert (opened, grid.selected) == ([entries[0]], {entries[0]})
    assert card.selection_badge.text() == "✓"


def test_new_entries_keep_only_the_visible_part_of_the_selection(grid):
    grid, entries = grid
    grid.select_all()
    grid.show_entries(entries[:2], root="", scope="")

    assert grid.selected == set(entries[:2])
    assert grid.entries == entries[:2]


def test_escape_clears_the_selection(grid):
    grid, entries = grid
    changes = []
    grid.selection_changed.connect(lambda: changes.append(len(grid.selected)))
    grid.select_all()
    grid.escape()

    assert grid.selected == set()
    assert changes == [5, 0]


def test_previews_loaded_for_another_library_are_discarded(app, monkeypatch):
    import threading

    from PyQt6.QtGui import QColor, QImage

    release = threading.Event()

    def fake_load(entries, root="", scope=""):
        # The first library's worker is still running when the library switches.
        if scope == "stick-a":
            release.wait(2)
        image = QImage(4, 4, QImage.Format.Format_RGB32)
        image.fill(QColor("red" if scope == "stick-a" else "blue"))
        return {entry.media_path: image for entry in entries}

    monkeypatch.setattr("mediavault.gui.card_grid.load_thumbnails", fake_load)
    grid = CardGrid()
    same_path = [MediaItem("x", image_path="Bilder/1.png")]
    grid.show_entries(same_path, root="/media/a", scope="stick-a")
    grid.forget_all()
    grid.show_entries(
        [MediaItem("x", image_path="Bilder/1.png")], root="/media/b", scope="stick-b"
    )
    release.set()
    for _ in range(200):
        app.processEvents()
        if not grid.is_loading:
            break
        if grid._thumb_worker is not None:
            grid._thumb_worker.wait(20)
    assert not grid.is_loading
    pixmap = grid._pixmaps["Bilder/1.png"]
    assert pixmap.toImage().pixelColor(0, 0) == QColor("blue")


def test_card_preview_fills_the_square_and_detail_preview_fits(app):
    from PyQt6.QtGui import QColor, QPixmap

    from mediavault.gui.widgets import rounded_pixmap

    wide = QPixmap(200, 100)
    wide.fill(QColor("red"))

    filled = rounded_pixmap(wide, size=100, radius=0, fill=True).toImage()
    fitted = rounded_pixmap(wide, size=100, radius=0).toImage()

    # Top edge: covered by the image on cards, empty (letterbox) in the detail view.
    assert filled.pixelColor(50, 2).red() == 255
    assert fitted.pixelColor(50, 2).alpha() == 0


def test_a_click_ends_the_rubber_band_so_escape_clears(grid):
    grid, entries = grid
    grid._on_drag_pressed(entries[0], grid.mapToGlobal(grid.rect().center()))
    grid._on_card_clicked(entries[0], NONE)
    assert not grid._rubber.active

    grid.escape()
    assert grid.selected == set()  # not undone back to the press snapshot


def test_rebuilding_the_cards_moves_focus_off_them_and_keeps_the_scroll(app):
    from PyQt6.QtTest import QTest

    grid = CardGrid()
    entries = [MediaItem(f"e{i}") for i in range(120)]
    grid.resize(600, 400)
    grid.show_entries(entries, root="", scope="")
    grid.show()
    grid.activateWindow()
    if not QTest.qWaitForWindowActive(grid):
        pytest.skip("platform without window activation")
    for _ in range(5):
        app.processEvents()
    bar = grid.verticalScrollBar()
    bar.setValue(bar.maximum() // 3)
    middle = bar.value()
    grid.cards[30].setFocus()

    grid.show_entries(entries, root="", scope="")
    app.processEvents()

    assert QApplication.focusWidget() is grid
    assert bar.value() == middle
    grid.wait_for_previews(2000)


def test_a_release_without_its_press_is_no_click(app):
    from PyQt6.QtCore import QPoint
    from PyQt6.QtTest import QTest

    from mediavault.gui.widgets import MediaCard

    card = MediaCard(MediaItem("x"), None)
    card.show()
    clicks = []
    card.clicked.connect(lambda *_: clicks.append(True))

    QTest.mouseRelease(card, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    assert clicks == []  # the press went to the click that closed a dialog

    QTest.mouseClick(card, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    assert clicks == [True]


def test_wheel_notch_scrolls_about_one_card_row(app):
    step = CardGrid().verticalScrollBar().singleStep()
    notch = step * QApplication.wheelScrollLines()
    assert CARD_HEIGHT - 3 <= notch <= CARD_HEIGHT + CardGrid.GRID_SPACING


def _wheel(angle_y, pixel_y=0, phase=Qt.ScrollPhase.NoScrollPhase):
    from PyQt6.QtCore import QPoint, QPointF
    from PyQt6.QtGui import QWheelEvent

    pos = QPointF(10, 10)
    return QWheelEvent(
        pos,
        pos,
        QPoint(0, pixel_y),
        QPoint(0, angle_y),
        Qt.MouseButton.NoButton,
        NONE,
        phase,
        False,
    )


def test_wheel_notches_glide_and_add_up(app):
    grid = CardGrid()
    bar = grid.verticalScrollBar()
    bar.setRange(0, 5000)
    row = bar.singleStep() * QApplication.wheelScrollLines()
    grid.wheelEvent(_wheel(-120))
    grid.wheelEvent(_wheel(-120))
    assert bar.value() < 2 * row  # still gliding, not jumped
    assert grid._wheel_anim.endValue() == 2 * row


def test_mouse_wheel_with_pixel_delta_still_glides(app):
    # Wayland reports a pixelDelta for plain mouse wheels as well.
    grid = CardGrid()
    grid.verticalScrollBar().setRange(0, 5000)
    grid.wheelEvent(_wheel(-120, pixel_y=-40))
    assert grid._wheel_anim.endValue() is not None


def test_touchpad_scrolling_is_not_animated(app):
    grid = CardGrid()
    grid.verticalScrollBar().setRange(0, 5000)
    grid.wheelEvent(_wheel(-120, pixel_y=-40, phase=Qt.ScrollPhase.ScrollUpdate))
    assert grid._wheel_anim.endValue() is None


def _drain(app, grid):
    """Process events until the preview workers are done."""
    for _ in range(500):
        app.processEvents()
        if not grid.is_loading:
            return
        if grid._thumb_worker is not None:
            grid._thumb_worker.wait(20)
    raise AssertionError("previews never finished loading")


def test_rebuild_reuses_cards_and_shows_changed_values(grid):
    grid, entries = grid
    cards = list(grid.cards)
    entries[0].title, entries[0].score, entries[0].group = "neu", 90, "g"

    grid.show_entries(entries[:3], root="", scope="")

    assert grid.cards == cards[:3]
    assert cards[0].title_lbl.toolTip() == "neu"
    assert cards[0].score_lbl.text() == "Score 90"
    assert cards[0].group_lbl.toolTip() == "g"
    changes = []
    grid.selection_changed.connect(lambda: changes.append(1))
    cards[0].clicked.emit(entries[0], CTRL)
    assert changes == [1]  # still connected once
    assert grid.selected == {entries[0]}


def test_previews_load_in_batches_and_eviction_does_not_reload(app, monkeypatch):
    from PyQt6.QtGui import QImage

    loads = []

    def fake_load(entries, root="", scope=""):
        loads.append(len(entries))
        image = QImage(640, 480, QImage.Format.Format_RGB32)
        image.fill(0)
        return {entry.media_path: image for entry in entries}

    monkeypatch.setattr("mediavault.gui.card_grid.load_thumbnails", fake_load)
    monkeypatch.setattr(CardGrid, "PREVIEW_BATCH", 4)
    monkeypatch.setattr(CardGrid, "PREVIEW_CACHE", 6)
    grid = CardGrid()
    entries = [MediaItem(str(i), image_path=f"/p/{i}.png") for i in range(10)]
    grid.show_entries(entries, root="", scope="")
    _drain(app, grid)
    grid.show_entries(entries, root="", scope="")
    _drain(app, grid)

    assert loads == [4, 4, 2]
    assert len(grid._pixmaps) == 6
    assert all(card.preview_key == card.entry.media_path for card in grid.cards)
    assert grid._pixmaps["/p/9.png"].width() == 320


def test_a_file_name_that_is_not_utf8_still_gets_a_card(app):
    from mediavault.gui.thumbnails import cache_path

    name = "bad\udcff.png"
    entry = MediaItem(name, image_path=f"/nowhere/{name}")
    grid = CardGrid()
    grid.show_entries([entry], root="", scope="")
    _drain(app, grid)

    assert cache_path(entry)
    assert grid.cards[0].entry is entry
    assert grid.pixmap(entry) is None
