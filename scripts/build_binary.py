"""Build a standalone MediaVault executable with PyInstaller."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def build() -> Path:
    """Build the single-file executable for the current OS and return its path."""
    is_windows = sys.platform == "win32"
    target_name = (
        "MediaVault-windows-x86_64" if is_windows else "MediaVault-linux-x86_64"
    )
    assets_dir = ROOT / "mediavault" / "assets"
    icon_path = assets_dir / ("icon.ico" if is_windows else "icon.png")
    launcher = ROOT / "scripts" / "launcher.py"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name",
        target_name,
        "--icon",
        str(icon_path),
        "--add-data",
        f"{assets_dir}{os.pathsep}mediavault/assets",
        "--copy-metadata",
        "mediavault",
        "--collect-submodules",
        "mediavault",
        "--collect-binaries",
        "cv2",
        "--hidden-import",
        "cv2",
        str(launcher),
    ]
    subprocess.run(cmd, cwd=ROOT, check=True)

    binary = ROOT / "dist" / (f"{target_name}.exe" if is_windows else target_name)
    if not binary.is_file():
        raise FileNotFoundError(f"Expected built binary missing: {binary}")
    size_mb = binary.stat().st_size / (1024 * 1024)
    print(f"Built {binary} ({size_mb:.1f} MiB)")
    return binary


if __name__ == "__main__":
    build()
