"""The first start of a freshly updated version, reported to the launcher.

After applying an update, the launcher (bootstrap/launch.py) writes a small watch file and
names it in TAILORED_UPDATE_WATCH before it execs the app. The app clears the file once its
page has started (``started``, from Api.boot), or marks it failed when it could not start
(``failed``): a crash at start, written before the crash dialog waits for the user, or a window
closed before the page ever started. The next launch rolls back only a release marked failed;
a force-quit or any other kill leaves the file pending and never causes a rollback.

Standard library only, and nothing here ever raises.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

ENV = "TAILORED_UPDATE_WATCH"


def _path() -> Optional[Path]:
    value = os.environ.get(ENV)
    return Path(value) if value else None


def pending() -> bool:
    """True while the watch file is there and not marked failed."""
    path = _path()
    try:
        return path is not None and json.loads(path.read_text(encoding="utf-8")).get("state") == "pending"
    except (OSError, ValueError, AttributeError):
        return False


def started() -> None:
    """The page started: this version works, stop watching it."""
    path = _path()
    if path is None:
        return
    try:
        path.unlink()
    except OSError:
        pass


def failed(reason: str) -> None:
    """This version could not start: the next launch may go back to the previous one."""
    path = _path()
    if path is None or not path.exists():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return
        data.update(state="failed", reason=str(reason))
        partial = path.with_name(path.name + ".partial")
        partial.write_text(json.dumps(data), encoding="utf-8")
        partial.replace(path)
    except (OSError, ValueError):
        pass
