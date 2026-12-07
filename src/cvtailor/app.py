from __future__ import annotations

import os
from pathlib import Path

from . import db, settings
from .api import Api

# Resolved from this file, never from the current folder (Finder starts apps in /).
UI_INDEX = Path(__file__).resolve().parent / "ui" / "index.html"

# "#desktop" tells bridge.js to wait for pywebview instead of using its browser mock.
# pywebview serves the ui folder over its own local HTTP server, so ES modules and
# fetch() of the i18n files work.
START_URL = str(UI_INDEX) + "#desktop"

BACKGROUND = {"light": "#F5F7F6", "dark": "#101514"}


def main() -> None:
    import webview

    conn = db.open_db()
    api = Api(conn)
    theme = settings.get(conn, "theme", "system")
    window = webview.create_window(
        "CV Tailor",
        START_URL,
        js_api=api,
        width=1180,
        height=780,
        min_size=(960, 640),
        background_color=BACKGROUND.get(theme, BACKGROUND["light"]),
    )
    api.attach_window(window)
    webview.start(debug=os.environ.get("CVT_DEBUG") == "1")
