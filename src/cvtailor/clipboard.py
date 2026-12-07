"""Copy text to the macOS clipboard from Python.

The web view's own ways to copy can fail on older WebKit: the async clipboard
API may be refused, and ``execCommand('copy')`` after an awaited refusal may no
longer count as a click. Python writes the text straight to the system
pasteboard instead.

APIs used, with their minimum macOS version:
- ``NSPasteboard generalPasteboard``, ``clearContents``,
  ``setString:forType:`` and ``NSPasteboardTypeString``: macOS 10.6.
- ``/usr/bin/pbcopy``, used when AppKit cannot be loaded or refuses: every macOS.
"""
from __future__ import annotations

import logging
import os
import subprocess
import threading
from typing import Any, Callable, Dict

log = logging.getLogger(__name__)

MAX_CHARS = 2000000
MAIN_THREAD_TIMEOUT = 5.0  # seconds to wait for the main thread
PBCOPY = "/usr/bin/pbcopy"
PBCOPY_TIMEOUT = 10


class ClipboardError(Exception):
    """Neither AppKit nor pbcopy could copy the text."""


def _write_pasteboard(text: str) -> bool:
    """Main thread only. True when the pasteboard took the text."""
    from AppKit import NSPasteboard, NSPasteboardTypeString

    board = NSPasteboard.generalPasteboard()
    board.clearContents()
    return bool(board.setString_forType_(text, NSPasteboardTypeString))


def _call_after(fn: Callable[[], None]) -> None:
    """Queue ``fn`` on the GUI main thread, as pywebview's Cocoa backend does."""
    from PyObjCTools import AppHelper

    AppHelper.callAfter(fn)


def _on_main_thread(fn: Callable[[], Any]) -> Any:
    """Run ``fn`` on the main thread and return its result (or raise its error)."""
    if threading.current_thread() is threading.main_thread():
        return fn()
    done = threading.Event()
    box: Dict[str, Any] = {}

    def run() -> None:
        try:
            box["value"] = fn()
        except Exception as exc:
            box["error"] = exc
        finally:
            done.set()

    _call_after(run)
    if not done.wait(MAIN_THREAD_TIMEOUT):
        raise TimeoutError("the main thread did not answer in time")
    if "error" in box:
        raise box["error"]
    return box["value"]


def _pbcopy(text: str) -> bool:
    # pbcopy decodes its input with the locale; a Finder-started app may have none.
    env = dict(os.environ, LANG="en_US.UTF-8", LC_ALL="en_US.UTF-8")
    try:
        done = subprocess.run(
            [PBCOPY],
            input=text.encode("utf-8"),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=PBCOPY_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("pbcopy could not run: %s", exc)
        return False
    if done.returncode != 0:
        log.warning("pbcopy exited with %s", done.returncode)
        return False
    return True


def copy(text: str) -> None:
    """Put ``text`` on the clipboard. Raises ClipboardError when nothing worked."""
    try:
        if _on_main_thread(lambda: _write_pasteboard(text)):
            return
        log.warning("the pasteboard refused the text; trying pbcopy")
    except Exception as exc:
        log.warning("the pasteboard is unavailable (%s); trying pbcopy", exc)
    if not _pbcopy(text):
        raise ClipboardError("Neither the pasteboard nor pbcopy could copy the text.")
