"""Tests for the plugin post preview dialog."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QPushButton  # noqa: E402

from mediavault.gui import preview_dialog  # noqa: E402
from mediavault.models import RemotePost  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_clicking_thumbnail_opens_full_file(app, monkeypatch):
    opened = []
    monkeypatch.setattr(preview_dialog, "open_file", opened.append)
    post = RemotePost("1", "https://example.org/1.mp4")
    dlg = preview_dialog.PreviewDialog(None, "Test", [post], {})

    thumb = next(
        b for b in dlg.findChildren(QPushButton) if b.text() == "keine Vorschau"
    )
    thumb.click()

    assert opened == ["https://example.org/1.mp4"]
    assert dlg.selected_ids() == {"1"}
