from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from .. import db

_COLUMNS = (
    "id, profile_id, task, provider, request_json, raw_answer, parsed_json, "
    "status, created_at, decided_at"
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


# What request_json holds once the request is no longer kept (the column is NOT NULL).
FORGOTTEN = "{}"
# A request still pending after this many days is dropped at start-up.
STALE_DAYS = 30


def reject_pending(conn: sqlite3.Connection, profile_id: Optional[str], proposal_id: object) -> None:
    """A request that will not be used any more: rejected (if still pending), its request not kept."""
    if not isinstance(proposal_id, str):
        return
    with db.LOCK:
        conn.execute(
            "UPDATE proposals SET status = 'rejected', decided_at = ?, request_json = ? "
            "WHERE id = ? AND profile_id IS ? AND status = 'pending'",
            (_now(), FORGOTTEN, proposal_id, profile_id),
        )


def forget(conn: sqlite3.Connection, profile_id: Optional[str], proposal_id: object) -> None:
    """What it belongs to is deleted: rejected if pending, and neither its request nor its
    answer is kept (the row stays, as a trace that a request was made)."""
    if not isinstance(proposal_id, str):
        return
    with db.LOCK:
        conn.execute(
            "UPDATE proposals SET status = CASE WHEN status = 'pending' THEN 'rejected' ELSE status END, "
            "decided_at = COALESCE(decided_at, ?), request_json = ?, raw_answer = NULL, parsed_json = NULL "
            "WHERE id = ? AND profile_id IS ?",
            (_now(), FORGOTTEN, proposal_id, profile_id),
        )


def clear_stale(conn: sqlite3.Connection, days: int = STALE_DAYS) -> int:
    """Start-up clean-up, every profile: a request pending for more than ``days`` is rejected,
    and no decided proposal keeps its request (rows decided before this rule). Returns how many
    rows changed."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="microseconds")
    with db.LOCK:
        stale = conn.execute(
            "UPDATE proposals SET status = 'rejected', decided_at = ?, request_json = ? "
            "WHERE status = 'pending' AND created_at < ?",
            (_now(), FORGOTTEN, cutoff),
        ).rowcount
        decided = conn.execute(
            "UPDATE proposals SET request_json = ? WHERE status != 'pending' AND request_json != ?",
            (FORGOTTEN, FORGOTTEN),
        ).rowcount
    return stale + decided


def _row(row: sqlite3.Row) -> Dict[str, object]:
    parsed = row["parsed_json"]
    request = json.loads(row["request_json"])
    local = request.pop("_local_contacts", {})
    return {
        "id": row["id"],
        "profile_id": row["profile_id"],
        "task": row["task"],
        "provider": row["provider"],
        "request": request,
        "contacts": local,
        "raw_answer": row["raw_answer"],
        "parsed": json.loads(parsed) if parsed is not None else None,
        "status": row["status"],
        "created_at": row["created_at"],
        "decided_at": row["decided_at"],
    }


def create(
    conn: sqlite3.Connection,
    profile_id: Optional[str],
    task: str,
    provider: str,
    request: dict,
    *, contacts: Optional[Dict[str, str]] = None,
) -> str:
    proposal_id = uuid.uuid4().hex
    if contacts:
        request = dict(request, _local_contacts=contacts)
    with db.LOCK:
        conn.execute(
            "INSERT INTO proposals (id, profile_id, task, provider, request_json, "
            "status, created_at) VALUES (?, ?, ?, ?, ?, 'pending', ?)",
            (proposal_id, profile_id, task, provider, json.dumps(request), _now()),
        )
    return proposal_id


def record_answer(conn: sqlite3.Connection, proposal_id: str, raw: str, parsed) -> None:
    with db.LOCK:
        cur = conn.execute(
            "UPDATE proposals SET raw_answer = ?, parsed_json = ? WHERE id = ?",
            (raw, json.dumps(parsed) if parsed is not None else None, proposal_id),
        )
        if cur.rowcount == 0:
            raise KeyError(proposal_id)


def decide(conn: sqlite3.Connection, proposal_id: str, status: str) -> None:
    """Accept or reject a pending proposal. The request that was sent (résumé, notes, ad text)
    is not kept once it is decided; the answer stays (a refused answer is quoted in the
    correction request)."""
    if status not in ("accepted", "rejected"):
        raise ValueError("status must be 'accepted' or 'rejected'")
    with db.LOCK:
        cur = conn.execute(
            "UPDATE proposals SET status = ?, decided_at = ?, request_json = ? "
            "WHERE id = ? AND status = 'pending'",
            (status, _now(), FORGOTTEN, proposal_id),
        )
        if cur.rowcount == 0:
            exists = conn.execute(
                "SELECT 1 FROM proposals WHERE id = ?", (proposal_id,)
            ).fetchone()
            if exists is None:
                raise KeyError(proposal_id)
            raise ValueError("proposal already decided")


def get(conn: sqlite3.Connection, proposal_id: str) -> Dict[str, object]:
    with db.LOCK:
        row = conn.execute(
            "SELECT %s FROM proposals WHERE id = ?" % _COLUMNS, (proposal_id,)
        ).fetchone()
    if row is None:
        raise KeyError(proposal_id)
    return _row(row)


def list_pending(conn: sqlite3.Connection, profile_id: Optional[str]) -> List[Dict[str, object]]:
    with db.LOCK:
        rows = conn.execute(
            "SELECT %s FROM proposals WHERE profile_id IS ? AND status = 'pending' "
            "ORDER BY created_at, id" % _COLUMNS,
            (profile_id,),
        ).fetchall()
    return [_row(r) for r in rows]
