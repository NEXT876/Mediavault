"""Tests for Qt-free .mov to .mp4 video conversion."""

import os
import subprocess
from types import SimpleNamespace

import pytest

from mediavault import video_convert
from mediavault.database import MediaDatabase
from mediavault.importer import content_hash
from mediavault.models import LibraryRoot, MediaItem, MediaType


def test_is_mov_entry():
    assert video_convert.is_mov_entry(
        MediaItem("Clip", entry_type=MediaType.VIDEO, video_link="/lib/a.MOV")
    )
    assert not video_convert.is_mov_entry(
        MediaItem("Clip", entry_type=MediaType.VIDEO, video_link="/lib/a.mp4")
    )
    assert not video_convert.is_mov_entry(
        MediaItem("Pic", entry_type=MediaType.IMAGE, image_path="/lib/a.mov")
    )


def test_unique_mp4_path_avoids_existing_files(tmp_path):
    src = tmp_path / "clip.mov"
    assert video_convert.unique_mp4_path(str(src)) == str(tmp_path / "clip.mp4")
    (tmp_path / "clip.mp4").write_bytes(b"taken")
    assert video_convert.unique_mp4_path(str(src)) == str(tmp_path / "clip-2.mp4")
    (tmp_path / "clip-2.mp4").write_bytes(b"taken2")
    assert video_convert.unique_mp4_path(str(src)) == str(tmp_path / "clip-3.mp4")


def test_convert_mov_to_mp4_builds_remux_and_reencode_commands(tmp_path, monkeypatch):
    seen = []

    def fake_run(cmd, **kwargs):
        seen.append(cmd)
        # Write the expected temp output file (last arg).
        with open(cmd[-1], "wb") as f:
            f.write(b"mp4-bytes")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    src = tmp_path / "a.mov"
    src.write_bytes(b"mov")

    dst_fast = tmp_path / "a.mp4"
    video_convert.convert_mov_to_mp4(
        str(src), str(dst_fast), reencode=False, ffmpeg="ffmpeg"
    )
    assert dst_fast.read_bytes() == b"mp4-bytes"
    assert not os.path.exists(f"{dst_fast}.tmp")
    assert ["-c", "copy"] == seen[0][seen[0].index("-c") : seen[0].index("-c") + 2]
    assert "+faststart" in seen[0]
    assert ["-map", "0:v:0", "-map", "0:a:0?"] == seen[0][
        seen[0].index("-map") : seen[0].index("-map") + 4
    ]

    dst_enc = tmp_path / "b.mp4"
    video_convert.convert_mov_to_mp4(
        str(src), str(dst_enc), reencode=True, ffmpeg="ffmpeg"
    )
    assert dst_enc.read_bytes() == b"mp4-bytes"
    assert "libx264" in seen[1]
    assert "yuv420p" in seen[1]
    assert "+faststart" in seen[1]


def test_convert_mov_to_mp4_cleans_up_temp_file_on_error(tmp_path, monkeypatch):
    def fake_run(cmd, **kwargs):
        with open(cmd[-1], "wb") as f:
            f.write(b"partial")
        return SimpleNamespace(returncode=1, stderr="bad codec")

    monkeypatch.setattr(subprocess, "run", fake_run)
    dst = tmp_path / "out.mp4"
    with pytest.raises(RuntimeError, match="bad codec"):
        video_convert.convert_mov_to_mp4(
            str(tmp_path / "in.mov"), str(dst), ffmpeg="ffmpeg"
        )
    assert not dst.exists()
    assert not os.path.exists(f"{dst}.tmp")


