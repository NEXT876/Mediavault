"""Modal dialogs of the main window.

- :class:`DetailDialog`: preview, statistics, quick rating and playback of
  one entry.
- :class:`EditDialog`: create or edit an entry (title, group, description,
  score, file paths).
- :class:`GroupRandomDialog`: choose groups and media types for a random
  pick.
- :class:`ConfigDialog`: switch to, create, edit or delete a config.
- :class:`EditConfigDialog`: change name, mode and folder of one config.
- :class:`FolderPreviewDialog`: confirm files found by a folder sync.
- :class:`AnalysisDialog`: prompt statistics of an AI config.

Dialogs that change entries save the database themselves, except
:class:`EditDialog` edits of existing entries, which the caller saves.
"""

import os
import time
from collections.abc import Callable, Iterable, Sequence
from functools import partial
from html import escape
from typing import Any

from PyQt6.QtCore import (
    QElapsedTimer,
    QEvent,
    QEventLoop,
    QObject,
    QSettings,
    QSize,
    Qt,
    QTimer,
)
from PyQt6.QtGui import (
    QIcon,
    QImageReader,
    QKeySequence,
    QPixmap,
    QResizeEvent,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from mediavault import library, phone, volumes
from mediavault.ai_meta import format_ai_meta, summarize_prompts
from mediavault.config import create_config, locate, name_in_use, save_configs
from mediavault.database import MediaDatabase
from mediavault.gui import file_dialogs
from mediavault.gui.theme import APPLICATION, ORGANIZATION
from mediavault.gui.widgets import (
    DETAIL_IMAGE_MIN,
    FORM_WIDTH,
    SMART_ALIGN,
    FitImage,
    button,
    field_label,
    form_layout,
    hint_label,
    plural,
)
from mediavault.importer import content_hash
from mediavault.models import MODE_AI, MODE_NORMAL, MediaItem, MediaType, VaultConfig

VIDEO_EDITOR_KEY = "video_editor"  # QSettings: path of the chosen program
TEXT_MIN_HEIGHT = 56  # two readable lines in the detail view
VIEW_MS = 3000  # an image shown this long counts as seen
RATING_HINT = "Bewerten (Tasten 1–5): 1 = schlecht (−10) … 5 = super (+10)"
NO_GROUP = "Ohne Gruppe"


class _OutsideClickCloser(QObject):
    """Reject a dialog when its parent window is clicked; the click is swallowed."""

    def __init__(self, dialog: QDialog) -> None:
        super().__init__(dialog)
        self._dialog = dialog
        self._opened = QElapsedTimer()
        self._opened.start()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        """Close on a press inside the parent window, not in the dialog's own popups.

        One click opens the dialog, so the second press of a double click is
        dropped: it would close the dialog again or hit a button in it.
        """
        if event.type() in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonDblClick,
        ) and isinstance(obj, QWidget):
            outside = obj.window() is self._dialog.parentWidget().window()
            if outside or obj.window() is self._dialog:
                if self._opened.elapsed() < QApplication.doubleClickInterval():
                    return True
            if outside:
                self._dialog.reject()
                return True
        return False


def exec_closable(dialog: QDialog) -> int:
    """Show ``dialog`` until it is closed, also by a click on its parent window.

    A modal dialog blocks every click on its parent, so the dialog runs
    non-modal in its own event loop and an application-wide filter turns a
    click on the parent window into a close.

    Returns:
        The dialog's result, as :meth:`QDialog.exec` would.
    """
    closer = _OutsideClickCloser(dialog)
    app = QApplication.instance()
    app.installEventFilter(closer)
    loop = QEventLoop()
    dialog.finished.connect(loop.exit)
    try:
        dialog.show()
        loop.exec()
    finally:
        app.removeEventFilter(closer)
    return dialog.result()


