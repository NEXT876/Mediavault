<div align="center">

# MediaVault

**A place to collect the images that matter to you, rate them, and keep rediscovering them.**

[![CI](https://github.com/NEXT876/Mediavault/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/NEXT876/Mediavault/actions/workflows/ci.yml)
[![Coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/NEXT876/Mediavault/badges/coverage.json)](https://github.com/NEXT876/Mediavault/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/NEXT876/Mediavault?include_prereleases&sort=semver)](https://github.com/NEXT876/Mediavault/releases)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

![MediaVault library in the dark theme: sidebar, image grid with scores and groups](docs/screenshots/library_dark.png)

</div>

MediaVault is a desktop app for images and videos, built with Python and PyQt6.
You rate every item from 1 to 100, sort it into groups, and let MediaVault
pick something for you: at random, weighted by score, or from the top of your
ranking. Everything stays on your machine in a single JSON file. It suits fan
art collectors (import with plugins, rediscover favorites) and photographers
(index a shoot, rate, shortlist the best).

> [!NOTE]
> The user interface is currently in German.

## Features

- Responsive grid of images and videos, with groups, full-text search and
  sorting by title, score, last viewed, longest unseen or newest
- Items with a score of 20 or less are sorted out automatically: hidden from the
  grid and random picks until you choose "Aussortiert" or their score rises
- Multi-select with batch rating, grouping and deleting; bulk import with
  duplicate detection
- Scores from 1 to 100, random picks (including **Smart** mode, which weighs
  score, views and time since last view) and a configurable prize wheel
- Several libraries, each with its own folder and database; **stick mode**
  keeps a library on a USB stick
- Works on top of `rclone mount` ([Cloud storage](docs/cloud-storage.md))
- Phone viewer for libraries synced to MEGA ([Phone viewer](docs/phone-viewer.md))
- Import plugins ([plugins/README.md](plugins/README.md)), AI metadata from
  PNGs, `.mov` to `.mp4` conversion (needs `ffmpeg`)
- Dark, light and neon themes ([Usage](docs/usage.md))

![The prize wheel](docs/screenshots/wheel.png)

## Installation

The newest version is on the
[latest release page](https://github.com/NEXT876/Mediavault/releases/latest).
The standalone files need no Python installation.

**Windows:** download `MediaVault-windows-x86_64.exe` and run it.

**Linux:** download `MediaVault-linux-x86_64`, then:

```bash
chmod +x MediaVault-linux-x86_64
./MediaVault-linux-x86_64
```

To use import plugins with a standalone file, put the `plugins/` folder next
to it.

**From source** (Python 3.10 or newer): run `start.bat` (Windows, double-click)
or `./start.sh` (Linux) in the repository folder. The first run sets up a
virtual environment; later runs start the app right away. Or do it by hand:

```bash
git clone https://github.com/NEXT876/Mediavault.git
cd Mediavault
pip install -e .
python -m mediavault
```

## More

- [Usage](docs/usage.md): keyboard shortcuts, plugins and themes
- [Cloud storage with rclone](docs/cloud-storage.md)
- [Phone viewer](docs/phone-viewer.md)
- [Development](docs/development.md): project structure and contributing

## License

[MIT](LICENSE) © Ben Waibel
