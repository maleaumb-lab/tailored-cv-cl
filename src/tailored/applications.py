"""Applications: one row per job applied to, whatever was sent (a résumé, a letter or both).

The user records one with a small form, or a finished tailoring makes one as a ``draft`` for
its job ad (one per ad: tailoring the same ad again updates its résumé link). Marking it
``sent`` gives it the day it was sent; the Analytics view counts from there.

Every query filters on the profile. A document link that points to a deleted document stays,
so the application still counts and says its résumé or letter was removed. Each recorded
application and each change of status is logged for Your Data.
"""
from __future__ import annotations

import logging
import sqlite3
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from . import activity, db

_logger = logging.getLogger(__name__)

STATUSES = ("draft", "sent", "reply", "interview", "offer", "rejected")
LANGUAGES = ("en", "fr")
TEXT_FIELDS = ("company", "role", "industry")
DOCUMENT_FIELDS = (("resume_document_id", "resume"), ("letter_document_id", "letter"))
FIELDS = TEXT_FIELDS + ("language", "resume_document_id", "letter_document_id", "status", "sent_on")
MAX_TEXT = 120
MAX_SUGGESTIONS = 50

_COLUMNS = (
    "a.id, a.job_ad_id, a.company, a.role, a.industry, a.language, a.resume_document_id, "
    "a.letter_document_id, a.status, a.sent_on, a.created_at, a.updated_at, "
    "r.title AS resume_title, l.title AS letter_title"
)
_FROM = (
    "FROM applications a "
    "LEFT JOIN documents r ON r.id = a.resume_document_id AND r.profile_id = a.profile_id "
    "LEFT JOIN documents l ON l.id = a.letter_document_id AND l.profile_id = a.profile_id "
)
# Not sent yet (no date) first, then the most recently sent.
ORDER = "ORDER BY (a.sent_on IS NULL) DESC, a.sent_on DESC, a.created_at DESC, a.rowid DESC"


class ApplicationError(Exception):
    """``code`` is ``not_found`` or ``invalid``; ``field`` names the field at fault, if one is."""

    def __init__(self, code: str, message: str = "", field: Optional[str] = None) -> None:
        super().__init__(message or code)
        self.code = code
        self.field = field


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _invalid(field: Optional[str], message: str) -> ApplicationError:
    return ApplicationError("invalid", message, field)


# ---------- reading ----------


def _link(document_id: Optional[str], title: Optional[str]) -> Optional[Dict[str, Any]]:
    if not document_id:
        return None
    return {"id": document_id, "title": title, "removed": title is None}


def _public(row: sqlite3.Row) -> Dict[str, Any]:
    out = {key: row[key] for key in (
        "id", "job_ad_id", "company", "role", "industry", "language", "status", "sent_on",
        "created_at", "updated_at",
    )}
    out["resume"] = _link(row["resume_document_id"], row["resume_title"])
    out["letter"] = _link(row["letter_document_id"], row["letter_title"])
    return out


def _fetch(conn: sqlite3.Connection, profile_id: str, application_id: Any) -> sqlite3.Row:
    row = None
    if isinstance(application_id, str):
        with db.LOCK:
            row = conn.execute(
                "SELECT %s %s WHERE a.id = ? AND a.profile_id = ?" % (_COLUMNS, _FROM),
                (application_id, profile_id),
            ).fetchone()
    if row is None:
        raise ApplicationError("not_found", "Application not found")
    return row


def get(conn: sqlite3.Connection, profile_id: str, application_id: Any) -> Dict[str, Any]:
    return _public(_fetch(conn, profile_id, application_id))


def list_all(
    conn: sqlite3.Connection, profile_id: str, limit: int = 200, offset: int = 0
) -> List[Dict[str, Any]]:
    """One page of the profile's applications, in the order of ``ORDER``."""
    with db.LOCK:
        rows = conn.execute(
            "SELECT %s %s WHERE a.profile_id = ? %s LIMIT ? OFFSET ?" % (_COLUMNS, _FROM, ORDER),
            (profile_id, int(limit), int(offset)),
        ).fetchall()
    return [_public(r) for r in rows]


