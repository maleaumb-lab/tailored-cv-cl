"""What the app did, per profile: the events behind Production history and the App log.

Every query filters on the profile. ``log`` never raises on a database problem (an event is
not worth failing the user's action for); an unknown kind is a programming error and raises
``ValueError``, which the tests catch at every call site.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import db

_logger = logging.getLogger(__name__)

KINDS = (
    "profile_opened",
    "document_created",
    "document_saved",
    "document_exported",
    "document_deleted",
    "ai_request",
    "notes_added",
    "notes_captured",
    "data_exported",
    "data_imported",
    "source_added",
    "source_deleted",
    # Tailor a résumé to a job ad
    "job_ad_added",
    "resume_tailored",
    # Analytics: an application recorded (by hand or by a tailoring), a change of its status
    "application_recorded",
    "application_status",
    # Write a cover letter for a job ad
    "letter_tailored",
    # Job Spotter: offers added (pasted or from files), an offer moved to another stage
    "offers_added",
    "offer_stage",
)
PAGE_SIZE = 100


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _check_kind(kind: Any) -> None:
    if kind not in KINDS:
        raise ValueError("unknown event kind: %r" % (kind,))


def log(
    conn: sqlite3.Connection,
    profile_id: str,
    kind: str,
    ref_id: Optional[str] = None,
    data: Optional[Dict[str, Any]] = None,
) -> None:
    _check_kind(kind)
    try:
        payload = json.dumps(data or {}, ensure_ascii=False)
        with db.LOCK:
            conn.execute(
                "INSERT INTO events (id, profile_id, kind, ref_id, data_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (uuid.uuid4().hex, profile_id, kind, ref_id, payload, _now()),
            )
    except Exception as exc:
        _logger.warning("event %s not recorded: %s", kind, exc)


def log_export(conn: sqlite3.Connection, profile_id: str, document_id: str, path: Any) -> None:
    """Record that a document was exported to ``path`` (called by the PDF export)."""
    text = str(path)
    log(conn, profile_id, "document_exported", document_id, {"path": text, "file": Path(text).name})


def _event(row: sqlite3.Row) -> Dict[str, Any]:
    try:
        data = json.loads(row["data_json"] or "{}")
    except ValueError:
        data = {}
    return {
        "id": row["id"],
        "kind": row["kind"],
        "ref_id": row["ref_id"],
        "data": data if isinstance(data, dict) else {},
        "created_at": row["created_at"],
    }


def list_events(
    conn: sqlite3.Connection,
    profile_id: str,
    kind: Optional[str] = None,
    limit: int = PAGE_SIZE,
    offset: int = 0,
) -> List[Dict[str, Any]]:
    """Newest first."""
    if kind is not None:
        _check_kind(kind)
    with db.LOCK:
        rows = conn.execute(
            "SELECT id, kind, ref_id, data_json, created_at FROM events "
            "WHERE profile_id = ? AND (? IS NULL OR kind = ?) "
            "ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
            (profile_id, kind, kind, int(limit), int(offset)),
        ).fetchall()
    return [_event(r) for r in rows]


def count_events(conn: sqlite3.Connection, profile_id: str, kind: Optional[str] = None) -> int:
    if kind is not None:
        _check_kind(kind)
    with db.LOCK:
        row = conn.execute(
            "SELECT COUNT(*) FROM events WHERE profile_id = ? AND (? IS NULL OR kind = ?)",
            (profile_id, kind, kind),
        ).fetchone()
    return int(row[0])


def document_title(conn: sqlite3.Connection, profile_id: str, document_id: Any) -> Optional[str]:
    if not isinstance(document_id, str):
        return None
    with db.LOCK:
        row = conn.execute(
            "SELECT title FROM documents WHERE id = ? AND profile_id = ?", (document_id, profile_id)
        ).fetchone()
    return row["title"] if row else None


def production(conn: sqlite3.Connection, profile_id: str) -> List[Dict[str, Any]]:
    """The profile's documents, newest first, with their number of saves and their exports."""
    with db.LOCK:
        docs = conn.execute(
            "SELECT id, title, kind, language, created_at, updated_at FROM documents "
            "WHERE profile_id = ? ORDER BY created_at DESC, rowid DESC",
            (profile_id,),
        ).fetchall()
        saved = dict(
            conn.execute(
                "SELECT ref_id, COUNT(*) FROM events WHERE profile_id = ? AND kind = 'document_saved' "
                "GROUP BY ref_id",
                (profile_id,),
            ).fetchall()
        )
        versions = dict(
            conn.execute(
                "SELECT v.document_id, COUNT(*) FROM document_versions v "
                "JOIN documents d ON d.id = v.document_id WHERE d.profile_id = ? "
                "GROUP BY v.document_id",
                (profile_id,),
            ).fetchall()
        )
        exports = conn.execute(
            "SELECT id, ref_id, data_json, created_at FROM events "
            "WHERE profile_id = ? AND kind = 'document_exported' "
            "ORDER BY created_at DESC, rowid DESC",
            (profile_id,),
        ).fetchall()
    by_doc: Dict[str, List[Dict[str, Any]]] = {}
    for row in exports:
        try:
            data = json.loads(row["data_json"] or "{}")
        except ValueError:
            continue
        path = data.get("path") if isinstance(data, dict) else None
        if not isinstance(path, str) or not path:
            continue
        by_doc.setdefault(row["ref_id"], []).append(
            {
                "id": row["id"],
                "date": row["created_at"],
                "path": path,
                "file": Path(path).name,
                "exists": Path(path).is_file(),
            }
        )
    out = []
    for d in docs:
        out.append(
            {
                "id": d["id"],
                "title": d["title"],
                "kind": d["kind"],
                "language": d["language"],
                "created_at": d["created_at"],
                "updated_at": d["updated_at"],
                # documents saved before the events table existed only have their versions
                "saves": max(saved.get(d["id"], 0), versions.get(d["id"], 0)),
                "exports": by_doc.get(d["id"], []),
            }
        )
    return out


def export_path(conn: sqlite3.Connection, profile_id: str, event_id: Any) -> Optional[str]:
    """The file of one of this profile's export events, or None."""
    if not isinstance(event_id, str):
        return None
    with db.LOCK:
        row = conn.execute(
            "SELECT data_json FROM events WHERE id = ? AND profile_id = ? AND kind = 'document_exported'",
            (event_id, profile_id),
        ).fetchone()
    if row is None:
        return None
    try:
        data = json.loads(row["data_json"] or "{}")
    except ValueError:
        return None
    path = data.get("path") if isinstance(data, dict) else None
    return path if isinstance(path, str) and path else None
