from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

APP_FOLDER = "Tailored CV + CL"
# LEGACY: the app's working name before it was renamed. It appears here only so that
# one test install made under that name keeps its data (see _migrate_legacy_folder).
LEGACY_APP_FOLDER = "CV Tailor"


def _migrate_legacy_folder(support: Path) -> None:
    """Move the old data folder (LEGACY_APP_FOLDER) to ``<support>/Tailored CV + CL``, once.

    Only when the new folder does not exist and the old one does. An atomic rename, so the
    data is either all moved or not at all; on failure the app starts with a new empty folder.
    """
    new = support / APP_FOLDER
    old = support / LEGACY_APP_FOLDER
    if new.exists() or not old.is_dir():
        return
    try:
        os.rename(str(old), str(new))
    except OSError as exc:
        log.warning("could not move %s to %s: %s", old, new, exc)


def data_dir() -> Path:
    env = os.environ.get("TAILORED_DATA_DIR")
    if env:
        p = Path(env)
    else:
        support = Path.home() / "Library" / "Application Support"
        _migrate_legacy_folder(support)
        p = support / APP_FOLDER
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    return data_dir() / "app.db"


def profile_files_dir(profile_id: str) -> Path:
    base = data_dir() / "files" / profile_id
    (base / "originals").mkdir(parents=True, exist_ok=True)
    (base / "exports").mkdir(parents=True, exist_ok=True)
    return base


def profile_photos_dir(profile_id: str) -> Path:
    """Photos used by this profile's résumés (the header names a file in here)."""
    photos = profile_files_dir(profile_id) / "photos"
    photos.mkdir(parents=True, exist_ok=True)
    return photos


def runtime_dir() -> Path:
    p = data_dir() / "runtime"
    p.mkdir(parents=True, exist_ok=True)
    return p
