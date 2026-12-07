"""Tests for native Linux file picker fallback and cancel handling."""

import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mediavault.gui import file_dialogs  # noqa: E402


@pytest.mark.parametrize("picker", ["kdialog", "zenity"])
def test_native_pick_returns_empty_list_on_cancel_and_none_on_error(
    monkeypatch, picker
):
    monkeypatch.setattr(file_dialogs.sys, "platform", "linux")
    monkeypatch.setattr(
        file_dialogs.shutil, "which", lambda name: f"/usr/bin/{name}" if name == picker else None
    )

    monkeypatch.setattr(
        file_dialogs.subprocess,
        "run",
        lambda *_a, **_kw: SimpleNamespace(returncode=1, stdout=""),
    )
    assert file_dialogs._native_pick(False, "Titel", "Bilder (*.png)", "") == []

    monkeypatch.setattr(
        file_dialogs.subprocess,
        "run",
        lambda *_a, **_kw: SimpleNamespace(returncode=2, stdout=""),
    )
    assert file_dialogs._native_pick(False, "Titel", "Bilder (*.png)", "") is None

    monkeypatch.setattr(
        file_dialogs.subprocess,
        "run",
        lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout="  \n"),
    )
    assert file_dialogs._native_pick(False, "Titel", "Bilder (*.png)", "") == []

    monkeypatch.setattr(
        file_dialogs.subprocess,
        "run",
        lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout="/a.png\n/b.png\n"),
    )
    assert file_dialogs._native_pick(True, "Titel", "Bilder (*.png)", "") == [
        "/a.png",
        "/b.png",
    ]


def test_pick_file_does_not_open_qt_when_native_cancelled(monkeypatch):
    monkeypatch.setattr(file_dialogs, "_native_pick", lambda *_a: [])

    def fail_qt(*_args):
        raise AssertionError("QFileDialog should not be called after native cancel")

    monkeypatch.setattr(file_dialogs.QFileDialog, "getOpenFileName", fail_qt)
    assert file_dialogs.pick_file(None, "Titel", "Bilder (*.png)") == ("", "")
