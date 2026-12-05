"""Tests for the automatic folder scan of the main window."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace  # noqa: E402

from mediavault.gui import main_window  # noqa: E402
from mediavault.gui.main_window import MainWindow  # noqa: E402


class _Window:
    """Just enough of MainWindow for auto_scan_folder."""

    auto_scan_folder = MainWindow.auto_scan_folder
    _on_auto_scanned = MainWindow._on_auto_scanned

    def __init__(self, ai=False, available=True):
        self.config = SimpleNamespace(is_ai=ai, mode="normal", volume_uuid="")
        self.db = object()
        self.location = SimpleNamespace(available=available)
        self.calls = []

    def _locate(self):
        return self.location

    def _sync_phone(self, location):
        self.calls.append("phone")

    def refresh_data(self):
        self.calls.append("refresh")


def _capture_worker(monkeypatch):
    pending = []
    monkeypatch.setattr(
        main_window,
        "run_with_progress",
        lambda parent, text, fn, on_done, **kwargs: pending.append(on_done),
    )
    return pending


def test_grid_refreshes_only_after_the_scan_finished(monkeypatch):
    pending = _capture_worker(monkeypatch)
    window = _Window()

    window.auto_scan_folder()
    # The worker still writes to the database: the grid must not read it yet.
    assert window.calls == []

    pending[0](SimpleNamespace(error=None, result=SimpleNamespace(added=0)))
    assert window.calls == ["phone", "refresh"]


def test_scan_of_a_replaced_library_does_not_refresh(monkeypatch):
    pending = _capture_worker(monkeypatch)
    window = _Window()

    window.auto_scan_folder()
    window.db = object()
    pending[0](SimpleNamespace(error=None, result=None))
    assert window.calls == []


def test_unplugged_library_refreshes_at_once(monkeypatch):
    pending = _capture_worker(monkeypatch)
    window = _Window(available=False)

    window.auto_scan_folder()
    assert pending == []
    assert window.calls == ["phone", "refresh"]


def test_sync_button_reports_the_result(monkeypatch):
    pending = _capture_worker(monkeypatch)
    shown = []
    monkeypatch.setattr(
        main_window.QMessageBox, "information", lambda *args: shown.append(args[2])
    )
    window = _Window()
    window._on_folder_synced = lambda added: window.calls.append("synced")

    window.auto_scan_folder(report=True)
    result = SimpleNamespace(added=2, duplicates=1, removed=3, cleaned=4)
    pending[0](SimpleNamespace(error=None, result=result))

    assert window.calls == ["phone", "refresh", "synced"]
    assert shown == ["2 neu, 3 entfernt (Datei gelöscht), 4 doppelte Dateien gelöscht"]
