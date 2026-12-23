"""Convert ``.mov`` videos to fast-start ``.mp4`` using ``ffmpeg``.

Qt-free core logic so conversion can run in a background worker and be tested
without a GUI. Conversion writes to a ``.tmp`` file first (ignored by MEGA's
default ``.megaignore``), replaces atomically into the target ``.mp4``, and
updates the existing :class:`MediaItem` in place so scores, groups and viewing
history stay intact.
"""

import logging
import os
import shutil
import subprocess
from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass, field

from mediavault import volumes
from mediavault.database import MediaDatabase
from mediavault.importer import content_hash
from mediavault.models import LibraryRoot, MediaItem, MediaType

logger = logging.getLogger(__name__)


@dataclass
class ConvertResult:
    """Outcome of converting a batch of ``.mov`` entries."""

    converted: int = 0
    skipped: int = 0
    failed: int = 0
    old_files: list[str] = field(default_factory=list)


def find_ffmpeg() -> str:
    """Return the path to the ``ffmpeg`` executable, or an empty string."""
    return shutil.which("ffmpeg") or ""


def is_mov_entry(entry: MediaItem) -> bool:
    """Return True when ``entry`` is a video pointing at a ``.mov`` file."""
    return (
        entry.entry_type == MediaType.VIDEO
        and os.path.splitext(entry.video_link)[1].casefold() == ".mov"
    )


def unique_mp4_path(src: str) -> str:
    """Return a non-colliding ``.mp4`` path next to ``src``."""
    stem, _ = os.path.splitext(src)
    candidate = f"{stem}.mp4"
    counter = 2
    while os.path.exists(candidate):
        candidate = f"{stem}-{counter}.mp4"
        counter += 1
    return candidate


def _ffmpeg_cmd(
    src: str, tmp: str, *, reencode: bool, ffmpeg: str
) -> list[str]:
    """Build the ``ffmpeg`` command line for remuxing or re-encoding to MP4."""
    base = [
        ffmpeg,
        "-y",
        "-v",
        "error",
        # Without it a truncated source converts "successfully" and is trashed.
        "-xerror",
        "-i",
        src,
        # Drop QuickTime-only metadata streams (e.g. mebx/tmcd) that break MP4 muxing.
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
    ]
    if reencode:
        codec = [
            "-c:v",
            "libx264",
            "-crf",
            "23",
            "-preset",
            "medium",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
        ]
    else:
        codec = ["-c", "copy"]
    return [*base, *codec, "-movflags", "+faststart", "-f", "mp4", tmp]


def convert_mov_to_mp4(
    src: str, dst: str, *, reencode: bool = False, ffmpeg: str = ""
) -> None:
    """Convert ``src`` to a fast-start ``.mp4`` at ``dst`` atomically.

    Args:
        src: Existing source ``.mov`` file.
        dst: Destination ``.mp4`` file path.
        reencode: If True, re-encode to H.264/AAC (smaller, smoother at 2x);
            otherwise remux losslessly (``-c copy``).
        ffmpeg: Optional explicit path to ``ffmpeg``.

    Raises:
        RuntimeError: When ``ffmpeg`` is missing or exits with an error.
    """
    exe = ffmpeg or find_ffmpeg()
    if not exe:
        raise RuntimeError("ffmpeg wurde nicht gefunden")
    tmp = f"{dst}.tmp"
    cmd = _ffmpeg_cmd(src, tmp, reencode=reencode, ffmpeg=exe)
    kwargs: dict[str, object] = {
        "capture_output": True,
        "text": True,
        "check": False,
    }
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        proc = subprocess.run(cmd, **kwargs)
        if proc.returncode != 0 or not os.path.isfile(tmp):
            detail = (proc.stderr or "").strip() or f"Exit-Code {proc.returncode}"
            raise RuntimeError(detail)
        os.replace(tmp, dst)
    except Exception:
        with suppress(OSError):
            if os.path.exists(tmp):
                os.remove(tmp)
        raise


def convert_entries(
    db: MediaDatabase,
    entries: Iterable[MediaItem],
    location: LibraryRoot,
    *,
    reencode: bool = False,
    ffmpeg: str = "",
) -> ConvertResult:
    """Convert selected ``.mov`` entries to ``.mp4`` and update them in place.

    Saves the database after each converted entry so progress survives a later
    failure. The old ``.mov`` paths are returned in :attr:`ConvertResult.old_files`
    so the GUI can move them to the system trash on the main thread.
    """
    result = ConvertResult()
    if db.read_only or not location.available:
        return result
    exe = ffmpeg or find_ffmpeg()
    if not exe:
        raise RuntimeError("ffmpeg wurde nicht gefunden")
    for entry in entries:
        if not is_mov_entry(entry):
            result.skipped += 1
            continue
        src = volumes.absolute_path(entry.video_link, location.volume)
        if not src or not os.path.isfile(src):
            result.skipped += 1
            continue
        dst = unique_mp4_path(src)
        old_link, old_hash = entry.video_link, entry.content_hash
        try:
            convert_mov_to_mp4(src, dst, reencode=reencode, ffmpeg=exe)
            new_link = volumes.stored_path(dst, location.volume)
            new_hash = content_hash(dst)
            with db.transaction():
                entry.set_file(new_link)
                entry.content_hash = new_hash
                db.save()
        except Exception:
            with db.transaction():
                entry.set_file(old_link)
                entry.content_hash = old_hash
            logger.warning("Could not convert %s to mp4", src, exc_info=True)
            with suppress(OSError):
                if os.path.exists(dst):
                    os.remove(dst)
            result.failed += 1
            continue
        result.converted += 1
        result.old_files.append(src)
    return result
