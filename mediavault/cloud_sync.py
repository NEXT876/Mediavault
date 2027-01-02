"""Keep a library folder equal to an rclone remote (e.g. MEGA) in both directions."""

import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field

from mediavault.scanner import DATA_DIR

# Lines of ``--dry-run``: "<file>: Skipped copy|delete|update as --dry-run ...".
_PLANNED = re.compile(r"NOTICE: (.+?): Skipped (copy|delete|update|move)\b")
_PERCENT = re.compile(r"(\d+)%, (.*)$")


@dataclass
class Preview:
    """What a sync would do: files to copy or update, files to delete, examples.

    ``app_only`` is True while only the app's own phone data would change.
    """

    copies: int = 0
    deletes: int = 0
    names: list[str] = field(default_factory=list)
    app_only: bool = True

    @property
    def empty(self) -> bool:
        """Return True when nothing would change."""
        return not (self.copies or self.deletes)


def _rclone(remote: str, folder: str, *flags: str) -> list[str]:
    """Return the ``rclone bisync`` command line; raise if rclone is missing.

    ``--size-only`` because MEGA stores no modification times. The first run of a
    pair needs ``rclone bisync … --resync`` by hand once (rclone's own rule).
    """
    exe = shutil.which("rclone")
    if not exe:
        raise RuntimeError("rclone ist nicht installiert (sudo dnf install rclone).")
    return [exe, "bisync", remote, folder, "--size-only", *flags]


def _fail(output: str) -> RuntimeError:
    return RuntimeError(output.strip()[-600:])


def preview(remote: str, folder: str) -> Preview:
    """Run a ``--dry-run`` and count what the real sync would change."""
    result = subprocess.run(
        _rclone(remote, folder, "--dry-run"),
        capture_output=True,
        # rclone always prints UTF-8; Windows would decode with the ANSI codepage.
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode:
        raise _fail(result.stderr or result.stdout)
    plan = Preview()
    for name, action in _PLANNED.findall(result.stderr):
        if action == "delete":
            plan.deletes += 1
        else:
            plan.copies += 1
        if not name.startswith(f"{DATA_DIR}/"):
            plan.app_only = False
        plan.names.append(
            f"{'löschen' if action == 'delete' else 'übertragen'}: {name}"
        )
    return plan


def bisync(
    remote: str, folder: str, report: Callable[[int, str], None] | None = None
) -> None:
    """Run the sync; ``report(percent, text)`` gets the progress about every second."""
    proc = subprocess.Popen(
        _rclone(remote, folder, "--stats", "1s", "--stats-one-line", "-v"),
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
    )
    tail: list[str] = []
    for line in proc.stderr:
        tail = [*tail[-9:], line]
        found = _PERCENT.search(line.strip())
        if found and report:
            report(int(found.group(1)), found.group(2))
    if proc.wait():
        raise _fail("".join(tail))


def push_app_data(remote: str, folder: str) -> None:
    """Sync the phone data the app wrote after the main sync, without asking.

    Otherwise the next sync would find it as a change. Does nothing when media
    files changed too: those need the user's confirmation.
    """
    plan = preview(remote, folder)
    if plan.app_only and not plan.empty:
        bisync(remote, folder)
