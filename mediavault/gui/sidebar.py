"""Sidebar with views, storage, random picks, online import, extras and settings.

The sidebar is purely presentational: every button emits a signal that
:class:`mediavault.gui.main_window.MainWindow` handles, and the window pushes
state back through the ``set_*`` methods (current page, stick status, sync
time, download count, theme). Sections that do not fit the active config
are hidden by :meth:`Sidebar.set_mode`: AI configs have no videos page and
no web import, but get the analysis button; every config with a folder gets
the folder sync button.
"""

from functools import partial

from PyQt6.QtCore import QPoint, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from mediavault.gui.collapsible import CollapsibleSection
from mediavault.gui.theme import THEME_LABELS
from mediavault.gui.widgets import SMART_ALIGN, button, hint_label
from mediavault.models import MediaType

SCROLLBAR_WIDTH = 10  # QScrollBar:vertical width in theme.py

_THEME_ICONS = {"dark": "☾", "light": "☀", "neon": "✦"}

# Pages besides the library views; MediaType values name the library views.
DOWNLOADS = "downloads"
WHEEL = "wheel"
ONLINE_SECTION_KEY = "sidebar/online_expanded"


def _section_label(text: str) -> QLabel:
    """Create a muted section heading."""
    label = QLabel(text)
    label.setObjectName("SectionLabel")
    label.setContentsMargins(4, 10, 0, 2)
    return label


def _hint_label() -> QLabel:
    """Create a small wrapped status line under a button."""
    label = hint_label()
    # Align with the icon of the nav buttons above (12px padding + 1px border).
    label.setContentsMargins(13, 0, 0, 0)
    return label


def _nav_button(text: str, checkable: bool = False) -> QPushButton:
    """Create a left-aligned nav button; checkable ones are mutually exclusive."""
    btn = QPushButton(text)
    btn.setProperty("nav", True)
    btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    if checkable:
        btn.setCheckable(True)
        btn.setAutoExclusive(True)
    return btn


def _set_shortcut(btn: QPushButton, keys: str) -> None:
    """Trigger ``btn`` with ``keys`` and name them in its tooltip."""
    btn.setShortcut(keys)
    label = keys.replace("Ctrl", "Strg").replace("Shift", "Umschalt")
    btn.setToolTip(f"{btn.toolTip()} ({label})".strip())


