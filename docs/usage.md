# Usage

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| Click | Select or deselect a tile |
| Shift+Click | Select a range from the last clicked tile |
| Drag | Rubber-band selection across tiles |
| Ctrl+A | Select all visible tiles |
| Esc | Clear the selection |
| Delete | Delete the selected entries |
| Ctrl+F | Focus the search field |
| Double-click | Open the detail view |
| Ctrl+Enter | Spin the prize wheel |

Ctrl+A, Ctrl+F, Esc and Delete only work on the library grid page.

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
