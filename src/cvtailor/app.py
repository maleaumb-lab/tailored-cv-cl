from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Tuple

from . import db, settings
from .api import Api

# Resolved from this file, never from the current folder (Finder starts apps in /).
UI_INDEX = Path(__file__).resolve().parent / "ui" / "index.html"

# "#desktop" tells bridge.js to wait for pywebview instead of using its browser mock.
# pywebview serves the ui folder over its own local HTTP server, so ES modules and
# fetch() of the i18n files work.
START_URL = str(UI_INDEX) + "#desktop"

BACKGROUND = {"light": "#F6F1E7", "dark": "#1E1712"}

PREFERRED_SIZE = (1180, 780)
MIN_SIZE = (900, 600)
FALLBACK_SIZE = (1100, 680)  # when the screen size is unknown
SCREEN_MARGIN = 40  # points left free around the window


def visible_screen_size() -> Optional[Tuple[float, float]]:
    """Width and height of the main screen without the menu bar and the Dock, or None."""
    try:
        from AppKit import NSScreen  # macOS 10.0+

        screen = NSScreen.mainScreen()
        if screen is None:
            return None
        size = screen.visibleFrame().size
        return (float(size.width), float(size.height))
    except Exception:
        return None


def initial_size(visible: Optional[Tuple[float, float]]) -> Tuple[int, int]:
    """The preferred window size, made smaller to fit ``visible`` with a margin.

    A 12-inch MacBook shows 1280 x 800 points by default; with the menu bar and
    the Dock, a 780-point-tall window would not fit.
    """
    if not visible or visible[0] <= 0 or visible[1] <= 0:
        return FALLBACK_SIZE
    width = min(PREFERRED_SIZE[0], int(visible[0]) - SCREEN_MARGIN)
    height = min(PREFERRED_SIZE[1], int(visible[1]) - SCREEN_MARGIN)
    return (max(MIN_SIZE[0], width), max(MIN_SIZE[1], height))


def main() -> None:
    import webview

    conn = db.open_db()
    api = Api(conn)
    theme = settings.get(conn, "theme", "system")
    width, height = initial_size(visible_screen_size())
    window = webview.create_window(
        "CV Tailor",
        START_URL,
        js_api=api,
        width=width,
        height=height,
        min_size=MIN_SIZE,
        background_color=BACKGROUND.get(theme, BACKGROUND["light"]),
    )
    api.attach_window(window)
    webview.start(debug=os.environ.get("CVT_DEBUG") == "1")
