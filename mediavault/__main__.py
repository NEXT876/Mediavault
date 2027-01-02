"""Application entry point: ``python -m mediavault`` or the ``mediavault`` script.

Sets up logging and the Qt application (Fusion style, shared font fallback,
stored theme), shows a themed splash screen while :class:`MainWindow` builds,
and then hands control to the Qt event loop. The first folder scan runs only
after the main window has painted, so the splash never freezes mid-redraw.
"""

import sys
import tempfile
from importlib import metadata
from pathlib import Path

from PyQt6.QtCore import (
    QCoreApplication,
    QLibraryInfo,
    QLockFile,
    Qt,
    QTimer,
    QTranslator,
)
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QIcon,
    QImage,
    QImageWriter,
    QPainter,
    QPixmap,
)
from PyQt6.QtWidgets import QApplication, QMessageBox, QSplashScreen

from mediavault import media_preview
from mediavault.config import APP_DIR, setup_logging
from mediavault.gui.main_window import MainWindow
from mediavault.gui.theme import FONT_FAMILIES, ThemeManager
from mediavault.plugins import default_plugin_root


def app_version() -> str:
    """Return the installed MediaVault version, falling back to ``1.1.0``."""
    try:
        return metadata.version("mediavault")
    except metadata.PackageNotFoundError:
        return "1.1.0"


def asset_path(name: str) -> Path:
    """Return the path to a bundled asset under ``mediavault/assets``."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "mediavault" / "assets" / name


def load_bundled_fonts() -> int:
    """Register the bundled Noto fonts so Linux/macOS render like Windows.

    Skipped on Windows, where Segoe UI and its symbol fallbacks already exist.

    Returns:
        The number of font files that were registered.
    """
    if sys.platform == "win32":
        return 0
    loaded = 0
    for font_file in sorted(asset_path("fonts").glob("*.ttf")):
        loaded += QFontDatabase.addApplicationFont(str(font_file)) >= 0
    return loaded


def run_self_test(log_path: str | None = None) -> int:
    """Verify bundled runtime capabilities (icon, image formats, OpenCV, plugins).

    Intended as a headless smoke test for standalone PyInstaller binaries.
    Writes a line-by-line report to ``log_path`` (when provided) and stdout.
    """
    _app = QApplication.instance() or QApplication([])
    lines: list[str] = []
    ok = True

    def record(passed: bool, label: str, detail: str = "") -> None:
        nonlocal ok
        if not passed:
            ok = False
        prefix = "OK" if passed else "FAIL"
        lines.append(f"{prefix}: {label}" + (f" ({detail})" if detail else ""))

    icon_file = asset_path("icon.png")
    icon_ok = icon_file.is_file() and not QIcon(str(icon_file)).isNull()
    record(icon_ok, "icon", str(icon_file))

    fonts = load_bundled_fonts()
    record(sys.platform == "win32" or fonts == 4, "bundled-fonts", f"{fonts} loaded")

    formats = {bytes(fmt).lower() for fmt in QImageWriter.supportedImageFormats()}
    required_formats = {b"webp", b"jpeg", b"png"}
    missing = sorted(f.decode("ascii") for f in (required_formats - formats))
    record(not missing, "qt-image-formats", "missing: " + ",".join(missing) if missing else "webp,jpeg,png")

    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            webp_path = Path(tmp_dir) / "probe.webp"
            probe_img = QImage(64, 64, QImage.Format.Format_RGB32)
            probe_img.fill(0x336699)
            saved = probe_img.save(str(webp_path), "WEBP")
            reloaded = QImage(str(webp_path))
            webp_ok = (
                saved
                and not reloaded.isNull()
                and (reloaded.width(), reloaded.height()) == (64, 64)
            )
            record(webp_ok, "webp-roundtrip")

            cv_ok = False
            cv_detail = "cv2 missing"
            if media_preview.HAS_CV2:
                import cv2
                import numpy as np

                avi_path = Path(tmp_dir) / "probe.avi"
                writer = cv2.VideoWriter(
                    str(avi_path),
                    cv2.VideoWriter_fourcc(*"MJPG"),
                    10.0,
                    (64, 64),
                )
                if not writer.isOpened():
                    cv_detail = "VideoWriter failed to open"
                else:
                    try:
                        frame = np.full((64, 64, 3), 128, dtype=np.uint8)
                        for _ in range(3):
                            writer.write(frame)
                    finally:
                        writer.release()
                    extracted = media_preview.get_video_frame_image(str(avi_path))
                    cv_ok = (
                        extracted is not None
                        and not extracted.isNull()
                        and (extracted.width(), extracted.height()) == (64, 64)
                    )
                    cv_detail = "64x64" if cv_ok else "invalid frame"
            record(cv_ok, "opencv-video-frame", cv_detail)
    except Exception as exc:  # noqa: BLE001
        record(False, "runtime-probe", f"{type(exc).__name__}: {exc}")

    plugin_root = default_plugin_root()
    frozen = bool(getattr(sys, "frozen", False))
    expected_frozen = Path(sys.executable).resolve().parent / "plugins"
    plugin_ok = isinstance(plugin_root, Path) and (
        not frozen or plugin_root == expected_frozen
    )
    record(plugin_ok, "plugin-root", str(plugin_root))

    report = "\n".join(lines) + "\n"
    if log_path:
        Path(log_path).write_text(report, encoding="utf-8")
    if sys.stdout is not None:
        print(report, end="")
    return 0 if ok else 1


def _splash_font(point_size: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    """Return a splash font using the same cross-platform family fallback as the app.

    Args:
        point_size: Font size in points.
        weight: Font weight, normal by default.

    Returns:
        A ``QFont`` configured with :data:`FONT_FAMILIES`.
    """
    font = QFont()
    font.setFamilies(FONT_FAMILIES)
    font.setPointSize(point_size)
    font.setWeight(weight)
    return font


def _build_splash_pixmap(colors: dict[str, str]) -> QPixmap:
    """Paint the splash image: the app name and a loading hint in theme colors.

    Args:
        colors: Theme palette from :meth:`ThemeManager.palette`; uses the
            ``bg``, ``text`` and ``primary`` keys.

    Returns:
        A 420x240 pixmap for ``QSplashScreen``.
    """
    pixmap = QPixmap(420, 240)
    pixmap.fill(QColor(colors["bg"]))

    painter = QPainter(pixmap)
    painter.setPen(QColor(colors["text"]))
    painter.setFont(_splash_font(22, QFont.Weight.Bold))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "MediaVault")

    painter.setPen(QColor(colors["primary"]))
    painter.setFont(_splash_font(11))
    painter.drawText(
        pixmap.rect().adjusted(0, 60, 0, 0),
        Qt.AlignmentFlag.AlignCenter,
        "Lade Bibliothek …",
    )
    painter.end()
    return pixmap


def acquire_instance_lock(folder: str) -> QLockFile | None:
    """Lock ``folder`` for this process, or return None if another one holds it.

    Two running instances would overwrite each other's databases. The lock of a
    crashed process is taken over. The caller must keep the returned object.
    """
    lock = QLockFile(str(Path(folder) / "mediavault.lock"))
    lock.setStaleLockTime(0)  # the app may run for days; only a dead owner is stale
    if lock.tryLock(100) or lock.error() != QLockFile.LockError.LockFailedError:
        return lock  # an unwritable folder must not prevent the start
    return None


def install_german(app: QApplication) -> bool:
    """Translate Qt's own texts (Yes, Cancel, file dialogs); return True if found."""
    translator = QTranslator(app)
    folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    return translator.load("qtbase_de", folder) and app.installTranslator(translator)


