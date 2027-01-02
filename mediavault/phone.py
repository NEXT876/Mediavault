"""Data exchange with the phone viewer through a folder inside the library.

The PC writes ``_MediaVault/phone.json`` (scores, groups, wheel lists) and the
video previews into ``_MediaVault/thumbs/``, so the phone shows them without
downloading the videos; the phone writes small files into ``_MediaVault/changes/`` (ratings, views) which
are applied here. The folder name has no leading dot because MEGA's desktop
sync skips dot-names by default. The event rules are the same on the phone
(``mobile/``), so both sides compute identical scores.
"""

import hashlib
import json
import logging
import math
import os
import time
from collections import Counter
from collections.abc import Callable, Mapping
from contextlib import suppress
from typing import Any

from mediavault import volumes
from mediavault.database import MediaDatabase
from mediavault.jsonio import write_json_atomic
from mediavault.models import LibraryRoot, MediaItem, MediaType
from mediavault.scanner import DATA_DIR

logger = logging.getLogger(__name__)

EXPORT_NAME = "phone.json"
CHANGES_DIR = "changes"
THUMBS_DIR = "thumbs"
MAX_APPLIED = 500
PAD_CYCLE = 1024
PENDING_SUFFIX = ".phone-pending"
RATE_DELTA = {1: -10, 2: -5, 3: 0, 4: 5, 5: 10}
# Change files that were applied but whose export failed, by database path; also
# stored in a file next to the database. Without it a failed write would apply
# the same file again on the next sync.
_pending: dict[str, list[str]] = {}


def _relative(entry: MediaItem, location: LibraryRoot) -> str | None:
    """Return the entry's file path relative to the library folder, or None.

    None means the file is not inside the folder (or has no usable path).
    """
    path = volumes.absolute_path(entry.file_path, location.volume)
    if not path:
        return None
    try:
        rel = os.path.relpath(path, location.folder)
    except ValueError:  # different drive on Windows
        return None
    rel = rel.replace(os.sep, "/")
    return None if rel == ".." or rel.startswith("../") else rel


def thumb_name(rel: str) -> str:
    """Return the file name of a video's preview in :data:`THUMBS_DIR`."""
    return hashlib.sha1(rel.encode("utf-8", "surrogatepass")).hexdigest() + ".webp"


def export_thumbs(
    db: MediaDatabase, location: LibraryRoot, thumb_file: Callable[[MediaItem], str]
) -> None:
    """Copy the previews of the library's videos into ``_MediaVault/thumbs/``.

    Previews of videos that left the library are deleted. Never raises: a
    missing preview only means the phone shows a placeholder.

    Args:
        db: Database whose videos are exported.
        location: Library folder to write into.
        thumb_file: Returns the path of an entry's preview image, or "".
    """
    if not location.available or not os.path.isdir(location.folder):
        return
    target = os.path.join(location.folder, DATA_DIR, THUMBS_DIR)
    wanted = set()
    try:
        os.makedirs(target, exist_ok=True)
        for entry in db.snapshot():
            rel = _relative(entry, location)
            if entry.entry_type != MediaType.VIDEO or rel is None:
                continue
            name = thumb_name(rel)
            wanted.add(name)
            dest = os.path.join(target, name)
            # shortcut: an existing preview is never replaced; delete the folder if a video changed in place.
            if os.path.exists(dest):
                continue
            try:
                src = thumb_file(entry)
                if src:
                    with open(src, "rb") as f:
                        data = f.read()
                    with open(dest + ".tmp", "wb") as f:
                        f.write(data)
                    os.replace(dest + ".tmp", dest)
            except Exception:  # One bad video must not stop the others.
                logger.debug("Preview not exported: %s", rel, exc_info=True)
        for name in os.listdir(target):
            if name not in wanted:
                with suppress(OSError):
                    os.remove(os.path.join(target, name))
    except OSError:
        logger.warning("Exporting phone previews failed", exc_info=True)


