from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

from . import db, settings
from .api import LANGUAGES, Api, system_language

# Resolved from this file, never from the current folder (Finder starts apps in /).
UI_INDEX = Path(__file__).resolve().parent / "ui" / "index.html"

# "#desktop" tells bridge.js to wait for pywebview instead of using its browser mock.
# pywebview serves the ui folder over its own local HTTP server, so ES modules and
# fetch() of the i18n files work.
START_URL = str(UI_INDEX) + "#desktop"

# The window's colour before the page paints: the opening screen's, else the theme's.
BACKGROUND = {"light": "#F6F1E7", "dark": "#1E1712"}
SPLASH_BACKGROUND = "#24392B"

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


def start_url(splash: bool, language: str) -> str:
    """START_URL plus what the opening screen needs before the bridge is ready.

    bridge.js reads it back (launchHints); pywebview drops the "#..." part when it works
    out the folder to serve.
    """
    return "%s&splash=%d&lang=%s" % (START_URL, 1 if splash else 0, language)


def window_background(splash: bool, theme: object) -> str:
    if splash:
        return SPLASH_BACKGROUND
    return BACKGROUND.get(theme, BACKGROUND["light"]) if isinstance(theme, str) else BACKGROUND["light"]


# Run in the page when the window is asked to close while the editor holds unsaved changes:
# it asks Save / Discard / Cancel and calls Api.app_quit for the first two.
CONFIRM_QUIT_SCRIPT = "window.__tailoredConfirmQuit && window.__tailoredConfirmQuit()"


def _in_background(fn: Callable[[], Any]) -> None:
    threading.Thread(target=fn, daemon=True).start()


def guard_closing(window: Any, api: Api, run: Callable[[Callable[[], Any]], None] = _in_background) -> None:
    """Closing the window (or Command+Q) with unsaved editor changes asks the page first.

    pywebview runs the closing handlers on the main thread and waits for them, so the page
    cannot be asked from inside one (evaluate_js would wait for that same thread). The page
    tells Api whether it holds unsaved changes as they come and go; the handler reads that
    flag, cancels the close, and asks the page from another thread once it has returned.
    """

    def on_closing() -> bool:
        if api._close_allowed():
            return True
        run(lambda: window.evaluate_js(CONFIRM_QUIT_SCRIPT))
        return False

    window.events.closing += on_closing


def main() -> None:
    import webview

    conn = db.open_db()
    api = Api(conn)
    theme = settings.get(conn, "theme", "system")
    splash = settings.get(conn, "splash", True) is not False
    language = settings.get(conn, "language")
    if language not in LANGUAGES:
        language = system_language()
    width, height = initial_size(visible_screen_size())
    window = webview.create_window(
        "Tailored CV + CL",
        start_url(splash, language),
        js_api=api,
        width=width,
        height=height,
        min_size=MIN_SIZE,
        background_color=window_background(splash, theme),
    )
    api.attach_window(window)
    guard_closing(window, api)
    webview.start(debug=os.environ.get("TAILORED_DEBUG") == "1")