class DetailDialog(QDialog):
    """Dialog with preview, statistics and rating buttons for one entry.

    Rating buttons 1-5 change the score by -10/-5/0/+5/+10 (clamped to 1-100)
    and also count as a viewing. Opening the file counts as a viewing too, and
    so does looking at an image for :data:`VIEW_MS`. Every change is saved
    immediately; the last ratings of the shown entry can be undone.

    Keyboard: 1-5 rate, Ctrl+Z undoes a rating, R draws again after a random
    pick, the left and right arrow show the neighbouring entry,
    E edits, V opens a video in the video editor (Shift+V chooses another one),
    Enter opens the file and Esc closes.

    Attributes:
        entry: Entry shown right now; changes while browsing.
        edit_requested: True when the user asked to edit the entry; the caller
            then opens :class:`EditDialog`.
    """

    def __init__(
        self,
        parent: QWidget | None,
        entry: MediaItem,
        db: MediaDatabase,
        get_pixmap_func: Callable[[MediaItem], QPixmap | None],
        root: str = "",
        preview_file: Callable[[MediaItem], str] | None = None,
        entries: Sequence[MediaItem] = (),
        redraw: Callable[[], MediaItem | None] | None = None,
    ) -> None:
        """Initialize the detail dialog for ``entry``.

        Args:
            parent: Parent window.
            entry: Entry to show.
            db: Database that is saved after ratings and viewings.
            get_pixmap_func: Returns the entry's preview (the grid's cache).
            root: Volume root to resolve relative paths.
            preview_file: Returns an entry's cached preview on disk, larger than
                the grid's; used for videos, which have no image file of their own.
            entries: Entries to browse through, in display order.
            redraw: Draws the next random entry; adds the "Nochmal" button.
        """
        super().__init__(parent)
        self.entry = entry
        self.db = db
        self.preview_file = preview_file
        self.get_pixmap = get_pixmap_func
        self.root = root
        self._browsable = list(entries)
        self.entries = self._browsable if entry in entries else [entry]
        self._redraw = redraw
        self._undo: list[tuple[int, int, int, float]] = []
        self._view_timer = QTimer(self)
        self._view_timer.setSingleShot(True)
        self._view_timer.setInterval(VIEW_MS)
        self._view_timer.timeout.connect(self._count_view)
        self.setMinimumSize(540, 560)
        # Room for the texts, so they do not squeeze the image; never taller than
        # the screen, or the rating buttons end up below its edge.
        wanted = 880 if entry.ai_meta or entry.description else 760
        self.resize(560, min(wanted, self.screen().availableGeometry().height() - 48))
        self.edit_requested = False
        frame = QVBoxLayout(self)
        frame.setContentsMargins(0, 0, 0, 0)
        self._body = QWidget()
        frame.addWidget(self._body)
        self._build_ui()
        for rating in range(1, 6):
            shortcut = self._add_shortcut(str(rating), partial(self._apply_rating, rating))
            shortcut.setAutoRepeat(False)  # a held key must not rate again and again
        self._add_shortcut("Left", partial(self._browse, -1))
        self._add_shortcut("Right", partial(self._browse, 1))
        self._add_shortcut("E", self._trigger_edit)
        self._add_shortcut("Ctrl+Z", self._undo_rating)
        if redraw is not None:
            self._add_shortcut("R", self._draw_again).setAutoRepeat(False)
        for key, choose in (("V", False), ("Shift+V", True)):
            shortcut = self._add_shortcut(key, partial(self._open_editor, choose))
            shortcut.setAutoRepeat(False)  # a held key must not start many editors

    def _add_shortcut(self, key: str, slot: Callable[[], object]) -> QShortcut:
        """Call ``slot`` when ``key`` is pressed anywhere in the dialog."""
        shortcut = QShortcut(QKeySequence(key), self)
        shortcut.activated.connect(slot)
        return shortcut

    def done(self, result: int) -> None:
        """Close the dialog; a view cut short does not count."""
        self._view_timer.stop()
        super().done(result)

    def _browse(self, step: int) -> None:
        """Show the entry ``step`` places further in the list; stop at its ends."""
        index = self.entries.index(self.entry) + step
        if not 0 <= index < len(self.entries):
            return
        self._show_entry(self.entries[index])

    def _draw_again(self) -> None:
        """Show the next random entry in the same dialog."""
        entry = self._redraw()
        if entry is not None:
            self.entries = self._browsable if entry in self._browsable else [entry]
            self._show_entry(entry)

    def _show_entry(self, entry: MediaItem) -> None:
        """Replace the shown entry and rebuild the content."""
        self.entry = entry
        self._undo.clear()
        old, self._body = self._body, QWidget()
        self.layout().replaceWidget(old, self._body)
        old.hide()
        old.deleteLater()
        self._build_ui()
        self._body.show()  # Qt would show it one event loop later: a blank flash
        (self._btn_play or self).setFocus()

    def _nav_button(self, text: str, step: int, tooltip: str) -> QPushButton:
        """Create a browse button, disabled at that end of the list."""
        btn = button(text, "ghost", partial(self._browse, step), tooltip=tooltip)
        btn.setAccessibleName(tooltip)
        btn.setAutoDefault(False)
        index = self.entries.index(self.entry) + step
        btn.setEnabled(0 <= index < len(self.entries))
        if len(self.entries) == 1:
            btn.hide()
        return btn

    def _build_ui(self) -> None:
        """Build the layout of the current entry from top to bottom.

        Preview, title, group, play button, description, AI metadata and prompts,
        statistics, rating buttons and the edit/close actions; optional parts only
        appear when the entry has them.
        """
        self.setWindowTitle(self.entry.title)
        if self.entry.entry_type == MediaType.IMAGE:
            self._view_timer.start()
        else:
            self._view_timer.stop()
        outer = QVBoxLayout(self._body)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.setSpacing(12)

        pixmap = self.get_pixmap(self.entry)
        if pixmap and not pixmap.isNull():
            source = (
                volumes.absolute_path(self.entry.image_path, self.root)
                or (self.preview_file(self.entry) if self.preview_file else "")
            )
            img_lbl = FitImage(pixmap, source)
        else:
            img_lbl = QLabel("Kein Vorschaubild")
            img_lbl.setObjectName("DialogImage")
            img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            img_lbl.setMinimumHeight(DETAIL_IMAGE_MIN)
        # The image takes all extra height; the controls below keep their size.
        outer.addWidget(img_lbl, 1)
        controls = QWidget()
        controls.setMaximumWidth(FORM_WIDTH)
        centered = QHBoxLayout()
        centered.addWidget(controls)
        outer.addLayout(centered)
        layout = QVBoxLayout(controls)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        title_lbl = QLabel(self.entry.title)
        title_lbl.setObjectName("DialogTitle")
        title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_lbl.setWordWrap(True)
        title_row = QHBoxLayout()
        title_row.addWidget(self._nav_button("‹", -1, "Vorheriger Eintrag (←)"))
        title_row.addWidget(title_lbl, 1)
        title_row.addWidget(self._nav_button("›", 1, "Nächster Eintrag (→)"))
        layout.addLayout(title_row)

        grp_text = f"▸ {self.entry.group}" if self.entry.group else "▸ Keine Gruppe"
        if len(self.entries) > 1:
            position = self.entries.index(self.entry) + 1
            grp_text += f"  ·  {position} von {len(self.entries)}"
        grp_lbl = QLabel(grp_text)
        grp_lbl.setObjectName("MutedLabel")
        grp_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(grp_lbl)

        self._btn_play = None
        main_row = QHBoxLayout()
        main_row.setSpacing(8)
        layout.addLayout(main_row)
        if self.entry.file_path:
            self._btn_play = btn_play = button(
                "▶  Abspielen / Öffnen",
                "primary",
                self._play_media,
                tooltip="Enter",
                cursor=True,
            )
            main_row.addWidget(btn_play, 1)
        if self._redraw is not None:
            btn_again = button(
                "⚄  Nochmal",
                "secondary",
                self._draw_again,
                tooltip="Nächster Zufallstreffer (R)",
                cursor=True,
            )
            btn_again.setAutoDefault(False)
            main_row.addWidget(btn_again)

        if self.entry.description:
            desc = QTextEdit()
            desc.setReadOnly(True)
            desc.setPlainText(self.entry.description)
            desc.setMinimumHeight(TEXT_MIN_HEIGHT)
            desc.setMaximumHeight(110)
            layout.addWidget(desc)

        if self.entry.ai_meta:
            summary = format_ai_meta(self.entry.ai_meta)
            if summary:
                meta_lbl = hint_label(summary, "MutedLabel")
                layout.addWidget(meta_lbl)
            prompts = QHBoxLayout()
            prompts.setSpacing(12)
            for label, key in (
                ("Prompt", "prompt"),
                ("Negative Prompt", "negative_prompt"),
            ):
                value = self.entry.ai_meta.get(key, "")
                if not value:
                    continue
                column = QVBoxLayout()
                column.addWidget(field_label(label))
                box = QTextEdit()
                box.setReadOnly(True)
                box.setPlainText(value)
                box.setMinimumHeight(TEXT_MIN_HEIGHT)
                box.setMaximumHeight(100)
                column.addWidget(box)
                prompts.addLayout(column)
            layout.addLayout(prompts)

        self.lbl_stats = QLabel(self._get_stats_text())
        self.lbl_stats.setObjectName("MutedLabel")
        self.lbl_stats.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.lbl_stats)

        self.lbl_rating = hint_label(RATING_HINT)
        self.lbl_rating.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_rating.linkActivated.connect(lambda _href: self._undo_rating())
        layout.addWidget(self.lbl_rating)
        rating_layout = QHBoxLayout()
        rating_layout.setSpacing(8)
        for rating in range(1, 6):
            btn = button(
                str(rating),
                "secondary",
                lambda value=rating: self._apply_rating(value),
                tooltip=f"Bewertung {rating}: Score {phone.RATE_DELTA[rating]:+d}",
                cursor=True,
            )
            btn.setAccessibleName(btn.toolTip())
            btn.setAutoDefault(False)  # Enter must never rate by accident
            rating_layout.addWidget(btn)
        layout.addLayout(rating_layout)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        btn_edit = button(
            "✎  Bearbeiten",
            "secondary",
            self._trigger_edit,
            tooltip="E",
            cursor=True,
        )
        btn_edit.setAutoDefault(False)
        btn_close = button(
            "Schließen", "ghost", self.reject, tooltip="Esc", cursor=True
        )
        buttons.addWidget(btn_edit)
        if self.entry.entry_type == MediaType.VIDEO and self.entry.file_path:
            btn_editor = button(
                "✂  Video-Editor",
                "secondary",
                lambda: self._open_editor(
                    bool(
                        QApplication.keyboardModifiers()
                        & Qt.KeyboardModifier.ShiftModifier
                    )
                ),
                tooltip="V · Umschalt+Klick: anderen Editor wählen",
                cursor=True,
            )
            btn_editor.setAutoDefault(False)
            buttons.addWidget(btn_editor)
        buttons.addStretch()
        buttons.addWidget(btn_close)
        layout.addLayout(buttons)

    def _get_stats_text(self) -> str:
        """Format score, viewings and rating count as rich text."""
        count = self.entry.rating_count
        return (
            f"<b>Score {self.entry.score}/100</b> · "
            f"{self.entry.watched_counter}× angesehen · "
            f"{count} {'Bewertung' if count == 1 else 'Bewertungen'}"
        )

    def _persist_stats(self) -> None:
        """Save the database and refresh the statistics line."""
        try:
            self.db.save()
        except OSError as exc:
            QMessageBox.warning(
                self,
                "Speichern fehlgeschlagen",
                f"Die Mediathek konnte nicht gespeichert werden:\n{exc}",
            )
        self.lbl_stats.setText(self._get_stats_text())

    def _reachable_file(self) -> str:
        """Return the path of the entry's file.

        Warns and returns "" when it is not reachable, e.g. because the stick is
        unplugged.
        """
        path = volumes.absolute_path(self.entry.file_path, self.root)
        if not path or not os.path.isfile(path):
            # Only stick libraries store relative paths.
            unplugged = not self.root and not os.path.isabs(self.entry.file_path)
            QMessageBox.warning(
                self,
                "Nicht verfügbar",
                "Die Datei ist nicht erreichbar. Ist der Stick mit dieser "
                "Mediathek verbunden?"
                if unplugged
                else "Die Datei wurde nicht gefunden. Wurde sie verschoben oder "
                f"gelöscht?\n\nErwartet unter:\n{path}",
            )
            return ""
        return path

    def _open_editor(self, choose: bool = False) -> None:
        """Open the video in the user's video editor.

        No system has a default video *editor*, so the user picks the program
        once and it is remembered.

        Args:
            choose: Ask for the program even if one is remembered.
        """
        if self.entry.entry_type != MediaType.VIDEO or not self.entry.file_path:
            return
        path = self._reachable_file()
        if not path:
            return
        settings = QSettings(ORGANIZATION, APPLICATION)
        program = settings.value(VIDEO_EDITOR_KEY, "", str)
        if choose or not os.path.isfile(program):
            program = file_dialogs.pick_program(self, "Video-Editor wählen")
            if not program:
                return
        if not file_dialogs.open_with(program, path):
            QMessageBox.warning(
                self,
                "Video-Editor",
                f"Das Programm konnte nicht gestartet werden:\n{program}\n\n"
                "Mit Umschalt+Klick wählst du ein anderes.",
            )
            return
        settings.setValue(VIDEO_EDITOR_KEY, program)

    def _play_media(self) -> None:
        """Open the entry's file with the system application and count a viewing."""
        path = self._reachable_file()
        if not path:
            return
        file_dialogs.open_file(path)
        self._count_view()

    def _count_view(self) -> None:
        """Count one viewing of the shown entry."""
        self._view_timer.stop()
        if not self.db.read_only:
            phone.apply_event(self.entry, {"kind": "view", "at": time.time()})
            self._persist_stats()

    def _apply_rating(self, rating: int) -> None:
        """Apply a 1-5 rating with the phone's rules and persist it.

        Also counts a rating and a viewing and sets the last viewing time, which
        lowers the entry's weight in smart random picks.
        """
        if self.db.read_only:
            QMessageBox.warning(
                self,
                "Mediathek schreibgeschützt",
                "Die Mediathek ist schreibgeschützt. Änderungen sind gesperrt.",
            )
            return
        self._view_timer.stop()  # the rating counts as the viewing
        entry = self.entry
        before = entry.score
        self._undo.append(
            (before, entry.rating_count, entry.watched_counter, entry.last_watched)
        )
        phone.apply_event(entry, {"kind": "rate", "value": rating, "at": time.time()})
        self._persist_stats()
        text = f"Score {before} → {entry.score}"
        if entry.sorted_out:
            text += " · jetzt unter „Aussortiert“"
        self.lbl_rating.setText(f'{text} · <a href="undo">Rückgängig</a> (Strg+Z)')

    def _undo_rating(self) -> None:
        """Take back the last rating of the shown entry."""
        if not self._undo:
            return
        entry = self.entry
        (
            entry.score,
            entry.rating_count,
            entry.watched_counter,
            entry.last_watched,
        ) = self._undo.pop()
        self._persist_stats()
        self.lbl_rating.setText(f"Zurückgenommen, Score wieder {entry.score}")

    def _trigger_edit(self) -> None:
        """Flag an edit request and close the dialog."""
        self.edit_requested = True
        self.accept()


