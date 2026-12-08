"""Document storage: résumés and cover letters per profile, with a save history.

The content of a document is checked with the model of its kind (content.validate_kind: a
résumé, or a letter from letter_content.py); a document never changes kind.

Every function takes the profile id and every query filters on it, so a document of one
profile is ``not_found`` through another. Reads and writes run under ``db.LOCK``; a change
of several rows runs in one transaction.
"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional, Tuple

from . import content as content_model
from . import db
from .ai import proposals
from .content import ContentError

KINDS = ("resume", "letter")
CATEGORIES = ("generic", "specific", "industry")
META_FIELDS = ("category", "company", "role", "industry")
MAX_TITLE_LENGTH = 120
MAX_META_LENGTH = 120
MAX_NOTE_LENGTH = 200
MAX_VERSIONS = 50
MAX_ERRORS_SHOWN = 10

_TEMPLATE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_SUMMARY_COLUMNS = (
    "id, kind, title, language, template, category, company, role, industry, "
    "created_at, updated_at"
)


class DocumentError(Exception):
    def __init__(self, code: str, message: str = "", errors: Optional[List[str]] = None) -> None:
        super().__init__(message or code)
        self.code = code
        self.errors = list(errors or [])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


@contextmanager
def _transaction(conn: sqlite3.Connection) -> Iterator[None]:
    with db.LOCK:
        conn.execute("BEGIN")
        try:
            yield
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")


def _clean_title(title: Any) -> str:
    clean = title.strip() if isinstance(title, str) else ""
    if not clean:
        raise DocumentError("title_empty", "Give the document a title")
    if len(clean) > MAX_TITLE_LENGTH:
        raise DocumentError("title_too_long", "The title is too long")
    return clean


def _clean_template(template: Any) -> str:
    if not isinstance(template, str) or not _TEMPLATE_RE.match(template):
        raise DocumentError("bad_request", "Unknown template name")
    return template


def _clean_note(note: Any) -> Optional[str]:
    clean = note.strip() if isinstance(note, str) else ""
    return clean[:MAX_NOTE_LENGTH] or None


def _clean_meta(**given: Any) -> Dict[str, Optional[str]]:
    """Fields to write: a trimmed string, or None for NULL; fields given as None are left out."""
    out: Dict[str, Optional[str]] = {}
    for key, value in given.items():
        if value is None:
            continue
        if not isinstance(value, str):
            raise DocumentError("invalid_meta", "%s must be text" % key)
        clean = value.strip()
        if len(clean) > MAX_META_LENGTH:
            raise DocumentError(
                "invalid_meta", "%s must be at most %d characters" % (key, MAX_META_LENGTH)
            )
        if key == "category" and clean and clean not in CATEGORIES:
            raise DocumentError("invalid_meta", "category must be one of: %s" % ", ".join(CATEGORIES))
        out[key] = clean or None
    return out


def _check_kind(kind: Any) -> str:
    if kind not in KINDS:
        raise DocumentError("bad_request", "Unknown document kind")
    return kind


def _check_content(value: Any, kind: str) -> None:
    errors = content_model.validate_kind(value, kind)
    if errors:
        shown = "; ".join(errors[:MAX_ERRORS_SHOWN])
        if len(errors) > MAX_ERRORS_SHOWN:
            shown += " (and %d more)" % (len(errors) - MAX_ERRORS_SHOWN)
        raise DocumentError("invalid_content", shown, errors)


def _whole_characters(value: Any) -> Any:
    """``value`` with every lone half of a surrogate pair dropped from its texts (SQLite cannot
    store one: the save would fail with an internal error). The same object when it had none;
    never changed in place."""
    if isinstance(value, str):
        if not any("\ud800" <= c <= "\udfff" for c in value):
            return value
        # a pair written as two code points is joined; a lone half goes
        return value.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "ignore")
    if isinstance(value, list):
        items = [_whole_characters(v) for v in value]
        return items if any(a is not b for a, b in zip(items, value)) else value
    if isinstance(value, dict):
        pairs = [(_whole_characters(k), _whole_characters(v)) for k, v in value.items()]
        changed = any(k2 is not k or v2 is not v for (k2, v2), (k, v) in zip(pairs, value.items()))
        return dict(pairs) if changed else value
    return value


class _Count:
    """labels.repair's notes, counted."""

    def __init__(self) -> None:
        self.counts: Dict[str, int] = {}

    def add(self, kind: str, n: int = 1) -> None:
        if n > 0:
            self.counts[kind] = self.counts.get(kind, 0) + n


