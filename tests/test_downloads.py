"""Tests for the download queue's job state and status line."""

from mediavault.database import MediaDatabase
from mediavault.gui.downloads import DownloadJob, JobState, download_status_text


def _job(tmp_path, **changes) -> DownloadJob:
    """Build a job with two selected posts and apply the given overrides."""
    job = DownloadJob(
        number=1,
        label="test",
        db=MediaDatabase(str(tmp_path / "db.json")),
        folder=str(tmp_path),
        key="src",
        posts=[],
        selected_ids={"1", "2"},
        fallback_group="cat",
        plugin_state={},
    )
    for name, value in changes.items():
        setattr(job, name, value)
    return job


def test_status_text_covers_every_state(tmp_path):
    assert download_status_text(_job(tmp_path)) == "Wartet in der Warteschlange"

    assert (
        download_status_text(_job(tmp_path, state=JobState.RUNNING))
        == "Startet …"
    )

    running = _job(tmp_path, state=JobState.RUNNING, done=1, total=2)
    assert download_status_text(running) == "Lädt Datei 2 von 2"

    done = _job(
        tmp_path, state=JobState.DONE, imported=3, duplicates=1, failed=0
    )
    assert download_status_text(done) == "3 importiert, 1 Duplikat"

    failed = _job(
        tmp_path, state=JobState.DONE, imported=3, duplicates=1, failed=2
    )
    assert download_status_text(failed) == "3 importiert, 1 Duplikat, 2 fehlgeschlagen"

    assert download_status_text(_job(tmp_path, state=JobState.ERROR)) == "Fehlgeschlagen"


def test_status_text_never_claims_a_file_past_the_total(tmp_path):
    # After the last progress callback ``done`` equals ``total``; the label must
    # not jump to "Datei 3 von 2" while the worker finishes.
    job = _job(tmp_path, state=JobState.RUNNING, done=2, total=2)

    assert download_status_text(job) == "Lädt Datei 2 von 2"


def test_cancel_and_retry(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from types import SimpleNamespace

    from PyQt6.QtWidgets import QApplication

    from mediavault.gui import downloads

    app = QApplication.instance() or QApplication([])
    assert app is not None
    started = []
    monkeypatch.setattr(
        downloads.DownloadsPage,
        "_start_next",
        lambda self: started.append([j.number for j in self._jobs]),
    )
    page = downloads.DownloadsPage()
    waiting = _job(tmp_path)
    failed = _job(
        tmp_path, number=2, state=JobState.DONE, failed=1, failed_ids={"2"}
    )
    page._jobs += [waiting, failed]

    page.cancel(waiting)
    assert waiting.state is JobState.CANCELLED
    page.retry(waiting)  # never started: everything again
    assert (waiting.state, waiting.selected_ids) == (JobState.WAITING, {"1", "2"})
    page.retry(failed)  # only the failed post
    assert (failed.state, failed.selected_ids) == (JobState.WAITING, {"2"})
    assert (failed.failed, failed.failed_ids) == (0, set())
    assert len(started) == 2

    stopped = []
    waiting.state = JobState.RUNNING
    page._active = waiting
    page._worker = SimpleNamespace(requestInterruption=lambda: stopped.append(1))
    page.cancel(waiting)
    assert waiting.state is JobState.RUNNING and waiting.cancelling and stopped
    page._active = page._worker = None
