"""Find media files in a folder that the database does not know yet.

Defines which extensions count as images (:data:`IMAGE_EXTS`) and videos
(:data:`VIDEO_EXTS`) throughout the app. The folder is walked recursively;
comparing against known paths goes through :func:`volumes.path_key`, so
entries stored relative to a stick still match the absolute paths on disk.
"""

import logging
import os
from collections.abc import Iterable

from mediavault import volumes

logger = logging.getLogger(__name__)

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
# GIFs are animations, so they sit with the videos.
VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".wmv", ".gif"}
# Phone exchange folder (:mod:`mediavault.phone`); its previews are no media.
DATA_DIR = "_MediaVault"
# Folders that never hold library media: the phone data, the local rubbish
# folders of the MEGA desktop app, where files deleted in the cloud end up, and
# the Windows recycle bin.
SKIP_DIRS = {DATA_DIR, "Rubbish", ".debris", "SyncDebris", "$RECYCLE.BIN"}


def is_skipped_dir(name: str) -> bool:
    """Return True for folders without library media: :data:`SKIP_DIRS` and trash.

    Linux and macOS keep a volume's trash in ``.Trash-<uid>`` and ``.Trashes``.
    """
    name = os.path.normcase(name)
    return name.startswith(os.path.normcase(".Trash")) or name in {
        os.path.normcase(skipped) for skipped in SKIP_DIRS
    }


def is_video(path: str) -> bool:
    """Return True if a path has a video extension (case-insensitive)."""
    return os.path.splitext(path)[1].casefold() in VIDEO_EXTS


def find_new_media(
    folder: str,
    known_paths: Iterable[str],
    *,
    image_exts: Iterable[str] = IMAGE_EXTS,
    video_exts: Iterable[str] = VIDEO_EXTS,
    root: str = "",
) -> tuple[list[str], list[str]]:
    """Return the images and videos in ``folder`` that are not yet known.

    Args:
        folder: Directory to walk recursively.
        known_paths: Stored or absolute paths of files already in the database.
        image_exts: Extensions that count as images.
        video_exts: Extensions that count as videos.
        root: Volume root that relative ``known_paths`` refer to.

    Returns:
        ``(images, videos)`` as sorted absolute paths; both empty (with a
        logged warning) when the folder does not exist. Folders matching
        :func:`is_skipped_dir` are skipped.
    """
    if not os.path.isdir(folder):
        logger.warning("Folder not found: %s", folder)
        return [], []
    known = {volumes.path_key(path, root) for path in known_paths if path}
    images_ext = {extension.casefold() for extension in image_exts}
    videos_ext = {extension.casefold() for extension in video_exts}
    images: list[str] = []
    videos: list[str] = []
    for current, dirs, files in os.walk(folder):
        dirs[:] = [name for name in dirs if not is_skipped_dir(name)]
        for name in files:
            extension = os.path.splitext(name)[1].casefold()
            if extension in images_ext:
                bucket = images
            elif extension in videos_ext:
                bucket = videos
            else:
                continue
            path = os.path.join(current, name)
            if volumes.path_key(path, root) not in known:
                bucket.append(path)
    return sorted(images), sorted(videos)