def _ready_to_save(value: Any, kind: str) -> Tuple[Any, int]:
    """The content as it can be stored, and how many labels were left out or moved.

    A save never fails because of a lone surrogate or because of labels: texts lose their lone
    halves of a pair, and when only the labels keep the content from validating, the labels that
    can be kept are (labels.repair); when even those do not validate, none."""
    try:
        value = _whole_characters(value)
    except RecursionError:  # nested beyond reason: validation refuses it
        return value, 0
    if not isinstance(value, dict) or not isinstance(value.get("labels"), list):
        return value, 0
    errors = content_model.validate_kind(value, kind)
    if not errors or not all(e.startswith("labels") for e in errors):
        return value, 0
    raw = value["labels"]
    rest = {k: v for k, v in value.items() if k != "labels"}
    notes = _Count()
    fixed = content_model.labels_model.repair(raw, rest, kind, notes, content_model.new_id) or []
    out = dict(rest, labels=fixed)
    if content_model.validate_kind(out, kind):
        out = dict(rest, labels=[])
        fixed = []
    by_id = {label["id"]: label for label in fixed}
    changed = 0
    for label in raw:
        lid = label.get("id") if isinstance(label, dict) else None
        if not (isinstance(lid, str) and by_id.get(lid) == label):
            changed += 1
    return out, max(changed, 1)


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _load(stored: str, kind: str) -> Tuple[Dict[str, Any], List[str]]:
    """Stored JSON to valid content; old or damaged content is repaired, never trusted."""
    try:
        value = json.loads(stored)
        return content_model.repair_kind(value, kind)
    except (ValueError, RecursionError, ContentError) as exc:  # Recursion: nested too deeply
        raise DocumentError("invalid_content", "The stored content cannot be read: %s" % exc)


def _summary(row: sqlite3.Row) -> Dict[str, Any]:
    return {key: row[key] for key in row.keys()}


def _fetch(conn: sqlite3.Connection, profile_id: str, document_id: Any, columns: str) -> sqlite3.Row:
    row = None
    if isinstance(document_id, str):
        row = conn.execute(
            "SELECT %s FROM documents WHERE id = ? AND profile_id = ?" % columns,
            (document_id, profile_id),
        ).fetchone()
    if row is None:
        raise DocumentError("not_found", "Document not found")
    return row


def _summary_of(conn: sqlite3.Connection, profile_id: str, document_id: str) -> Dict[str, Any]:
    return _summary(_fetch(conn, profile_id, document_id, _SUMMARY_COLUMNS))


def create(
    conn: sqlite3.Connection,
    profile_id: str,
    kind: str,
    title: str,
    language: str,
    content: Any,
    template: str = "classic",
    category: Optional[str] = None,
    company: Optional[str] = None,
    role: Optional[str] = None,
    industry: Optional[str] = None,
) -> Dict[str, Any]:
    _check_kind(kind)
    if language not in content_model.LANGUAGES:
        raise DocumentError("bad_request", "Unknown language")
    clean_title = _clean_title(title)
    clean_template = _clean_template(template)
    meta = _clean_meta(category=category, company=company, role=role, industry=industry)
    content, _ = _ready_to_save(content, kind)
    _check_content(content, kind)
    if content["language"] != language:
        raise DocumentError("invalid_content", "language: must match the document language")
    document_id = uuid.uuid4().hex
    now = _now()
    with _transaction(conn):
        if conn.execute("SELECT 1 FROM profiles WHERE id = ?", (profile_id,)).fetchone() is None:
            raise DocumentError("not_found", "Profile not found")
        conn.execute(
            "INSERT INTO documents (id, profile_id, kind, title, language, template, "
            "content_json, created_at, updated_at, category, company, role, industry) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                document_id, profile_id, kind, clean_title, language, clean_template,
                _dump(content), now, now,
                meta.get("category"), meta.get("company"), meta.get("role"), meta.get("industry"),
            ),
        )
    with db.LOCK:
        return _summary_of(conn, profile_id, document_id)


