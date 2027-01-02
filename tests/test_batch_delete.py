"""Tests for deleting selected entries in the main window, with or without files."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402

from mediavault.gui import main_window  # noqa: E402
from mediavault.gui.main_window import MainWindow  # noqa: E402
from mediavault.models import LibraryRoot, MediaItem, MediaType  # noqa: E402


class _Box:
    """Stand-in for QMessageBox that clicks the button named in ``choice``."""

    ButtonRole = main_window.QMessageBox.ButtonRole
    choice = ""
    warnings = []

    def __init__(self, parent):
        self._buttons = {}

    def setWindowTitle(self, text): ...
    def setText(self, text): ...
    def setInformativeText(self, text): ...
    def setDefaultButton(self, button): ...

    def addButton(self, text, role):
        self._buttons[text] = object()
        return self._buttons[text]

    def exec(self):
        return 0

    def clickedButton(self):
        return self._buttons.get(self.choice)

    @staticmethod
    def warning(parent, title, text):
        _Box.warnings.append(text)


class _Window:
    _batch_delete = MainWindow._batch_delete
    _require_writable = MainWindow._require_writable

    def __init__(self, entries, folder, ready=True, read_only=False):
        self.grid = SimpleNamespace(selected=list(entries), forget=self._forget)
        self.db = SimpleNamespace(
            delete_multiple=self._delete,
            read_only=read_only,
            snapshot=lambda: list(entries),
        )
        self.recent_picks = list(entries)
        self.location = LibraryRoot(folder=folder)
        self.config = SimpleNamespace(has_folder=bool(folder))
        self.ready = ready
        self.forgotten, self.deleted = set(), set()

    def _forget(self, entries):
        self.forgotten = set(entries)

    def _delete(self, entries):
        self.deleted = set(entries)

    def _library_ready(self):
        return self.ready

    def _locate(self):
        return self.location

    def _finish_batch(self): ...


@pytest.fixture
def box(monkeypatch):
    _Box.warnings = []
    monkeypatch.setattr(main_window, "QMessageBox", _Box)
    return _Box


@pytest.fixture
def trashed(monkeypatch):
    calls = []

    def move(path):
        calls.append(path)
        if "locked" in path:
            return False, ""
        os.remove(path)
        return True, "trash"

    monkeypatch.setattr(main_window.QFile, "moveToTrash", move)
    return calls


def _entry(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(b"x")
    return MediaItem(name, image_path=str(path))


def test_delete_files_trashes_them_and_keeps_entries_whose_file_stays(
    tmp_path, box, trashed
):
    ok, locked = _entry(tmp_path, "a.png"), _entry(tmp_path, "locked.png")
    window = _Window([ok, locked], str(tmp_path))
    box.choice = "Dateien löschen"

    window._batch_delete()

    assert window.deleted == {ok}
    assert not os.path.exists(ok.image_path)
    assert os.path.exists(locked.image_path)
    assert len(box.warnings) == 1


def test_entries_only_leaves_the_files(tmp_path, box, trashed):
    entry = _entry(tmp_path, "a.png")
    window = _Window([entry], str(tmp_path))
    box.choice = "Nur aus MediaVault entfernen"

    window._batch_delete()

    assert window.deleted == {entry}
    assert trashed == []


@pytest.mark.parametrize("choice, ready", [("Abbrechen", True), ("Dateien löschen", False)])
def test_cancel_or_unplugged_stick_deletes_nothing(tmp_path, box, trashed, choice, ready):
    entry = _entry(tmp_path, "a.png")
    window = _Window([entry], str(tmp_path), ready=ready)
    box.choice = choice

    window._batch_delete()

    assert window.deleted == set()
    assert trashed == []


def test_read_only_db_blocks_batch_delete(tmp_path, box, trashed):
    entry = _entry(tmp_path, "a.png")
    window = _Window([entry], str(tmp_path), read_only=True)
    box.choice = "Dateien löschen"

    window._batch_delete()

    assert window.deleted == set()
    assert trashed == []
    assert len(box.warnings) == 1


def test_a_cover_that_another_entry_uses_stays_on_disk(tmp_path, box, trashed):
    picture = _entry(tmp_path, "cover.png")
    clip = tmp_path / "v.mp4"
    clip.write_bytes(b"v")
    video = MediaItem(
        "v", picture.image_path, entry_type=MediaType.VIDEO, video_link=str(clip)
    )
    window = _Window([video], str(tmp_path))
    window.db.snapshot = lambda: [picture, video]
    box.choice = "Dateien löschen"

    window._batch_delete()

    assert window.deleted == {video}
    assert trashed == [str(clip)]
    assert os.path.exists(picture.image_path)
