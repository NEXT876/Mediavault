"""Tests for the detail view image that grows with its window."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QPixmap  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from mediavault.gui.widgets import FitImage  # noqa: E402

app = QApplication.instance() or QApplication([])


def test_loads_the_original_only_when_the_preview_gets_too_small(tmp_path):
    source = tmp_path / "big.png"
    big = QPixmap(1200, 900)
    big.fill()
    big.save(str(source))
    label = FitImage(big.scaled(512, 384), str(source))
    label.show()

    label.resize(400, 400)
    app.processEvents()
    assert label._image.width() == 512

    label.resize(1000, 800)
    app.processEvents()
    assert label._image.width() == 1200


def test_missing_original_keeps_the_preview(tmp_path):
    preview = QPixmap(512, 384)
    preview.fill()
    label = FitImage(preview, str(tmp_path / "gone.png"))
    label.show()
    label.resize(1000, 800)
    app.processEvents()
    assert label._image.width() == 512
