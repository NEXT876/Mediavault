"""Tests for background preview loading."""

import os
from pathlib import Path

import pytest
from PyQt6.QtGui import QImage

from mediavault.gui import thumbnails
from mediavault.gui.thumbnails import load_thumbnail
from mediavault.importer import content_hash
from mediavault.models import MediaItem


@pytest.fixture(autouse=True)
def isolated_thumb_cache(tmp_path, monkeypatch):
    """Keep the preview cache out of the developer's home directory."""
    monkeypatch.setattr(thumbnails, "CACHE_DIR", str(tmp_path / "thumbs"))


def _write_image(path: Path, width: int, height: int) -> str:
    """Write a solid-color test image and return its path."""
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(0xFF0000)
    assert image.save(str(path))
    return str(path)


def test_load_thumbnail_scales_to_cache_bounds(tmp_path):
    entry = MediaItem(title="a", image_path=_write_image(tmp_path / "a.png", 800, 400))

    image = load_thumbnail(entry)

    edge = thumbnails._MAX_EDGE
    assert (image.width(), image.height()) == (edge, edge // 2)


def test_load_thumbnail_returns_none_for_missing_file(tmp_path):
    entry = MediaItem(title="a", image_path=str(tmp_path / "missing.png"))

    assert load_thumbnail(entry) is None


def test_load_thumbnails_keeps_other_previews_when_one_fails(tmp_path, monkeypatch):
    good = MediaItem(
        title="good", image_path=_write_image(tmp_path / "good.png", 20, 10)
    )
    bad = MediaItem(title="bad", image_path="broken")

    def fake_load(entry, root="", scope=""):
        if entry is bad:
            raise OSError("broken file")
        return load_thumbnail(entry, root, scope)

    monkeypatch.setattr(thumbnails, "load_thumbnail", fake_load)

    previews = thumbnails.load_thumbnails([good, bad])

    assert previews[good.media_path] is not None
    assert previews[bad.media_path] is None


def test_thumbnail_is_cached_and_survives_a_missing_source(tmp_path):
    source = tmp_path / "a.png"
    entry = MediaItem(title="a", image_path=_write_image(source, 640, 480))

    first = load_thumbnail(entry)
    source.unlink()
    second = load_thumbnail(entry)

    assert first is not None and second is not None
    assert (second.width(), second.height()) == (first.width(), first.height())


def test_missing_source_leaves_no_cache_file(tmp_path):
    entry = MediaItem(title="gone", image_path=str(tmp_path / "nope.png"))

    assert load_thumbnail(entry) is None
    assert not os.path.exists(thumbnails.cache_path(entry))


def test_cache_key_is_scoped_per_volume_without_hash():
    entry = MediaItem(title="a", image_path="same/rel.png")

    assert thumbnails.cache_key(entry, "stick-1") != thumbnails.cache_key(
        entry, "stick-2"
    )
    hashed = MediaItem(title="a", image_path="x.png", content_hash="abc")
    assert thumbnails.cache_key(hashed, "s1") == thumbnails.cache_key(hashed, "s2")


def test_changed_content_gets_a_fresh_preview(tmp_path):
    source = tmp_path / "a.png"
    _write_image(source, 40, 20)
    entry = MediaItem(
        title="a", image_path=str(source), content_hash=content_hash(str(source))
    )
    load_thumbnail(entry)

    _write_image(source, 20, 40)
    entry.content_hash = content_hash(str(source))
    image = load_thumbnail(entry)

    assert (image.width(), image.height()) == (20, 40)


def test_custom_video_preview_invalidates_cache_key_and_renders(tmp_path):
    from mediavault.models import MediaType

    cover1 = _write_image(tmp_path / "cover1.png", 30, 10)
    cover2 = _write_image(tmp_path / "cover2.png", 10, 30)
    entry = MediaItem(
        title="clip",
        entry_type=MediaType.VIDEO,
        video_link=str(tmp_path / "clip.mp4"),
        content_hash="same-video-hash",
    )
    frame_key = thumbnails.cache_key(entry, "s1")

    entry.image_path = cover1
    key1 = thumbnails.cache_key(entry, "s1")
    img1 = load_thumbnail(entry, scope="s1")

    entry.image_path = cover2
    key2 = thumbnails.cache_key(entry, "s1")
    img2 = load_thumbnail(entry, scope="s1")

    assert key1 != frame_key
    assert key2 != key1
    assert (img1.width(), img1.height()) == (30, 10)
    assert (img2.width(), img2.height()) == (10, 30)


def test_concurrent_write_cache_uses_unique_temp_files(tmp_path):
    import threading

    entry = MediaItem(title="a", image_path=_write_image(tmp_path / "a.png", 40, 20))
    image = QImage(40, 20, QImage.Format.Format_RGB32)
    image.fill(0x00FF00)
    errors = []

    def writer():
        try:
            for _ in range(5):
                thumbnails._write_cache(entry, image)
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=writer) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert os.path.isfile(thumbnails.cache_path(entry))
    assert not list((tmp_path / "thumbs").glob("*.tmp"))
