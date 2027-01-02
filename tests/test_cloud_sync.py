import subprocess

import pytest

from mediavault import cloud_sync
from mediavault.config import config_from_dict


def _fake_run(stderr, code=0):
    return lambda *a, **k: subprocess.CompletedProcess(a, code, "", stderr)


def test_missing_rclone(monkeypatch):
    monkeypatch.setattr(cloud_sync.shutil, "which", lambda _name: None)
    with pytest.raises(RuntimeError, match="rclone"):
        cloud_sync.preview("mega:x", "/tmp/x")


def test_preview_counts(monkeypatch):
    monkeypatch.setattr(cloud_sync.shutil, "which", lambda _name: "/bin/rclone")
    out = (
        "2026 NOTICE: a b.mov: Skipped delete as --dry-run is set (size 1Mi)\n"
        "2026 NOTICE: c.mp4: Skipped copy as --dry-run is set (size 2Mi)\n"
    )
    monkeypatch.setattr(subprocess, "run", _fake_run(out))
    plan = cloud_sync.preview("mega:x", "/tmp/x")
    assert (plan.copies, plan.deletes) == (1, 1) and not plan.empty
    assert "löschen: a b.mov" in plan.names


def test_preview_failure(monkeypatch):
    monkeypatch.setattr(cloud_sync.shutil, "which", lambda _name: "/bin/rclone")
    monkeypatch.setattr(subprocess, "run", _fake_run("boom", 2))
    with pytest.raises(RuntimeError, match="boom"):
        cloud_sync.preview("mega:x", "/tmp/x")


@pytest.mark.parametrize(
    ("names", "synced"),
    [
        (["_MediaVault/phone.json", "_MediaVault/thumbs/a.webp"], True),
        (["_MediaVault/phone.json", "a.mp4"], False),  # media needs a confirmation
        ([], False),
    ],
)
def test_push_app_data_syncs_only_the_apps_own_files(monkeypatch, names, synced):
    monkeypatch.setattr(cloud_sync.shutil, "which", lambda _name: "/bin/rclone")
    out = "".join(f"NOTICE: {n}: Skipped delete as --dry-run is set\n" for n in names)
    monkeypatch.setattr(subprocess, "run", _fake_run(out))
    calls = []
    monkeypatch.setattr(cloud_sync, "bisync", lambda *args: calls.append(args))
    cloud_sync.push_app_data("mega:x", "/tmp/x")
    assert bool(calls) is synced


def test_config_keeps_remote():
    cfg = config_from_dict({"name": "a", "cloud_sync": "mega:goon"})
    assert cfg.cloud_sync == "mega:goon"


def test_worker_passes_progress():
    from PyQt6.QtWidgets import QApplication, QWidget

    from mediavault.gui.worker import Worker

    app = QApplication.instance() or QApplication([])
    seen = []
    parent = QWidget()
    worker = Worker(parent, lambda report: report(50, "x") or 7, report=True)
    worker.progress.connect(lambda p, t: seen.append(p))
    worker.run()
    app.processEvents()
    assert worker.error is None and worker.result == 7 and seen == [50]