def main() -> None:
    """Start the Qt application with the stored theme and a splash screen.

    Order of work: configure logging and the Qt organization/app name (used by
    ``QSettings``), apply the theme, show the splash, build :class:`MainWindow`,
    then after at least 1.2 s show the window and schedule the first folder scan.
    Never returns; exits the process with the Qt event loop's return code.
    """
    args = sys.argv[1:]
    if "--version" in args:
        if sys.stdout is not None:
            print(f"MediaVault {app_version()}")
        sys.exit(0)
    if "--self-test" in args:
        idx = args.index("--self-test")
        log_path = (
            args[idx + 1]
            if idx + 1 < len(args) and not args[idx + 1].startswith("-")
            else None
        )
        sys.exit(run_self_test(log_path))

    setup_logging()
    QCoreApplication.setOrganizationName("MediaVault")
    QCoreApplication.setApplicationName("MediaVault")

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    install_german(app)
    load_bundled_fonts()
    icon_file = asset_path("icon.png")
    if icon_file.is_file():
        app.setWindowIcon(QIcon(str(icon_file)))
    font = app.font()
    font.setFamilies(FONT_FAMILIES)
    app.setFont(font)

    # Held until the process ends.
    instance_lock = acquire_instance_lock(APP_DIR)
    if instance_lock is None:
        QMessageBox.warning(None, "MediaVault", "MediaVault läuft bereits.")
        sys.exit(1)

    theme = ThemeManager()
    theme.apply(app)

    splash = QSplashScreen(_build_splash_pixmap(theme.palette()))
    splash.show()
    app.processEvents()

    window = MainWindow(theme)
    window.restore_view()

    def _scan_after_show() -> None:
        """Index the config folder and fill the grid once the window is visible."""
        window.auto_scan_folder()

    # Keep the splash visible for at least 1.2 s so it does not just flash.
    def _show_main() -> None:
        """Swap the splash for the main window and queue the first scan."""
        window.show()
        splash.finish(window)
        # Scan after the first paint so the splash is not frozen mid-redraw.
        QTimer.singleShot(0, _scan_after_show)

    QTimer.singleShot(1200, _show_main)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
