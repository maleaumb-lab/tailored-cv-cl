"""The main window's first size fits the screen it opens on."""
from __future__ import annotations

import sys

import pytest

from tailored import app


@pytest.mark.parametrize(
    "visible,expected",
    [
        # 12-inch MacBook default: 1280 x 800, minus menu bar and Dock
        ((1280, 705), (1180, 665)),
        # 13-inch at 1440 x 900 with the Dock hidden
        ((1440, 875), (1180, 780)),
        # big screen: the preferred size
        ((2560, 1415), (1180, 780)),
        # narrower than preferred
        ((1100, 900), (1060, 780)),
        # smaller than the minimum: the minimum
        ((800, 500), (900, 600)),
        # fractional points
        ((1280.0, 704.5), (1180, 664)),
    ],
)
def test_initial_size_fits_the_visible_screen(visible, expected):
    assert app.initial_size(visible) == expected


@pytest.mark.parametrize("visible", [None, (0, 0), (-5, 700), (1280, 0)])
def test_initial_size_falls_back_without_a_usable_screen(visible):
    assert app.initial_size(visible) == (1100, 680)


def test_min_size_is_lower_than_any_initial_size():
    assert app.MIN_SIZE == (900, 600)


def test_visible_screen_size_is_none_without_appkit(monkeypatch):
    monkeypatch.setitem(sys.modules, "AppKit", None)  # import AppKit now fails
    assert app.visible_screen_size() is None


def test_visible_screen_size_reads_the_main_screen(monkeypatch):
    class Size:
        width = 1280.0
        height = 705.0

    class Frame:
        size = Size()

    class Screen:
        def visibleFrame(self):
            return Frame()

    class NSScreen:
        @staticmethod
        def mainScreen():
            return Screen()

    fake = type(sys)("AppKit")
    fake.NSScreen = NSScreen
    monkeypatch.setitem(sys.modules, "AppKit", fake)
    assert app.visible_screen_size() == (1280.0, 705.0)


def test_visible_screen_size_is_none_without_a_main_screen(monkeypatch):
    class NSScreen:
        @staticmethod
        def mainScreen():
            return None

    fake = type(sys)("AppKit")
    fake.NSScreen = NSScreen
    monkeypatch.setitem(sys.modules, "AppKit", fake)
    assert app.visible_screen_size() is None


def test_start_url_carries_the_opening_screen_hints():
    assert app.start_url(True, "fr") == app.START_URL + "&splash=1&lang=fr"
    assert app.start_url(False, "en") == app.START_URL + "&splash=0&lang=en"
    assert app.START_URL.endswith("index.html#desktop")


def test_window_background_follows_the_opening_screen_then_the_theme():
    assert app.window_background(True, "dark") == app.SPLASH_BACKGROUND
    assert app.window_background(False, "dark") == "#1E1712"
    assert app.window_background(False, "light") == "#F6F1E7"
    assert app.window_background(False, "system") == "#F6F1E7"
    assert app.window_background(False, None) == "#F6F1E7"
