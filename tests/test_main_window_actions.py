"""Tests for import, detail view and the busy dialog of the main window."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QProgressDialog, QWidget  # noqa: E402

from mediavault.database import MediaDatabase  # noqa: E402
from mediavault.gui import main_window  # noqa: E402
from mediavault.gui.main_window import MainWindow  # noqa: E402
from mediavault.gui.worker import has_active_workers, run_with_progress  # noqa: E402
from mediavault.models import LibraryRoot, MediaItem, MediaType  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _wait(app, parent):
    """Process events until the background call of ``parent`` finished."""
    deadline = time.time() + 5
    while has_active_workers(parent) and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()


class _Importer(QWidget):
    _batch_import = MainWindow._batch_import
    _on_batch_imported = MainWindow._on_batch_imported

    def __init__(self, db, folder):
        super().__init__()
        self.db = db
        self.config = SimpleNamespace(mode="normal")
        self.combo_group = SimpleNamespace(currentText=lambda: "Urlaub")
        self.location = LibraryRoot(folder=folder)
        self.refreshed = 0

    def _require_writable(self):
        return True

    def _library_ready(self):
        return True

    def _locate(self):
        return self.location

    def refresh_data(self):
        self.refreshed += 1


def test_batch_import_copies_in_the_background_into_the_starting_library(
    app, tmp_path, monkeypatch
):
    source = tmp_path / "a.png"
    source.write_bytes(b"x")
    monkeypatch.setattr(
        main_window.file_dialogs, "pick_files", lambda *_: ([str(source)], "")
    )
    db = MediaDatabase(str(tmp_path / "db.json"))
    window = _Importer(db, str(tmp_path / "lib"))

    window._batch_import(MediaType.IMAGE)
    window.db = None  # another library by the time the copy is done
    window.location = LibraryRoot(folder=str(tmp_path / "other"))
    assert window.refreshed == 0
    _wait(app, window)

    assert [(e.group, e.image_path) for e in db.entries] == [
        ("Urlaub", str(tmp_path / "lib" / "a.png"))
    ]
    assert window.refreshed == 0


def test_cancelled_edit_after_the_detail_view_still_refreshes(monkeypatch):
    deleted, calls = [], []
    opened, shown_last = MediaItem("a"), MediaItem("b")
    dlg = SimpleNamespace(
        edit_requested=True, entry=shown_last, deleteLater=lambda: deleted.append(1)
    )
    monkeypatch.setattr(main_window, "DetailDialog", lambda *_a, **_k: dlg)
    monkeypatch.setattr(main_window, "exec_closable", lambda _dlg: 0)
    window = SimpleNamespace(
        recent_picks=[],
        db=None,
        grid=SimpleNamespace(
            pixmap=None,
            entries=[opened, shown_last],
            set_current=lambda entry: calls.append(("current", entry)),
        ),
        config=SimpleNamespace(volume_uuid=""),
        _locate=LibraryRoot,
        _open_edit=lambda entry: calls.append(("edit", entry)),
        refresh_data=lambda: calls.append("refresh"),
    )

    MainWindow._open_detail(window, opened)

    # Edit and grid follow the entry the user browsed to in the dialog.
    assert calls == [("edit", shown_last), "refresh", ("current", shown_last)]
    assert deleted == [1]


def test_busy_dialog_stays_until_the_call_returns(app):
    window = QWidget()
    window.show()

    def work(report):
        report(100, "done")
        time.sleep(0.5)

    run_with_progress(window, "x", work, lambda _worker: None, report=True)
    dialog = window.findChild(QProgressDialog)
    for _ in range(20):
        app.processEvents()
        time.sleep(0.01)

    assert has_active_workers(window)
    assert dialog.isVisible()
    _wait(app, window)


def test_random_skips_sorted_out_entries(monkeypatch):
    pools = []
    window = SimpleNamespace(
        db=SimpleNamespace(get_random=lambda pool, *_: pools.append(pool)),
        recent_picks=[],
        _locate=lambda: LibraryRoot(folder=""),
    )
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *_: None)
    keep = MediaItem("Keep", score=21)

    MainWindow._pick_and_open(window, [MediaItem("Low", score=20), keep], True)

    assert pools == [[keep]]
