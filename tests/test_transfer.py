"""Tests for copying new media into a config folder."""

import os

from mediavault.transfer import copy_into_folder, is_inside, unique_destination


def _write(path, payload=b"data"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return str(path)


def test_copies_a_file_into_the_folder(tmp_path):
    source = _write(tmp_path / "inbox" / "a.png")
    target = tmp_path / "library"

    result = copy_into_folder([source], str(target))

    assert result.copied == [str(target / "a.png")]
    assert os.path.isfile(result.copied[0])
    # The source is left alone.
    assert os.path.isfile(source)


def test_name_collision_gets_a_suffix(tmp_path):
    target = tmp_path / "library"
    _write(target / "a.png", b"old")
    source = _write(tmp_path / "inbox" / "a.png", b"new")

    result = copy_into_folder([source], str(target))

    assert result.copied == [str(target / "a-2.png")]
    assert (target / "a.png").read_bytes() == b"old"
    assert (target / "a-2.png").read_bytes() == b"new"


def test_file_already_inside_the_folder_is_kept(tmp_path):
    target = tmp_path / "library"
    inside = _write(target / "a.png", b"x")

    result = copy_into_folder([inside], str(target))

    assert result.copied == [inside]
    assert os.listdir(target) == ["a.png"]


def test_missing_source_is_reported_as_failure(tmp_path):
    result = copy_into_folder([str(tmp_path / "nope.png")], str(tmp_path / "lib"))

    assert result.copied == []
    assert len(result.failed) == 1
    assert "nope.png" in str(result.failed[0])


def test_unique_destination_counts_up(tmp_path):
    _write(tmp_path / "a.png", b"1")
    _write(tmp_path / "a-2.png", b"2")

    assert unique_destination(str(tmp_path), "a.png") == str(tmp_path / "a-3.png")


def test_is_inside_handles_prefix_lookalikes(tmp_path):
    folder = tmp_path / "lib"
    inside = _write(folder / "a.png")
    outside = _write(tmp_path / "lib2" / "a.png")

    assert is_inside(inside, str(folder))
    assert not is_inside(outside, str(folder))
    assert not is_inside(inside, "")


def test_failed_copy_leaves_no_partial_file(tmp_path, monkeypatch):
    source = tmp_path / "big.jpg"
    source.write_bytes(b"x" * 100)

    def copy2(_src, dst):
        with open(dst, "wb") as f:
            f.write(b"x")
        raise OSError("disk full")

    monkeypatch.setattr("mediavault.transfer.shutil.copy2", copy2)
    target = tmp_path / "lib"

    result = copy_into_folder([str(source)], str(target))

    assert result.failed == [str(source)]
    assert list(target.iterdir()) == []
