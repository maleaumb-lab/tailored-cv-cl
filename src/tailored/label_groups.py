"""Keyword label groups: a profile's groups ("Leadership", "Data"...), each with a colour and a
place in the list, shared by all its documents (migration 008). The labels themselves are in
each document's content (labels.py).

Every function takes the profile id and every query filters on it; writes run under
``db.LOCK``. Group names are 1 to 40 characters, unique per profile ignoring case.
Deleting a group does not touch the documents: a label whose group is gone is dropped by the
editor when its document is next opened (and by Import, which only attaches known groups).

The "Show labels" switch and the experience bands are remembered per profile in the settings
table (key ``labels_view:<profile id>``).
"""
from __future__ import annotations

import sqlite3
import unicodedata
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from . import db, settings

MAX_NAME = 40
MAX_GROUPS = 40
# Muted tints, the same keys as ui/js/doc/labels.js (the CSS draws them, doc.css).
COLORS = ("blue", "teal", "green", "yellow", "peach", "pink", "purple", "grey")
STARTERS = {
    "en": ("Skills", "Results", "Leadership", "Tools", "Languages"),
    "fr": ("Compétences", "Résultats", "Leadership", "Outils", "Langues"),
}
VIEW_KEYS = ("shown", "bands")


class LabelGroupError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _key(name: str) -> str:
    return unicodedata.normalize("NFC", " ".join(name.split())).casefold()


def _clean_name(name: Any) -> str:
    clean = " ".join(name.split()) if isinstance(name, str) else ""
    if not clean:
        raise LabelGroupError("name_empty", "Give the group a name")
    if len(clean) > MAX_NAME:
        raise LabelGroupError("name_too_long", "A group name has at most %d characters" % MAX_NAME)
    return clean


def _clean_color(color: Any) -> str:
    if color not in COLORS:
        raise LabelGroupError("bad_color", "Unknown colour")
    return str(color)


def _row(row: sqlite3.Row) -> Dict[str, Any]:
    return {"id": row["id"], "name": row["name"], "color": row["color"], "position": row["position"]}


def list_groups(conn: sqlite3.Connection, profile_id: str) -> List[Dict[str, Any]]:
    with db.LOCK:
        rows = conn.execute(
            "SELECT id, name, color, position FROM label_groups WHERE profile_id = ? "
            "ORDER BY position, created_at, rowid",
            (profile_id,),
        ).fetchall()
    return [_row(r) for r in rows]


def get(conn: sqlite3.Connection, profile_id: str, group_id: Any) -> Dict[str, Any]:
    row = None
    if isinstance(group_id, str):
        with db.LOCK:
            row = conn.execute(
                "SELECT id, name, color, position FROM label_groups WHERE id = ? AND profile_id = ?",
                (group_id, profile_id),
            ).fetchone()
    if row is None:
        raise LabelGroupError("not_found", "Label group not found")
    return _row(row)


def _taken(conn: sqlite3.Connection, profile_id: str, name: str, except_id: Optional[str] = None) -> bool:
    row = conn.execute(
        "SELECT id FROM label_groups WHERE profile_id = ? AND name_key = ?", (profile_id, _key(name))
    ).fetchone()
    return row is not None and row["id"] != except_id


def _next_color(used: Sequence[str]) -> str:
    for color in COLORS:
        if color not in used:
            return color
    return COLORS[len(used) % len(COLORS)]


def create(conn: sqlite3.Connection, profile_id: str, name: Any, color: Any = None) -> Dict[str, Any]:
    """A new group at the end of the list; without a colour, the first one not yet used."""
    clean = _clean_name(name)
    with db.LOCK:
        if conn.execute("SELECT 1 FROM profiles WHERE id = ?", (profile_id,)).fetchone() is None:
            raise LabelGroupError("not_found", "Profile not found")
        groups = list_groups(conn, profile_id)
        if len(groups) >= MAX_GROUPS:
            raise LabelGroupError("too_many_groups", "A profile has at most %d label groups" % MAX_GROUPS)
        if _taken(conn, profile_id, clean):
            raise LabelGroupError("name_taken", "A group with this name exists")
        chosen = _clean_color(color) if color is not None else _next_color([g["color"] for g in groups])
        group_id = uuid.uuid4().hex
        position = max([g["position"] for g in groups] + [-1]) + 1
        conn.execute(
            "INSERT INTO label_groups (id, profile_id, name, name_key, color, position, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (group_id, profile_id, clean, _key(clean), chosen, position, _now()),
        )
        return get(conn, profile_id, group_id)