class EditDialog(QDialog):
    """Dialog for creating or editing a media entry.

    New entries are added to the database on save. Edits of an existing entry
    change the entry object in place; the caller saves the database after
    ``exec()`` returned accepted. Paths inside the volume are stored relative
    to it, and the content hash is recomputed from the entry's own file.

    Attributes:
        entry: The edited entry, or the newly created one after saving.
        inp_img: Preview image path field; callers may prefill it.
        inp_video: Video path field (video entries only).
    """

    def __init__(
        self,
        parent: QWidget | None,
        db: MediaDatabase,
        entry_type: str,
        entry: MediaItem | None = None,
        ai_meta: dict[str, Any] | None = None,
        root: str = "",
    ) -> None:
        """Initialize the edit dialog for a new or existing entry.

        Args:
            parent: Parent window.
            db: Database for group suggestions and new entries.
            entry_type: :class:`MediaType` value for a new entry; ignored when
                ``entry`` is given.
            entry: Existing entry to edit, or None to create one.
            ai_meta: AI metadata stored with a new entry.
            root: Volume root, so paths are stored relative to the stick.
        """
        super().__init__(parent)
        self.db = db
        self.entry = entry
        self.ai_meta = ai_meta or {}
        self.root = root
        self.entry_type = entry.entry_type if entry else entry_type
        self.setWindowTitle("Bearbeiten" if entry else "Erstellen")
        self.setMinimumSize(460, 560)
        self.resize(480, 680)
        self._build_ui()
        self._populate()
        self._saved_values = self._values()

    def _build_ui(self) -> None:
        """Build the inputs for title, group, description, score and file paths."""
        layout = form_layout(self, 10)

        layout.addWidget(field_label("Titel"))
        self.inp_title = QLineEdit()
        layout.addWidget(self.inp_title)

        layout.addWidget(field_label("Gruppe"))
        self.inp_group = QComboBox()
        self.inp_group.setEditable(True)
        self.inp_group.addItems([""] + self.db.get_all_groups())
        layout.addWidget(self.inp_group)

        layout.addWidget(field_label("Beschreibung"))
        self.inp_desc = QTextEdit()
        self.inp_desc.setMinimumHeight(120)
        layout.addWidget(self.inp_desc, 1)

        if self.entry_type == MediaType.VIDEO:
            self.inp_video = self._path_row(
                layout,
                "Video-Datei",
                "Video wählen",
                library.file_filter(MediaType.VIDEO),
            )

        layout.addWidget(field_label("Score (1-100)"))
        self.inp_score = QSpinBox()
        self.inp_score.setRange(1, 100)
        self.inp_score.setValue(50)
        self.inp_score.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        layout.addWidget(self.inp_score)

        self.inp_img = self._path_row(
            layout,
            "Vorschaubild",
            "Bild wählen",
            "Bilder (*.png *.jpg *.jpeg *.bmp *.webp)",
        )

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        btn_cancel = button("Abbrechen", "ghost", self.reject)
        btn_save = button("Speichern", "primary", self._save)
        buttons.addStretch()
        buttons.addWidget(btn_cancel)
        buttons.addWidget(btn_save)
        layout.addLayout(buttons)

    def _populate(self) -> None:
        """Fill the inputs with the values of an existing entry."""
        if self.entry:
            self.inp_title.setText(self.entry.title)
            self.inp_group.setCurrentText(self.entry.group)
            self.inp_desc.setPlainText(self.entry.description)
            self.inp_score.setValue(self.entry.score)
            self.inp_img.setText(self.entry.image_path)
            if self.entry_type == MediaType.VIDEO:
                self.inp_video.setText(self.entry.video_link)

    def _values(self) -> tuple[object, ...]:
        """Return the inputs; a new entry's file is set by the caller, not typed."""
        paths = (self.inp_img.text(),) if self.entry else ()
        if self.entry and self.entry_type == MediaType.VIDEO:
            paths += (self.inp_video.text(),)
        return (
            self.inp_title.text(),
            self.inp_group.currentText(),
            self.inp_desc.toPlainText(),
            self.inp_score.value(),
            *paths,
        )

    def reject(self) -> None:
        """Ask before Esc, Cancel or the window button throw away typed changes."""
        if self._values() != self._saved_values:
            box = QMessageBox(self)
            box.setWindowTitle("Änderungen verwerfen?")
            box.setText("Deine Änderungen sind noch nicht gespeichert.")
            discard = box.addButton(
                "Verwerfen", QMessageBox.ButtonRole.DestructiveRole
            )
            stay = box.addButton(
                "Weiter bearbeiten", QMessageBox.ButtonRole.RejectRole
            )
            box.setDefaultButton(stay)
            box.exec()
            if box.clickedButton() is not discard:
                return
        super().reject()

    def _path_row(
        self, layout: QVBoxLayout, label: str, title: str, file_filter: str
    ) -> QLineEdit:
        """Add a labelled path input with a button that opens a file picker."""
        layout.addWidget(field_label(label))
        row = QHBoxLayout()
        row.setSpacing(8)
        line = QLineEdit()
        row.addWidget(line)
        choose = partial(self._choose, line, title, file_filter)
        row.addWidget(button("Wählen", "secondary", choose))
        layout.addLayout(row)
        return line

    def _choose(self, line: QLineEdit, title: str, file_filter: str) -> None:
        """Open a file dialog and put the chosen path into ``line``."""
        path, _ = file_dialogs.pick_file(self, title, file_filter)
        if path:
            line.setText(path)

    def _save(self) -> None:
        """Validate the inputs and save the entry.

        A title is required. If the file cannot be read, e.g. while the stick is unplugged, an
        entry keeps its old hash as long as it still points at the same file.
        """
        if not self.inp_title.text().strip():
            QMessageBox.warning(
                self, "Titel fehlt", "Bitte gib dem Eintrag einen Titel."
            )
            self.inp_title.setFocus()
            return

        title = self.inp_title.text().strip()
        group = self.inp_group.currentText().strip()
        desc = self.inp_desc.toPlainText().strip()
        img = volumes.stored_path(self.inp_img.text().strip(), self.root)
        vid = (
            volumes.stored_path(self.inp_video.text().strip(), self.root)
            if self.entry_type == MediaType.VIDEO
            else ""
        )

        own_file = vid if self.entry_type == MediaType.VIDEO else img
        media = volumes.absolute_path(own_file, self.root)
        try:
            file_hash = content_hash(media) if media else ""
        except OSError:
            file_hash = ""
        if not file_hash and self.entry and own_file == self.entry.file_path:
            file_hash = self.entry.content_hash

        if self.db.read_only:
            QMessageBox.warning(
                self,
                "Mediathek schreibgeschützt",
                "Die Mediathek ist schreibgeschützt. Änderungen sind gesperrt.",
            )
            return

        if self.entry:
            self.entry.title = title
            self.entry.group = group
            self.entry.description = desc
            self.entry.image_path = img
            self.entry.video_link = vid
            self.entry.score = self.inp_score.value()
            self.entry.content_hash = file_hash
        else:
            new_entry = MediaItem(
                title,
                img,
                self.inp_score.value(),
                desc,
                self.entry_type,
                vid,
                group=group,
                ai_meta=dict(self.ai_meta),
                content_hash=file_hash,
            )
            try:
                self.db.add(new_entry)
            except OSError as exc:
                QMessageBox.warning(
                    self,
                    "Speichern fehlgeschlagen",
                    f"Der Eintrag konnte nicht gespeichert werden:\n{exc}",
                )
                return
            self.entry = new_entry

        self.accept()


