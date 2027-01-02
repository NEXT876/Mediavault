"""Tests for the automatic folder scan of the main window."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from collections import Counter  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402

from mediavault.cloud_sync import Preview  # noqa: E402
from mediavault.gui import main_window  # noqa: E402
from mediavault.gui.main_window import MainWindow  # noqa: E402
from mediavault.models import ImportResult, VaultConfig  # noqa: E402


class _Window:
    """Just enough of MainWindow for auto_scan_folder."""

    auto_scan_folder = MainWindow.auto_scan_folder
    _on_auto_scanned = MainWindow._on_auto_scanned
    _report_sync = MainWindow._report_sync
    _show_scan_notice = MainWindow._show_scan_notice
    _remove_missing = MainWindow._remove_missing

    def __init__(self, ai=False, available=True):
        self.config = SimpleNamespace(
            is_ai=ai, mode="normal", volume_uuid="", cloud_sync=""
        )
        self.db = object()
        self.location = SimpleNamespace(available=available, folder="/lib")
        self.calls = []
        self.notices = []
        self.notice = SimpleNamespace(
            show_notice=lambda text, *action: self.notices.append((text, *action))
        )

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

    pending[0](SimpleNamespace(error=None, result=ImportResult()))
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
    result = ImportResult(added=2, duplicates=1, missing=3, cleaned=4)
    pending[0](SimpleNamespace(error=None, result=result))

    assert window.calls == ["phone", "refresh", "synced"]
    assert shown == [
        "2 neue Dateien aufgenommen\n"
        "4 doppelte Dateien in den Papierkorb verschoben\n"
        "3 Dateien nicht gefunden (Einträge bleiben)"
    ]
    assert window.notices[0][1] == "Einträge entfernen …"


@pytest.mark.parametrize(
    "error, result, expected",
    [
        (None, ImportResult(added=3), None),
        (None, ImportResult(cleaned=1), "1 doppelte Datei in den Papierkorb"),
        (None, ImportResult(missing=2), "2 Dateien fehlen im Ordner"),
        (OSError("kaputt"), None, "kaputt"),
    ],
)
def test_start_scan_reports_above_the_grid(monkeypatch, error, result, expected):
    pending = _capture_worker(monkeypatch)
    window = _Window()

    window.auto_scan_folder()
    pending[0](SimpleNamespace(error=error, result=result))

    texts = [notice[0] for notice in window.notices]
    assert texts == [] if expected is None else expected in texts[0]


def test_cloud_sync_pushes_the_phone_data_before_reporting(monkeypatch):
    """Data written after the cloud sync must not wait for the next one."""
    pending = _capture_worker(monkeypatch)
    shown = []
    for kind in ("information", "warning"):
        monkeypatch.setattr(
            main_window.QMessageBox, kind, lambda *args: shown.append(args[2])
        )
    window = _Window()
    window.config.cloud_sync = "mega:x"
    window._on_folder_synced = lambda added: window.calls.append("synced")

    window.auto_scan_folder(report=True)
    result = ImportResult()
    pending[0](SimpleNamespace(error=None, result=result))
    assert window.calls == ["phone", "refresh"] and shown == []

    pending[1](SimpleNamespace(error=RuntimeError("offline"), result=None))
    # A failed cloud sync is no sync: the sidebar keeps the old time.
    assert window.calls == ["phone", "refresh"]
    assert len(shown) == 1 and "offline" in shown[0]
    assert "neuesten Stand" not in shown[0]


def test_sync_report_names_phone_ratings_and_skips_zeros(monkeypatch):
    shown = []
    monkeypatch.setattr(
        main_window.QMessageBox, "information", lambda *args: shown.append(args[2])
    )
    window = _Window()
    window._on_folder_synced = lambda added: None
    worker = SimpleNamespace(error=None, result=ImportResult())

    # Only the app's own files moved: the ratings in them are what counts.
    own = "löschen: _MediaVault/changes/1-a.json"
    window._cloud_plan = Preview(deletes=1, names=[own])
    window._report_sync(worker, from_phone=Counter(rate=2, set=1, view=1))
    window._cloud_plan = Preview(copies=1, deletes=1, names=["übertragen: a.jpg", own])
    window._report_sync(worker)
    window._report_sync(worker)

    assert shown == [
        "3 Bewertungen vom Handy übernommen\n1 Aufruf vom Handy übernommen",
        "1 Datei mit der Cloud abgeglichen",
        "Alles ist schon auf dem neuesten Stand.",
    ]


def test_duplicate_auto_scan_for_same_db_is_skipped(monkeypatch):
    pending = _capture_worker(monkeypatch)
    window = _Window()

    window.auto_scan_folder()
    window.auto_scan_folder()
    assert len(pending) == 1

    pending[0](SimpleNamespace(error=None, result=ImportResult()))
    window.auto_scan_folder()
    assert len(pending) == 2


def test_activate_config_syncs_previous_library_before_switching():
    calls = []

    class _Dummy:
        _activate_config = MainWindow._activate_config

        def __init__(self):
            self.config = SimpleNamespace(db_path="a.json")
            self.db = object()
            self.plugin_import = SimpleNamespace(abandon=lambda: calls.append("abandon"))
            self.grid = SimpleNamespace(forget_all=lambda: calls.append("forget"))
            self.notice = SimpleNamespace(hide=lambda: None)
            self.folder_sync = SimpleNamespace(reset=lambda: calls.append("reset"))
            self.inp_search = SimpleNamespace(
                blockSignals=lambda _b: None, clear=lambda: None
            )

        def _locate(self):
            return f"loc:{self.config.db_path}"

        def _sync_phone(self, location):
            calls.append(("sync", location))

        def _load_config(self, db_path):
            self.config = SimpleNamespace(db_path=db_path)
            self.db = object()

        def _apply_config_ui(self):
            calls.append("ui")

        def auto_scan_folder(self):
            calls.append("scan")

    dummy = _Dummy()
    dummy._activate_config("b.json")
    assert calls[0] == ("sync", "loc:a.json")
    assert "abandon" in calls and "scan" in calls


def test_scan_spares_other_libraries_and_trashes_duplicates(monkeypatch):
    work, calls = [], {}
    monkeypatch.setattr(
        main_window,
        "run_with_progress",
        lambda parent, text, fn, on_done, **kwargs: work.append(fn),
    )
    monkeypatch.setattr(
        main_window.library,
        "scan",
        lambda db, mode, location, **kwargs: calls.update(kwargs),
    )
    monkeypatch.setattr(main_window.phone, "export_thumbs", lambda *_args: None)
    monkeypatch.setattr(main_window.QFile, "moveToTrash", lambda path: (False, ""))
    window = _Window()
    window.location.volume = ""
    other = VaultConfig("B", db_path="b.json", folder="/other")
    window.configs = [window.config, other, VaultConfig("C", db_path="c.json")]

    window.auto_scan_folder()
    work[0](lambda percent, text: None, lambda: False)

    assert calls["exclude"] == ["/other"]
    with pytest.raises(OSError):
        calls["remove"]("/lib/copy.png")


def test_a_new_folder_sync_forgets_the_old_cloud_counts():
    window = SimpleNamespace(
        _cloud_plan="old",
        _require_writable=lambda: True,
        config=SimpleNamespace(cloud_sync=""),
        _locate=lambda: SimpleNamespace(folder="/lib"),
        _scan_folder=lambda: None,
    )

    MainWindow._sync_folder(window)

    assert window._cloud_plan is None
