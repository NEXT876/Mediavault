# Development

## Setup

```bash
pip install -e ".[dev]"
QT_QPA_PLATFORM=offscreen pytest -q
ruff check mediavault tests scripts
node --test mobile/*.test.js
```

`node --test` runs the phone viewer tests. Release builds use PyInstaller
(`pip install ".[build]"`, then `python scripts/build_binary.py`).

## Project structure

Three layers, from the inside out: **data classes** (`models/`) import
nothing else from the app, the **logic** (modules directly in `mediavault/`)
works without Qt, and the **GUI** (`gui/`) wires everything together.
Optional extras such as the prize wheel live in `extras/` and are only used by
the main window. Boundary tests (`test_models_boundary.py`,
`test_core_boundary.py`, `test_extras_boundary.py`) keep these rules in place.

```
mediavault/
├── __main__.py         # entry point, splash screen
├── models/             # plain data classes (media, vault config, results, posts)
├── config.py           # load/save configs, database paths, stick lookup, logging
├── database.py         # MediaDatabase: loading, atomic saving, random picks
├── jsonio.py           # crash-safe JSON writing
├── library.py          # filtering/sorting for the grid, folder indexing
├── importer.py         # import with duplicate detection
├── scanner.py          # find new media in a folder
├── transfer.py         # copy files into the library folder
├── volumes.py          # stick marker and relative paths
├── ai_meta.py          # read AI metadata (prompt, seed, model) from PNGs
├── plugins.py          # plugin interface and discovery
├── remote.py           # download and import plugin posts
├── cloud_sync.py       # rclone bisync between a folder and a remote
├── phone.py            # data exchange with the phone viewer
├── video_convert.py    # .mov to fast-start .mp4 with ffmpeg
├── media_preview.py    # video frames and system thumbnails
├── extras/wheel/       # prize wheel
└── gui/                # main window, sidebar, grid, dialogs, themes, workers
mobile/                 # phone viewer (web app)
plugins/                # import plugins; private/ is not committed
scripts/                # build_binary.py, screenshots.py (regenerates docs/screenshots)
tests/
start.bat, start.sh     # start scripts for Windows and Linux
```

## Contributing

- `develop` is the working branch. `main` only receives releases (one squash
  commit per release).
- Branch names start with their type: `feature/`, `fix/`, `refactor/`,
  `docs/`, `test/`, `chore/` (for example `feature/duel-mode`).
- Pull requests target `develop`, use the template and name the type in the
  title (`Feature: ...`, `Fix: ...`, `Refactor: ...`). GitHub squashes on
  merge, so the title becomes the commit message.
- CI (Ruff and tests) runs on every pull request. The release pull request
  into `main` also updates the coverage badge.
- Pushing a `v*` tag builds the Windows and Linux binaries and publishes the
  GitHub release (`.github/workflows/release.yml`).
