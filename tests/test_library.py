"""Tests for indexing the library folder, including stick libraries."""

import errno
import os

import pytest

from mediavault import library
from mediavault.database import MediaDatabase
from mediavault.models import MODE_AI, MODE_NORMAL, LibraryRoot, MediaItem, MediaType
from mediavault.volumes import path_key


def _touch(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return str(path)


def test_find_unindexed_matches_paths_stored_relative_to_the_stick(tmp_path):
    stick = tmp_path / "stick"
    known = _touch(stick / "media" / "a.png", b"a")
    new = _touch(stick / "media" / "b.png", b"b")
    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries.append(MediaItem("a", image_path="media/a.png"))
    location = LibraryRoot(volume=str(stick), folder=str(stick / "media"))

    found = library.find_unindexed(db, MODE_NORMAL, location)

    assert found[MediaType.IMAGE] == [new]
    assert known not in found[MediaType.IMAGE]


def test_find_unindexed_skips_ignored_files(tmp_path):
    ignored = _touch(tmp_path / "lib" / "x.png")
    db = MediaDatabase(str(tmp_path / "db.json"))

    found = library.find_unindexed(
        db, MODE_NORMAL, LibraryRoot(folder=str(tmp_path / "lib")), [ignored]
    )

    assert found[MediaType.IMAGE] == []


def test_ai_mode_only_indexes_png(tmp_path):
    exts = library.media_exts(MODE_AI)

    assert exts[MediaType.IMAGE] == {".png"}
    assert exts[MediaType.VIDEO] == set()


def test_scan_stores_stick_paths_relative(tmp_path):
    stick = tmp_path / "stick"
    _touch(stick / "media" / "a.png", b"a")
    _touch(stick / "media" / "clip.mp4", b"v")
    db = MediaDatabase(str(tmp_path / "db.json"))
    location = LibraryRoot(volume=str(stick), folder=str(stick / "media"))

    result = library.scan(db, MODE_NORMAL, location)

    assert result.added == 2
    assert sorted(entry.file_path for entry in db.entries) == [
        "media/a.png",
        "media/clip.mp4",
    ]
    assert library.scan(db, MODE_NORMAL, location).added == 0


def test_scan_skips_the_phone_data_folder_and_drops_its_old_entries(tmp_path):
    lib = tmp_path / "lib"
    _touch(lib / "a.png", b"a")
    _touch(lib / "anim.gif", b"g")
    preview = _touch(lib / "_MediaVault" / "thumbs" / "p.webp", b"p")
    _touch(lib / "sub" / "_MediaVault" / "q.webp", b"q")
    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries.append(MediaItem("old preview", image_path=preview))
    location = LibraryRoot(folder=str(lib))

    result = library.scan(db, MODE_NORMAL, location)

    assert result.added == 2
    assert sorted((e.title, e.entry_type) for e in db.entries) == [
        ("a", MediaType.IMAGE),
        ("anim", MediaType.VIDEO),
    ]
    assert (lib / "_MediaVault" / "thumbs" / "p.webp").exists()


def test_scan_keeps_entries_without_a_file_until_they_are_dropped(tmp_path):
    lib = tmp_path / "lib"
    keep = _touch(lib / "keep.png", b"k")
    gone = str(lib / "gone.png")
    outside = str(tmp_path / "elsewhere" / "x.png")  # not in the library folder
    _touch(lib / "Rubbish" / "gone.png", b"g")  # where MEGA moves deleted files
    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries += [
        MediaItem("keep", image_path=keep),
        MediaItem("gone", image_path=gone),
        MediaItem("outside", image_path=outside),
    ]

    result = library.scan(db, MODE_NORMAL, LibraryRoot(folder=str(lib)))

    assert result.missing == 1
    assert result.added == 0  # the rubbish copy is not imported again
    assert sorted(e.title for e in db.entries) == ["gone", "keep", "outside"]

    assert library.drop_vanished(db, LibraryRoot(folder=str(lib))) == 1
    assert sorted(e.title for e in db.entries) == ["keep", "outside"]


def test_scan_keeps_entries_when_every_file_is_missing(tmp_path):
    lib = tmp_path / "lib"
    lib.mkdir()  # e.g. an empty rclone mount
    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries += [
        MediaItem("a", image_path=str(lib / "a.png")),
        MediaItem("b", image_path=str(lib / "b.png")),
    ]

    result = library.scan(db, MODE_NORMAL, LibraryRoot(folder=str(lib)))

    assert result.missing == 0  # an unmounted folder is no list of lost files
    assert library.drop_vanished(db, LibraryRoot(folder=str(lib))) == 0
    assert len(db.entries) == 2


def test_scan_does_nothing_while_the_stick_is_unplugged(tmp_path):
    db = MediaDatabase(str(tmp_path / "db.json"))

    assert library.scan(db, MODE_NORMAL, LibraryRoot()).added == 0
    assert db.entries == []


def test_not_indexed_reports_rejected_files(tmp_path):
    stick = tmp_path / "stick"
    kept = _touch(stick / "a.png", b"a")
    copy = _touch(stick / "copy.png", b"a")
    db = MediaDatabase(str(tmp_path / "db.json"))
    location = LibraryRoot(volume=str(stick), folder=str(stick))
    found = library.find_unindexed(db, MODE_NORMAL, location)

    library.index_files(db, found, MODE_NORMAL, location)

    # Same content under a second name is a duplicate and stays out.
    assert library.not_indexed(db, [kept, copy], location) == {copy}


def test_file_filter_lists_every_known_extension():
    image_filter = library.file_filter(MediaType.IMAGE)
    video_filter = library.file_filter(MediaType.VIDEO)

    assert image_filter.startswith("Bilder (") and "*.png" in image_filter
    assert video_filter.startswith("Videos (") and "*.m4v" in video_filter


def test_drop_vanished_ignores_a_missing_folder(tmp_path):
    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries.append(MediaItem("a", image_path=str(tmp_path / "lib" / "a.png")))

    assert library.drop_vanished(db, LibraryRoot(folder=str(tmp_path / "lib"))) == 0
    assert library.drop_vanished(db, LibraryRoot(folder="")) == 0
    assert len(db.entries) == 1


def test_scan_deletes_byte_identical_copies_and_keeps_the_rated_file(tmp_path):
    lib = tmp_path / "lib"
    original = _touch(lib / "cat.png", b"same picture")
    copy = _touch(lib / "Vom Handy" / "IMG_1.png", b"same picture")
    other = _touch(lib / "Vom Handy" / "IMG_2.png", b"another picture")
    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries.append(MediaItem("cat", image_path=original, score=90))

    result = library.scan(db, MODE_NORMAL, LibraryRoot(folder=str(lib)))

    assert result.cleaned == 1
    assert not os.path.exists(copy)
    assert os.path.exists(original) and os.path.exists(other)
    assert sorted(e.title for e in db.entries) == ["IMG_2", "cat"]


def test_scan_keeps_files_that_only_share_the_quick_hash(tmp_path):
    lib = tmp_path / "lib"
    size = 3 * 1024 * 1024  # content_hash only reads the first and last MiB
    data = bytearray(size)
    original = _touch(lib / "a.mp4", bytes(data))
    data[size // 2] = 1
    lookalike = _touch(lib / "b.mp4", bytes(data))
    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries.append(MediaItem("a", entry_type=MediaType.VIDEO, video_link=original))

    result = library.scan(db, MODE_NORMAL, LibraryRoot(folder=str(lib)))

    assert result.duplicates == 1  # the importer still takes it for a copy
    assert result.cleaned == 0
    assert os.path.exists(lookalike)


def test_ai_scan_never_deletes_files(tmp_path):
    lib = tmp_path / "lib"
    original = _touch(lib / "a.png", b"x")
    copy = _touch(lib / "b.png", b"x")
    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries.append(MediaItem("a", image_path=original))

    library.scan(db, MODE_AI, LibraryRoot(folder=str(lib)))

    assert os.path.exists(copy)


def test_entry_files_lists_own_file_and_a_preview_inside_the_library(tmp_path):
    lib = tmp_path / "lib"
    clip = _touch(lib / "clip.mp4")
    preview = _touch(lib / "clip.jpg")
    elsewhere = _touch(tmp_path / "shared" / "cover.jpg")
    location = LibraryRoot(folder=str(lib))
    video = MediaItem("c", entry_type=MediaType.VIDEO, video_link=clip, image_path=preview)
    shared = MediaItem("s", entry_type=MediaType.VIDEO, video_link=clip, image_path=elsewhere)
    gone = MediaItem("g", image_path=str(lib / "gone.png"))

    assert library.entry_files(video, location) == [clip, preview]
    assert library.entry_files(shared, location) == [clip]
    assert library.entry_files(gone, location) == []


def test_scan_keeps_the_rating_of_a_renamed_or_moved_file(tmp_path):
    lib = tmp_path / "lib"
    old = _touch(lib / "a.png", b"picture a")
    _touch(lib / "b.png", b"picture b")
    db = MediaDatabase(str(tmp_path / "db.json"))
    library.scan(db, MODE_NORMAL, LibraryRoot(folder=str(lib)))
    rated = next(e for e in db.entries if e.title == "a")
    rated.score = 97
    new = _touch(lib / "Urlaub" / "renamed.png", b"picture a")
    os.remove(old)

    result = library.scan(db, MODE_NORMAL, LibraryRoot(folder=str(lib)))

    assert (result.added, result.missing) == (0, 0)
    assert len(db.entries) == 2
    assert rated.image_path == new and rated.score == 97


def test_scan_keeps_a_copy_of_a_file_outside_the_library(tmp_path):
    outside = _touch(tmp_path / "Downloads" / "a.png", b"same picture")
    copy = _touch(tmp_path / "lib" / "a.png", b"same picture")
    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries.append(MediaItem("a", image_path=outside))

    result = library.scan(db, MODE_NORMAL, LibraryRoot(folder=str(tmp_path / "lib")))

    assert result.cleaned == 0
    assert os.path.exists(copy)


def test_scan_does_not_import_a_video_preview_as_a_picture(tmp_path):
    lib = tmp_path / "lib"
    clip = _touch(lib / "clip.mp4", b"video")
    preview = _touch(lib / "clip.jpg", b"preview")
    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries.append(
        MediaItem("c", entry_type=MediaType.VIDEO, video_link=clip, image_path=preview)
    )

    result = library.scan(db, MODE_NORMAL, LibraryRoot(folder=str(lib)))

    assert result.added == 0
    assert len(db.entries) == 1


def test_entry_files_and_drop_vanished_handle_filesystem_root_folder(
    tmp_path, monkeypatch
):
    # Simulate a drive root (e.g. E:\ on Windows or / on POSIX) where
    # os.path.abspath(folder) already ends with os.sep.
    root = tmp_path / "drive"
    root.mkdir()
    clip = _touch(root / "clip.mp4", b"v")
    preview = _touch(root / "clip.jpg", b"p")
    keep = _touch(root / "keep.png", b"k")
    gone = str(root / "gone.png")
    outside = _touch(tmp_path / "outside.png", b"o")
    rubbish = _touch(root / "_MediaVault" / "thumbs" / "p.webp", b"t")

    real_abspath = os.path.abspath
    fake_drive = os.sep + "fake_drive" + os.sep

    def fake_abspath(p):
        norm = real_abspath(p)
        prefix = str(root)
        if norm == prefix:
            return fake_drive
        if norm.startswith(prefix + os.sep):
            return fake_drive + norm[len(prefix) + 1 :]
        return norm

    from mediavault import volumes

    monkeypatch.setattr(os.path, "abspath", fake_abspath)
    location = LibraryRoot(folder=str(root))
    video = MediaItem(
        "c", entry_type=MediaType.VIDEO, video_link=clip, image_path=preview
    )
    assert library.entry_files(video, location) == [clip, preview]
    assert not volumes.is_inside(outside, str(root))

    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries = [
        MediaItem("keep", image_path=keep),
        MediaItem("gone", image_path=gone),
        MediaItem("outside", image_path=outside),
        MediaItem("thumb", image_path=rubbish),
    ]
    assert library.drop_vanished(db, location) == 1
    assert [e.title for e in db.entries] == ["keep", "outside"]


def test_cleanup_never_deletes_the_target_of_a_symlink(tmp_path):
    real = _touch(tmp_path / "lib" / "z_real.jpg", b"abc")
    try:
        os.symlink(real, tmp_path / "lib" / "a_link.jpg")
    except OSError:
        pytest.skip("no symlinks here")
    db = MediaDatabase(str(tmp_path / "db.json"))

    library.scan(db, MODE_NORMAL, LibraryRoot(folder=str(tmp_path / "lib")))

    assert os.path.exists(real)


def test_cleanup_spares_other_libraries_and_uses_remove(tmp_path):
    lib = tmp_path / "lib"
    _touch(lib / "a.jpg", b"same")
    db = MediaDatabase(str(tmp_path / "db.json"))
    location = LibraryRoot(folder=str(lib))
    library.scan(db, MODE_NORMAL, location)
    other = _touch(lib / "best" / "a.jpg", b"same")
    copy = _touch(lib / "b.jpg", b"same")
    removed = []

    result = library.scan(
        db,
        MODE_NORMAL,
        location,
        exclude=[str(lib / "best")],
        remove=removed.append,
    )

    assert removed == [copy]
    assert result.cleaned == 1
    assert os.path.exists(other)


def test_scan_ignores_trash_folders_and_drops_their_entries(tmp_path):
    lib = tmp_path / "lib"
    _touch(lib / "a.jpg", b"a")
    trashed = _touch(lib / ".Trash-1000" / "files" / "b.jpg", b"b")
    _touch(lib / "$RECYCLE.BIN" / "S-1" / "c.jpg", b"c")
    db = MediaDatabase(str(tmp_path / "db.json"))
    db.add(MediaItem("b", image_path=trashed))

    library.scan(db, MODE_NORMAL, LibraryRoot(folder=str(lib)))

    assert [entry.title for entry in db.entries] == ["a"]


def test_unreadable_files_keep_their_entries(tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    good = _touch(lib / "good.jpg", b"g")
    bad = str(lib / "sub" / "bad.jpg")
    gone = str(lib / "gone.jpg")
    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries = [MediaItem(t, image_path=p) for t, p in
                  (("good", good), ("bad", bad), ("gone", gone))]
    real_stat = os.stat

    def stat(path, *args, **kwargs):
        if path == bad:
            raise OSError(errno.EIO, "I/O error")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)

    assert library.drop_vanished(db, LibraryRoot(folder=str(lib))) == 1
    assert [entry.title for entry in db.entries] == ["good", "bad"]


def test_paths_in_use_covers_previews_of_the_remaining_entries(tmp_path):
    picture = MediaItem("p", image_path="media/p.png")
    video = MediaItem(
        "v",
        entry_type=MediaType.VIDEO,
        video_link="media/v.mp4",
        image_path="media/p.png",
    )
    db = MediaDatabase(str(tmp_path / "db.json"))
    db.entries = [picture, video]
    location = LibraryRoot(volume=str(tmp_path), folder=str(tmp_path / "media"))

    assert library.paths_in_use(db, [video], location) == {
        path_key(str(tmp_path / "media" / "p.png"), str(tmp_path))
    }


def test_a_cancelled_scan_keeps_what_was_indexed(tmp_path):
    lib = tmp_path / "lib"
    for name in ("a", "b", "c"):
        _touch(lib / f"{name}.png", name.encode())
    db = MediaDatabase(str(tmp_path / "db.json"))
    seen = []

    result = library.scan(
        db,
        MODE_NORMAL,
        LibraryRoot(folder=str(lib)),
        progress=lambda number, total: seen.append((number, total)),
        cancelled=lambda: len(seen) >= 2,
    )

    assert result.cancelled and result.added == len(db.entries) == 2
    assert seen == [(1, 3), (2, 3)]


def test_sort_by_last_viewing_and_by_age(tmp_path):
    old, new = MediaItem("old", last_watched=5.0), MediaItem("new", last_watched=1.0)
    entries = [old, new]
    assert library.visible_entries(entries, "", "", "long_unseen")[0] is new
    assert library.visible_entries(entries, "", "", "newest")[0] is new
