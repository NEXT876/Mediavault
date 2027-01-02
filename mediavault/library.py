"""Qt-free library operations: grid filtering and indexing the media folder.

The GUI decides when to run these; what they do lives here so the startup
scan, the manual folder sync and the tests share one implementation.

- :func:`visible_entries` filters and sorts entries for the card grid.
- :func:`find_unindexed`, :func:`index_files` and :func:`scan` find media
  files in the config folder that the database does not know yet and import
  them through :func:`importer.import_paths` (duplicates are skipped there).
- :func:`media_exts` and :func:`file_filter` define which files count as
  media for a config mode and for the file dialogs.
"""

import filecmp
import logging
import os
from collections.abc import Callable, Iterable
from itertools import count

from mediavault.database import MediaDatabase
from mediavault.importer import content_hash, import_paths
from mediavault.models import (
    MODE_AI,
    MODE_NORMAL,
    SORTED_OUT_MAX,
    ImportResult,
    LibraryRoot,
    MediaItem,
    MediaType,
)
from mediavault.scanner import IMAGE_EXTS, VIDEO_EXTS, find_new_media, is_skipped_dir
from mediavault.volumes import absolute_path, is_inside, path_key, stored_path

logger = logging.getLogger(__name__)

ALL_GROUPS = "Alle Gruppen"
# Filter for entries with a very low score. The score in the name keeps it apart
# from a group the user may have called "Aussortiert".
SORTED_OUT = f"Aussortiert (Score ≤ {SORTED_OUT_MAX})"

# (key, label) pairs; the key is what visible_entries understands.
SORT_MODES = (
    ("title", "Titel A–Z"),
    ("score_desc", "Score ↓"),
    ("score_asc", "Score ↑"),
    ("last_watched", "Zuletzt gesehen"),
    ("long_unseen", "Lange nicht gesehen"),
    ("newest", "Neu hinzugefügt"),
)


def _matches(entry: MediaItem, needle: str) -> bool:
    """Return True if the lowercased search text occurs in a searchable field.

    Searched fields: title, description, group and the AI (negative) prompt.
    """
    haystacks = (
        entry.title,
        entry.description,
        entry.group,
        entry.ai_meta.get("prompt"),
        entry.ai_meta.get("negative_prompt"),
    )
    return any(needle in (text or "").casefold() for text in haystacks)


def visible_entries(
    entries: Iterable[MediaItem],
    group_filter: str,
    query: str,
    sort_mode: str,
) -> list[MediaItem]:
    """Filter entries by group and search text, then sort them for the card grid.

    Sorted-out entries (:attr:`MediaItem.sorted_out`) only appear under
    :data:`SORTED_OUT`, never in their own group or in a search.

    Args:
        entries: All entries of the current page.
        group_filter: Group name, :data:`ALL_GROUPS` / empty for no filter, or
            :data:`SORTED_OUT`.
        query: Case-insensitive search text; matches title, description, group
            and the AI prompts.
        sort_mode: One of the keys in :data:`SORT_MODES`; unknown keys sort by
            title.

    Returns:
        A new, sorted list. "last_watched" puts entries that were never watched
        last, "long_unseen" puts them first, "newest" reverses the order of
        ``entries``; score sorting breaks ties by title.
    """
    only_sorted_out = group_filter == SORTED_OUT
    entries = [entry for entry in entries if entry.sorted_out == only_sorted_out]
    if group_filter and group_filter not in (ALL_GROUPS, SORTED_OUT):
        entries = [entry for entry in entries if entry.group == group_filter]
    needle = query.strip().casefold()
    if needle:
        entries = [entry for entry in entries if _matches(entry, needle)]

    if sort_mode == "score_desc":
        entries.sort(key=lambda entry: (-entry.score, entry.title.casefold()))
    elif sort_mode == "score_asc":
        entries.sort(key=lambda entry: (entry.score, entry.title.casefold()))
    elif sort_mode == "last_watched":
        entries.sort(
            key=lambda entry: (entry.last_watched > 0, entry.last_watched),
            reverse=True,
        )
    elif sort_mode == "long_unseen":
        entries.sort(key=lambda entry: entry.last_watched)
    elif sort_mode == "newest":
        entries.reverse()
    else:
        entries.sort(key=lambda entry: entry.title.casefold())
    return entries


