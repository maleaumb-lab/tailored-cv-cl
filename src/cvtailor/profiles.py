from __future__ import annotations

import shutil
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Dict, List

from . import db, paths

MAX_NAME_LENGTH = 60

_COLUMNS = "id, name, created_at, last_opened_at"


class ProfileError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _clean_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not cleaned:
        raise ProfileError("name_empty", "Profile name is empty")
    if len(cleaned) > MAX_NAME_LENGTH:
        raise ProfileError("name_too_long", "Profile name is too long")
    return cleaned


def _name_key(name: str) -> str:
    return " ".join(name.split()).casefold()


def _row(row: sqlite3.Row) -> Dict[str, object]:
    return {
        "id": row["id"],
        "name": row["name"],
        "created_at": row["created_at"],
        "last_opened_at": row["last_opened_at"],
    }


def get(conn: sqlite3.Connection, profile_id: str) -> Dict[str, object]:
    row = conn.execute(
        "SELECT %s FROM profiles WHERE id = ?" % _COLUMNS, (profile_id,)
    ).fetchone()
    if row is None:
        raise ProfileError("not_found", "Profile not found")
    return _row(row)


def list_all(conn: sqlite3.Connection) -> List[Dict[str, object]]:
    rows = conn.execute(
        "SELECT %s FROM profiles ORDER BY last_opened_at IS NULL, "
        "last_opened_at DESC, created_at DESC, rowid DESC" % _COLUMNS
    ).fetchall()
    return [_row(r) for r in rows]


def create(conn: sqlite3.Connection, name: str) -> Dict[str, object]:
    clean = _clean_name(name)
    profile_id = uuid.uuid4().hex
    with db.LOCK:
        try:
            conn.execute(
                "INSERT INTO profiles (id, name, name_key, created_at) "
                "VALUES (?, ?, ?, ?)",
                (profile_id, clean, _name_key(clean), _now()),
            )
        except sqlite3.IntegrityError:
            raise ProfileError("name_taken", "A profile with this name exists")
        paths.profile_files_dir(profile_id)
        return get(conn, profile_id)


def rename(conn: sqlite3.Connection, profile_id: str, name: str) -> Dict[str, object]:
    clean = _clean_name(name)
    with db.LOCK:
        get(conn, profile_id)
        try:
            conn.execute(
                "UPDATE profiles SET name = ?, name_key = ? WHERE id = ?",
                (clean, _name_key(clean), profile_id),
            )
        except sqlite3.IntegrityError:
            raise ProfileError("name_taken", "A profile with this name exists")
        return get(conn, profile_id)


def mark_opened(conn: sqlite3.Connection, profile_id: str) -> Dict[str, object]:
    with db.LOCK:
        get(conn, profile_id)
        conn.execute(
            "UPDATE profiles SET last_opened_at = ? WHERE id = ?",
            (_now(), profile_id),
        )
        return get(conn, profile_id)


def delete(conn: sqlite3.Connection, profile_id: str, typed_name: str) -> None:
    with db.LOCK:
        profile = get(conn, profile_id)
        if (typed_name or "").strip() != profile["name"]:
            raise ProfileError("confirm_mismatch", "Typed name does not match")
        try:
            conn.execute("BEGIN")
            conn.execute("DELETE FROM tasks WHERE profile_id = ?", (profile_id,))
            conn.execute("DELETE FROM proposals WHERE profile_id = ?", (profile_id,))
            conn.execute("DELETE FROM profiles WHERE id = ?", (profile_id,))
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        shutil.rmtree(paths.data_dir() / "files" / profile_id, ignore_errors=True)
