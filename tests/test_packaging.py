"""Tests for packaging helpers, bundled assets, and standalone self-test."""

import os
import sys
from pathlib import Path

import tomllib

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mediavault.__main__ import (  # noqa: E402
    acquire_instance_lock,
    app_version,
    asset_path,
    run_self_test,
)
from mediavault.plugins import default_plugin_root  # noqa: E402


def test_default_plugin_root_source_and_frozen(monkeypatch, tmp_path):
    source_root = default_plugin_root()
    assert source_root == Path(__file__).resolve().parent.parent / "plugins"

    fake_exe = tmp_path / "bundle" / "MediaVault"
    fake_exe.parent.mkdir(parents=True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))
    assert default_plugin_root() == fake_exe.parent / "plugins"


def test_asset_path_source_and_meipass(monkeypatch, tmp_path):
    assert asset_path("icon.png").is_file()
    assert asset_path("icon.ico").is_file()

    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert asset_path("icon.png") == tmp_path / "mediavault" / "assets" / "icon.png"


def test_app_version_matches_pyproject():
    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    expected = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"][
        "version"
    ]
    assert app_version() == expected == "1.1.0"


def test_run_self_test_succeeds_and_writes_log(tmp_path):
    log_file = tmp_path / "self-test.log"
    exit_code = run_self_test(str(log_file))
    assert exit_code == 0
    lines = [
        line
        for line in log_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(lines) == 6
    assert all(line.startswith("OK: ") for line in lines), lines


def test_bundled_fonts_ship_with_license():
    fonts = asset_path("fonts")
    assert len(list(fonts.glob("*.ttf"))) == 4
    assert (fonts / "OFL.txt").is_file()


def test_only_one_instance_gets_the_lock(tmp_path):
    first = acquire_instance_lock(str(tmp_path))

    assert first is not None
    assert acquire_instance_lock(str(tmp_path)) is None
    first.unlock()
    assert acquire_instance_lock(str(tmp_path)) is not None
