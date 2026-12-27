# Usage

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| Click | Select or deselect a tile |
| Shift+Click | Select a range from the last clicked tile |
| Drag | Rubber-band selection across tiles |
| Ctrl+A | Select all visible tiles |
| Arrow keys, Home, End | Move between tiles |
| Enter | Open the current tile |
| Space | Select or deselect the current tile |
| Esc | Clear the selection; in the search field, clear the search |
| Delete | Delete the selected entries |
| Ctrl+F | Focus the search field (Down jumps to the tiles) |
| Ctrl+N | New entry |
| Ctrl+1 / Ctrl+2 / Ctrl+3 | Images / videos / prize wheel |
| Ctrl+R / Ctrl+G | Random pick from the current view / the whole library |
| Ctrl+Shift+R / Ctrl+Shift+G | The same as a **Smart** pick |
| F1 | Show all shortcuts |
| Double-click | Open the detail view |
| Ctrl+Enter | Spin the prize wheel |

Ctrl+A, Ctrl+F, Esc, Delete and the tile keys only work on the library grid page.

In the detail view:

| Shortcut | Action |
| --- | --- |
| Left / Right | Previous / next entry of the grid |
| 1 to 5 | Rate the entry |
| Enter | Open the file |
| E | Edit the entry |
| V | Open the video in your video editor |
| Shift+V | Choose another video editor |
| Esc | Close |

The first time you open a video in the editor, MediaVault asks for the program
(e.g. Shotcut or Kdenlive) and remembers it. Export the result as a new file in
the library folder; the next folder sync adds it as its own entry.

## Plugins

An import plugin is a folder with an `__init__.py` that defines `PLUGIN`.
MediaVault finds plugins in `plugins/` and in `plugins/private/` (local only,
ignored by git) at startup. A plugin only fetches posts. The preview, the
download queue and the duplicate-aware import come from the app. Without
plugins the "WEB-IMPORT" section of the sidebar stays hidden.

With a standalone binary, put the `plugins/` folder next to it.
The interface and an example are in [plugins/README.md](../plugins/README.md).

## Themes

The theme button at the bottom of the sidebar switches to the next theme
(dark, light, neon, then dark again). MediaVault remembers the choice.

| Dark (default) | Light | Neon |
| --- | --- | --- |
| ![Dark theme](screenshots/library_dark.png) | ![Light theme](screenshots/library_light.png) | ![Neon theme](screenshots/library_neon.png) |

Neon adds gradient borders to primary buttons and selected cards, and the
hovered and selected cards glow.