def media_exts(mode: str) -> dict[MediaType, set[str]]:
    """Return the file extensions a config of ``mode`` indexes, per media type.

    AI configs only take PNGs, the format that carries generation metadata.
    """
    if mode == MODE_AI:
        return {MediaType.IMAGE: {".png"}, MediaType.VIDEO: set()}
    return {MediaType.IMAGE: IMAGE_EXTS, MediaType.VIDEO: VIDEO_EXTS}


def file_filter(media_type: MediaType) -> str:
    """Return the Qt file-dialog filter string for one media type."""
    label = "Bilder" if media_type == MediaType.IMAGE else "Videos"
    exts = IMAGE_EXTS if media_type == MediaType.IMAGE else VIDEO_EXTS
    patterns = " ".join(f"*{ext}" for ext in sorted(exts))
    return f"{label} ({patterns});;Alle Dateien (*.*)"


def find_unindexed(
    db: MediaDatabase,
    mode: str,
    location: LibraryRoot,
    ignored: Iterable[str] = (),
) -> dict[MediaType, list[str]]:
    """Return the files in the library folder that the database does not know yet.

    Stored paths may be relative to the volume, so every comparison goes
    through the location's volume root.

    Args:
        db: Database of the active config.
        mode: Config mode; decides which extensions count (:func:`media_exts`).
        location: Where the config's media currently lives.
        ignored: Additional paths to treat as known, e.g. files the user
            declined in an earlier sync.

    Returns:
        New file paths per media type.
    """
    exts = media_exts(mode)
    # A video's preview image is known too, or it would come back as a picture.
    known = [path for e in db.snapshot() for path in (e.image_path, e.video_link)]
    known.extend(ignored)
    images, videos = find_new_media(
        location.folder,
        known,
        image_exts=exts[MediaType.IMAGE],
        video_exts=exts[MediaType.VIDEO],
        root=location.volume,
    )
    return {MediaType.IMAGE: images, MediaType.VIDEO: videos}