def list_all(conn: sqlite3.Connection, profile_id: str, kind: str) -> List[Dict[str, Any]]:
    _check_kind(kind)
    with db.LOCK:
        rows = conn.execute(
            "SELECT %s FROM documents WHERE profile_id = ? AND kind = ? "
            "ORDER BY updated_at DESC, rowid DESC" % _SUMMARY_COLUMNS,
            (profile_id, kind),
        ).fetchall()
    return [_summary(r) for r in rows]


def _with_content(summary: Dict[str, Any], stored: str, kind: str) -> Dict[str, Any]:
    fixed, notes = _load(stored, kind)
    summary["content"] = fixed
    if notes:
        summary["repair_notes"] = notes
    return summary


def get(conn: sqlite3.Connection, profile_id: str, document_id: str) -> Dict[str, Any]:
    with db.LOCK:
        row = _fetch(conn, profile_id, document_id, _SUMMARY_COLUMNS + ", content_json")
    summary = _summary(row)
    return _with_content(summary, summary.pop("content_json"), summary["kind"])


def save(
    conn: sqlite3.Connection,
    profile_id: str,
    document_id: str,
    content: Any,
    template: str,
    note: Optional[str] = None,
) -> Dict[str, Any]:
    with db.LOCK:
        kind = _fetch(conn, profile_id, document_id, "kind")["kind"]
    content, labels_changed = _ready_to_save(content, kind)
    _check_content(content, kind)
    clean_template = _clean_template(template)
    clean_note = _clean_note(note)
    stored = _dump(content)
    now = _now()
    with _transaction(conn):
        _fetch(conn, profile_id, document_id, "id")
        conn.execute(
            "UPDATE documents SET content_json = ?, template = ?, language = ?, updated_at = ? "
            "WHERE id = ? AND profile_id = ?",
            (stored, clean_template, content["language"], now, document_id, profile_id),
        )
        conn.execute(
            "INSERT INTO document_versions (id, document_id, content_json, template, note, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (uuid.uuid4().hex, document_id, stored, clean_template, clean_note, now),
        )
        conn.execute(
            "DELETE FROM document_versions WHERE document_id = ? "
            "AND document_id IN (SELECT id FROM documents WHERE id = ? AND profile_id = ?) "
            "AND id NOT IN (SELECT id FROM document_versions WHERE document_id = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT %d)" % MAX_VERSIONS,
            (document_id, document_id, profile_id, document_id),
        )
    with db.LOCK:
        summary = _summary_of(conn, profile_id, document_id)
    if labels_changed:
        # the editor takes these labels, so it and the file agree
        summary["labels_changed"] = labels_changed
        summary["labels"] = content["labels"]
    return summary


def rename(
    conn: sqlite3.Connection, profile_id: str, document_id: str, title: str
) -> Dict[str, Any]:
    clean = _clean_title(title)
    with _transaction(conn):
        _fetch(conn, profile_id, document_id, "id")
        conn.execute(
            "UPDATE documents SET title = ? WHERE id = ? AND profile_id = ?",
            (clean, document_id, profile_id),
        )
    with db.LOCK:
        return _summary_of(conn, profile_id, document_id)


def set_meta(
    conn: sqlite3.Connection,
    profile_id: str,
    document_id: str,
    category: Optional[str] = None,
    company: Optional[str] = None,
    role: Optional[str] = None,
    industry: Optional[str] = None,
) -> Dict[str, Any]:
    """Set the filing fields. A field left as None is unchanged; an empty string clears it."""
    meta = _clean_meta(category=category, company=company, role=role, industry=industry)
    with _transaction(conn):
        _fetch(conn, profile_id, document_id, "id")
        for key, value in meta.items():  # keys come from META_FIELDS, never from the caller
            conn.execute(
                "UPDATE documents SET %s = ? WHERE id = ? AND profile_id = ?" % key,
                (value, document_id, profile_id),
            )
    with db.LOCK:
        return _summary_of(conn, profile_id, document_id)


def duplicate(
    conn: sqlite3.Connection, profile_id: str, document_id: str, title: str
) -> Dict[str, Any]:
    clean = _clean_title(title)
    new_id = uuid.uuid4().hex
    now = _now()
    with _transaction(conn):
        _fetch(conn, profile_id, document_id, "id")
        conn.execute(
            "INSERT INTO documents (id, profile_id, kind, title, language, template, "
            "content_json, created_at, updated_at, category, company, role, industry) "
            "SELECT ?, profile_id, kind, ?, language, template, content_json, ?, ?, category, "
            "company, role, industry FROM documents WHERE id = ? AND profile_id = ?",
            (new_id, clean, now, now, document_id, profile_id),
        )
    with db.LOCK:
        return _summary_of(conn, profile_id, new_id)


