"""What happens around the app's start: the log file, and a crash that leaves evidence.

A double-clicked app has no terminal, so an exception at start-up (a missing or
broken pywebview or pyobjc, a database problem) would otherwise end the app in
silence. ``run()`` writes such an exception to ``crash.log`` in the data folder
and tells the user in a native dialog.

Standard library only (plus ``paths`` and the version): the libraries that
failed must not be needed to report the failure.
"""
from __future__ import annotations

import json
import logging
import logging.handlers
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import List, Optional

from . import __version__, paths, update_watch

LOG_NAME = "tailored.log"
CRASH_NAME = "crash.log"
LOG_MAX_BYTES = 1024 * 1024
LOG_BACKUPS = 2
CRASH_LIMIT_BYTES = 1024 * 1024
DIALOG_TIMEOUT = 600
# A window closed sooner without its page starting may just be a slow start the user gave up
# on: the update watch then stays pending instead of asking for a rollback.
NO_START_SECONDS = 15.0
HANDLER_MARK = "_tailored_log"

I18N_DIR = Path(__file__).resolve().parent / "ui" / "i18n"
DIALOG_KEY = "startup.crash_dialog"
# Used only when the translation files themselves cannot be read.
DIALOG_FALLBACK = (
    "Tailored CV + CL could not start. A file named crash.log was saved in {folder}. "
    "Please send it to the person who gave you the app."
)


def _folder() -> Path:
    """The data folder, or the temporary folder when the data folder cannot be made."""
    try:
        return paths.data_dir()
    except Exception:
        return Path(tempfile.gettempdir())


def setup_logging() -> Optional[logging.handlers.RotatingFileHandler]:
    """Send WARNING and above to ``<data_dir>/tailored.log`` (1 MB, 2 backups). Never raises."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, HANDLER_MARK, False):
            root.removeHandler(handler)
            handler.close()
    try:
        handler = logging.handlers.RotatingFileHandler(
            str(_folder() / LOG_NAME),
            maxBytes=LOG_MAX_BYTES,
            backupCount=LOG_BACKUPS,
            encoding="utf-8",
        )
    except Exception:
        return None
    handler.setLevel(logging.WARNING)
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    setattr(handler, HANDLER_MARK, True)
    root.addHandler(handler)
    return handler


def _macos_version() -> str:
    try:
        return "%s (%s)" % (platform.mac_ver()[0] or "unknown", platform.machine())
    except Exception:
        return "unknown"


def write_crash_log(exc: BaseException) -> Path:
    """Append the exception, its traceback and the versions to ``crash.log``."""
    path = _folder() / CRASH_NAME
    lines = [
        "==== %s ====" % time.strftime("%Y-%m-%d %H:%M:%S"),
        "Tailored CV + CL %s" % __version__,
        "macOS %s" % _macos_version(),
        "Python %s" % sys.version.replace("\n", " "),
        "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).rstrip(),
        "",
    ]
    try:
        if path.exists() and path.stat().st_size > CRASH_LIMIT_BYTES:
            path.write_bytes(path.read_bytes()[-CRASH_LIMIT_BYTES // 2:])
        with open(str(path), "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    except Exception:
        try:
            sys.stderr.write("\n".join(lines) + "\n")
        except Exception:
            pass
    return path


# ---------- the dialog ----------


def parse_apple_languages(output: str) -> List[str]:
    """The list printed by ``defaults read -g AppleLanguages``, e.g. ``("fr-FR", "en")``."""
    found = []
    for line in output.splitlines():
        item = line.strip().rstrip(",").strip().strip('"')
        if item and item not in ("(", ")"):
            found.append(item)
    return found


def _appkit_languages() -> List[str]:
    from Foundation import NSLocale  # pyobjc: may be the very thing that is broken

    return [str(x) for x in NSLocale.preferredLanguages()]


def system_language() -> str:
    """``"fr"`` or ``"en"``, from the macOS language list. Never raises."""
    preferred: List[str] = []
    try:
        preferred = _appkit_languages()
    except Exception:
        preferred = []
    if not preferred:
        try:
            done = subprocess.run(
                ["defaults", "read", "-g", "AppleLanguages"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
            preferred = parse_apple_languages(done.stdout.decode("utf-8", "replace"))
        except Exception:
            preferred = []
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        if os.environ.get(var):
            preferred.append(os.environ[var])
    for tag in preferred:
        base = re.split(r"[-_.]", str(tag))[0].lower()
        if base in ("en", "fr"):
            return base
    return "en"


def dialog_text(language: str, folder: Path) -> str:
    try:
        table = json.loads((I18N_DIR / ("%s.json" % language)).read_text(encoding="utf-8"))
        template = table[DIALOG_KEY]
    except Exception:
        template = DIALOG_FALLBACK
    return template.replace("{folder}", str(folder))


def show_crash_dialog(folder: Path) -> None:
    """Native stop dialog through ``osascript``. Best effort: never raises."""
    try:
        message = dialog_text(system_language(), folder)
        subprocess.run(
            [
                "osascript",
                "-e", "on run argv",
                "-e", 'display dialog (item 1 of argv) with title "Tailored CV + CL" buttons {"OK"} default button "OK" with icon stop',
                "-e", "end run",
                message,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=DIALOG_TIMEOUT,
            check=False,
        )
    except Exception:
        pass


def report_crash(exc: BaseException) -> None:
    try:
        path = write_crash_log(exc)
        show_crash_dialog(path.parent)
    except Exception:
        pass


def run() -> int:
    """Start the app; on any exception leave crash.log, show the dialog, return 1."""
    setup_logging()
    opened = time.monotonic()
    try:
        from . import app

        app.main()
    except Exception as exc:
        update_watch.failed("crash")  # before the dialog, which waits for the user
        report_crash(exc)
        return 1
    # The window stayed open a while and its page never started (a blank window).
    if update_watch.pending() and time.monotonic() - opened >= NO_START_SECONDS:
        update_watch.failed("no_start")
    return 0
