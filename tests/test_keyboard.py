"""Tests for keyboard control of the grid, the detail view and the main window."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json  # noqa: E402

import pytest  # noqa: E402
from PyQt6.QtCore import QSettings, Qt  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QPushButton  # noqa: E402

from mediavault import config  # noqa: E402
from mediavault.database import MediaDatabase  # noqa: E402
from mediavault.gui import main_window  # noqa: E402
from mediavault.gui.card_grid import CardGrid  # noqa: E402
from mediavault.gui.dialogs import DetailDialog  # noqa: E402
from mediavault.gui.theme import ThemeManager  # noqa: E402
from mediavault.library import ALL_GROUPS  # noqa: E402
from mediavault.models import MediaItem  # noqa: E402

Key = Qt.Key
CTRL = Qt.KeyboardModifier.ControlModifier


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def grid(app):
    # Entries without files: preview loading finds nothing and stays harmless.
    grid = CardGrid()
    grid.show_entries([MediaItem(name) for name in "abcdefgh"], root="", scope="")
    grid._cols = 3  # a b c / d e f / g h
    yield grid
    grid.wait_for_previews(2000)


@pytest.mark.parametrize(
    "keys, title",
    [
        ([Key.Key_Right], "a"),  # the first press only shows where the cursor is
        ([Key.Key_Right, Key.Key_Right], "b"),
        ([Key.Key_Home, Key.Key_Left], "a"),
        ([Key.Key_Home, Key.Key_Up], "a"),
        ([Key.Key_Home, Key.Key_Down, Key.Key_Down], "g"),
        ([Key.Key_Home, Key.Key_Down, Key.Key_Down, Key.Key_Down], "g"),
        ([Key.Key_End, Key.Key_Up, Key.Key_Right, Key.Key_Down], "h"),
        ([Key.Key_End, Key.Key_Right], "h"),
    ],
)
def test_arrow_keys_move_between_the_cards(grid, keys, title):
    for key in keys:
        QTest.keyClick(grid, key)
    assert grid._current.title == title
    outlined = [c.entry.title for c in grid.cards if c.property("current") == "true"]
    assert outlined == [title]


def test_space_selects_and_enter_opens_the_current_card(grid):
    opened = []
    grid.open_requested.connect(opened.append)
    QTest.keyClick(grid, Key.Key_Return)
    assert opened == []  # nothing chosen yet

    QTest.keyClick(grid, Key.Key_End)
    QTest.keyClick(grid, Key.Key_Space)
    QTest.keyClick(grid, Key.Key_Return)
    assert grid.selected == {grid.entries[-1]}
    assert opened == [grid.entries[-1]]


def test_the_cursor_is_dropped_with_its_entry(grid):
    QTest.keyClick(grid, Key.Key_End)
    grid.show_entries(grid.entries[:2], root="", scope="")
    assert grid._current is None


@pytest.fixture
def detail(app, tmp_path):
    db = MediaDatabase(str(tmp_path / "db.json"))
    entries = [MediaItem(name, score=50) for name in "abc"]
    dialog = DetailDialog(None, entries[1], db, lambda _e: None, entries=entries)
    dialog.show()
    dialog.activateWindow()
    if not QTest.qWaitForWindowActive(dialog):
        pytest.skip("platform without window activation")
    yield dialog, entries
    dialog.close()


def test_detail_view_rates_and_browses_with_the_keyboard(detail):
    dialog, entries = detail
    QTest.keyClick(dialog, Key.Key_5)
    QTest.keyClick(dialog, Key.Key_Right)
    assert dialog.windowTitle() == "c"
    QTest.keyClick(dialog, Key.Key_Right)  # end of the list
    QTest.keyClick(dialog, Key.Key_1)
    assert [entry.score for entry in entries] == [50, 60, 40]

    QTest.keyClick(dialog, Key.Key_E)
    assert dialog.edit_requested
    assert dialog.entry is entries[2]


def test_enter_in_the_detail_view_never_rates(detail):
    dialog, entries = detail
    QTest.keyClick(dialog, Key.Key_Return)
    ratings = [b for b in dialog.findChildren(QPushButton) if b.text().isdigit()]
    assert len(ratings) == 5
    assert not any(button.autoDefault() for button in ratings)
    assert [entry.score for entry in entries] == [50, 50, 50]


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    """Show a real main window on a throwaway library and settings folder."""
    db_path = tmp_path / "media_data.json"
    db_path.write_text(
        json.dumps([{"title": t, "group": g} for t, g in ("aA", "bB", "cB")])
    )
    monkeypatch.setattr(config, "APP_DIR", str(tmp_path))
    configs = [config.VaultConfig(name="Test", db_path=str(db_path))]
    monkeypatch.setattr(main_window, "load_configs", lambda: (configs, str(db_path)))
    monkeypatch.setattr(main_window, "is_configs_corrupt", lambda: False)
    monkeypatch.setattr(main_window, "discover_plugins", dict)
    ini = str(tmp_path / "settings.ini")
    monkeypatch.setattr(
        main_window,
        "QSettings",
        lambda *_: QSettings(ini, QSettings.Format.IniFormat),
    )
    theme = ThemeManager(QSettings(ini, QSettings.Format.IniFormat))
    window = main_window.MainWindow(theme)
    window.show()
    window.activateWindow()
    if not QTest.qWaitForWindowActive(window):
        pytest.skip("platform without window activation")
    yield window
    window._volume_timer.stop()
    window.grid.wait_for_previews(2000)
    window.hide()
    window.deleteLater()


def _titles(window):
    return [entry.title for entry in window.grid.entries]


def test_escape_clears_the_search_then_returns_to_the_grid(window):
    QTest.keyClick(window, Key.Key_F, CTRL)
    QTest.keyClicks(window.inp_search, "b")
    window._flush_search()
    assert _titles(window) == ["b", "c"]  # title or group

    QTest.keyClick(window.inp_search, Key.Key_Escape)
    assert _titles(window) == ["a", "b", "c"]
    assert window.inp_search.hasFocus()
    QTest.keyClick(window.inp_search, Key.Key_Escape)
    assert window.grid.hasFocus()


def test_an_empty_filter_result_offers_a_reset(window):
    assert not window.btn_reset_filter.isVisible()
    window.combo_group.setCurrentText("A")
    window.inp_search.setText("zzz")
    window._flush_search()
    assert window.btn_reset_filter.isVisible()

    window.btn_reset_filter.click()
    assert window.combo_group.currentText() == ALL_GROUPS
    assert _titles(window) == ["a", "b", "c"]
    assert not window.btn_reset_filter.isVisible()


def test_an_empty_library_offers_no_filter_reset(window):
    QTest.keyClick(window, Key.Key_2, CTRL)
    QTest.qWait(200)  # a button shortcut clicks after a short animation
    assert window.lbl_view_title.text().endswith("Videos")
    assert "Noch keine Videos" in window.lbl_empty.text()
    assert not window.btn_reset_filter.isVisible()


def test_random_without_a_reachable_file_says_so(window, monkeypatch):
    shown = []
    monkeypatch.setattr(
        main_window.QMessageBox, "information", lambda *args: shown.append(args[2])
    )
    monkeypatch.setattr(window, "_library_ready", lambda: True)
    QTest.keyClick(window, Key.Key_R, CTRL)
    QTest.qWait(200)
    assert len(shown) == 1


def test_window_size_and_sort_order_survive_a_restart(window):
    # Only the height: Qt limits the width to the small offscreen test screen.
    window.resize(1180, 700)
    window.combo_sort.setCurrentIndex(1)
    window._save_view()
    window.resize(1180, 750)
    window.combo_sort.setCurrentIndex(0)

    window.restore_view()

    assert (window.height(), window.combo_sort.currentIndex()) == (700, 1)


def test_the_button_hides_only_groups_made_by_imports(window):
    window.db.add_many(
        [
            MediaItem("a", image_path="/x/1.png", group="search", import_group="search"),
            MediaItem("b", image_path="/x/2.png", group="mine"),
        ]
    )
    window.refresh_data()
    shown = len(window.grid.cards)

    def offered():
        return {"search", "mine"} & {
            window.combo_group.itemText(i) for i in range(window.combo_group.count())
        }

    assert offered() == {"search", "mine"}
    window.combo_group.setCurrentText("search")
    window.btn_import_groups.click()
    assert offered() == {"mine"} == {"search", "mine"} & set(window._groups())
    # The filter falls back to all groups, and no entry disappears.
    assert window.combo_group.currentText() == ALL_GROUPS
    assert len(window.grid.cards) == shown

    window._save_view()
    window.btn_import_groups.click()
    assert offered() == {"search", "mine"}
    window.restore_view()
    window.refresh_data()
    assert offered() == {"mine"}
