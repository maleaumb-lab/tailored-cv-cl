"""The welcome tour: for which app version it was last skipped or finished (one settings row).

It starts by itself once per version of the app, for the whole app (not per profile): on a
fresh install (nothing stored) and after each new release (another version stored). No migration.
"""
from __future__ import annotations

import sqlite3

from . import __version__, db, settings

KEY = "tour_version"


def is_due(conn: sqlite3.Connection, version: str = __version__) -> bool:
    with db.LOCK:
        return settings.get(conn, KEY) != version


def mark_seen(conn: sqlite3.Connection, version: str = __version__) -> None:
    with db.LOCK:
        settings.set(conn, KEY, version)