def count(conn: sqlite3.Connection, profile_id: str) -> int:
    with db.LOCK:
        return conn.execute("SELECT COUNT(*) FROM applications WHERE profile_id = ?", (profile_id,)).fetchone()[0]


def on_day(conn: sqlite3.Connection, profile_id: str, day: date) -> List[Dict[str, Any]]:
    """The applications sent on one day (drafts have no day)."""
    with db.LOCK:
        rows = conn.execute(
            "SELECT %s %s WHERE a.profile_id = ? AND a.status != 'draft' AND a.sent_on = ? "
            "ORDER BY a.created_at, a.rowid" % (_COLUMNS, _FROM),
            (profile_id, day.isoformat()),
        ).fetchall()
    return [_public(r) for r in rows]


def for_document(conn: sqlite3.Connection, profile_id: str, document_id: Any) -> Optional[Dict[str, Any]]:
    """The application that uses this résumé or letter (the most recent one), or None."""
    if not isinstance(document_id, str) or not document_id:
        return None
    with db.LOCK:
        row = conn.execute(
            "SELECT %s %s WHERE a.profile_id = ? AND (a.resume_document_id = ? OR a.letter_document_id = ?) "
            "ORDER BY a.updated_at DESC, a.rowid DESC LIMIT 1" % (_COLUMNS, _FROM),
            (profile_id, document_id, document_id),
        ).fetchone()
    return _public(row) if row else None


def label_key(value: str) -> str:
    """The key labels are grouped by: case and spaces aside."""
    return " ".join(value.split()).casefold()


def group_labels(values: List[Optional[str]]) -> List[Dict[str, Any]]:
    """Values grouped case and spaces aside: ``[{"key", "label", "count"}]`` with the most used
    spelling as the label (on a tie, the first in sort order), most used first, then by label.
    Empty values are left out."""
    groups: Dict[str, Dict[str, int]] = {}
    for value in values:
        clean = " ".join(value.split()) if isinstance(value, str) else ""
        if not clean:
            continue
        spellings = groups.setdefault(label_key(clean), {})
        spellings[clean] = spellings.get(clean, 0) + 1
    out = []
    for key, spellings in groups.items():
        label = min(spellings, key=lambda s: (-spellings[s], s))
        out.append({"key": key, "label": label, "count": sum(spellings.values())})
    out.sort(key=lambda g: (-g["count"], g["label"].casefold(), g["label"]))
    return out


def suggestions(conn: sqlite3.Connection, profile_id: str) -> Dict[str, List[str]]:
    """Earlier companies, roles and industries (applications, documents, job ads), most used first."""
    out: Dict[str, List[str]] = {}
    with db.LOCK:
        for field, name in (("company", "companies"), ("role", "roles"), ("industry", "industries")):
            values: List[Optional[str]] = []
            for table in ("applications", "documents", "job_ads"):  # fixed names, never the caller's
                values.extend(
                    r[0] for r in conn.execute(
                        "SELECT %s FROM %s WHERE profile_id = ?" % (field, table), (profile_id,)
                    ).fetchall()
                )
            out[name] = [g["label"] for g in group_labels(values)][:MAX_SUGGESTIONS]
    return out


# ---------- checking what the user gives ----------


def _clean_text(field: str, value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _invalid(field, "The %s must be text" % field)
    clean = " ".join(value.split())
    if len(clean) > MAX_TEXT:
        raise _invalid(field, "The %s can be at most %d characters" % (field, MAX_TEXT))
    return clean or None


def _clean_language(value: Any) -> Optional[str]:
    if value is None or value == "":
        return None
    if value not in LANGUAGES:
        raise _invalid("language", "The language must be English or French")
    return value


def _clean_status(value: Any) -> str:
    if value not in STATUSES:
        raise _invalid("status", "Choose one of the listed statuses")
    return value


def _clean_day(value: Any, today: date) -> Optional[str]:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) != 10:
        raise _invalid("sent_on", "Give the date sent as a calendar date")
    try:
        day = date.fromisoformat(value)
    except ValueError:
        raise _invalid("sent_on", "Give the date sent as a calendar date")
    if day > today:
        raise _invalid("sent_on", "The date sent cannot be in the future")
    return day.isoformat()


