"""Tests for the system thumbnail lookup (mediavault.media_preview)."""

import hashlib
import sys

import pytest

from mediavault import media_preview


@pytest.mark.skipif(sys.platform != "linux", reason="freedesktop thumbnails")
def test_system_thumbnail_uses_the_uri_escaping_of_glib(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    # The escaping `gio info` prints for this name.
    uri = "file:///v/a%3Bb&c=(1)!'%5Bx%5D~%23.mp4"
    thumb = tmp_path / ".cache" / "thumbnails" / "large"
    thumb.mkdir(parents=True)
    thumb /= hashlib.md5(uri.encode()).hexdigest() + ".png"
    thumb.write_bytes(b"png")

    assert media_preview.get_os_thumbnail("/v/a;b&c=(1)!'[x]~#.mp4") == str(thumb)
