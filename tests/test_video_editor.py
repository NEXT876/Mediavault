"""Tests for opening a video of the detail view in the user's video editor."""

import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PyQt6.QtCore import QSettings  # noqa: E402
from PyQt6.QtWidgets import QApplication, QPushButton  # noqa: E402

from mediavault.database import MediaDatabase  # noqa: E402
from mediavault.gui import dialogs, file_dialogs  # noqa: E402
from mediavault.models import MediaItem, MediaType  # noqa: E402


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """Return a function that opens a detail view, plus the recorded calls."""
    app = QApplication.instance() or QApplication([])
    ini = str(tmp_path / "settings.ini")
    monkeypatch.setattr(
        dialogs, "QSettings", lambda *_: QSettings(ini, QSettings.Format.IniFormat)
    )
    editor, video = tmp_path / "editor", tmp_path / "clip.mp4"
    editor.touch()
    video.touch()
    calls = {"picked": 0, "opened": [], "starts": True, "app": app}

    def pick(*_args):
        calls["picked"] += 1
        return str(editor)

    def open_with(program, path):
        calls["opened"].append((program, path))
        return calls["starts"]

    monkeypatch.setattr(dialogs.file_dialogs, "pick_program", pick)
    monkeypatch.setattr(dialogs.file_dialogs, "open_with", open_with)
    monkeypatch.setattr(dialogs.QMessageBox, "warning", lambda *_a: None)
    db = MediaDatabase(str(tmp_path / "db.json"))

    def detail(entry_type=MediaType.VIDEO):
        entry = MediaItem("clip", entry_type=entry_type, video_link=str(video))
        return dialogs.DetailDialog(None, entry, db, lambda _e: None)

    return detail, calls, (str(editor), str(video))


def _button(dialog):
    return next(
        (b for b in dialog.findChildren(QPushButton) if "Video-Editor" in b.text()),
        None,
    )


def test_the_editor_is_asked_for_once_and_can_be_changed(setup):
    detail, calls, opened = setup
    _button(detail()).click()
    _button(detail()).click()
    assert calls["picked"] == 1
    assert calls["opened"] == [opened, opened]

    detail()._open_editor(True)
    assert calls["picked"] == 2


def test_an_editor_that_does_not_start_is_not_remembered(setup):
    detail, calls, _ = setup
    calls["starts"] = False
    detail()._open_editor()
    detail()._open_editor()
    assert calls["picked"] == 2


def test_images_have_no_video_editor(setup):
    detail, calls, _ = setup
    dialog = detail(MediaType.IMAGE)
    assert _button(dialog) is None
    dialog._open_editor()
    assert calls["opened"] == []


@pytest.mark.skipif(sys.platform == "win32", reason="uses a shell script")
def test_open_with_starts_the_program_without_our_bundled_libraries(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(file_dialogs.sys, "frozen", True, raising=False)
    monkeypatch.setattr(file_dialogs.sys, "platform", "linux")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/bundle")
    out, script = tmp_path / "out", tmp_path / "editor.sh"
    script.write_text(
        f'#!/bin/sh\necho "$1|$LD_LIBRARY_PATH" > "{out}.tmp"\nmv "{out}.tmp" "{out}"\n'
    )
    script.chmod(0o755)

    assert file_dialogs.open_with(str(script), "/my clip.mp4")
    deadline = time.monotonic() + 5
    while not out.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert out.read_text().strip() == "/my clip.mp4|"
    assert not file_dialogs.open_with(str(tmp_path / "gone"), "/x.mp4")