class Sidebar(QWidget):
    """Left navigation column; it only reports clicks and shows state.

    Signals:
        view_requested(MediaType): Show the images or videos page.
        downloads_requested: Show the downloads page.
        random_requested(bool, bool): Random pick; ``(smart, global pool)``.
        group_random_requested: Random pick from chosen groups.
        stick_requested: Open the stick setup.
        analysis_requested: Open the AI prompt analysis.
        sync_requested: Sync the config folder now.
        plugin_requested(str): Open the import of the plugin with this key.
        wheel_requested: Show the wheel of fortune.
        config_requested: Open the config switcher.
        theme_requested(str): Switch to the theme with this name.
        new_requested: Create a new entry.
    """

    view_requested = pyqtSignal(object)
    downloads_requested = pyqtSignal()
    random_requested = pyqtSignal(bool, bool)  # smart, global pool
    group_random_requested = pyqtSignal()
    stick_requested = pyqtSignal()
    analysis_requested = pyqtSignal()
    sync_requested = pyqtSignal()
    plugin_requested = pyqtSignal(str)
    wheel_requested = pyqtSignal()
    config_requested = pyqtSignal()
    theme_requested = pyqtSignal(str)
    new_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        """Build all sections; mode-specific ones start visible."""
        super().__init__(parent)
        self.setObjectName("Sidebar")
        # Plain QWidget subclasses ignore stylesheet backgrounds without this.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(250)
        outer = QVBoxLayout(self)
        # Right margin is shared with the scroll bar, see _fit_scrollbar.
        outer.setContentsMargins(16, 22, 16 - SCROLLBAR_WIDTH, 22)
        outer.setSpacing(2)

        # The sections scroll when they outgrow the window (e.g. an open web
        # import); the buttons at the bottom stay pinned.
        nav = QWidget()
        layout = QVBoxLayout(nav)
        layout.setSpacing(2)
        self._nav_layout = layout
        self._scroll = QScrollArea()
        self._scroll.setWidget(nav)
        nav.setAutoFillBackground(False)  # setWidget turns it on; keep the sidebar color
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._scroll.verticalScrollBar().rangeChanged.connect(self._fit_scrollbar)
        self._fit_scrollbar(0, 0)
        outer.addWidget(self._scroll, 1)
        bottom = QVBoxLayout()
        bottom.setContentsMargins(0, 0, SCROLLBAR_WIDTH, 0)
        bottom.setSpacing(8)
        outer.addLayout(bottom)

        title = QLabel("MediaVault")
        title.setObjectName("AppTitle")
        subtitle = QLabel("Deine Medienbibliothek")
        subtitle.setObjectName("AppSubtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addSpacing(6)

        layout.addWidget(_section_label("ANSICHTEN"))
        self._view_buttons = {
            MediaType.IMAGE: _nav_button("▣  Bilder", checkable=True),
            MediaType.VIDEO: _nav_button("▶  Videos", checkable=True),
        }
        for view, btn in self._view_buttons.items():
            btn.clicked.connect(lambda _=False, v=view: self.view_requested.emit(v))
            layout.addWidget(btn)
        # Qt ignores shortcuts of hidden buttons, e.g. the videos in AI mode.
        _set_shortcut(self._view_buttons[MediaType.IMAGE], "Ctrl+1")
        _set_shortcut(self._view_buttons[MediaType.VIDEO], "Ctrl+2")

        layout.addWidget(_section_label("SPEICHER"))
        btn_stick = self._add(layout, "↯  Stick einrichten", self.stick_requested)
        btn_stick.setToolTip(
            "Ordner auf einem USB-Stick als Mediathek einrichten oder zuweisen"
        )
        self._lbl_stick = _hint_label()
        layout.addWidget(self._lbl_stick)

        self._ai_widgets: list[QWidget] = [_section_label("KI-ANALYSE")]
        layout.addWidget(self._ai_widgets[0])
        self._ai_widgets.append(
            self._add(layout, "▮  Analyse", self.analysis_requested)
        )
        self._btn_sync = self._add(
            layout, "⟳  Synchronisieren", self.sync_requested
        )
        self._btn_sync.setToolTip(
            "Ordner jetzt nach neuen Dateien durchsuchen, z. B. vom Handy hochgeladene"
        )
        self._lbl_last_sync = _hint_label()
        layout.addWidget(self._lbl_last_sync)

        # Normal and smart side by side, one row per pool, to keep the column short.
        layout.addWidget(_section_label("ZUFALL"))
        for global_pool, text, tip, key in (
            (False, "⚄  Ansicht", "aus der aktuellen Ansicht", "R"),
            (True, "◍  Alles", "aus der ganzen Bibliothek", "G"),
        ):
            row = QHBoxLayout()
            row.setSpacing(4)
            normal = self._add_random(
                row, text, False, global_pool, f"Zufällig {tip}"
            )
            smart = self._add_random(
                row, "⚖  Smart", True, global_pool,
                f"Zufällig {tip}, gewichtet nach Score",
            )
            # The taller font of ⚖ pushes the text down.
            smart.setStyleSheet(SMART_ALIGN)
            height = max(normal.sizeHint().height(), smart.sizeHint().height())
            for btn in (normal, smart):
                btn.setFixedHeight(height)
            if not global_pool:
                self._view_random = (normal, smart)
            _set_shortcut(normal, f"Ctrl+{key}")
            _set_shortcut(smart, f"Ctrl+Shift+{key}")
            layout.addLayout(row)
        self._add(layout, "☰  Aus Gruppen", self.group_random_requested)

        # Collapsed by default; the open/closed state is remembered.
        self._online_section = CollapsibleSection(
            "WEB-IMPORT", ONLINE_SECTION_KEY, expanded=False
        )
        layout.addWidget(self._online_section)
        self._plugin_buttons: dict[str, QPushButton] = {}
        self._plugin_names: dict[str, str] = {}
        self._ai = False
        self.set_plugins([])
        self._btn_downloads = _nav_button("⬇  Downloads", checkable=True)
        self._btn_downloads.clicked.connect(self.downloads_requested)
        self._btn_downloads.setVisible(False)
        layout.addWidget(self._btn_downloads)

        layout.addWidget(_section_label("EXTRAS"))
        self._btn_wheel = _nav_button("◎  Glücksrad", checkable=True)
        self._btn_wheel.clicked.connect(lambda _=False: self.wheel_requested.emit())
        layout.addWidget(self._btn_wheel)
        _set_shortcut(self._btn_wheel, "Ctrl+3")

        layout.addStretch()
        config_row = QHBoxLayout()
        config_row.setSpacing(4)
        self._add(config_row, "⚙  Mediatheken", self.config_requested)
        self._btn_theme = _nav_button("")
        self._btn_theme.clicked.connect(lambda _=False: self._choose_theme())
        config_row.addWidget(self._btn_theme)
        self._btn_theme.setProperty("iconOnly", True)
        self._btn_theme.setFixedWidth(36)
        config_row.setStretch(0, 1)
        bottom.addLayout(config_row)

        self.btn_new = btn_new = button(
            "+  Neuer Eintrag", "primary", self.new_requested.emit, cursor=True
        )
        btn_new.setFixedHeight(40)
        _set_shortcut(btn_new, "Ctrl+N")
        bottom.addWidget(btn_new)

    def _fit_scrollbar(self, _minimum: int, maximum: int) -> None:
        """Let the scroll bar take the right margin only while it is shown."""
        right = 0 if maximum > 0 else SCROLLBAR_WIDTH
        self._nav_layout.setContentsMargins(0, 0, right, 0)

    def _add(self, layout: QVBoxLayout | QHBoxLayout, text: str, signal: pyqtSignal) -> QPushButton:
        """Add a navigation button that emits ``signal`` when clicked."""
        btn = _nav_button(text)
        btn.clicked.connect(lambda _=False: signal.emit())
        layout.addWidget(btn)
        return btn

    def _add_random(
        self,
        layout: QHBoxLayout,
        text: str,
        smart: bool,
        global_pool: bool,
        tooltip: str,
    ) -> QPushButton:
        """Add a button that requests a random pick with this pool and weighting."""
        btn = _nav_button(text)
        btn.setToolTip(tooltip)
        btn.clicked.connect(
            lambda _=False: self.random_requested.emit(smart, global_pool)
        )
        layout.addWidget(btn)
        return btn

    # --- State ---
    def set_mode(self, ai: bool, has_folder: bool) -> None:
        """Show only the sections that fit the active config's mode.

        Args:
            ai: True for AI configs: hides videos and web import, shows analysis.
            has_folder: True when the config has a folder; shows folder sync.
        """
        self._view_buttons[MediaType.VIDEO].setVisible(not ai)
        for widget in self._ai_widgets:
            widget.setVisible(ai)
        self._btn_sync.setVisible(has_folder)
        self._lbl_last_sync.setVisible(has_folder)
        self._ai = ai
        self._update_online_section()

    def set_page(self, page: MediaType | str) -> None:
        """Check the button of the shown page: a MediaType, DOWNLOADS or WHEEL."""
        for media_type, btn in self._view_buttons.items():
            btn.setChecked(media_type == page)
        self._btn_downloads.setChecked(page == DOWNLOADS)
        self._btn_wheel.setChecked(page == WHEEL)
        # Other pages have no "current view" to draw from.
        for btn in self._view_random:
            btn.setEnabled(isinstance(page, MediaType))

    def set_stick_status(self, text: str) -> None:
        """Show the connection state of the config's stick."""
        self._lbl_stick.setText(text)

    def set_last_sync(self, stamp: str) -> None:
        """Show when the config's folder was last synchronized."""
        self._lbl_last_sync.setText(
            f"Zuletzt: {stamp}" if stamp else "Noch nicht synchronisiert"
        )

    def set_sync_running(self, running: bool) -> None:
        """Disable the sync button while a folder sync runs."""
        self._btn_sync.setEnabled(not running)

    def set_plugins(self, items: list[tuple[str, str]]) -> None:
        """Show one button per import plugin; hide the section without plugins.

        Args:
            items: ``(key, name)`` per plugin, in display order.
        """
        for btn in self._plugin_buttons.values():
            btn.deleteLater()
        self._plugin_buttons = {}
        self._plugin_names = dict(items)
        for key, _name in items:
            btn = _nav_button("")
            btn.clicked.connect(lambda _=False, k=key: self.plugin_requested.emit(k))
            self._online_section.add_widget(btn)
            self._plugin_buttons[key] = btn
            self.set_plugin_loading(key, False)
        self._update_online_section()

    def _update_online_section(self) -> None:
        """Show the web import only outside AI mode and with at least one plugin."""
        self._online_section.setVisible(not self._ai and bool(self._plugin_buttons))

    def set_plugin_loading(self, key: str, loading: bool) -> None:
        """Disable a plugin's button and show a loading text while it fetches."""
        btn = self._plugin_buttons.get(key)
        if btn is None:
            return
        btn.setEnabled(not loading)
        btn.setText("⬇  Lade Posts …" if loading else f"⬇  {self._plugin_names[key]}")

    def set_downloads(self, open_jobs: int, has_jobs: bool) -> None:
        """Mirror the download queue on its button.

        Args:
            open_jobs: Waiting and running jobs, shown as a count.
            has_jobs: False hides the button entirely.
        """
        self._btn_downloads.setText(
            f"⬇  Downloads ({open_jobs})" if open_jobs else "⬇  Downloads"
        )
        self._btn_downloads.setVisible(has_jobs)

    def set_theme(self, name: str, next_name: str) -> None:
        """Show the active theme's icon; the menu preselects ``next_name``."""
        self._theme, self._next_theme = name, next_name
        self._btn_theme.setText(_THEME_ICONS[name])
        self._btn_theme.setToolTip(f"{THEME_LABELS[name]} – klicken zum Wechseln")
        self._btn_theme.setAccessibleName(f"Theme wechseln, jetzt {THEME_LABELS[name]}")

    def theme_menu(self) -> QMenu:
        """Build the menu with one checkable entry per theme."""
        menu = QMenu(self)
        for name, label in THEME_LABELS.items():
            action = menu.addAction(f"{_THEME_ICONS[name]}  {label}")
            action.setCheckable(True)
            action.setChecked(name == self._theme)
            action.triggered.connect(partial(self._request_theme, name))
            if name == self._next_theme:
                menu.setActiveAction(action)
        return menu

    def _request_theme(self, name: str, _checked: bool = False) -> None:
        """Ask the window for the chosen theme."""
        self.theme_requested.emit(name)

    def _choose_theme(self) -> None:
        """Open the theme menu above its button."""
        menu = self.theme_menu()
        top = self._btn_theme.mapToGlobal(self._btn_theme.rect().topLeft())
        menu.exec(top - QPoint(0, menu.sizeHint().height()))
        menu.deleteLater()
