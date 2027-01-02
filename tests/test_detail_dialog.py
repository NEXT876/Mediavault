"""Tests for rating, undo, viewing count and redraw in the detail dialog."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QApplication,
    QDialog,
    QMessageBox,
    QPushButton,
)

from mediavault.database import MediaDatabase  # noqa: E402
from mediavault.gui import dialogs, main_window  # noqa: E402
from mediavault.gui.dialogs import (  # noqa: E402
    DetailDialog,
    EditDialog,
    FolderPreviewDialog,
    GroupRandomDialog,
)
from mediavault.gui.main_window import MainWindow  # noqa: E402
from mediavault.models import LibraryRoot, MediaItem, MediaType  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def db(tmp_path):
    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries += [
        MediaItem("a", score=25),
        MediaItem("b", group="Urlaub"),
        MediaItem("clip", entry_type=MediaType.VIDEO),
    ]
    db.save()
    return db


def _detail(entry, db, **kwargs):
    return DetailDialog(None, entry, db, lambda _e: None, **kwargs)


def _stats(entry):
    return entry.score, entry.rating_count, entry.watched_counter, entry.last_watched


def test_ratings_can_be_undone_one_by_one(app, db):
    entry = db.entries[0]
    before = _stats(entry)
    dlg = _detail(entry, db)

    dlg._apply_rating(1)
    assert entry.sorted_out and "Aussortiert" in dlg.lbl_rating.text()
    dlg._apply_rating(5)
    dlg._undo_rating()
    assert entry.score == 15
    dlg._undo_rating()
    assert _stats(entry) == before
    dlg._undo_rating()  # nothing left
    assert _stats(entry) == before
    stored = MediaDatabase(db.filepath)
    stored.load()
    assert stored.entries[0].score == 25


def test_undo_never_reaches_an_entry_browsed_away_from(app, db):
    first, second = db.entries[:2]
    dlg = _detail(first, db, entries=db.entries)
    dlg._apply_rating(5)
    dlg._browse(1)
    dlg._undo_rating()
    assert dlg.entry is second
    assert (first.score, second.score) == (35, 50)


def test_looking_at_an_image_counts_once(app, db):
    image, _other, video = db.entries
    dlg = _detail(image, db)
    assert dlg._view_timer.isActive()
    dlg._view_timer.timeout.emit()
    assert image.watched_counter == 1 and not dlg._view_timer.isActive()

    rated = _detail(image, db)
    rated._apply_rating(3)  # the rating is the viewing
    assert image.watched_counter == 2 and not rated._view_timer.isActive()

    assert not _detail(video, db)._view_timer.isActive()


def test_viewing_timer_stops_when_the_dialog_closes(app, db):
    dlg = _detail(db.entries[0], db)
    dlg.show()
    dlg.reject()
    assert not dlg._view_timer.isActive()


def test_again_draws_the_next_entry_in_place(app, db):
    picks = [db.entries[1], None]
    dlg = _detail(db.entries[0], db, redraw=lambda: picks.pop(0))
    dlg._draw_again()
    assert dlg.entry is db.entries[1]
    dlg._draw_again()  # nothing left to draw
    assert dlg.entry is db.entries[1]


def test_random_hands_a_redraw_to_the_detail_view(monkeypatch, tmp_path):
    path = tmp_path / "a.png"
    path.write_bytes(b"x")
    keep = MediaItem("Keep", image_path=str(path))
    opened = []
    window = SimpleNamespace(
        db=SimpleNamespace(get_random=lambda pool, *_: pool[0] if pool else None),
        recent_picks=[],
        _locate=lambda: LibraryRoot(folder=""),
        _open_detail=lambda entry, redraw: opened.append((entry, redraw)),
    )
    MainWindow._pick_and_open(window, [keep], False)
    entry, redraw = opened[0]
    assert entry is keep and redraw() is keep
    keep.score = 20  # sorted out by the rating in the dialog
    assert redraw() is None


def test_view_random_only_draws_what_the_grid_shows():
    shown, pools = [MediaItem("shown")], []
    window = SimpleNamespace(
        db=SimpleNamespace(snapshot=lambda: [*shown, MediaItem("hidden")]),
        grid=SimpleNamespace(entries=shown),
        _library_ready=lambda: True,
        _search_timer=SimpleNamespace(isActive=lambda: False),
        _pick_and_open=lambda pool, smart: pools.append(len(pool)),
    )
    MainWindow._do_random(window, False, False)
    MainWindow._do_random(window, False, True)
    assert pools == [1, 2]


def test_enter_in_a_field_saves_instead_of_pressing_another_button(app, db):
    dlg = EditDialog(None, db, MediaType.IMAGE, db.entries[0])
    dlg.show()
    defaults = [b.text() for b in dlg.findChildren(QPushButton) if b.isDefault()]
    assert defaults == ["Speichern"]
    dlg.inp_title.setText("neu")
    QTest.keyClick(dlg.inp_title, Qt.Key.Key_Return)
    assert dlg.result() == QDialog.DialogCode.Accepted
    assert db.entries[0].title == "neu"


@pytest.mark.parametrize(
    "choice, closes", [("Verwerfen", True), ("Weiter bearbeiten", False)]
)
def test_edit_asks_before_dropping_changes(app, db, monkeypatch, choice, closes):
    asked = []

    def click(box):
        asked.append(box.text())
        next(b for b in box.buttons() if b.text() == choice).click()

    monkeypatch.setattr(QMessageBox, "exec", click)
    dlg = EditDialog(None, db, MediaType.IMAGE, db.entries[0])
    dlg.show()
    dlg.inp_title.setText("neu")
    dlg.reject()
    assert len(asked) == 1 and dlg.isVisible() is not closes

    untouched = EditDialog(None, db, MediaType.IMAGE, db.entries[0])
    untouched.show()
    untouched.reject()
    assert len(asked) == 1 and not untouched.isVisible()


def test_group_random_offers_entries_without_group_and_remembers(app, db):
    dlg = GroupRandomDialog(None, db)
    dlg._set_all(False)
    dlg.group_boxes[""].setChecked(True)
    dlg.cb_vid.setChecked(False)
    dlg._execute(False)
    assert [e.title for e in dlg.result_pool] == ["a"]

    again = GroupRandomDialog(None, db, dlg.unchecked)
    assert again.group_boxes[""].isChecked()
    assert not again.group_boxes["Urlaub"].isChecked()
    assert not again.cb_vid.isChecked()


def test_folder_preview_returns_only_checked_files(app, tmp_path):
    paths = [str(tmp_path / name) for name in ("a.png", "b.png")]
    dlg = FolderPreviewDialog(None, paths)
    assert dlg.selected_paths() == paths
    dlg.list_files.item(0).setCheckState(Qt.CheckState.Unchecked)
    assert dlg.selected_paths() == paths[1:]
    assert dlg.btn_import.text() == "1 importieren"
    for _ in range(3):
        dlg._load_next()  # unreadable files must not stop the previews
    assert not dlg._timer.isActive()


def test_batch_undo_keeps_values_changed_since(db):
    a, b = db.entries[:2]
    notices = []
    window = SimpleNamespace(
        grid=SimpleNamespace(selected=[a, b]),
        notice=SimpleNamespace(show_notice=lambda *args: notices.append(args)),
        _save_db=lambda: True,
        _finish_batch=lambda: None,
        refresh_data=lambda: None,
    )
    MainWindow._set_for_selection(window, "score", 80, "Score 80 gesetzt")
    assert (a.score, b.score) == (80, 80)
    b.score = 90
    text, action, undo = notices[0]
    assert (text, action) == ("2 Einträge: Score 80 gesetzt.", "Rückgängig")
    undo()
    assert (a.score, b.score) == (25, 90)


def test_missing_entries_are_only_removed_after_a_yes(monkeypatch):
    started, defaults = [], []
    monkeypatch.setattr(
        main_window, "run_with_progress", lambda *args, **_k: started.append(args[2])
    )
    window = SimpleNamespace(
        db=None,
        _require_writable=lambda: True,
        _library_ready=lambda: True,
        _locate=lambda: None,
    )
    for answer in (QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes):

        def ask(*_args, defaultButton, answer=answer):
            defaults.append(defaultButton)
            return answer

        monkeypatch.setattr(main_window.QMessageBox, "question", ask)
        MainWindow._remove_missing(window)
    assert started == [main_window.library.drop_vanished]
    assert set(defaults) == {QMessageBox.StandardButton.No}


def test_missing_local_file_names_its_path(app, db, monkeypatch, tmp_path):
    shown = []
    monkeypatch.setattr(dialogs.QMessageBox, "warning", lambda *a: shown.append(a[2]))
    gone = str(tmp_path / "gone.png")
    dlg = _detail(MediaItem("x", image_path=gone), db)
    dlg._play_media()
    assert gone in shown[0] and "Stick" not in shown[0]