def update(conn: sqlite3.Connection, profile_id: str, group_id: Any, fields: Any) -> Dict[str, Any]:
    """Rename and/or recolour: ``fields`` holds ``name`` and/or ``color``."""
    if not isinstance(fields, dict) or not fields or not set(fields) <= {"name", "color"}:
        raise LabelGroupError("bad_request", "Give a name or a colour")
    with db.LOCK:
        group = get(conn, profile_id, group_id)
        if "name" in fields:
            clean = _clean_name(fields["name"])
            if _taken(conn, profile_id, clean, group["id"]):
                raise LabelGroupError("name_taken", "A group with this name exists")
            conn.execute(
                "UPDATE label_groups SET name = ?, name_key = ? WHERE id = ? AND profile_id = ?",
                (clean, _key(clean), group["id"], profile_id),
            )
        if "color" in fields:
            conn.execute(
                "UPDATE label_groups SET color = ? WHERE id = ? AND profile_id = ?",
                (_clean_color(fields["color"]), group["id"], profile_id),
            )
        return get(conn, profile_id, group["id"])


def reorder(conn: sqlite3.Connection, profile_id: str, ids: Any) -> List[Dict[str, Any]]:
    """The groups in the order of ``ids`` (every group of the profile, each once)."""
    with db.LOCK:
        current = [g["id"] for g in list_groups(conn, profile_id)]
        if not isinstance(ids, list) or sorted(map(str, ids)) != sorted(current) or len(set(ids)) != len(ids):
            raise LabelGroupError("bad_request", "Give every group of the profile once")
        conn.execute("BEGIN")
        try:
            for position, group_id in enumerate(ids):
                conn.execute(
                    "UPDATE label_groups SET position = ? WHERE id = ? AND profile_id = ?",
                    (position, group_id, profile_id),
                )
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        return list_groups(conn, profile_id)


def delete(conn: sqlite3.Connection, profile_id: str, group_id: Any) -> None:
    with db.LOCK:
        group = get(conn, profile_id, group_id)
        conn.execute("DELETE FROM label_groups WHERE id = ? AND profile_id = ?", (group["id"], profile_id))


def add_starters(conn: sqlite3.Connection, profile_id: str, language: str) -> List[Dict[str, Any]]:
    """The five starter groups in ``language`` (a name the profile already has is skipped).
    Returns the groups made."""
    made = []
    with db.LOCK:
        for name in STARTERS.get(language, STARTERS["en"]):
            if _taken(conn, profile_id, name):
                continue
            made.append(create(conn, profile_id, name))
    return made


def find_or_create(conn: sqlite3.Connection, profile_id: str, name: str, color: Any = None) -> Dict[str, Any]:
    """The profile's group of this name (ignoring case), made when missing (Import)."""
    clean = _clean_name(name)
    with db.LOCK:
        row = conn.execute(
            "SELECT id, name, color, position FROM label_groups WHERE profile_id = ? AND name_key = ?",
            (profile_id, _key(clean)),
        ).fetchone()
        if row is not None:
            return _row(row)
        return create(conn, profile_id, clean, color if color in COLORS else None)


# ---------------------------------------------------------------------------
# The view (per profile)


def _view_key(profile_id: str) -> str:
    return "labels_view:%s" % profile_id


def get_view(conn: sqlite3.Connection, profile_id: str) -> Dict[str, bool]:
    with db.LOCK:
        stored = settings.get(conn, _view_key(profile_id), {})
    stored = stored if isinstance(stored, dict) else {}
    return {key: stored.get(key) is True for key in VIEW_KEYS}


def set_view(conn: sqlite3.Connection, profile_id: str, view: Any) -> Dict[str, bool]:
    if not isinstance(view, dict) or not view or any(k not in VIEW_KEYS or type(v) is not bool for k, v in view.items()):
        raise LabelGroupError("bad_request", "Give shown and/or bands as true or false")
    with db.LOCK:
        current = get_view(conn, profile_id)
        current.update(view)
        settings.set(conn, _view_key(profile_id), current)
        return current


def forget_profile(conn: sqlite3.Connection, profile_id: str) -> None:
    """A deleted profile: its view setting goes (its groups go with it by the foreign key)."""
    with db.LOCK:
        conn.execute("DELETE FROM settings WHERE key = ?", (_view_key(profile_id),))