def delete(conn: sqlite3.Connection, profile_id: str, document_id: str) -> None:
    with _transaction(conn):
        _fetch(conn, profile_id, document_id, "id")
        # Tailor a résumé to a job ad: a tailoring goes with the résumé it made, and an
        # unfinished one with the résumé it starts from (a finished one keeps its result).
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'tailorings'").fetchone():
            gone = (
                "profile_id = ? AND (result_document_id = ? OR "
                "(base_document_id = ? AND status IN ('draft', 'waiting', 'failed')))"
            )
            params: Tuple[str, ...] = (profile_id, document_id, document_id)
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(tailorings)").fetchall()}
            if "letter_document_id" in columns:
                # Write a cover letter: a tailoring that made a résumé and a letter keeps the
                # one that stays (with its facts to check) and forgets the one deleted; one
                # that made only this letter goes with it, as a résumé's does.
                for kept in conn.execute(
                    "SELECT id, summary_json FROM tailorings WHERE profile_id = ? AND letter_document_id = ? "
                    "AND result_document_id IS NOT NULL",
                    (profile_id, document_id),
                ).fetchall():
                    # The letter's facts to check go with it; the résumé's stay.
                    try:
                        summary = json.loads(kept["summary_json"] or "null")
                    except ValueError:
                        summary = None
                    if isinstance(summary, dict) and "letter" in summary:
                        summary.pop("letter")
                        conn.execute(
                            "UPDATE tailorings SET summary_json = ? WHERE id = ? AND profile_id = ?",
                            (json.dumps(summary, ensure_ascii=False), kept["id"], profile_id),
                        )
                conn.execute(
                    "UPDATE tailorings SET letter_document_id = NULL WHERE profile_id = ? AND letter_document_id = ? "
                    "AND result_document_id IS NOT NULL",
                    (profile_id, document_id),
                )
                conn.execute(
                    "UPDATE tailorings SET result_document_id = NULL WHERE profile_id = ? AND result_document_id = ? "
                    "AND letter_document_id IS NOT NULL",
                    (profile_id, document_id),
                )
                gone = gone[:-1] + " OR letter_document_id = ?)"
                params = params + (document_id,)
            # Their AI requests (the résumé, notes and ad text that were sent) do not stay either.
            for row in conn.execute("SELECT proposal_id FROM tailorings WHERE " + gone, params).fetchall():
                proposals.forget(conn, profile_id, row["proposal_id"])
            conn.execute("DELETE FROM tailorings WHERE " + gone, params)
        conn.execute(
            "DELETE FROM document_versions WHERE document_id IN "
            "(SELECT id FROM documents WHERE id = ? AND profile_id = ?)",
            (document_id, profile_id),
        )
        conn.execute(
            "DELETE FROM documents WHERE id = ? AND profile_id = ?", (document_id, profile_id)
        )


def versions(conn: sqlite3.Connection, profile_id: str, document_id: str) -> List[Dict[str, Any]]:
    with db.LOCK:
        _fetch(conn, profile_id, document_id, "id")
        rows = conn.execute(
            "SELECT v.id, v.note, v.created_at FROM document_versions v "
            "JOIN documents d ON d.id = v.document_id "
            "WHERE d.id = ? AND d.profile_id = ? ORDER BY v.created_at DESC, v.rowid DESC",
            (document_id, profile_id),
        ).fetchall()
    return [_summary(r) for r in rows]


def version_get(
    conn: sqlite3.Connection, profile_id: str, document_id: str, version_id: str
) -> Dict[str, Any]:
    row = None
    with db.LOCK:
        _fetch(conn, profile_id, document_id, "id")
        if isinstance(version_id, str):
            row = conn.execute(
                "SELECT v.id, v.note, v.template, v.created_at, v.content_json, d.kind "
                "FROM document_versions v JOIN documents d ON d.id = v.document_id "
                "WHERE v.id = ? AND d.id = ? AND d.profile_id = ?",
                (version_id, document_id, profile_id),
            ).fetchone()
    if row is None:
        raise DocumentError("not_found", "Version not found")
    summary = _summary(row)
    kind = summary.pop("kind")
    return _with_content(summary, summary.pop("content_json"), kind)