def group_checklist(groups: list[str]) -> tuple[QScrollArea, dict[str, QCheckBox]]:
    """Build a scrollable list with one checked checkbox per group.

    Returns:
        ``(scroll area, {group: checkbox})``.
    """
    content = QWidget()
    vbox = QVBoxLayout(content)
    vbox.setContentsMargins(4, 4, 4, 4)
    vbox.setSpacing(6)
    boxes: dict[str, QCheckBox] = {}
    for group in groups:
        # "" stands for entries without a group; "&" alone would mark a shortcut.
        boxes[group] = box = QCheckBox((group or NO_GROUP).replace("&", "&&"))
        box.setChecked(True)
        vbox.addWidget(box)
    vbox.addStretch()
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.verticalScrollBar().setSingleStep(30)
    scroll.setWidget(content)
    return scroll, boxes


def checked_groups(boxes: dict[str, QCheckBox]) -> list[str]:
    """Return the groups whose checkbox is checked."""
    return [group for group, box in boxes.items() if box.isChecked()]


class GroupRandomDialog(QDialog):
    """Dialog to choose groups and media types for a random pick.

    Attributes:
        result_pool: Entries matching the chosen groups and types, set when the
            dialog was accepted.
        smart: True when the user asked for a weighted ("Smart") pick.
        unchecked: Groups and media types left out, to preset the next dialog.
    """

    def __init__(
        self,
        parent: QWidget | None,
        db: MediaDatabase,
        unchecked: Iterable[str] = (),
        groups: Iterable[str] | None = None,
    ) -> None:
        """Initialize the dialog with the groups of ``db``.

        Args:
            parent: Parent window.
            db: Database to draw from.
            unchecked: ``unchecked`` of the previous dialog.
            groups: Groups to offer; None for all of ``db``.
        """
        super().__init__(parent)
        self.db = db
        self._groups = list(db.get_all_groups() if groups is None else groups)
        self.unchecked = set(unchecked)
        self.result_pool: list[MediaItem] = []
        self.smart = False
        self.setWindowTitle("Gruppen-Zufall")
        self.setMinimumSize(380, 480)
        self.resize(400, 520)
        self._build_ui()

    def _build_ui(self) -> None:
        """Build group checkboxes, type selection and action buttons."""
        layout = form_layout(self, 12)

        groups = list(self._groups)
        if any(not entry.group.strip() for entry in self.db.snapshot()):
            groups.append("")
        scroll, self.group_boxes = group_checklist(groups)
        header = QHBoxLayout()
        header.addWidget(field_label("Gruppen"))
        header.addStretch()
        header.addWidget(button("Alle", "ghost", lambda: self._set_all(True)))
        header.addWidget(button("Keine", "ghost", lambda: self._set_all(False)))
        layout.addLayout(header)
        layout.addWidget(scroll, 1)

        layout.addWidget(field_label("Medientyp"))
        type_row = QHBoxLayout()
        type_row.setSpacing(16)
        self.cb_img = QCheckBox("Bilder")
        self.cb_img.setChecked(True)
        self.cb_vid = QCheckBox("Videos")
        self.cb_vid.setChecked(True)
        # Media types cannot clash with group names here: they get a prefix.
        self._boxes = {f"g:{group}": box for group, box in self.group_boxes.items()}
        self._boxes |= {"t:image": self.cb_img, "t:video": self.cb_vid}
        for key in self.unchecked & self._boxes.keys():
            self._boxes[key].setChecked(False)
        type_row.addWidget(self.cb_img)
        type_row.addWidget(self.cb_vid)
        type_row.addStretch()
        layout.addLayout(type_row)

        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        btn_cancel = button("Abbrechen", "ghost", self.reject)
        btn_normal = button(
            "⚄  Zufällig",
            "secondary",
            lambda: self._execute(False),
            tooltip="Alle Einträge haben die gleiche Chance",
        )
        btn_smart = button(
            "⚖  Smart",
            "primary",
            lambda: self._execute(True),
            tooltip="Gut bewertete und lange nicht gesehene Einträge kommen öfter",
        )
        btn_smart.setStyleSheet(SMART_ALIGN)
        button_row.addWidget(btn_cancel)
        button_row.addStretch()
        button_row.addWidget(btn_normal)
        button_row.addWidget(btn_smart)
        layout.addLayout(button_row)

    def _set_all(self, checked: bool) -> None:
        """Check or uncheck every group."""
        for box in self.group_boxes.values():
            box.setChecked(checked)

    def _execute(self, smart: bool) -> None:
        """Build the pick pool from the chosen groups and types and close the dialog.

        Requires at least one group and one media type.
        """
        selected_groups = checked_groups(self.group_boxes)
        selected_types = []
        if self.cb_img.isChecked():
            selected_types.append(MediaType.IMAGE)
        if self.cb_vid.isChecked():
            selected_types.append(MediaType.VIDEO)

        if not selected_groups or not selected_types:
            QMessageBox.warning(
                self,
                "Hinweis",
                "Bitte mindestens eine Gruppe und einen Typ wählen.",
            )
            return

        self.result_pool = [
            entry
            for entry in self.db.entries
            if entry.group.strip() in selected_groups
            and entry.entry_type in selected_types
        ]
        self.smart = smart
        self.unchecked = {k for k, box in self._boxes.items() if not box.isChecked()}
        self.accept()


