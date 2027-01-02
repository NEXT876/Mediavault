"""Tests for the sidebar's page highlight and mode-dependent sections."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from mediavault.gui.sidebar import DOWNLOADS, WHEEL, Sidebar  # noqa: E402
from mediavault.models import MediaType  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def sidebar(app, tmp_path, monkeypatch):
    # Keep the collapsible section's state out of the real user settings.
    path = str(tmp_path / "settings.ini")
    monkeypatch.setattr(
        "mediavault.gui.collapsible.QSettings",
        lambda *_args: QSettings(path, QSettings.Format.IniFormat),
    )
    return Sidebar()


def _checked(sidebar):
    return {
        "image": sidebar._view_buttons[MediaType.IMAGE].isChecked(),
        "video": sidebar._view_buttons[MediaType.VIDEO].isChecked(),
        "downloads": sidebar._btn_downloads.isChecked(),
        "wheel": sidebar._btn_wheel.isChecked(),
    }


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        (MediaType.IMAGE, "image"),
        (MediaType.VIDEO, "video"),
        (DOWNLOADS, "downloads"),
        (WHEEL, "wheel"),
    ],
)
def test_set_page_checks_exactly_one_button(sidebar, page, expected):
    sidebar.set_page(page)
    checked = _checked(sidebar)
    assert checked.pop(expected)
    assert not any(checked.values())


def test_online_section_only_outside_ai_mode(sidebar):
    sidebar.set_plugins([("a", "A")])
    sidebar.set_mode(ai=False, has_folder=False)
    assert not sidebar._online_section.isHidden()
    sidebar.set_mode(ai=True, has_folder=False)
    assert sidebar._online_section.isHidden()


def test_wheel_button_emits_request(sidebar):
    calls = []
    sidebar.wheel_requested.connect(lambda: calls.append(True))
    sidebar._btn_wheel.click()
    assert calls == [True]


def test_online_section_hidden_without_plugins(sidebar):
    sidebar.set_plugins([])
    assert not sidebar._online_section.isVisibleTo(sidebar)


def test_one_button_per_plugin(sidebar):
    sidebar.set_plugins([("a", "A"), ("b", "B")])
    assert sidebar._online_section.isVisibleTo(sidebar)
    assert [btn.text() for btn in sidebar._plugin_buttons.values()] == [
        "⬇  A",
        "⬇  B",
    ]
    clicked = []
    sidebar.plugin_requested.connect(clicked.append)
    sidebar._plugin_buttons["b"].click()
    assert clicked == ["b"]


def test_set_plugins_replaces_old_buttons(sidebar):
    sidebar.set_plugins([("a", "A")])
    sidebar.set_plugins([("b", "B")])
    assert list(sidebar._plugin_buttons) == ["b"]


def test_plugin_loading_text(sidebar):
    sidebar.set_plugins([("a", "A")])
    sidebar.set_plugin_loading("a", True)
    button = sidebar._plugin_buttons["a"]
    assert (button.text(), button.isEnabled()) == ("⬇  Lade Posts …", False)
    sidebar.set_plugin_loading("a", False)
    assert (button.text(), button.isEnabled()) == ("⬇  A", True)
    sidebar.set_plugin_loading("unknown", True)  # no error for stale keys


def test_online_section_stays_hidden_without_plugins_in_normal_mode(sidebar):
    sidebar.set_plugins([])
    sidebar.set_mode(ai=False, has_folder=False)
    assert sidebar._online_section.isHidden()


def test_set_plugins_keeps_section_hidden_in_ai_mode(sidebar):
    sidebar.set_mode(ai=True, has_folder=False)
    sidebar.set_plugins([("a", "A")])
    assert sidebar._online_section.isHidden()


def test_theme_menu_marks_the_active_theme_and_requests_any(sidebar):
    sidebar.set_theme("neon", "dark")

    assert sidebar._btn_theme.text() == "✦"
    assert sidebar._btn_theme.toolTip() == "Neon-Theme – klicken zum Wechseln"

    asked = []
    sidebar.theme_requested.connect(asked.append)
    actions = sidebar.theme_menu().actions()
    assert [a.isChecked() for a in actions] == [False, False, True]
    actions[1].trigger()
    assert asked == ["light"]


@pytest.mark.parametrize("ai", [False, True])
def test_folder_sync_button_for_every_config_with_a_folder(sidebar, ai):
    sidebar.set_mode(ai=ai, has_folder=True)
    assert not sidebar._btn_sync.isHidden()
    sidebar.set_mode(ai=ai, has_folder=False)
    assert sidebar._btn_sync.isHidden()


def test_open_web_import_keeps_bottom_buttons_in_place(sidebar):
    sidebar.set_plugins([(f"p{i}", f"Plugin {i}") for i in range(6)])
    sidebar.resize(250, 600)
    sidebar.show()
    sidebar._online_section.set_expanded(False, persist=False)
    QApplication.processEvents()
    bottom = sidebar._btn_theme.geometry()
    sidebar._online_section.set_expanded(True, persist=False)
    QApplication.processEvents()
    assert sidebar._btn_theme.geometry() == bottom
    assert bottom.bottom() < sidebar.height()


def test_fits_a_720px_window_with_web_import_open(sidebar):
    sidebar.set_plugins([("a", "Rule34"), ("b", "Demo")])
    sidebar.set_mode(ai=False, has_folder=True)
    sidebar._online_section.set_expanded(True, persist=False)
    sidebar.resize(250, 720)
    sidebar.show()
    QApplication.processEvents()
    assert sidebar._scroll.verticalScrollBar().maximum() == 0
