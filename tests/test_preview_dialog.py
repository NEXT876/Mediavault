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


def test_clicking_thumbnail_prefers_the_web_page(app, monkeypatch):
    opened = []
    monkeypatch.setattr(preview_dialog, "open_file", opened.append)
    post = RemotePost("1", "https://h/1.mp4", page_url="https://h/video/1/")
    dlg = preview_dialog.PreviewDialog(None, "Test", [post], {})
    dlg._thumbs[0].click()
    assert opened == ["https://h/video/1/"]


def test_tiles_grow_in_both_directions_with_the_window(app):
    normal_columns, normal = preview_dialog.tile_layout(860, 560)
    columns, size = preview_dialog.tile_layout(1880, 920)

    assert size > normal
    assert columns > normal_columns
    assert columns * size + (columns - 1) * preview_dialog.GAP <= 1880


def test_import_button_counts_the_checked_posts(app):
    posts = [RemotePost(str(n), f"https://example.org/{n}.jpg") for n in range(3)]
    dlg = preview_dialog.PreviewDialog(None, "Test", posts, {})
    assert dlg._btn_start.text() == "3 importieren"

    dlg._boxes["1"].setChecked(False)
    assert dlg._btn_start.text() == "2 importieren"

    dlg._set_all(False)
    assert dlg._btn_start.text() == "Alle ablehnen"
    assert dlg._btn_start.isEnabled()