def _check_document(conn: sqlite3.Connection, profile_id: str, field: str, kind: str, value: Any) -> Optional[str]:
    if value is None or value == "":
        return None
    word = "résumé" if kind == "resume" else "letter"
    row = None
    if isinstance(value, str):
        with db.LOCK:
            row = conn.execute(
                "SELECT kind FROM documents WHERE id = ? AND profile_id = ?", (value, profile_id)
            ).fetchone()
    if row is None or row["kind"] != kind:
        raise _invalid(field, "Choose a %s of this profile" % word)
    return value


def _clean(
    conn: sqlite3.Connection, profile_id: str, given: Dict[str, Any], today: date,
    current: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """The given fields, checked; only the keys given come back. ``current`` is the stored
    record being edited: a document id equal to the one it already holds is kept as it is, even
    when that document was deleted since (the link then still reads as removed)."""
    unknown = [k for k in given if k not in FIELDS]
    if unknown:
        raise _invalid(None, "These fields cannot be set: %s" % ", ".join(sorted(unknown)))
    out: Dict[str, Any] = {}
    for key, value in given.items():
        if key in TEXT_FIELDS:
            out[key] = _clean_text(key, value)
        elif key == "language":
            out[key] = _clean_language(value)
        elif key == "status":
            out[key] = _clean_status(value)
        elif key == "sent_on":
            out[key] = _clean_day(value, today)
    for field, kind in DOCUMENT_FIELDS:
        if field in given:
            if current is not None and given[field] and given[field] == current.get(field):
                out[field] = given[field]
            else:
                out[field] = _check_document(conn, profile_id, field, kind, given[field])
    return out


def _require_name(record: Dict[str, Any]) -> None:
    """What the user types must name the job: a company or a job title. Only ``create`` and an
    ``update`` of those fields ask for it: a draft a tailoring made from an ad that named
    neither can still be marked sent."""
    if not record.get("company") and not record.get("role"):
        raise _invalid("company", "Give the company or the job title")


def _settle(record: Dict[str, Any], today: date) -> None:
    """A draft has no date; anything else has one (today when none was given)."""
    if record["status"] == "draft":
        record["sent_on"] = None
    elif not record.get("sent_on"):
        record["sent_on"] = today.isoformat()


def _log(conn: sqlite3.Connection, profile_id: str, kind: str, record: Dict[str, Any]) -> None:
    activity.log(
        conn, profile_id, kind, record["id"],
        {"company": record.get("company"), "role": record.get("role"), "status": record["status"]},
    )


# ---------- writing ----------


def create(conn: sqlite3.Connection, profile_id: str, today: Optional[date] = None, **fields: Any) -> Dict[str, Any]:
    """Record an application. Without a status it is ``sent``, on ``sent_on`` or today."""
    today = today or date.today()
    record = {k: None for k in FIELDS}
    record["status"] = "sent"
    record.update(_clean(conn, profile_id, fields, today))
    _require_name(record)
    _settle(record, today)
    record["id"] = uuid.uuid4().hex
    now = _now()
    with db.LOCK:
        if conn.execute("SELECT 1 FROM profiles WHERE id = ?", (profile_id,)).fetchone() is None:
            raise ApplicationError("not_found", "Profile not found")
        conn.execute(
            "INSERT INTO applications (id, profile_id, company, role, industry, language, resume_document_id, "
            "letter_document_id, status, sent_on, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record["id"], profile_id, record["company"], record["role"], record["industry"], record["language"],
                record["resume_document_id"], record["letter_document_id"], record["status"], record["sent_on"],
                now, now,
            ),
        )
        _log(conn, profile_id, "application_recorded", record)
        return get(conn, profile_id, record["id"])


