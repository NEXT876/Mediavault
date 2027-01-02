"""Main window of MediaVault: wires sidebar, filter bar, grid, pages and dialogs.

:class:`MainWindow` owns the application state at runtime:

- the active config and its open :class:`MediaDatabase` (databases stay
  open per config, so a background download keeps writing to the same
  object after a config switch),
- the page stack: card grid (images/videos), downloads and wheel,
- helpers for the folder sync (:class:`FolderSync`) and the plugin imports
  (:class:`PluginImport`),
- a 4 s timer that notices when the config's stick is plugged in or pulled
  and refreshes the view.

User actions from the sidebar, the top bar, the action bar and keyboard
shortcuts end up in the methods below; they delegate the actual work to the
Qt-free core modules and the dialogs.
"""

import logging
import os
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from functools import partial
from typing import Any

from PyQt6.QtCore import QEvent, QFile, QPoint, QSettings, Qt, QTimer
from PyQt6.QtGui import QCloseEvent, QKeyEvent, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mediavault import cloud_sync, library, phone, video_convert, volumes
from mediavault.ai_meta import extract_ai_metadata
from mediavault.config import is_configs_corrupt, load_configs, locate, save_configs
from mediavault.database import MediaDatabase
from mediavault.extras.wheel import WheelPage
from mediavault.extras.wheel.configs import load_wheel_configs
from mediavault.gui import file_dialogs
from mediavault.gui.card_grid import CardGrid, LoadingLabel
from mediavault.gui.dialogs import (
    AnalysisDialog,
    ConfigDialog,
    DetailDialog,
    EditDialog,
    GroupRandomDialog,
    exec_closable,
)
from mediavault.gui.downloads import DownloadJob, DownloadsPage
from mediavault.gui.folder_sync import FolderSync
from mediavault.gui.notice import NoticeBar
from mediavault.gui.plugin_import import PluginImport, apply_imported
from mediavault.gui.sidebar import DOWNLOADS, WHEEL, Sidebar
from mediavault.gui.stick_banner import StickBanner
from mediavault.gui.stick_dialog import StickDialog
from mediavault.gui.theme import APPLICATION, ORGANIZATION, ThemeManager
from mediavault.gui.thumbnails import cache_path, thumbnail_file
from mediavault.gui.widgets import button, plural
from mediavault.gui.worker import Worker, has_active_workers, run_with_progress
from mediavault.importer import find_duplicate, import_paths
from mediavault.library import ALL_GROUPS, SORT_MODES, SORTED_OUT
from mediavault.models import ImportResult, LibraryRoot, MediaItem, MediaType
from mediavault.plugins import discover_plugins, migrate_settings
from mediavault.scanner import DATA_DIR
from mediavault.transfer import copy_into_folder

logger = logging.getLogger(__name__)

# Display labels live in the GUI; MediaType values are storage keys.
PAGE_TITLES = {
    MediaType.IMAGE: "▣ Bilder",
    MediaType.VIDEO: "▶ Videos",
    DOWNLOADS: "⬇ Downloads",
    WHEEL: "◎ Glücksrad",
}
# Singular and plural for the "new entry" menu.
TYPE_NAMES = {MediaType.IMAGE: ("Bild", "Bilder"), MediaType.VIDEO: ("Video", "Videos")}
RECENT_PICKS = 2
GEOMETRY_KEY = "window/geometry"
SORT_KEY = "library/sort"
IMPORT_GROUPS_KEY = "view/import_groups"
SHORTCUTS = (
    ("Pfeiltasten, Pos1, Ende", "Zwischen Kacheln wechseln"),
    ("Enter", "Eintrag öffnen"),
    ("Leertaste", "Kachel auswählen oder abwählen"),
    ("Strg+A / Esc", "Alle auswählen / Auswahl aufheben"),
    ("Entf", "Ausgewählte Einträge löschen"),
    ("Strg+F", "Suchen (Esc leert die Suche, ↓ springt zu den Kacheln)"),
    ("Strg+N", "Neuer Eintrag"),
    ("Strg+1 / 2 / 3", "Bilder / Videos / Glücksrad"),
    ("Strg+R / Strg+G", "Zufall aus der Ansicht / aus allem (mit Umschalt: Smart)"),
    ("Strg+Enter", "Glücksrad drehen"),
    ("", ""),
    ("← / →", "Detailansicht: vorheriger / nächster Eintrag"),
    ("1 – 5 / Strg+Z", "Detailansicht: bewerten / zurücknehmen"),
    ("R", "Detailansicht nach einem Zufall: nochmal ziehen"),
    ("E", "Detailansicht: bearbeiten"),
    ("V", "Detailansicht: Video-Editor öffnen (mit Umschalt: anderen wählen)"),
)


def _move_to_trash(path: str) -> None:
    """Move a file to the system trash.

    Raises:
        OSError: When it cannot be moved.
    """
    if not QFile.moveToTrash(path)[0]:
        raise OSError(f"Could not move to trash: {path}")


def _copy_into_library(path: str, folder: str) -> str | None:
    """Copy one accepted file into a config's media folder.

    Configs without a managed folder keep files where they are.

    Returns:
        The stored path (the copy, or the original path), or None when the
        copy failed. Callers check for duplicates before.
    """
    if not folder:
        return path
    result = copy_into_folder([path], folder)
    return result.copied[0] if result.copied else None


def _sync_summary(
    result: ImportResult, plan: cloud_sync.Preview | None, from_phone: Counter[str]
) -> str:
    """Return one line for each thing a folder sync changed, "" for nothing.

    The app's own files in the cloud plan are left out: what they carry is
    already told by the line about the phone.

    Args:
        result: What the folder scan found.
        plan: What the cloud sync did, None without one.
        from_phone: Applied phone events by kind (rate, set, view).
    """
    media = [n for n in (plan.names if plan else ()) if f": {DATA_DIR}/" not in n]
    deleted = sum(name.startswith("löschen") for name in media)
    ratings, views = from_phone["rate"] + from_phone["set"], from_phone["view"]
    lines = [
        (ratings, "Bewertung vom Handy übernommen", "Bewertungen vom Handy übernommen"),
        (views, "Aufruf vom Handy übernommen", "Aufrufe vom Handy übernommen"),
        (
            len(media) - deleted,
            "Datei mit der Cloud abgeglichen",
            "Dateien mit der Cloud abgeglichen",
        ),
        (
            deleted,
            "Datei beim Cloud-Abgleich gelöscht",
            "Dateien beim Cloud-Abgleich gelöscht",
        ),
        (result.added, "neue Datei aufgenommen", "neue Dateien aufgenommen"),
        (
            result.cleaned,
            "doppelte Datei in den Papierkorb verschoben",
            "doppelte Dateien in den Papierkorb verschoben",
        ),
        (
            result.missing,
            "Datei nicht gefunden (Eintrag bleibt)",
            "Dateien nicht gefunden (Einträge bleiben)",
        ),
    ]
    shown = [plural(number, one, many) for number, one, many in lines if number]
    return "\n".join(shown)