class ConfigDialog(QDialog):
    """Dialog to open an existing vault config or create a new one.

    Lists every config with its mode and location (local folder or stick with
    its connection state). Existing configs can be edited or deleted; deleting
    only removes the entry, never the database file or any media. Creating a
    config optionally takes a local folder; stick configs are handed over to
    :class:`StickDialog`. The configs file is saved by the dialog.

    Attributes:
        selected_config: Config to activate after the dialog was accepted.
        wants_stick_setup: True when the user chose "Vom Stick…"; the caller
            then opens the stick dialog.
        changed: True when a config was edited or deleted, even if the dialog
            was cancelled afterwards; the caller must then reload the configs.
    """

    def __init__(
        self,
        parent: QWidget | None,
        configs: list[VaultConfig],
        current_db_path: str,
    ) -> None:
        """Initialize the dialog with the known configs.

        Args:
            parent: Parent window.
            configs: All configs; the dialog works on a copy of the list.
            current_db_path: Database path of the active config, preselected.
        """
        super().__init__(parent)
        self.configs = list(configs)
        self.selected_config: VaultConfig | None = None
        self.wants_stick_setup = False
        self.changed = False
        self._current_db_path = current_db_path
        self.setWindowTitle("Mediathek wechseln")
        self.setMinimumSize(520, 560)
        self._build_ui(current_db_path)

    def _build_ui(self, current_db_path: str) -> None:
        """Build the config list, the create form and the action buttons."""
        layout = form_layout(self, 10)

        layout.addWidget(field_label("Deine Mediatheken"))
        self.list_configs = QListWidget()
        for config in self.configs:
            item = QListWidgetItem(self._item_text(config))
            item.setData(Qt.ItemDataRole.UserRole, config.db_path)
            self.list_configs.addItem(item)
            if config.db_path == current_db_path:
                self.list_configs.setCurrentItem(item)
        self.list_configs.itemDoubleClicked.connect(lambda _item: self._open_selected())
        layout.addWidget(self.list_configs, 1)

        list_buttons = QHBoxLayout()
        list_buttons.setSpacing(8)
        list_buttons.addStretch()
        list_buttons.addWidget(button("Bearbeiten…", "secondary", self._edit_selected))
        list_buttons.addWidget(button("Löschen", "danger", self._delete_selected))
        layout.addLayout(list_buttons)

        # Opening is the common case, so the form only appears on request.
        self.form_new = QWidget()
        self.form_new.hide()
        layout.addWidget(self.form_new)
        outer, layout = layout, QVBoxLayout(self.form_new)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(field_label("Neue Mediathek"))
        self.inp_name = QLineEdit()
        self.inp_name.setPlaceholderText("Name")
        layout.addWidget(self.inp_name)

        self.combo_mode = QComboBox()
        self.combo_mode.addItem("Normale Medien", MODE_NORMAL)
        self.combo_mode.addItem("KI-Bilder", MODE_AI)
        layout.addWidget(self.combo_mode)

        folder_row = QHBoxLayout()
        folder_row.setSpacing(8)
        self.inp_folder = QLineEdit()
        self.inp_folder.setPlaceholderText(
            "Ordner (optional)"
        )
        folder_row.addWidget(self.inp_folder)
        btn_folder = button("Ordner wählen…", "secondary", self._choose_folder)
        folder_row.addWidget(btn_folder)
        btn_stick = button(
            "Vom Stick…",
            "secondary",
            self._request_stick_setup,
            tooltip="Ordner auf einem Stick als eigene Mediathek einrichten",
        )
        folder_row.addWidget(btn_stick)
        layout.addLayout(folder_row)

        hint = hint_label(
            "Neue Dateien im Ordner kommen bei jedem Start dazu. Ohne Ordner "
            "startet die Mediathek leer. „Vom Stick…“ legt sie auf einem "
            "USB-Stick an.",
            "MutedLabel",
        )
        layout.addWidget(hint)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        btn_cancel = button("Abbrechen", "ghost", self.reject)
        self.btn_new = button("Neue Mediathek …", "secondary", self._show_form)
        self.btn_open = button("Öffnen", "primary", self._open_selected)
        self.btn_create = button("Erstellen && öffnen", "primary", self._create)
        self.btn_create.hide()
        buttons.addWidget(self.btn_new)
        buttons.addStretch()
        buttons.addWidget(btn_cancel)
        buttons.addWidget(self.btn_open)
        buttons.addWidget(self.btn_create)
        outer.addLayout(buttons)
        self.btn_open.setDefault(True)

    def _show_form(self) -> None:
        """Switch from opening a library to creating one."""
        self.form_new.show()
        self.btn_new.hide()
        self.btn_open.hide()
        self.btn_create.show()
        self.btn_create.setDefault(True)
        self.inp_name.setFocus()

    def _choose_folder(self) -> None:
        """Pick a local media folder for a new config."""
        folder = QFileDialog.getExistingDirectory(self, "Ordner wählen")
        if folder:
            self.inp_folder.setText(folder)

    def _request_stick_setup(self) -> None:
        """Hand the stick flow over to StickDialog, which owns volume binding."""
        self.wants_stick_setup = True
        self.accept()

    @staticmethod
    def _item_text(config: VaultConfig) -> str:
        """Return the list line: name, mode and location of a config."""
        mode = "KI-Bilder" if config.mode == MODE_AI else "Normal"
        if config.volume_uuid:
            state = "verbunden" if locate(config).available else "nicht verbunden"
            location = f"{config.volume_label or 'Stick'} · {state}"
        else:
            location = config.folder or "kein Ordner"
        return f"{config.name} · {mode} · {location}"

    def _selected(self) -> VaultConfig | None:
        """Return the highlighted config, warning the user when none is selected."""
        item = self.list_configs.currentItem()
        if item is None:
            QMessageBox.warning(self, "Hinweis", "Bitte eine Mediathek auswählen.")
            return None
        db_path = item.data(Qt.ItemDataRole.UserRole)
        return next(config for config in self.configs if config.db_path == db_path)

    def _open_selected(self) -> None:
        """Select the highlighted config, store it as the last used one and close."""
        config = self._selected()
        if config is None:
            return
        try:
            save_configs(self.configs, config.db_path)
        except OSError as exc:
            QMessageBox.warning(
                self,
                "Speichern fehlgeschlagen",
                f"Die Konfiguration konnte nicht gespeichert werden:\n{exc}",
            )
            return
        self.selected_config = config
        self.accept()

    def _edit_selected(self) -> None:
        """Edit name, mode and folder of the highlighted config and save at once."""
        config = self._selected()
        if config is None:
            return
        old = (config.name, config.mode, config.folder, config.folder_last_sync)
        dlg = EditConfigDialog(self, config, self.configs)
        accepted = dlg.exec()
        dlg.deleteLater()
        if not accepted:
            return
        try:
            save_configs(self.configs, self._current_db_path)
        except OSError as exc:
            (
                config.name,
                config.mode,
                config.folder,
                config.folder_last_sync,
            ) = old
            QMessageBox.warning(
                self,
                "Speichern fehlgeschlagen",
                f"Die Konfiguration konnte nicht gespeichert werden:\n{exc}",
            )
            return
        self.list_configs.currentItem().setText(self._item_text(config))
        self.changed = True

    def _delete_selected(self) -> None:
        """Remove the highlighted config after confirmation; keep its files.

        The active config cannot be deleted, so the main window always has a
        library to show. The database file and the media stay on disk.
        """
        config = self._selected()
        if config is None:
            return
        if config.db_path == self._current_db_path:
            QMessageBox.warning(
                self,
                "Hinweis",
                "Die geöffnete Mediathek kann nicht gelöscht werden. "
                "Öffne zuerst eine andere.",
            )
            return
        answer = QMessageBox.question(
            self,
            "Mediathek löschen",
            f"Mediathek „{config.name}“ aus der Liste löschen?\n\n"
            "Medien und Datenbank bleiben erhalten:\n"
            f"{config.db_path}",
            defaultButton=QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        idx = self.configs.index(config)
        self.configs.remove(config)
        try:
            save_configs(self.configs, self._current_db_path)
        except OSError as exc:
            self.configs.insert(idx, config)
            QMessageBox.warning(
                self,
                "Speichern fehlgeschlagen",
                f"Die Konfiguration konnte nicht gespeichert werden:\n{exc}",
            )
            return
        self.list_configs.takeItem(self.list_configs.currentRow())
        self.changed = True

    def _create(self) -> None:
        """Validate the form, create and save the config and select it.

        Requires a unique name (case-insensitive) and, if given, an existing folder.
        """
        name = self.inp_name.text().strip()
        if not name:
            QMessageBox.warning(self, "Fehler", "Name ist erforderlich.")
            return
        if name_in_use(self.configs, name):
            QMessageBox.warning(
                self, "Fehler", "Eine Mediathek mit diesem Namen existiert bereits."
            )
            return
        folder = self.inp_folder.text().strip()
        if folder and not os.path.isdir(folder):
            QMessageBox.warning(self, "Fehler", "Der Ordner existiert nicht.")
            return

        config = create_config(
            name, self.combo_mode.currentData(), folder, self.configs
        )
        self.configs.append(config)
        try:
            save_configs(self.configs, config.db_path)
        except OSError as exc:
            self.configs.pop()
            QMessageBox.warning(
                self,
                "Speichern fehlgeschlagen",
                f"Die Konfiguration konnte nicht gespeichert werden:\n{exc}",
            )
            return
        self.selected_config = config
        self.accept()


class EditConfigDialog(QDialog):
    """Edit the name, mode and local folder of one config in place.

    The database path never changes, so ratings and groups stay attached.
    Stick configs keep their stick binding; their folder is changed through
    :class:`StickDialog` instead. The caller saves the configs file.
    """

    def __init__(
        self, parent: QWidget | None, config: VaultConfig, configs: list[VaultConfig]
    ) -> None:
        """Initialize the form with the current values of ``config``.

        Args:
            parent: Parent window.
            config: The config to edit; changed only when the dialog is accepted.
            configs: All configs, used to keep names unique.
        """
        super().__init__(parent)
        self.config = config
        self.configs = configs
        self.setWindowTitle("Mediathek bearbeiten")
        self.setMinimumWidth(480)

        layout = form_layout(self, 10)

        layout.addWidget(field_label("Name"))
        self.inp_name = QLineEdit(config.name)
        layout.addWidget(self.inp_name)

        layout.addWidget(field_label("Modus"))
        self.combo_mode = QComboBox()
        self.combo_mode.addItem("Normale Medien", MODE_NORMAL)
        self.combo_mode.addItem("KI-Bilder", MODE_AI)
        self.combo_mode.setCurrentIndex(self.combo_mode.findData(config.mode))
        layout.addWidget(self.combo_mode)

        layout.addWidget(field_label("Ordner"))
        folder_row = QHBoxLayout()
        folder_row.setSpacing(8)
        self.inp_folder = QLineEdit(config.folder)
        self.inp_folder.setPlaceholderText("Ordner (optional)")
        btn_folder = button("Ordner wählen…", "secondary", self._choose_folder)
        folder_row.addWidget(self.inp_folder)
        folder_row.addWidget(btn_folder)
        layout.addLayout(folder_row)
        if config.volume_uuid:
            self.inp_folder.setText(config.folder_rel)
            self.inp_folder.setEnabled(False)
            btn_folder.setEnabled(False)
            layout.addWidget(
                hint_label(
                    "Liegt auf einem Stick; den Ordner über „Vom Stick…“ ändern.",
                    "MutedLabel",
                )
            )

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch()
        buttons.addWidget(button("Abbrechen", "ghost", self.reject))
        buttons.addWidget(button("Speichern", "primary", self._save))
        layout.addLayout(buttons)

    def _choose_folder(self) -> None:
        """Pick a new local media folder."""
        folder = QFileDialog.getExistingDirectory(
            self, "Ordner wählen", self.inp_folder.text()
        )
        if folder:
            self.inp_folder.setText(folder)

    def _save(self) -> None:
        """Validate the form, write the values into the config and close.

        Requires a non-empty name that no other config uses and, for local
        configs, an existing folder when one is given.
        """
        name = self.inp_name.text().strip()
        if not name:
            QMessageBox.warning(self, "Fehler", "Name ist erforderlich.")
            return
        if name_in_use(self.configs, name, exclude=self.config):
            QMessageBox.warning(
                self, "Fehler", "Eine Mediathek mit diesem Namen existiert bereits."
            )
            return
        folder = self.inp_folder.text().strip()
        if not self.config.volume_uuid:
            if folder and not os.path.isdir(folder):
                QMessageBox.warning(self, "Fehler", "Der Ordner existiert nicht.")
                return
            if folder != self.config.folder:
                self.config.folder = folder
                self.config.folder_last_sync = ""
        self.config.name = name
        self.config.mode = self.combo_mode.currentData()
        self.accept()


class FolderPreviewDialog(QDialog):
    """Show the files found in the config folder before they are imported.

    Displays every file as a checked icon with its name; accepting imports the
    files that are still checked. Used by :class:`mediavault.gui.folder_sync.FolderSync`.
    """

    THUMB = 96

    def __init__(self, parent: QWidget | None, paths: list[str]) -> None:
        """Initialize the thumbnail grid from the found image paths."""
        super().__init__(parent)
        self.setWindowTitle("Neue Bilder importieren")
        self.resize(760, 600)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        found = plural(len(paths), "neues Bild", "neue Bilder")
        heading = QLabel(f"{found} gefunden")
        heading.setObjectName("DialogTitle")
        layout.addWidget(heading)

        hint = hint_label("Häkchen = wird importiert. Nur Bilder mit KI-Metadaten werden übernommen.")
        layout.addWidget(hint)

        self.list_files = QListWidget()
        self.list_files.setViewMode(QListWidget.ViewMode.IconMode)
        self.list_files.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list_files.setMovement(QListWidget.Movement.Static)
        self.list_files.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.list_files.setWordWrap(True)
        for path in paths:
            item = QListWidgetItem(os.path.basename(path))
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setCheckState(Qt.CheckState.Checked)
            item.setToolTip(path)
            self.list_files.addItem(item)
        layout.addWidget(self.list_files, 1)

        buttons = QHBoxLayout()
        buttons.addStretch()
        btn_cancel = button("Abbrechen", "ghost", self.reject)
        self.btn_import = button("", "primary", self.accept)
        buttons.addWidget(btn_cancel)
        buttons.addWidget(self.btn_import)
        layout.addLayout(buttons)
        self._update_count()
        self.list_files.itemChanged.connect(lambda _item: self._update_count())
        # One preview per event loop turn, so the dialog opens at once.
        self._pending = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._load_next)
        self._timer.start(0)

    def selected_paths(self) -> list[str]:
        """Return the files that are still checked."""
        items = map(self.list_files.item, range(self.list_files.count()))
        return [
            item.data(Qt.ItemDataRole.UserRole)
            for item in items
            if item.checkState() == Qt.CheckState.Checked
        ]

    def _update_count(self) -> None:
        """Show the number of checked files on the import button."""
        count = len(self.selected_paths())
        self.btn_import.setText(f"{count} importieren")
        self.btn_import.setEnabled(count > 0)

    def _load_next(self) -> None:
        """Load the next preview, scaled down while decoding."""
        item = self.list_files.item(self._pending)
        self._pending += 1
        if item is None:
            self._timer.stop()
            return
        reader = QImageReader(item.data(Qt.ItemDataRole.UserRole))
        size = QSize(2 * self.THUMB, 2 * self.THUMB)
        reader.setScaledSize(
            reader.size().scaled(size, Qt.AspectRatioMode.KeepAspectRatio)
        )
        self.list_files.blockSignals(True)  # an icon is no changed check mark
        item.setIcon(QIcon(QPixmap.fromImage(reader.read())))
        self.list_files.blockSignals(False)

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Grow the thumbnails with the window height."""
        super().resizeEvent(event)
        thumb = min(2 * self.THUMB, max(self.THUMB, self.height() // 5))
        self.list_files.setIconSize(QSize(thumb, thumb))
        cell = QSize(thumb + 54, thumb + 44)
        self.list_files.setGridSize(cell)
        # Equal items keep their places while the previews are still loading.
        self.list_files.blockSignals(True)
        for row in range(self.list_files.count()):
            self.list_files.item(row).setSizeHint(cell)
        self.list_files.blockSignals(False)


class AnalysisDialog(QDialog):
    """Read-only local prompt statistics for the current AI config.

    Shows the result of :func:`ai_meta.summarize_prompts`: counts and averages,
    top tags, models, samplers, the best-rated tags and prompts.
    """

    def __init__(self, parent: QWidget | None, db: MediaDatabase) -> None:
        """Initialize the dialog from the database entries."""
        super().__init__(parent)
        self.setWindowTitle("Prompt-Analyse")
        self.setMinimumSize(560, 600)
        self.resize(620, 700)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(10)

        text = QTextEdit()
        text.setReadOnly(True)
        text.setHtml(self._build_html(summarize_prompts(db.entries)))
        layout.addWidget(text)

        btn_close = button("Schließen", "secondary", self.accept)
        layout.addWidget(btn_close, alignment=Qt.AlignmentFlag.AlignRight)

    @staticmethod
    def _build_html(summary: dict[str, Any]) -> str:
        """Format the summary dictionary as rich text; all user text is HTML-escaped."""
        if not summary["count"]:
            return "<h2>Prompt-Analyse</h2><p>Keine KI-Bilder mit Prompt gefunden.</p>"

        def listing(rows: list[Any], formatter: Callable[[Any], str]) -> str:
            """Join formatted rows with line breaks, or a dash when there are none."""
            return "<br>".join(formatter(row) for row in rows) or "–"

        def counted(row: Any) -> str:
            """Format a ``(name, count)`` row as "name (n×)"."""
            return f"{escape(row[0])} ({row[1]}×)"

        tags = listing(summary["top_tags"], counted)
        models = listing(summary["models"], counted)
        samplers = listing(summary["samplers"], counted)
        scored = listing(
            summary["top_tags_by_score"],
            lambda row: f"{escape(row[0])} · Ø {row[2]:.0f} ({row[1]}×)",
        )
        prompts = listing(
            summary["top_prompts"],
            lambda row: (
                f"<b>{escape(row['title'])}</b> ({row['score']}) – "
                f"{escape(row['prompt'])}"
            ),
        )
        return (
            "<h2>Prompt-Analyse</h2>"
            f"<p><b>{summary['count']}</b> Bilder mit Prompt · "
            f"Ø Score <b>{summary['average_score']:.0f}/100</b> · "
            f"Ø Prompt-Länge {summary['average_prompt_length']:.0f} Zeichen</p>"
            f"<h3>Top-Tags</h3><p>{tags}</p>"
            f"<h3>Modelle</h3><p>{models}</p>"
            f"<h3>Sampler</h3><p>{samplers}</p>"
            f"<h3>Tags nach Score (min. 3×)</h3><p>{scored}</p>"
            f"<h3>Bestbewertete Prompts</h3><p>{prompts}</p>"
        )