def index_files(
    db: MediaDatabase,
    found: dict[MediaType, list[str]],
    mode: str,
    location: LibraryRoot,
    *,
    progress: Callable[[int, int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> ImportResult:
    """Import found files into the database and return the combined counts.

    Files keep their place on disk (no copy) and get no group.

    Args:
        db: Database of the active config.
        found: File paths per media type, as returned by :func:`find_unindexed`.
        mode: Config mode; AI configs skip files without AI metadata.
        location: Where the config's media currently lives.
        progress: Called with ``(number, total)`` before each file.
        cancelled: See :func:`import_paths`.

    Returns:
        Counts summed over all media types.
    """
    total = ImportResult()
    numbers = count(1)
    files = sum(map(len, found.values()))

    def step() -> None:
        """Report the next file."""
        if progress is not None:
            progress(next(numbers), files)

    for media_type, paths in found.items():
        if not paths:
            continue
        result = import_paths(
            db,
            paths,
            type_str=media_type,
            group="",
            mode=mode,
            root=location.volume,
            progress=step,
            cancelled=cancelled,
        )
        total.added += result.added
        total.duplicates += result.duplicates
        total.skipped_no_ai += result.skipped_no_ai
        total.failed += result.failed
    return total


def scan(
    db: MediaDatabase,
    mode: str,
    location: LibraryRoot,
    *,
    exclude: Iterable[str] = (),
    remove: Callable[[str], None] = os.remove,
    progress: Callable[[int, int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> ImportResult:
    """Index every new file of the folder and count entries without a file.

    Entries whose file is missing keep their rating until the user removes them
    (:func:`drop_vanished`): the file may only be somewhere else for a while.

    Does nothing and returns empty counts while the folder is unavailable, e.g.
    because the stick is unplugged. ``exclude`` and ``remove`` are passed to
    :func:`delete_duplicate_files`, ``progress`` and ``cancelled`` to
    :func:`index_files`. A cancelled scan deletes no duplicates.
    """
    if not location.available or not os.path.isdir(location.folder):
        return ImportResult()
    missing = find_vanished(db, location)
    result = index_files(
        db,
        find_unindexed(db, mode, location),
        mode,
        location,
        progress=progress,
        cancelled=cancelled,
    )
    result.missing = len(missing)
    result.cancelled = cancelled is not None and cancelled()
    if result.duplicates and mode != MODE_AI and not result.cancelled:
        result.cleaned = len(
            delete_duplicate_files(db, mode, location, exclude=exclude, remove=remove)
        )
    return result


def delete_duplicate_files(
    db: MediaDatabase,
    mode: str,
    location: LibraryRoot,
    *,
    exclude: Iterable[str] = (),
    remove: Callable[[str], None] = os.remove,
) -> list[str]:
    """Delete files of the library folder that are copies of an entry's file.

    Only files without an entry are deleted, so the file that carries the
    ratings stays, and only copies of a file inside the folder: a copy of a
    file elsewhere is the library's only one. A copy must match byte for byte, not only by
    :func:`content_hash`. In a MEGA-synced folder a deleted file can be
    restored from MEGA's rubbish bin.

    Args:
        db: Database of the active config.
        mode: Config mode, see :func:`media_exts`.
        location: Where the config's media currently lives.
        exclude: Folders of other libraries; their files are never deleted,
            because this database does not know their entries.
        remove: Deletes one file; raises OSError on failure.

    Returns:
        Paths of the deleted files.
    """
    found = find_unindexed(db, mode, location)
    exclude = list(exclude)
    candidates = [
        path
        for paths in found.values()
        for path in paths
        if not any(is_inside(path, folder) for folder in exclude)
    ]
    if not candidates:
        return []
    originals: dict[str, str] = {}
    for entry in db.snapshot():
        path = absolute_path(entry.file_path, location.volume)
        inside = path and is_inside(path, location.folder)
        if not inside or not os.path.isfile(path):
            continue
        try:
            originals.setdefault(entry.content_hash or content_hash(path), path)
        except OSError:
            continue
    deleted = []
    for path in candidates:
        try:
            original = originals.get(content_hash(path))
            # samefile: a symlink or a second spelling of the name is no copy.
            copy = original is not None and not os.path.samefile(original, path)
            if copy and filecmp.cmp(path, original, shallow=False):
                remove(path)
                deleted.append(path)
                logger.info("Deleted duplicate %s (copy of %s)", path, original)
        except OSError:
            logger.warning("Could not check or delete %s", path, exc_info=True)
    return deleted


def entry_files(entry: MediaItem, location: LibraryRoot) -> list[str]:
    """Return the existing files that deleting an entry removes from disk.

    The entry's own file, and for videos also a separate preview image if it
    lies inside the library folder; left behind, the next scan would import
    that preview as a new picture.
    """
    files = []
    own = absolute_path(entry.file_path, location.volume)
    if own and os.path.isfile(own):
        files.append(own)
    if entry.entry_type == MediaType.VIDEO and entry.image_path and location.folder:
        preview = absolute_path(entry.image_path, location.volume)
        if (
            preview
            and os.path.isfile(preview)
            and is_inside(preview, location.folder)
        ):
            files.append(preview)
    return files


def paths_in_use(
    db: MediaDatabase, doomed: Iterable[MediaItem], location: LibraryRoot
) -> set[str]:
    """Return the path keys of all files that entries outside ``doomed`` refer to.

    Used before deleting files: a picture can also be the preview of a video.
    Compare with :func:`volumes.path_key` and the location's volume.
    """
    doomed = set(doomed)
    return {
        path_key(path, location.volume)
        for entry in db.snapshot()
        if entry not in doomed
        for path in (entry.image_path, entry.video_link)
        if path
    }


def _is_gone(path: str) -> bool:
    """Return True only if the file certainly does not exist.

    Other errors, e.g. an I/O error of a cloud mount, say nothing about the
    file; treating it as deleted would lose its rating.
    """
    try:
        os.stat(path)
    except (FileNotFoundError, NotADirectoryError, ValueError):
        return True
    except OSError:
        logger.warning("Could not check %s", path, exc_info=True)
    return False


def find_vanished(db: MediaDatabase, location: LibraryRoot) -> list[MediaItem]:
    """Return the entries of the library folder whose file no longer exists.

    Removes entries an older scan imported from skipped folders (the
    phone's previews, MEGA's rubbish, a trash folder). Entries outside the folder stay. An
    entry whose file was renamed or moved inside the folder follows its file
    (same content hash), so its rating survives. When
    every file of the folder is missing, nothing is returned: that looks like a
    broken mount, not like deleted files.
    """
    if not location.available or not os.path.isdir(location.folder):
        return []
    folder = os.path.normcase(os.path.abspath(location.folder))
    present, skipped, missing = 0, [], []
    for entry in db.snapshot():
        path = absolute_path(entry.file_path, location.volume)
        if not path or not is_inside(path, location.folder):
            continue
        norm = os.path.normcase(os.path.abspath(path))
        if norm == folder:
            continue
        if any(map(is_skipped_dir, os.path.relpath(norm, folder).split(os.sep)[:-1])):
            skipped.append(entry)
        elif _is_gone(path):
            missing.append(entry)
        else:
            present += 1
    if missing:
        moved = _follow_moved(db, missing, location)
        present += len(moved)
        missing = [entry for entry in missing if entry not in moved]
    if missing and not present:
        logger.warning(
            "All %d files of %s are missing; keeping their entries",
            len(missing),
            location.folder,
        )
        missing = []
    if skipped:
        db.delete_multiple(skipped)
    return missing


def drop_vanished(db: MediaDatabase, location: LibraryRoot) -> int:
    """Remove the entries :func:`find_vanished` reports, with their ratings.

    Returns:
        Number of entries removed because their file was missing.
    """
    missing = find_vanished(db, location)
    if missing:
        db.delete_multiple(missing)
    return len(missing)


def _follow_moved(
    db: MediaDatabase, missing: list[MediaItem], location: LibraryRoot
) -> list[MediaItem]:
    """Point missing entries at a new file of the folder with the same content.

    Saves the database when an entry moved.

    Returns:
        The entries that now point at their renamed or moved file.
    """
    by_hash = {entry.content_hash: entry for entry in missing if entry.content_hash}
    if not by_hash:
        return []
    moved = []
    # Normal mode lists every media extension, so AI libraries are covered too.
    for media_type, paths in find_unindexed(db, MODE_NORMAL, location).items():
        for path in paths:
            try:
                entry = by_hash.get(content_hash(path))
            except OSError:
                continue
            if entry is not None and entry.entry_type == media_type:
                entry.set_file(stored_path(path, location.volume))
                del by_hash[entry.content_hash]
                moved.append(entry)
    if moved:
        db.save()
    return moved


def not_indexed(
    db: MediaDatabase, paths: Iterable[str], location: LibraryRoot
) -> set[str]:
    """Return the paths that an import run left out of the database.

    Used after a sync to remember skipped files (duplicates, files without AI
    metadata) so they are not offered again.
    """
    stored = {path_key(entry.file_path, location.volume) for entry in db.snapshot()}
    return {path for path in paths if path_key(path, location.volume) not in stored}