def test_convert_entries_preserves_metadata_updates_hash_and_handles_failures(
    tmp_path, monkeypatch
):
    folder = tmp_path / "lib"
    folder.mkdir()
    good_mov = folder / "good.mov"
    bad_mov = folder / "bad.mov"
    mp4 = folder / "keep.mp4"
    good_mov.write_bytes(b"orig-mov-data")
    bad_mov.write_bytes(b"broken-mov")
    mp4.write_bytes(b"already-mp4")

    good = MediaItem(
        "Urlaub",
        entry_type=MediaType.VIDEO,
        video_link=str(good_mov),
        score=88,
        group="Reisen",
        watched_counter=5,
        last_watched=1234.5,
        rating_count=3,
        content_hash=content_hash(str(good_mov)),
    )
    bad = MediaItem(
        "Kaputt",
        entry_type=MediaType.VIDEO,
        video_link=str(bad_mov),
        score=42,
        content_hash=content_hash(str(bad_mov)),
    )
    other = MediaItem(
        "Schon MP4",
        entry_type=MediaType.VIDEO,
        video_link=str(mp4),
        score=70,
    )
    missing = MediaItem(
        "Weg",
        entry_type=MediaType.VIDEO,
        video_link=str(folder / "missing.mov"),
    )

    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries = [good, bad, other, missing]
    loc = LibraryRoot(folder=str(folder))

    def fake_convert(src, dst, *, reencode=False, ffmpeg=""):
        if src == str(bad_mov):
            raise RuntimeError("boom")
        with open(dst, "wb") as f:
            f.write(b"new-mp4-content")

    monkeypatch.setattr(video_convert, "convert_mov_to_mp4", fake_convert)

    res = video_convert.convert_entries(
        db, [good, bad, other, missing], loc, reencode=True, ffmpeg="ffmpeg"
    )

    expected_dst = str(folder / "good.mp4")
    assert res.converted == 1
    assert res.failed == 1
    assert res.skipped == 2
    assert res.old_files == [str(good_mov)]
    assert good.video_link == expected_dst
    assert good.content_hash == content_hash(expected_dst)
    assert (
        good.title,
        good.score,
        good.group,
        good.watched_counter,
        good.last_watched,
        good.rating_count,
    ) == ("Urlaub", 88, "Reisen", 5, 1234.5, 3)
    assert bad.video_link == str(bad_mov)
    assert not (folder / "bad.mp4").exists()
    # Saved database reflects the updated .mp4 entry.
    reloaded = MediaDatabase(str(tmp_path / "db.json"))
    reloaded.load()
    assert reloaded.entries[0].video_link == expected_dst
    assert reloaded.entries[0].score == 88


def test_convert_entries_stores_stick_relative_path(tmp_path, monkeypatch):
    volume = tmp_path / "stick"
    folder = volume / "media"
    folder.mkdir(parents=True)
    src = folder / "clip.mov"
    src.write_bytes(b"mov")
    entry = MediaItem("Clip", entry_type=MediaType.VIDEO, video_link="media/clip.mov")
    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries = [entry]
    loc = LibraryRoot(volume=str(volume), folder=str(folder))

    monkeypatch.setattr(
        video_convert,
        "convert_mov_to_mp4",
        lambda s, d, **kw: open(d, "wb").write(b"mp4"),
    )

    res = video_convert.convert_entries(db, [entry], loc, ffmpeg="ffmpeg")
    assert res.converted == 1
    assert entry.video_link == "media/clip.mp4"


def test_convert_entries_rolls_back_entry_when_db_save_fails(tmp_path, monkeypatch):
    folder = tmp_path / "lib"
    folder.mkdir()
    src = folder / "clip.mov"
    src.write_bytes(b"orig-mov")
    old_hash = content_hash(str(src))
    entry = MediaItem(
        "Clip",
        entry_type=MediaType.VIDEO,
        video_link=str(src),
        content_hash=old_hash,
    )
    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries = [entry]
    loc = LibraryRoot(folder=str(folder))

    monkeypatch.setattr(
        video_convert,
        "convert_mov_to_mp4",
        lambda s, d, **kw: open(d, "wb").write(b"new-mp4"),
    )

    def fail_save():
        raise OSError("disk full")

    monkeypatch.setattr(db, "save", fail_save)

    res = video_convert.convert_entries(db, [entry], loc, ffmpeg="ffmpeg")

    assert res.converted == 0
    assert res.failed == 1
    assert res.old_files == []
    assert entry.video_link == str(src)
    assert entry.content_hash == old_hash
    assert not (folder / "clip.mp4").exists()