def update(
    conn: sqlite3.Connection, profile_id: str, application_id: Any, today: Optional[date] = None, **fields: Any
) -> Dict[str, Any]:
    """Change the fields given (an empty text clears it). A new status is logged."""
    today = today or date.today()
    with db.LOCK:
        row = _fetch(conn, profile_id, application_id)
        record = {k: row[k] for k in FIELDS}
        before = record["status"]
        record.update(_clean(conn, profile_id, fields, today, current=record))
        if "company" in fields or "role" in fields:
            _require_name(record)
        _settle(record, today)  # a draft marked sent gets today, unless a date was given
        conn.execute(
            "UPDATE applications SET company = ?, role = ?, industry = ?, language = ?, resume_document_id = ?, "
            "letter_document_id = ?, status = ?, sent_on = ?, updated_at = ? WHERE id = ? AND profile_id = ?",
            (
                record["company"], record["role"], record["industry"], record["language"],
                record["resume_document_id"], record["letter_document_id"], record["status"], record["sent_on"],
                _now(), application_id, profile_id,
            ),
        )
        if record["status"] != before:
            record["id"] = application_id
            _log(conn, profile_id, "application_status", record)
        return get(conn, profile_id, application_id)


def set_status(
    conn: sqlite3.Connection, profile_id: str, application_id: Any, status: Any, today: Optional[date] = None
) -> Dict[str, Any]:
    return update(conn, profile_id, application_id, today=today, status=status)


def delete(conn: sqlite3.Connection, profile_id: str, application_id: Any) -> None:
    with db.LOCK:
        _fetch(conn, profile_id, application_id)
        conn.execute("DELETE FROM applications WHERE id = ? AND profile_id = ?", (application_id, profile_id))


# ---------- made by a tailoring ----------


def _upsert_for_job_ad(
    conn: sqlite3.Connection, profile_id: str, job_ad: Dict[str, Any], document_id: str, kind: str = "resume"
) -> Dict[str, Any]:
    # One job, one application: a letter written for the ad joins the résumé's application.
    column = "letter_document_id" if kind == "letter" else "resume_document_id"
    with db.LOCK:
        row = conn.execute(
            "SELECT id FROM applications WHERE profile_id = ? AND job_ad_id = ?", (profile_id, job_ad["id"])
        ).fetchone()
        now = _now()
        if row is not None:
            conn.execute(
                "UPDATE applications SET %s = ?, updated_at = ? WHERE id = ? AND profile_id = ?" % column,
                (document_id, now, row["id"], profile_id),
            )
            return get(conn, profile_id, row["id"])
        record = {
            "id": uuid.uuid4().hex,
            "company": _short(job_ad.get("company")),
            "role": _short(job_ad.get("role")),
            "industry": _short(job_ad.get("industry")),
            "language": job_ad.get("language") if job_ad.get("language") in LANGUAGES else None,
            "status": "draft",
        }
        conn.execute(
            "INSERT INTO applications (id, profile_id, job_ad_id, company, role, industry, language, "
            "%s, status, sent_on, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'draft', NULL, ?, ?)" % column,
            (
                record["id"], profile_id, job_ad["id"], record["company"], record["role"], record["industry"],
                record["language"], document_id, now, now,
            ),
        )
        _log(conn, profile_id, "application_recorded", record)
        return get(conn, profile_id, record["id"])


def _short(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    return " ".join(value.split())[:MAX_TEXT] or None


def record_tailoring(
    conn: sqlite3.Connection, profile_id: str, job_ad: Dict[str, Any], document_id: str, kind: str = "resume"
) -> Optional[Dict[str, Any]]:
    """Called when a tailoring completes: the job ad's application, made as a draft or pointed
    at the new résumé (or, ``kind`` "letter", the new cover letter). Never raises: a missing
    application is not worth failing the tailoring."""
    try:
        return _upsert_for_job_ad(conn, profile_id, job_ad, document_id, kind)
    except Exception as exc:
        _logger.warning("the application for a tailored résumé was not recorded: %s", exc)
        return None