class MainWindow(QMainWindow):
    """Main window with sidebar, filter bar, card grid and batch actions.

    Attributes:
        config: Active :class:`VaultConfig`.
        configs: All configs, reloaded from disk on every config switch.
        db: Database of the active config.
        current_view: Media type shown by the grid.
        recent_picks: Last random picks, excluded from the next pick so the
            same entries do not come up again and again.
    """

    def __init__(self, theme_manager: ThemeManager | None = None) -> None:
        """Load the last used config and build the user interface.

        Args:
            theme_manager: Shared theme manager; a new one when omitted (tests).
        """
        super().__init__()
        self.resize(1180, 820)
        self.theme = theme_manager or ThemeManager()
        self.current_view = MediaType.IMAGE
        self.recent_picks: list[MediaItem] = []
        # Keyed by db_path, so switching back reuses the object a background
        # download is writing to instead of overwriting its entries.
        self._databases: dict[str, MediaDatabase] = {}
        self._scanning_dbs: set[MediaDatabase] = set()
        self._cloud_plan: cloud_sync.Preview | None = None
        # Groups left out in the last group random, per database.
        self._group_unchecked: dict[str, set[str]] = {}
        # Last resolved media location, used to notice a plugged or pulled volume.
        self._location = LibraryRoot()

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(200)
        self._search_timer.timeout.connect(self.refresh_data)

        self._setup_ui()
        self.folder_sync = FolderSync(self)
        self.folder_sync.running_changed.connect(self.sidebar.set_sync_running)
        self.folder_sync.synced.connect(self._on_folder_synced)
        self.plugin_import = PluginImport(self, self.downloads_page)
        self.plugin_import.loading_changed.connect(self.sidebar.set_plugin_loading)
        self.plugins = discover_plugins()
        self.sidebar.set_plugins(
            [(key, plugin.name) for key, plugin in self.plugins.items()]
        )
        self.sidebar.set_theme(self.theme.name, self.theme.next_name)

        corrupt_configs = is_configs_corrupt()
        self._load_config(load_configs()[1])
        if corrupt_configs:
            QTimer.singleShot(0, self._report_corrupt_configs)
        self._apply_config_ui()
        self.refresh_data()

        self._volume_timer = QTimer(self)
        self._volume_timer.setInterval(4000)
        self._volume_timer.timeout.connect(self._check_volumes)
        self._volume_timer.start()
        # Start in the grid; otherwise Qt focuses the first sidebar button.
        self.grid.setFocus()

    # --- UI construction ---
    def _setup_ui(self) -> None:
        """Build the window layout and wire the signals of all child widgets.

        Sidebar on the left; stick banner, top bar, action bar and the page stack
        (grid, downloads, wheel) on the right.
        """
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        self.sidebar = Sidebar()
        self.sidebar.view_requested.connect(self._show_page)
        self.sidebar.downloads_requested.connect(lambda: self._show_page(DOWNLOADS))
        self.sidebar.random_requested.connect(self._do_random)
        self.sidebar.group_random_requested.connect(self._open_group_random)
        self.sidebar.stick_requested.connect(self._open_stick)
        self.sidebar.analysis_requested.connect(self._open_analysis)
        self.sidebar.sync_requested.connect(self._sync_folder)
        self.sidebar.plugin_requested.connect(self._start_plugin_import)
        self.sidebar.wheel_requested.connect(self._show_wheel)
        self.sidebar.config_requested.connect(self._switch_config)
        self.sidebar.theme_requested.connect(self._set_theme)
        self.sidebar.new_requested.connect(self._create_new)
        main_layout.addWidget(self.sidebar)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(24, 20, 24, 20)
        content_layout.setSpacing(12)

        self.stick_banner = StickBanner()
        self.stick_banner.setup_requested.connect(self._open_stick)
        content_layout.addWidget(self.stick_banner)
        self.notice = NoticeBar()
        content_layout.addWidget(self.notice)
        content_layout.addLayout(self._build_top_bar())
        self.action_bar = self._build_action_bar()
        content_layout.addWidget(self.action_bar)

        self.lbl_empty = QLabel("Keine Einträge gefunden.")
        self.lbl_empty.setObjectName("MutedLabel")
        self.lbl_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty.hide()
        content_layout.addWidget(self.lbl_empty)
        self.btn_reset_filter = button(
            "Filter zurücksetzen", "secondary", self._reset_filter
        )
        self.btn_reset_filter.hide()
        content_layout.addWidget(
            self.btn_reset_filter, alignment=Qt.AlignmentFlag.AlignHCenter
        )
        self.lbl_loading = LoadingLabel()
        content_layout.addWidget(self.lbl_loading)

        self.grid = CardGrid()
        self.grid.selection_changed.connect(self._update_action_bar)
        self.grid.open_requested.connect(self._open_detail)
        self.grid.loading_changed.connect(self._sync_loading)

        self.downloads_page = DownloadsPage()
        self.downloads_page.job_finished.connect(self._on_download_finished)
        self.downloads_page.queue_changed.connect(
            lambda: self.sidebar.set_downloads(
                self.downloads_page.open_count, self.downloads_page.has_jobs
            )
        )
        self.downloads_page.reveal_requested.connect(self._reveal_downloads)
        self.downloads_page.emptied.connect(self._leave_empty_downloads)

        self.wheel_page = WheelPage(
            self.theme.palette(), lambda: self._groups()
        )
        self.wheel_page.group_random_requested.connect(self._random_from_group)
        self.theme.theme_changed.connect(
            lambda _name: self.wheel_page.apply_theme(self.theme.palette())
        )

        self._side_pages = {DOWNLOADS: self.downloads_page, WHEEL: self.wheel_page}
        self.pages = QStackedWidget()
        self.pages.addWidget(self.grid)
        for page in self._side_pages.values():
            self.pages.addWidget(page)
        content_layout.addWidget(self.pages, 1)
        main_layout.addWidget(content, 1)
        QShortcut(QKeySequence("F1"), self).activated.connect(self._show_shortcuts)

    def _build_top_bar(self) -> QHBoxLayout:
        """Build the page title, search field, group filter and sort order."""
        top_bar = QHBoxLayout()
        top_bar.setSpacing(10)
        self.lbl_view_title = QLabel(PAGE_TITLES[MediaType.IMAGE])
        self.lbl_view_title.setObjectName("PageTitle")
        top_bar.addWidget(self.lbl_view_title)
        self.lbl_count = QLabel()
        self.lbl_count.setObjectName("MutedLabel")
        top_bar.addWidget(self.lbl_count)
        top_bar.addStretch()

        self.inp_search = QLineEdit()
        self.inp_search.setClearButtonEnabled(True)
        self.inp_search.setMinimumWidth(120)
        self.inp_search.setMaximumWidth(240)
        self.inp_search.setPlaceholderText("Suchen …")
        self.inp_search.setAccessibleName("Suchen")
        self.inp_search.textChanged.connect(self._schedule_search_refresh)
        self.inp_search.returnPressed.connect(self._flush_search)
        self.combo_group = QComboBox()
        self.combo_group.setMinimumWidth(110)
        self.combo_group.setAccessibleName("Gruppe")
        self.combo_group.currentTextChanged.connect(self.refresh_data)
        self.btn_import_groups = button("", "secondary", self.refresh_data)
        self.btn_import_groups.setProperty("toggle", True)
        self.btn_import_groups.setCheckable(True)
        self.btn_import_groups.setChecked(True)
        self.combo_sort = QComboBox()
        self.combo_sort.setMinimumWidth(110)
        self.combo_sort.setAccessibleName("Sortierung")
        for sort_key, sort_label in SORT_MODES:
            self.combo_sort.addItem(sort_label, sort_key)
        self.combo_sort.currentIndexChanged.connect(self.refresh_data)

        # Only meaningful for the grid; hidden on the downloads page.
        controls = (
            self.inp_search,
            self.combo_group,
            self.btn_import_groups,
            self.combo_sort,
        )
        for widget in controls:
            top_bar.addWidget(widget)
        self._library_controls = (self.lbl_count, *controls)
        return top_bar

    def _build_action_bar(self) -> QWidget:
        """Build the selection counter, select all/none and the batch action buttons."""
        bar = QWidget()
        bar.setObjectName("ActionBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)

        self.btn_sel_all = button(
            "Alle", "ghost", lambda: self.grid.select_all(), tooltip="Strg+A"
        )
        self.btn_sel_none = button(
            "Keine", "ghost", lambda: self.grid.clear_selection(), tooltip="Esc"
        )
        self.lbl_sel_count = QLabel()
        self.lbl_sel_count.setObjectName("SelectionCount")
        self.lbl_hint = QLabel(
            "Klick = öffnen · Strg+Klick = auswählen · F1 = Tastenkürzel"
        )
        self.lbl_hint.setObjectName("HintLabel")
        self.lbl_hint.setToolTip(
            "Strg+Klick oder ein Klick auf das Häkchen wählt aus oder ab · "
            "Umschalt+Klick wählt einen Bereich · "
            "Ziehen markiert mehrere Kacheln"
        )
        self.lbl_hint.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.btn_convert_mov = button(
            "In MP4 …", "secondary", self._batch_convert_mov,
            tooltip="Ausgewählte .mov-Videos in MP4 umwandeln",
        )
        self.btn_convert_mov.hide()
        self._batch_buttons = (
            button("Score …", "secondary", self._batch_score),
            button("Gruppe …", "secondary", self._batch_group),
            button("Löschen", "danger", self._batch_delete),
        )

        for widget in (
            self.btn_sel_all,
            self.btn_sel_none,
            self.lbl_sel_count,
        ):
            layout.addWidget(widget)
        layout.addWidget(self.lbl_hint, 1)
        layout.addStretch()
        layout.addWidget(self.btn_convert_mov)
        for widget in self._batch_buttons:
            layout.addWidget(widget)
        return bar

    # --- Pages ---
    def _show_page(self, page: MediaType | str) -> None:
        """Show the grid for a media type, or the DOWNLOADS or WHEEL page.

        Search, filters and the action bar are only shown for the grid. Switching
        pages clears the grid selection.
        """
        library_page = isinstance(page, MediaType)
        self.grid.reset_selection()
        self.sidebar.set_page(page)
        self.lbl_view_title.setText(PAGE_TITLES[page])
        for widget in self._library_controls:
            widget.setVisible(library_page)
        self.action_bar.setVisible(library_page)
        self.pages.setCurrentWidget(
            self.grid if library_page else self._side_pages[page]
        )
        if library_page:
            self.current_view = page
            self.refresh_data()
        else:
            self.lbl_empty.hide()
            self.btn_reset_filter.hide()
            self._sync_loading()

    def _open_analysis(self) -> None:
        """Show the prompt statistics of the active library."""
        dlg = AnalysisDialog(self, self.db)
        exec_closable(dlg)
        dlg.deleteLater()

    def _show_wheel(self) -> None:
        """Show the wheel of fortune page."""
        self._show_page(WHEEL)
        self.wheel_page.setFocus()

    def _on_grid_page(self) -> bool:
        """Return True while the card grid is the visible page."""
        return self.pages.currentWidget() is self.grid

    def _reveal_downloads(self) -> None:
        """Show the downloads page if a download still runs and the grid is shown."""
        if self._on_grid_page():
            self._show_page(DOWNLOADS)

    def _leave_empty_downloads(self) -> None:
        """Leave the download page once the last job is cleared."""
        if self.pages.currentWidget() is self.downloads_page:
            self._show_page(MediaType.IMAGE)

    def _sync_loading(self, *_args: object) -> None:
        """Show the preview spinner while the grid page loads previews."""
        self.lbl_loading.set_running(self.grid.is_loading and self._on_grid_page())

    def _groups(self) -> list[str]:
        """Return the groups to offer; import groups only while they are on."""
        groups = self.db.get_all_groups()
        if self.btn_import_groups.isChecked():
            return groups
        hidden = self.db.get_import_groups()
        return [group for group in groups if group not in hidden]

    def _update_import_button(self) -> None:
        """Show on the button whether import groups are listed, and how many exist."""
        count = len(self.db.get_import_groups())
        state = "an" if self.btn_import_groups.isChecked() else "aus"
        self.btn_import_groups.setText(f"Import-Gruppen: {state}")
        self.btn_import_groups.setEnabled(bool(count))
        self.btn_import_groups.setToolTip(
            f"{plural(count, 'Gruppe', 'Gruppen')} aus Importen ein- oder ausblenden. "
            "Die Einträge bleiben sichtbar, eigene Gruppen auch."
        )

    def refresh_data(self, *_args: object) -> None:
        """Rebuild the group filter and the cards of the current view.

        Keeps the chosen group when it still exists. Connected to every filter
        change, so it accepts and ignores signal arguments.
        """
        current_filter = self.combo_group.currentText()
        self._update_import_button()
        groups = [ALL_GROUPS, *self._groups(), SORTED_OUT]
        self.combo_group.blockSignals(True)
        self.combo_group.clear()
        self.combo_group.addItems(groups)
        if current_filter in groups:
            self.combo_group.setCurrentText(current_filter)
        self.combo_group.blockSignals(False)

        location = self._locate()
        self.grid.show_entries(
            library.visible_entries(
                self.db.get_by_type(self.current_view),
                self.combo_group.currentText(),
                self.inp_search.text(),
                self.combo_sort.currentData(),
            ),
            root=location.volume,
            scope=self.config.volume_uuid,
        )
        empty = not self.grid.cards and self._on_grid_page()
        entries = self.db.get_by_type(self.current_view)
        kept = sum(not entry.sorted_out for entry in entries)
        shown, group = len(self.grid.cards), self.combo_group.currentText()
        if group == SORTED_OUT:
            self.lbl_count.setText(f"{shown} aussortiert")
        elif shown == kept:
            self.lbl_count.setText(plural(kept, *TYPE_NAMES[self.current_view]))
        else:
            self.lbl_count.setText(f"{shown} von {kept}")
        filtered = bool(entries)
        self._all_sorted_out = filtered and not kept and group != SORTED_OUT
        self.btn_reset_filter.setText(
            "Aussortierte zeigen" if self._all_sorted_out else "Filter zurücksetzen"
        )
        self.lbl_empty.setText(
            "Hier ist alles aussortiert."
            if self._all_sorted_out
            else "Kein Eintrag passt zu Suche und Gruppe."
            if filtered
            else f"Noch keine {TYPE_NAMES[self.current_view][1]}. "
            "Mit „+ Neuer Eintrag“ (Strg+N) fügst du welche hinzu."
        )
        self.lbl_empty.setVisible(empty)
        self.btn_reset_filter.setVisible(empty and filtered)
        self._sync_loading()

    def _reset_filter(self) -> None:
        """Clear the search and show all entries, or the sorted-out ones if only
        those are left."""
        target = SORTED_OUT if self._all_sorted_out else ALL_GROUPS
        self.combo_group.setCurrentText(target)
        self.inp_search.clear()
        self.grid.setFocus()

    def _show_shortcuts(self) -> None:
        """Show the keyboard shortcuts."""
        rows = "".join(
            f"<tr style='white-space: pre'><td><b>{keys}</b>   </td><td>{text}</td></tr>"
            for keys, text in SHORTCUTS
        )
        QMessageBox.information(self, "Tastenkürzel", f"<table>{rows}</table>")

    def restore_view(self) -> None:
        """Restore the window size and sort order of the last session."""
        settings = QSettings(ORGANIZATION, APPLICATION)
        geometry = settings.value(GEOMETRY_KEY)
        if geometry:
            self.restoreGeometry(geometry)
        index = self.combo_sort.findData(settings.value(SORT_KEY))
        if index >= 0:
            self.combo_sort.setCurrentIndex(index)
        self.btn_import_groups.setChecked(
            settings.value(IMPORT_GROUPS_KEY, True, type=bool)
        )
        self._update_import_button()  # the first scan fills the grid

    def _save_view(self) -> None:
        """Remember the window size and sort order for the next start."""
        settings = QSettings(ORGANIZATION, APPLICATION)
        settings.setValue(GEOMETRY_KEY, self.saveGeometry())
        settings.setValue(SORT_KEY, self.combo_sort.currentData())
        settings.setValue(IMPORT_GROUPS_KEY, self.btn_import_groups.isChecked())

    def _update_action_bar(self) -> None:
        """Show the counter and batch buttons for a selection, else the mouse hint."""
        count = len(self.grid.selected)
        self.lbl_sel_count.setText(f"{count} ausgewählt")
        self.lbl_sel_count.setVisible(count > 0)
        for btn in (*self._batch_buttons, self.btn_sel_none):
            btn.setVisible(count > 0)
        self.btn_sel_all.setEnabled(bool(self.grid.cards))
        self.lbl_hint.setVisible(count == 0)
        has_mov = any(video_convert.is_mov_entry(e) for e in self.grid.selected)
        self.btn_convert_mov.setVisible(has_mov)
        self.btn_convert_mov.setEnabled(has_mov)

    # --- Configs and volumes ---
    def _load_config(self, db_path: str) -> None:
        """Make the config with ``db_path`` active, reusing its open database.

        Configs are reloaded from disk; a database opened for the first time is
        loaded and load errors are reported once after the event loop runs.
        """
        self.configs = load_configs()[0]
        self.config = next(
            (config for config in self.configs if config.db_path == db_path),
            self.configs[0],
        )
        if migrate_settings(self.plugins, self.configs):
            try:
                save_configs(self.configs, self.config.db_path)
            except OSError:
                logger.warning("Migrated plugin settings not saved")
        db = self._databases.get(self.config.db_path)
        if db is None:
            db = MediaDatabase(self.config.db_path)
            db.load()
            self._databases[self.config.db_path] = db
            QTimer.singleShot(0, lambda: self._report_load_error(db))
        self.db = db
        self._location = locate(self.config)

    def _activate_config(self, db_path: str) -> None:
        """Switch to another config and reset all per-library state.

        Abandons a running plugin fetch for the old library, clears previews,
        random history, ignored sync files and the search, then scans the folder
        and shows the page that has entries.
        """
        previous = self.db
        if db_path != self.config.db_path:
            self._sync_phone(self._locate())
        self._load_config(db_path)
        if self.db is not previous:
            # Posts fetched for the old library must not land in the new one.
            self.plugin_import.abandon()
        self.grid.forget_all()
        self.recent_picks = []
        self.notice.hide()  # its action belongs to the old library
        self.folder_sync.reset()
        self.inp_search.blockSignals(True)
        self.inp_search.clear()
        self.inp_search.blockSignals(False)
        self._apply_config_ui()
        self.auto_scan_folder()

    def _apply_config_ui(self) -> None:
        """Fit the controls to the config and open a page that has entries.

        Shows the videos page only when the library has videos but no images.
        """
        ai = self.config.is_ai
        self.sidebar.set_mode(ai, self.config.has_folder)
        self.sidebar.set_last_sync(self.config.folder_last_sync)
        self.inp_search.setToolTip(
            f"Sucht in Titel, Beschreibung, Gruppe{' und Prompt' if ai else ''} (Strg+F)"
        )
        has_images = bool(self.db.get_by_type(MediaType.IMAGE))
        has_videos = bool(self.db.get_by_type(MediaType.VIDEO))
        self._show_page(
            MediaType.VIDEO if has_videos and not has_images else MediaType.IMAGE
        )
        self._check_volumes()

    def _report_load_error(self, database: MediaDatabase) -> None:
        """Tell the user once that a database failed to load and where its backup is."""
        if not database.load_error:
            return
        lines = [
            f"Die Mediathek „{database.filepath}“ konnte nicht geladen werden:",
            database.load_error,
        ]
        if database.backup_path:
            lines.append(f"Eine Sicherung liegt unter {database.backup_path}.")
        if database.read_only:
            lines.append(
                "Änderungen werden nicht gespeichert, bis die Datei lesbar ist."
            )
        QMessageBox.warning(self, "Mediathek nicht geladen", "\n\n".join(lines))
        database.load_error = ""

    def _report_corrupt_configs(self) -> None:
        """Warn once when configs.json could not be read at startup."""
        QMessageBox.warning(
            self,
            "Konfiguration beschädigt",
            "Die Konfigurationsdatei konnte nicht gelesen werden und wurde "
            "auf die Standard-Mediathek zurückgesetzt.\n\n"
            "Vor dem Überschreiben wird automatisch eine Sicherungskopie "
            "(configs.json.corrupt.*) angelegt.",
        )

    def _save_db(self) -> bool:
        """Persist the active database; warn and return False on OS errors."""
        try:
            self.db.save()
        except OSError as exc:
            logger.warning(
                "Could not save database %s", self.db.filepath, exc_info=True
            )
            QMessageBox.warning(
                self,
                "Speichern fehlgeschlagen",
                f"Die Mediathek konnte nicht gespeichert werden:\n{exc}",
            )
            return False
        return True

    def _require_writable(self) -> bool:
        """Warn and return False when the active database is read-only."""
        if getattr(self.db, "read_only", False):
            QMessageBox.warning(
                self,
                "Mediathek schreibgeschützt",
                "Die Mediathek ist schreibgeschützt, weil die Datenbankdatei "
                "nicht gelesen werden konnte. Änderungen sind gesperrt.",
            )
            return False
        return True

    def _locate(self) -> LibraryRoot:
        """Resolve where the active config's media lives right now."""
        return locate(self.config)

    def _check_volumes(self) -> None:
        """Keep location, window title, sidebar and stick banner in sync.

        Runs every 4 s. When the config's stick was plugged in or pulled, failed
        previews are retried, the folder is scanned and the grid refreshed. Also
        offers unassigned vault sticks in the banner.
        """
        location = self._locate()
        changed = location.volume != self._location.volume
        self._location = location

        suffix = " · KI" if self.config.is_ai else ""
        if self.config.volume_uuid and not location.available:
            suffix += " · ↯ Stick nicht verbunden"
        self.setWindowTitle(f"MediaVault – {self.config.name}{suffix}")
        self.sidebar.set_stick_status(
            f"↯ {self.config.volume_label or 'Stick'} · "
            f"{'verbunden' if location.available else 'nicht verbunden'}"
            if self.config.volume_uuid
            else "Kein Stick zugeordnet"
        )
        used = {config.volume_uuid for config in self.configs if config.volume_uuid}
        self.stick_banner.offer(
            [(root, info) for root, info in volumes.vaults() if info.uuid not in used]
        )
        if changed:
            # Previews missed while unplugged must be retried, and files added
            # on another machine picked up.
            self.grid.forget_missing()
            self.auto_scan_folder()

    def _library_ready(self) -> bool:
        """Return False and warn when the config's stick is not connected."""
        if self.config.volume_uuid and not self._locate().available:
            QMessageBox.warning(
                self,
                "Mediathek nicht verbunden",
                "Der Stick mit dieser Mediathek ist nicht verbunden.",
            )
            return False
        return True

    def _sync_folder(self) -> None:
        """Sync the config folder on request.

        AI configs show the found files and import after confirmation; other
        configs run the same scan as at start (e.g. for files uploaded from
        the phone) and report how many files were added.
        """
        if not self._require_writable():
            return
        self._cloud_plan = None
        remote, folder = self.config.cloud_sync, self._locate().folder
        if remote and folder:
            run_with_progress(
                self,
                "Prüfe Änderungen in der Cloud …",
                cloud_sync.preview,
                lambda worker: self._confirm_cloud_sync(worker, remote, folder),
                remote=remote,
                folder=folder,
            )
        else:
            self._scan_folder()

    def _confirm_cloud_sync(self, worker: Worker, remote: str, folder: str) -> None:
        """Show what the cloud sync would change and run it after confirmation."""
        title = "Ordner synchronisieren"
        if worker.error is not None:
            QMessageBox.warning(
                self, title, f"Cloud-Abgleich fehlgeschlagen:\n{worker.error}"
            )
            return
        plan: cloud_sync.Preview = worker.result
        if plan.empty:
            self._scan_folder()
            return
        box = QMessageBox(self)
        box.setWindowTitle(title)
        copies = plural(plan.copies, "Datei", "Dateien")
        deletes = plural(plan.deletes, "Datei", "Dateien")
        box.setText(
            f"{copies} übertragen und {deletes} löschen?"
            if plan.deletes
            else f"{copies} übertragen?"
        )
        if plan.deletes:
            # rclone syncs both ways: a file deleted on one side goes on the other.
            box.setInformativeText(
                "Gelöscht wird, was auf der anderen Seite schon fehlt: am PC "
                "gelöschte Dateien in der Cloud, in der Cloud gelöschte am PC. "
                "Die Namen stehen unter „Details“."
            )
        # Deletions first, so they are never among the cut ones.
        names = sorted(plan.names, key=lambda name: not name.startswith("löschen"))
        shown = names[:30]
        more = len(plan.names) - len(shown)
        box.setDetailedText(
            "\n".join(shown) + (f"\n… und {more} weitere" if more else "")
        )
        start = box.addButton("Abgleichen", QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Cancel))
        box.exec()
        if box.clickedButton() is not start:
            return
        self._cloud_plan = plan
        run_with_progress(
            self,
            "Gleiche Ordner mit der Cloud ab …",
            cloud_sync.bisync,
            self._after_cloud_sync,
            report=True,
            remote=remote,
            folder=folder,
        )

    def _after_cloud_sync(self, worker: Worker) -> None:
        """Scan the folder once the cloud sync is through; report a failure."""
        if worker.error is not None:
            self._cloud_plan = None
            QMessageBox.warning(
                self,
                "Ordner synchronisieren",
                f"Cloud-Abgleich fehlgeschlagen:\n{worker.error}",
            )
            return
        self._scan_folder()

    def _scan_folder(self) -> None:
        """Index new files of the folder, the second half of the folder sync."""
        if self.config.is_ai:
            self.folder_sync.start(self.db, self.config.mode, self._locate())
        elif not self._locate().available:
            QMessageBox.warning(
                self, "Ordner synchronisieren", "Der Ordner ist nicht erreichbar."
            )
        else:
            self.auto_scan_folder(report=True)

    def auto_scan_folder(self, report: bool = False) -> None:
        """Index new files of the config folder in the background, except in AI mode.

        Hashing thousands of new files on a stick or an rclone mount takes
        minutes, so the scan runs in a worker behind a busy dialog. AI mode
        extracts metadata from every file, so it only syncs when the user asks
        for it. An unplugged volume simply yields no new entries: the database
        already holds the references from the first run. The worker also
        exports the video previews for the phone; afterwards the data is
        exchanged with the phone viewer (:mod:`mediavault.phone`) and the grid
        refreshed; callers must not refresh before, because the grid would
        read the database while the worker writes to it. The user can cancel;
        files indexed until then stay.

        Args:
            report: Show a summary afterwards and record the sync time, for the
                sync button.
        """
        scanning = getattr(self, "_scanning_dbs", None)
        if scanning is None:
            scanning = set()
            self._scanning_dbs = scanning
        if self.db in scanning:
            return
        location = self._locate()
        if not location.available:
            self._sync_phone(location)
            self.refresh_data()
            return
        db, mode, scan = self.db, self.config.mode, not self.config.is_ai
        scope = self.config.volume_uuid
        # Folders of the other libraries: the duplicate cleanup must not touch them.
        others = [
            folder
            for config in getattr(self, "configs", ())
            if config is not self.config and (folder := locate(config).folder)
        ]

        def work(
            report: Callable[[int, str], None], cancelled: Callable[[], bool]
        ) -> ImportResult:
            """Scan the folder, then export the video previews for the phone."""

            def progress(number: int, total: int) -> None:
                """Show "1.200 von 5.000" under the message."""
                text = f"{number:,} von {total:,} Dateien".replace(",", ".")
                report(100 * (number - 1) // total, text)

            def thumb(entry: MediaItem) -> str:
                """Build a missing preview; after a cancel only use finished ones."""
                if not cancelled():
                    return thumbnail_file(entry, location.volume, scope)
                path = cache_path(entry, scope)
                return path if path and os.path.isfile(path) else ""

            if scan:
                result = library.scan(
                    db,
                    mode,
                    location,
                    exclude=others,
                    remove=_move_to_trash,
                    progress=progress,
                    cancelled=cancelled,
                )
            else:  # AI configs only import on request
                result = ImportResult(missing=len(library.find_vanished(db, location)))
            phone.export_thumbs(db, location, thumb)
            return result

        scanning.add(db)
        try:
            run_with_progress(
                self,
                "Durchsuche Ordner nach neuen Dateien …",
                work,
                lambda worker: self._on_auto_scanned(worker, db, location, report),
                report=True,
                cancellable=True,
            )
        except Exception:
            scanning.discard(db)
            raise

    def _on_auto_scanned(
        self,
        worker: Worker,
        db: MediaDatabase,
        location: LibraryRoot,
        report: bool = False,
    ) -> None:
        """Sync the phone and refresh the grid once the background scan is done."""
        scanning = getattr(self, "_scanning_dbs", None)
        if scanning is not None:
            scanning.discard(db)
        if worker.error is not None:
            logger.warning("Folder scan failed", exc_info=worker.error)
        if db is not self.db:
            return
        from_phone = self._sync_phone(location)
        self.refresh_data()
        self._show_scan_notice(worker, report)
        if not report:
            return
        if worker.error is None and self.config.cloud_sync:
            # The scan and the phone export changed files after the cloud sync.
            run_with_progress(
                self,
                "Gleiche Handy-Daten mit der Cloud ab …",
                cloud_sync.push_app_data,
                lambda push: self._report_sync(worker, push.error, from_phone),
                remote=self.config.cloud_sync,
                folder=location.folder,
            )
            return
        self._report_sync(worker, from_phone=from_phone)

    def _show_scan_notice(self, worker: Worker, report: bool) -> None:
        """Tell above the grid what the scan did or could not do.

        Args:
            worker: The finished scan.
            report: True when a message box follows that names errors and cleaned
                files; then only missing files are offered here.
        """
        if worker.error is not None:
            if not report:
                self.notice.show_notice(
                    "Der Ordner konnte nicht durchsucht werden. "
                    f"Technischer Grund: {worker.error}",
                    "Erneut versuchen",
                    self.auto_scan_folder,
                )
            return
        result: ImportResult = worker.result
        parts = []
        if result.cleaned and not report:
            copies = plural(result.cleaned, "doppelte Datei", "doppelte Dateien")
            parts.append(f"{copies} in den Papierkorb verschoben.")
        if result.missing:
            files = plural(result.missing, "Datei fehlt", "Dateien fehlen")
            parts.append(f"{files} im Ordner. Einträge und Scores bleiben erhalten.")
        if result.missing:
            self.notice.show_notice(
                " ".join(parts), "Einträge entfernen …", self._remove_missing
            )
        elif parts:
            self.notice.show_notice(" ".join(parts))

    def _remove_missing(self) -> None:
        """Remove the entries without a file after confirmation."""
        if not self._require_writable() or not self._library_ready():
            return
        answer = QMessageBox.question(
            self,
            "Einträge ohne Datei entfernen",
            "Alle Einträge entfernen, deren Datei im Ordner fehlt?\n\n"
            "Ihre Scores und Gruppen gehen dabei verloren.",
            defaultButton=QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        db = self.db
        run_with_progress(
            self,
            "Entferne Einträge ohne Datei …",
            library.drop_vanished,
            lambda worker: self._on_missing_removed(worker, db),
            db=db,
            location=self._locate(),
        )

    def _on_missing_removed(self, worker: Worker, db: MediaDatabase) -> None:
        """Refresh the grid and say how many entries were removed."""
        if worker.error is not None:
            QMessageBox.warning(
                self,
                "Speichern fehlgeschlagen",
                f"Die Einträge konnten nicht entfernt werden:\n{worker.error}",
            )
            return
        if db is self.db:
            self.refresh_data()
            removed = plural(worker.result, "Eintrag", "Einträge")
            self.notice.show_notice(f"{removed} entfernt.")

    def _report_sync(
        self,
        worker: Worker,
        cloud_error: Exception | None = None,
        from_phone: Counter[str] | None = None,
    ) -> None:
        """Show the result of a folder sync and record its time.

        Args:
            worker: The finished folder scan.
            cloud_error: Why the phone data could not be synced afterwards.
            from_phone: Applied phone events by kind.
        """
        plan, self._cloud_plan = getattr(self, "_cloud_plan", None), None
        title = "Ordner synchronisieren"
        if worker.error is not None:
            QMessageBox.warning(self, title, f"Fehler beim Durchsuchen: {worker.error}")
            return
        result: ImportResult = worker.result
        counts = _sync_summary(result, plan, from_phone or Counter())
        if cloud_error is not None:
            QMessageBox.warning(
                self,
                title,
                "Der Ordner ist durchsucht, aber der Abgleich mit der Cloud ist "
                f"fehlgeschlagen.\n\n{counts or 'Keine Änderungen im Ordner.'}\n\nTechnischer Grund: {cloud_error}",
            )
            return
        if result.cancelled:
            QMessageBox.information(self, title, f"Abgebrochen. Bisher:\n\n{counts or 'keine Änderungen'}")
            return
        self._on_folder_synced(False)
        QMessageBox.information(
            self, title, counts or "Alles ist schon auf dem neuesten Stand."
        )

    def _sync_phone(self, location: LibraryRoot) -> Counter[str]:
        """Import the phone's changes and refresh its export; count them by kind."""
        counts: Counter[str] = Counter()
        if not self.db.read_only:
            scope = self.config.volume_uuid
            phone.export_thumbs(
                self.db,
                location,
                lambda e: (
                    p if (p := cache_path(e, scope)) and os.path.isfile(p) else ""
                ),
            )
        phone.sync(self.db, location, self.theme.name, load_wheel_configs(), counts)
        return counts

    def _on_folder_synced(self, added: bool) -> None:
        """Record the time of a completed folder sync and show new entries."""
        self.config.folder_last_sync = (
            datetime.now().astimezone().strftime("%d.%m.%Y %H:%M")
        )
        try:
            save_configs(self.configs, self.config.db_path)
        except OSError as exc:
            logger.warning("Could not save sync timestamp", exc_info=True)
            QMessageBox.warning(
                self,
                "Speichern fehlgeschlagen",
                f"Die Konfiguration konnte nicht gespeichert werden:\n{exc}",
            )
        self.sidebar.set_last_sync(self.config.folder_last_sync)
        if added:
            self.refresh_data()

    def _open_stick(self) -> None:
        """Open the stick dialog and activate the config it produced.

        When the active config was moved onto a stick, its stored paths are made
        relative to the stick first.
        """
        if not self._save_db():
            return
        dlg = StickDialog(self, self.configs, self.config)
        accepted = dlg.exec()
        dlg.deleteLater()
        if accepted and dlg.target_db_path:
            if dlg.migrate_root:
                database = self._databases.get(dlg.target_db_path)
                if database is not None:
                    try:
                        database.relativize(dlg.migrate_root)
                    except OSError as exc:
                        logger.warning(
                            "Could not save relativized paths", exc_info=True
                        )
                        QMessageBox.warning(
                            self,
                            "Speichern fehlgeschlagen",
                            f"Die Stick-Pfade konnten nicht gespeichert werden:\n{exc}",
                        )
            self._activate_config(dlg.target_db_path)

    def _switch_config(self) -> None:
        """Save the current database and open the config dialog; activate its choice.

        When configs were edited or deleted, the current config is reloaded even
        if the dialog was cancelled.
        """
        if not self._save_db():
            return
        dlg = ConfigDialog(self, self.configs, self.config.db_path)
        accepted = dlg.exec()
        dlg.deleteLater()
        if dlg.changed and not (accepted and dlg.selected_config is not None):
            # A stale list would bring deleted configs back on the next save.
            self._activate_config(self.config.db_path)
        if not accepted:
            return
        if dlg.wants_stick_setup:
            self._open_stick()
        elif dlg.selected_config is not None:
            self._activate_config(dlg.selected_config.db_path)

    def _set_theme(self, name: str) -> None:
        """Switch to a theme at runtime."""
        self.theme.apply(QApplication.instance(), name)
        self.sidebar.set_theme(self.theme.name, self.theme.next_name)

    # --- Import plugins ---
    def _start_plugin_import(self, key: str) -> None:
        """Start a plugin import into the active library, if its stick is connected."""
        if not self._require_writable():
            return
        plugin = self.plugins.get(key)
        if plugin is not None and self._library_ready():
            self.plugin_import.start(
                key, plugin, self.config, self.configs, self.db, self._locate()
            )

    def _on_download_finished(self, job: DownloadJob) -> None:
        """Hand the plugin state back after a clean run and refresh the grid.

        The grid only refreshes when the job imported into the active library.
        """
        apply_imported(job, self.plugins, self.configs, self.config.db_path)
        if job.imported and job.db is self.db:
            self.refresh_data()

    # --- Window events ---
    def closeEvent(self, event: QCloseEvent) -> None:
        """Keep the window open while background work could lose data.

        Refuses to close during a download, post fetch, scan or conversion, and
        when the preview worker does not finish within 3 s (a broken video can
        block OpenCV).
        """
        if (
            self.downloads_page.is_busy
            or self.plugin_import.is_busy
            or has_active_workers(self)
        ):
            QMessageBox.information(
                self,
                "Vorgang läuft",
                "Ein Hintergrundvorgang (Download, Scan oder Umwandlung) läuft "
                "noch. Bitte warte, bis er fertig ist, damit keine Datei halb "
                "geschrieben wird. Downloads kannst du auf der Seite „Downloads“ "
                "abbrechen.",
            )
            event.ignore()
            return
        # A broken video can block OpenCV, so never wait for previews forever.
        if not self.grid.wait_for_previews(3000):
            QMessageBox.information(
                self,
                "Vorschauen werden geladen",
                "Die Vorschaubilder werden noch geladen. Bitte schließe das "
                "Fenster gleich noch einmal.",
            )
            event.ignore()
            return
        self._sync_phone(self._locate())
        self._save_view()
        super().closeEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        """Cancel an active rubber-band selection when the window deactivates."""
        if event.type() == QEvent.Type.WindowDeactivate:
            self.grid.cancel_drag()
        super().changeEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Handle grid shortcuts: Ctrl+A, Ctrl+F, Esc and Delete.

        In the search field, Esc clears the text first and then, like Down, moves
        on to the cards.

        Only active while the grid page is shown, so they never act on hidden
        cards behind another page; Ctrl+F switches to it.
        """
        if event.matches(QKeySequence.StandardKey.Find) and not self._on_grid_page():
            self._show_page(self.current_view)
        # Grid shortcuts must not act on hidden cards behind another page.
        if not self._on_grid_page():
            super().keyPressEvent(event)
            return
        if event.matches(QKeySequence.StandardKey.SelectAll):
            self.grid.select_all()
        elif event.matches(QKeySequence.StandardKey.Find):
            self.inp_search.setFocus()
            self.inp_search.selectAll()
        elif self.focusWidget() is self.inp_search and event.key() in (
            Qt.Key.Key_Escape,
            Qt.Key.Key_Down,
        ):
            if event.key() == Qt.Key.Key_Escape and self.inp_search.text():
                self.inp_search.clear()
            else:
                self.grid.setFocus()
        elif event.key() == Qt.Key.Key_Escape:
            self.grid.escape()
        elif event.key() == Qt.Key.Key_Delete and self.grid.selected:
            self._batch_delete()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def _schedule_search_refresh(self, _text: str | None = None) -> None:
        """Debounce the grid rebuild by 200 ms while the user types."""
        if self.inp_search.text():
            self._search_timer.start()
        else:
            self._flush_search()

    def _flush_search(self) -> None:
        """Refresh the search immediately (Enter or cleared field)."""
        self._search_timer.stop()
        self.refresh_data()

    # --- Entries ---
    def _open_detail(
        self,
        entry: MediaItem,
        redraw: Callable[[], MediaItem | None] | None = None,
    ) -> None:
        """Open the detail dialog and remember the entry as a recent pick.

        Opens the edit dialog afterwards when the user asked for it. After browsing
        in the dialog, the grid continues at the entry shown last.

        Args:
            entry: Entry to show first.
            redraw: Draws another random entry for the dialog's "Nochmal" button.
        """

        def remember(pick: MediaItem) -> None:
            """Keep ``pick`` out of the next random picks."""
            others = [e for e in self.recent_picks if e is not pick]
            self.recent_picks = [*others, pick][-RECENT_PICKS:]

        def draw() -> MediaItem | None:
            """Draw the next entry and remember it."""
            pick = redraw()
            if pick is not None:
                remember(pick)
            return pick

        remember(entry)
        dlg = DetailDialog(
            self,
            entry,
            self.db,
            self.grid.pixmap,
            root=self._locate().volume,
            preview_file=lambda shown: cache_path(shown, self.config.volume_uuid),
            entries=self.grid.entries,
            redraw=draw if redraw is not None else None,
        )
        exec_closable(dlg)  # a click next to the dialog closes it
        dlg.deleteLater()
        if dlg.edit_requested:
            self._open_edit(dlg.entry)
        # Also after a cancelled edit: a rating may have changed the card.
        self.refresh_data()
        if dlg.entry is not entry:
            self.grid.set_current(dlg.entry)

    def _open_edit(self, entry: MediaItem) -> None:
        """Open the edit dialog; on save, persist, drop the old preview and refresh."""
        if not self._require_writable():
            return
        dlg = EditDialog(
            self, self.db, entry.entry_type, entry, root=self._locate().volume
        )
        accepted = dlg.exec()
        dlg.deleteLater()
        if accepted:
            self._save_db()
            self.grid.forget([entry])
            self.refresh_data()

    def _create_new(self) -> None:
        """Let the user add files; AI configs only take images.

        Otherwise a menu at the button asks for the media type first.
        """
        if not self._require_writable():
            return
        if self.config.is_ai:
            self._add_files(MediaType.IMAGE)
            return
        menu = QMenu(self)
        actions = {
            menu.addAction(f"{TYPE_NAMES[media_type][1]} …"): media_type
            for media_type in MediaType
        }
        menu.setActiveAction(next(iter(actions)))
        btn = self.sidebar.btn_new
        menu.setMinimumWidth(btn.width())
        top = btn.mapToGlobal(btn.rect().topLeft())
        chosen = menu.exec(top - QPoint(0, menu.sizeHint().height()))
        menu.deleteLater()
        if chosen is not None:
            self._add_files(actions[chosen])

    def _add_files(self, media_type: MediaType) -> None:
        """Pick files; one file opens the form, several are imported directly."""
        paths, _ = file_dialogs.pick_files(
            self,
            f"{TYPE_NAMES[media_type][1]} hinzufügen",
            library.file_filter(media_type),
        )
        if not paths or not self._library_ready():
            return
        if len(paths) == 1:
            self._create_single(media_type, paths[0])
        else:
            self._batch_import(media_type, paths)

    def _create_single(self, media_type: MediaType, path: str) -> None:
        """Check a file, copy it into the library and edit the new entry.

        AI configs require AI metadata; duplicates are rejected. The file is only
        copied once every check passed, and the copy is removed again if the user
        cancels the edit dialog.
        """
        meta: dict[str, Any] = {}
        if self.config.is_ai:
            meta = extract_ai_metadata(path) or {}
            if not meta:
                QMessageBox.warning(
                    self,
                    "Kein KI-Bild",
                    "In dieser Datei wurden keine KI-Metadaten gefunden.",
                )
                return
        db, location = self.db, self._locate()

        def work() -> str | None:
            """Check for a duplicate, then copy; an empty string means duplicate."""
            if find_duplicate(db, path, media_type, meta, root=location.volume):
                return ""
            # Only copy once every check passed; undone if the user backs out.
            return _copy_into_library(path, location.folder)

        run_with_progress(
            self,
            "Kopiere Datei …",
            work,
            lambda worker: self._edit_new_entry(
                worker, db, media_type, path, meta, location
            ),
        )

    def _edit_new_entry(
        self,
        worker: Worker,
        db: MediaDatabase,
        media_type: MediaType,
        path: str,
        meta: dict[str, Any],
        location: LibraryRoot,
    ) -> None:
        """Let the user complete the entry for a checked and copied file."""
        stored = worker.result
        if stored == "":
            QMessageBox.information(
                self, "Bereits vorhanden", "Dieses Medium ist bereits in der Sammlung."
            )
            return
        if stored is None:
            if worker.error is not None:
                logger.warning("Import failed: %s", path, exc_info=worker.error)
            QMessageBox.warning(
                self,
                "Kopieren fehlgeschlagen",
                "Die Datei konnte nicht in den Ordner der Mediathek kopiert werden.",
            )
            return

        dlg = EditDialog(self, db, media_type, ai_meta=meta, root=location.volume)
        field = dlg.inp_img if media_type == MediaType.IMAGE else dlg.inp_video
        field.setText(stored)
        accepted = dlg.exec()
        dlg.deleteLater()
        if accepted:
            self.refresh_data()
        elif stored != path:
            try:
                os.remove(stored)
            except OSError:
                logger.warning("Could not remove copy: %s", stored, exc_info=True)

    def _batch_import(self, media_type: MediaType, paths: list[str]) -> None:
        """Import several files as entries in the background, skipping duplicates.

        New entries get the group selected in the filter and are copied into the
        config folder. A summary is shown when files were skipped.
        """
        group = self.combo_group.currentText()
        db, location = self.db, self._locate()
        run_with_progress(
            self,
            f"Importiere {plural(len(paths), 'Datei', 'Dateien')} …",
            import_paths,
            lambda worker: self._on_batch_imported(worker, db),
            db=db,
            paths=paths,
            type_str=media_type,
            group="" if group in (ALL_GROUPS, SORTED_OUT) else group,
            mode=self.config.mode,
            root=location.volume,
            transfer=partial(_copy_into_library, folder=location.folder),
        )

    def _on_batch_imported(self, worker: Worker, db: MediaDatabase) -> None:
        """Refresh the grid and report what a batch import skipped or why it failed."""
        if worker.error is not None:
            logger.warning("Batch import failed", exc_info=worker.error)
            QMessageBox.warning(
                self,
                "Speichern fehlgeschlagen",
                f"Der Import konnte nicht gespeichert werden:\n{worker.error}",
            )
            return
        result: ImportResult = worker.result
        if result.added and db is self.db:
            self.refresh_data()
        if result.duplicates or result.skipped_no_ai or result.failed:
            skipped = []
            if result.duplicates:
                skipped.append(plural(result.duplicates, "Duplikat", "Duplikate"))
            if result.failed:
                skipped.append(f"{result.failed} nicht kopierbar")
            if result.skipped_no_ai:
                skipped.append(f"{result.skipped_no_ai} ohne KI-Metadaten")
            QMessageBox.information(
                self,
                "Import",
                f"{result.added} importiert.\nÜbersprungen: {', '.join(skipped)}.",
            )

    def _batch_delete(self) -> None:
        """Delete the selected entries after confirmation, with or without files.

        Files go to the system trash (in a MEGA folder the MEGA app then removes
        them in the cloud and on the phone). An entry whose file cannot be
        trashed stays, or the next scan would import the file again.
        """
        if not self._require_writable():
            return
        doomed = set(self.grid.selected)
        box = QMessageBox(self)
        box.setWindowTitle("Löschen")
        count = len(doomed)
        box.setText("Eintrag löschen?" if count == 1 else f"{count} Einträge löschen?")
        info = "„Dateien löschen“ verschiebt die Dateien in den Papierkorb."
        if self.config.has_folder:
            info += (
                "\n\n„Nur aus MediaVault entfernen“ löscht Score und Gruppe. Dateien im "
                "Ordner der Mediathek kommen beim nächsten Scan als neue Einträge "
                "zurück."
            )
        box.setInformativeText(info)
        btn_files = box.addButton(
            "Dateien löschen", QMessageBox.ButtonRole.DestructiveRole
        )
        btn_entries = box.addButton(
            "Nur aus MediaVault entfernen", QMessageBox.ButtonRole.AcceptRole
        )
        box.setDefaultButton(
            box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
        )
        box.exec()
        if box.clickedButton() is btn_files:
            if not self._library_ready():
                return
            location = self._locate()
            # A cover or file that another entry still uses stays on disk.
            in_use = library.paths_in_use(self.db, doomed, location)
            kept = set()
            for entry in doomed:
                for path in library.entry_files(entry, location):
                    if volumes.path_key(path, location.volume) in in_use:
                        continue
                    if not QFile.moveToTrash(path)[0]:
                        logger.warning("Could not move to trash: %s", path)
                        kept.add(entry)
                        break
            doomed -= kept
            if kept:
                QMessageBox.warning(
                    self,
                    "Löschen",
                    "Nicht in den Papierkorb verschoben: "
                    f"{plural(len(kept), 'Datei', 'Dateien')}. Die Einträge bleiben.",
                )
        elif box.clickedButton() is not btn_entries:
            return
        self.grid.forget(doomed)
        try:
            self.db.delete_multiple(doomed)
        except OSError as exc:
            logger.warning("Could not delete entries from database", exc_info=True)
            QMessageBox.warning(
                self,
                "Speichern fehlgeschlagen",
                f"Die Einträge konnten nicht gespeichert werden:\n{exc}",
            )
            self.refresh_data()
            return
        self.recent_picks = [
            entry for entry in self.recent_picks if entry not in doomed
        ]
        self._finish_batch()

    def _batch_score(self) -> None:
        """Set the score of all selected entries to a value the user enters."""
        if not self._require_writable():
            return
        score, ok = QInputDialog.getInt(
            self, "Score", "Neuer Score (1-100):", 50, 1, 100
        )
        if ok:
            self._set_for_selection("score", score, f"Score {score} gesetzt")

    def _batch_group(self) -> None:
        """Assign an existing or newly typed group to all selected entries."""
        if not self._require_writable():
            return
        group, ok = QInputDialog.getItem(
            self,
            "Gruppe",
            "Neue Gruppe (oder neuen Namen tippen):",
            ["", *self._groups()],
            0,
            True,
        )
        if ok:
            name = group.strip()
            done = f"Gruppe „{name}“ gesetzt" if name else "Gruppe entfernt"
            self._set_for_selection("group", name, done)

    def _set_for_selection(self, field: str, value: int | str, done: str) -> None:
        """Set ``score`` or ``group`` of the selected entries and offer the undo."""
        old = [(entry, getattr(entry, field)) for entry in self.grid.selected]
        for entry, _prev in old:
            setattr(entry, field, value)
        if not self._save_db():
            for entry, prev in old:
                setattr(entry, field, prev)
            return
        self._finish_batch()

        def undo() -> None:
            """Restore the old values, except where they changed again since."""
            for entry, prev in old:
                if getattr(entry, field) == value:
                    setattr(entry, field, prev)
            self._save_db()
            self.refresh_data()

        entries = plural(len(old), "Eintrag", "Einträge")
        self.notice.show_notice(f"{entries}: {done}.", "Rückgängig", undo)

    def _batch_convert_mov(self) -> None:
        """Convert selected .mov videos to fast-start .mp4, keeping all metadata."""
        if not self._require_writable() or not self._library_ready():
            return
        ffmpeg = video_convert.find_ffmpeg()
        if not ffmpeg:
            QMessageBox.information(
                self,
                "In MP4 umwandeln",
                "ffmpeg wurde nicht gefunden.\n\n"
                "Installiere ffmpeg (Windows: „winget install Gyan.FFmpeg“, "
                "Linux: „sudo apt install ffmpeg“) und starte MediaVault neu.",
            )
            return
        movs = [e for e in self.grid.selected if video_convert.is_mov_entry(e)]
        if not movs:
            return
        box = QMessageBox(self)
        box.setWindowTitle("In MP4 umwandeln")
        box.setText(
            f"{plural(len(movs), '.mov-Video', '.mov-Videos')} in MP4 umwandeln?"
        )
        box.setInformativeText(
            "Scores, Gruppen und Ansichten bleiben erhalten. Die alten .mov-Dateien "
            "wandern in den Papierkorb.\n\n"
            "• Schnell (verlustfrei): ~1 s pro Video, volle Qualität, faststart-MP4.\n"
            "• Komprimiert (H.264): kleiner und flüssiger bei 2× auf dem Handy."
        )
        btn_fast = box.addButton(
            "Schnell (verlustfrei)", QMessageBox.ButtonRole.AcceptRole
        )
        btn_reencode = box.addButton(
            "Komprimiert (H.264)", QMessageBox.ButtonRole.ActionRole
        )
        box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked not in (btn_fast, btn_reencode):
            return
        reencode = clicked is btn_reencode
        db, location, scope = self.db, self._locate(), self.config.volume_uuid

        def work() -> video_convert.ConvertResult:
            res = video_convert.convert_entries(
                db, movs, location, reencode=reencode, ffmpeg=ffmpeg
            )
            if res.converted:
                phone.export_thumbs(
                    db, location, lambda e: thumbnail_file(e, location.volume, scope)
                )
            return res

        run_with_progress(
            self,
            f"Wandle {plural(len(movs), 'Video', 'Videos')} in MP4 um …",
            work,
            lambda worker: self._on_mov_converted(worker, db, location),
        )

    def _on_mov_converted(
        self, worker: Worker, db: MediaDatabase, location: LibraryRoot
    ) -> None:
        """Move replaced .mov files to trash, sync phone export and refresh grid."""
        if worker.error is not None:
            QMessageBox.warning(
                self, "In MP4 umwandeln", f"Umwandeln fehlgeschlagen: {worker.error}"
            )
            return
        result: video_convert.ConvertResult = worker.result
        kept = 0
        for path in result.old_files:
            if not QFile.moveToTrash(path)[0]:
                logger.warning("Could not move converted .mov to trash: %s", path)
                kept += 1
        if db is self.db:
            self._sync_phone(location)
            self._finish_batch()
        parts = [f"{result.converted} umgewandelt"]
        if result.failed:
            parts.append(f"{result.failed} fehlgeschlagen")
        if kept:
            parts.append(f"{kept} alte .mov nicht in den Papierkorb verschoben")
        QMessageBox.information(self, "In MP4 umwandeln", ", ".join(parts) + ".")

    def _finish_batch(self) -> None:
        """Clear the selection and refresh the grid after a batch action."""
        self.grid.clear_selection()
        self.refresh_data()

    # --- Random picks ---
    def _pick_and_open(self, pool: list[MediaItem], smart: bool) -> None:
        """Open a random entry whose file is readable.

        Tries up to five picks, so a few missing files do not end in nothing; tells
        the user when none of them worked.

        Args:
            pool: Candidate entries; sorted-out ones are skipped.
            smart: True for the weighted pick (:meth:`MediaDatabase.get_random`).
        """
        root = self._locate().volume

        def draw() -> MediaItem | None:
            """Return a random readable entry; ratings may have sorted some out."""
            left = [entry for entry in pool if not entry.sorted_out]
            for _attempt in range(5):
                chosen = self.db.get_random(left, smart, self.recent_picks)
                if chosen is None:
                    break
                path = volumes.absolute_path(chosen.file_path, root)
                if path and os.path.isfile(path):
                    return chosen
            return None

        first = draw()
        if first is not None:
            self._open_detail(first, draw)
            return
        QMessageBox.information(
            self,
            "Zufall",
            "Die Dateien der gezogenen Einträge sind nicht erreichbar."
            if any(not entry.sorted_out for entry in pool)
            else "Hier gibt es keine Einträge zum Ziehen.",
        )

    def _do_random(self, smart: bool, global_pool: bool) -> None:
        """Pick a random entry from the shown cards or the library and open it."""
        if self._library_ready():
            if self._search_timer.isActive():
                self._flush_search()  # text typed just now belongs to the view
            pool = self.db.snapshot() if global_pool else list(self.grid.entries)
            self._pick_and_open(pool, smart)

    def _random_from_group(self, group: str) -> None:
        """Open a random entry of the group the wheel drew."""
        if self._library_ready():
            pool = [e for e in self.db.snapshot() if e.group == group]
            self._pick_and_open(pool, smart=False)

    def _open_group_random(self) -> None:
        """Let the user choose groups and types, then open a random entry from them."""
        key = self.db.filepath
        dlg = GroupRandomDialog(
            self, self.db, self._group_unchecked.get(key, ()), self._groups()
        )
        accepted = dlg.exec()
        dlg.deleteLater()
        if accepted:
            self._group_unchecked[key] = dlg.unchecked
            self._pick_and_open(dlg.result_pool, dlg.smart)
