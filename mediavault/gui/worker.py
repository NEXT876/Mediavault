"""Run one blocking call outside the GUI thread.

Folder scans and imports can take seconds on large libraries or slow
volumes. :func:`run_with_progress` runs such a call in a :class:`Worker`
thread behind a modal busy dialog and hands the result back on the GUI
thread, so the window stays responsive and cannot be edited meanwhile.
"""

from collections.abc import Callable
from typing import Any
from weakref import WeakKeyDictionary

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import QProgressDialog, QWidget


class Worker(QThread):
    """Run one blocking call outside the GUI thread.

    The outcome is stored instead of emitted: after ``finished`` fires, read
    ``result`` or ``error`` on the GUI thread.

    Attributes:
        result: Return value of the call, or None.
        error: Exception raised by the call, or None.

    Signals:
        progress(int, str): Percent done and a short status text, sent by calls
            that take a ``report`` argument (see :func:`run_with_progress`).
    """

    progress = pyqtSignal(int, str)

    def __init__(
        self,
        parent: QWidget,
        fn: Callable[..., Any],
        report: bool = False,
        **kwargs: Any,
    ) -> None:
        """Prepare the call; nothing runs until :meth:`start`.

        Args:
            parent: Owner widget, keeps the thread alive.
            fn: Blocking function to call.
            **kwargs: Keyword arguments passed to ``fn``.
        """
        super().__init__(parent)
        self._fn = fn
        self._kwargs = kwargs
        self._report = report
        self.result: Any = None
        self.error: Exception | None = None

    def run(self) -> None:
        """Run the call and store its outcome for the GUI thread."""
        try:
            extra = {"report": self.progress.emit} if self._report else {}
            self.result = self._fn(**self._kwargs, **extra)
        except Exception as exc:  # noqa: BLE001 - reported in the GUI thread
            self.error = exc


_ACTIVE_WORKERS: WeakKeyDictionary[QWidget, set[Worker]] = WeakKeyDictionary()


def has_active_workers(parent: QWidget) -> bool:
    """Return True while any :func:`run_with_progress` worker for ``parent`` runs."""
    return bool(_ACTIVE_WORKERS.get(parent))


class _BusyDialog(QProgressDialog):
    """Modal progress dialog that cannot be dismissed until the worker finishes."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._closable = False

    def allow_close(self) -> None:
        """Permit closing once the background worker has finished."""
        self._closable = True

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self._closable:
            event.ignore()
            return
        super().closeEvent(event)


def run_with_progress(
    parent: QWidget,
    text: str,
    fn: Callable[..., Any],
    on_done: Callable[[Worker], None],
    *,
    report: bool = False,
    **kwargs: Any,
) -> None:
    """Run ``fn`` in the background behind a modal busy dialog.

    The dialog has no cancel button and blocks its parent window until the call
    finished. ``on_done`` receives the finished worker after the dialog closed;
    it must check ``worker.error`` before using ``worker.result``. The worker is
    deleted afterwards.

    Args:
        parent: Window the dialog is modal to.
        text: Message shown in the busy dialog.
        fn: Blocking function to call.
        on_done: Callback on the GUI thread.
        report: Show a progress bar instead of the busy indicator; ``fn`` then
            receives ``report(percent, text)`` as an extra argument.
        **kwargs: Keyword arguments passed to ``fn``.
    """
    progress = _BusyDialog(text, "", 0, 100 if report else 0, parent)
    progress.setCancelButton(None)
    progress.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
    progress.setWindowModality(Qt.WindowModality.WindowModal)
    progress.setMinimumDuration(0)
    # A call may report 100 % long before it returns; the dialog must stay.
    progress.setAutoReset(False)
    progress.setAutoClose(False)
    worker = Worker(parent, fn, report=report, **kwargs)
    if report:
        worker.progress.connect(
            lambda percent, info: (
                progress.setValue(percent),
                progress.setLabelText(f"{text}\n{info}"),
            )
        )
    _ACTIVE_WORKERS.setdefault(parent, set()).add(worker)

    def finish() -> None:
        """Close the dialog, schedule cleanup and report back."""
        active = _ACTIVE_WORKERS.get(parent)
        if active is not None:
            active.discard(worker)
        progress.allow_close()
        progress.close()
        progress.deleteLater()
        worker.deleteLater()
        on_done(worker)

    worker.finished.connect(finish)
    worker.start()
    progress.show()
