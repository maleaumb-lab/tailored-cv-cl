"""The system's file dialogs and Finder, for the Api. Never call these under ``db.LOCK``:
the dialog waits for the user."""
from __future__ import annotations

import os
import subprocess
from typing import Any, Optional

# pywebview's webview.FileDialog values (checked in the tests), so importing this module does
# not import pywebview.
OPEN = 10
SAVE = 30
ZIP_TYPES = ("Tailored data (*.zip)",)


class NoWindow(Exception):
    """There is no window to show a dialog in (tests, or the window is closing)."""


def _first(result: Any) -> Optional[str]:
    if isinstance(result, (list, tuple)):
        result = result[0] if result else None
    return result if isinstance(result, str) and result else None


def save_path(window: Any, filename: str) -> Optional[str]:
    """The path the user chose in a Save dialog, or None when they cancelled."""
    if window is None:
        raise NoWindow()
    return _first(window.create_file_dialog(SAVE, save_filename=filename))


def open_path(window: Any) -> Optional[str]:
    """The .zip the user chose in an Open dialog, or None when they cancelled."""
    if window is None:
        raise NoWindow()
    return _first(window.create_file_dialog(OPEN, allow_multiple=False, file_types=ZIP_TYPES))


def reveal(path: str) -> None:
    """Show the file selected in a Finder window. Only an absolute path (never an option)."""
    if not os.path.isabs(path):
        raise ValueError("reveal needs an absolute path")
    subprocess.run(["/usr/bin/open", "-R", path], check=False, timeout=10)