def _read_events(path: str) -> list[dict[str, Any]]:
    """Read and validate one change file.

    Raises:
        OSError: When the file cannot be read.
        ValueError: When it is not valid JSON or has the wrong shape.
    """
    with open(path, encoding="utf-8") as f:
        events = json.load(f)["events"]
    if not isinstance(events, list):
        raise ValueError("events is not a list")
    for event in events:
        kind, value, at = event["kind"], event.get("value"), event["at"]
        valid = (
            isinstance(event["path"], str)
            and type(at) in (int, float)
            and math.isfinite(at)
            and (
                kind == "view"
                or (kind == "rate" and type(value) is int and 1 <= value <= 5)
                or (kind == "set" and type(value) is int and 1 <= value <= 100)
            )
        )
        if not valid:
            raise ValueError(f"bad event {event!r}")
    return events


def apply_event(entry: MediaItem, event: dict[str, Any]) -> None:
    """Apply one rating or viewing to an entry, the same way on PC and phone.

    ``set`` sets the score; ``rate`` (1-5) moves it by :data:`RATE_DELTA` and
    counts a rating and a viewing; ``view`` only counts a viewing.
    """
    kind, at = event["kind"], event["at"]
    if kind == "set":
        entry.score = min(100, max(1, event["value"]))
        return
    if kind == "rate":
        entry.score = min(100, max(1, entry.score + RATE_DELTA[event["value"]]))
        entry.rating_count += 1
    entry.watched_counter += 1
    entry.last_watched = max(entry.last_watched, at)


def apply_changes(
    db: MediaDatabase,
    location: LibraryRoot,
    applied: list[str],
    counts: Counter[str] | None = None,
) -> list[str]:
    """Apply the phone's change files that are not in ``applied`` yet.

    Events of all new files are applied together, oldest first. Files that are
    unreadable or malformed are renamed to ``<name>.bad`` and skipped.

    Args:
        db: Database whose entries are changed (not saved here).
        location: Library the phone data folder lives in.
        applied: Names of change files that were applied before.
        counts: Gets the number of applied events added by kind (rate, set, view).

    Returns:
        Names of the change files that were applied now.
    """
    changes = os.path.join(location.folder, DATA_DIR, CHANGES_DIR)
    try:
        names = sorted(n for n in os.listdir(changes) if n.endswith(".json"))
    except OSError:
        return []
    done, events = [], []
    for name in names:
        if name in applied:
            continue
        path = os.path.join(changes, name)
        try:
            events += _read_events(path)
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            logger.warning("Bad phone change file %s: %s", path, exc)
            try:
                os.replace(path, path + ".bad")
            except OSError:
                logger.warning("Could not rename %s", path, exc_info=True)
            continue
        done.append(name)
    exact, folded = {}, {}
    for entry in db.snapshot():
        rel = _relative(entry, location)
        if rel is not None:
            exact.setdefault(rel, entry)
            folded.setdefault(rel.lower(), entry)
    for event in sorted(events, key=lambda e: e["at"]):
        # Exact match first: on Linux "A.jpg" and "a.jpg" are two files.
        path = event["path"]
        entry = exact.get(path) or folded.get(path.lower())
        if entry is None:
            logger.info("Phone change for unknown path dropped: %s", path)
        else:
            apply_event(entry, event)
            if counts is not None:
                counts[event["kind"]] += 1
    return done


def write_export(
    db: MediaDatabase,
    location: LibraryRoot,
    theme: str,
    wheel: Mapping[str, list[str]],
    applied: list[str],
) -> None:
    """Write ``_MediaVault/phone.json`` for the phone viewer.

    Keeps the existing file when only the timestamp would change; otherwise
    every cloud sync would find a changed file again. A real change always gets
    a new file size (``pad``), because the cloud sync compares sizes only.

    Args:
        db: Database to export; entries outside the library folder are left out.
        location: Library folder to write into.
        theme: Name of the active theme.
        wheel: Saved wheel lists by name.
        applied: Names of applied change files; the last :data:`MAX_APPLIED`
            are kept.

    Raises:
        OSError: When the file cannot be written.
    """
    items = {}
    thumbs = os.path.join(location.folder, DATA_DIR, THUMBS_DIR)
    for entry in db.snapshot():
        rel = _relative(entry, location)
        if rel is not None:
            items[rel] = {
                "title": entry.title,
                "type": "video" if entry.entry_type == MediaType.VIDEO else "image",
                "score": entry.score,
                "group": entry.group,
                "watched": entry.watched_counter,
                "last_watched": entry.last_watched,
                "ratings": entry.rating_count,
            }
            if entry.entry_type == MediaType.VIDEO and os.path.isfile(
                os.path.join(thumbs, thumb_name(rel))
            ):
                items[rel]["thumb"] = thumb_name(rel)
    data_dir = os.path.join(location.folder, DATA_DIR)
    os.makedirs(data_dir, exist_ok=True)
    path = os.path.join(data_dir, EXPORT_NAME)
    data = {
        "version": 1,
        "generated": time.time(),
        "theme": theme,
        "groups": db.get_all_groups(),
        "wheel": dict(wheel),
        "applied": applied[-MAX_APPLIED:],
        "items": items,
    }
    with suppress(OSError, ValueError, KeyError, TypeError):
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
        del old["pad"]  # missing in files of older versions: rewrite those
        if {**old, "generated": data["generated"]} == data:
            return
    data["pad"] = ""
    with suppress(OSError):
        # One more than the old size, modulo PAD_CYCLE: no size repeats within
        # that many writes, however many happen between two cloud syncs.
        text = json.dumps(data, ensure_ascii=False, indent=2)
        size = len(text.replace("\n", os.linesep).encode("utf-8", "backslashreplace"))
        data["pad"] = " " * ((os.path.getsize(path) + 1 - size) % PAD_CYCLE)
    write_json_atomic(path, data)


def _is_safe_change_name(name: object) -> bool:
    """Return True if ``name`` is a plain ``.json`` filename without path segments."""
    return (
        isinstance(name, str)
        and name.endswith(".json")
        and "/" not in name
        and "\\" not in name
        and os.path.basename(name) == name
        and name not in (".", "..")
    )


def _read_pending(path: str) -> list[str]:
    """Return the change file names an earlier run applied but could not export."""
    try:
        with open(path, encoding="utf-8") as f:
            names = json.load(f)
    except (OSError, ValueError):
        return []
    if not isinstance(names, list):
        return []
    return [name for name in names if _is_safe_change_name(name)]


def sync(
    db: MediaDatabase,
    location: LibraryRoot,
    theme: str,
    wheel: Mapping[str, list[str]],
    counts: Counter[str] | None = None,
) -> int:
    """Import the phone's changes and refresh the export.

    The order is save database, write export, delete change files. A failed
    write keeps the applied names in memory and next to the database, so the
    next sync does not apply them twice, even after a restart; only a hard crash
    right after the save can still do that.
    Never raises: the app must start even when the folder is unwritable.

    ``counts`` gets the number of applied events added by kind.

    Returns:
        Number of change files applied; 0 for an unavailable location, a
        read-only or corrupt database or a failed write.
    """
    # A corrupt database starts empty: applying now would use up the phone's
    # ratings before the user can restore the backup.
    if db.read_only or db.backup_path or not location.available or not os.path.isdir(location.folder):
        return 0
    export = os.path.join(location.folder, DATA_DIR, EXPORT_NAME)
    changes = os.path.join(location.folder, DATA_DIR, CHANGES_DIR)
    try:
        applied, broken = [], False
        if os.path.exists(export):
            try:
                with open(export, encoding="utf-8") as f:
                    applied = [
                        n
                        for n in json.load(f)["applied"]
                        if _is_safe_change_name(n)
                    ]
            except (OSError, ValueError, KeyError, TypeError):
                logger.warning("Unreadable phone export %s, rewriting it", export)
                broken = True
        pending_file = db.filepath + PENDING_SUFFIX
        if db.filepath not in _pending:
            _pending[db.filepath] = _read_pending(pending_file)
        pending = _pending[db.filepath]
        new = [] if broken else apply_changes(db, location, applied + pending, counts)
        pending += new
        if pending:
            db.save()
            write_json_atomic(pending_file, pending)
        write_export(db, location, theme, wheel, applied + pending)
        done, pending[:] = list(pending), []
        with suppress(OSError):
            os.remove(pending_file)
        # Also files that came back after being applied (e.g. a MEGA re-sync).
        for name in applied + done:
            if not _is_safe_change_name(name):
                continue
            target = os.path.join(changes, name)
            if not volumes.is_inside(target, changes):
                continue
            with suppress(OSError):
                os.remove(target)
    except Exception:
        logger.warning("Phone sync failed", exc_info=True)
        return 0
    return len(done)
