"""The Analytics figures for one profile, computed in one pass from applications and events.

Days are the Mac's local calendar days (``tz=None``; the tests pass a fixed zone) and weeks
start on Monday. "Documents produced" on a day are the résumés and letters created, tailored or
exported that day, each counted once a day. "Applications sent" count each job once, whatever
was sent for it. The rankings and outcomes use the last 100 applications sent (any status but
``draft``), newest first.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from . import applications, db

_logger = logging.getLogger(__name__)

WINDOW = 100
TOP = 5
WEEKS = 12
MIN_FOR_RATE = 5
CALENDAR_DAYS = 365
MEASURES = ("documents", "applications")
# letter_tailored: a cover letter written for a job ad is a document produced, "tailored" too
DOCUMENT_KINDS = ("document_created", "resume_tailored", "document_exported", "letter_tailored")
ACTIONS = {
    "document_created": "created", "resume_tailored": "tailored", "document_exported": "exported",
    "letter_tailored": "tailored",
}
ANSWERED = ("reply", "interview", "offer", "rejected")


def local_day(stamp: str, tz: Optional[tzinfo] = None) -> Optional[date]:
    """The calendar day of a stored timestamp, in ``tz`` (None: the Mac's zone, with its
    daylight-saving rules for that moment). A timestamp without a zone is UTC."""
    try:
        moment = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(tz).date()


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def calendar_start(today: date) -> date:
    """The Monday that starts the calendar: 53 weeks that end with today's."""
    return monday(today - timedelta(days=CALENDAR_DAYS - 1))


def _ratio(part: int, whole: int) -> float:
    return round(part / whole, 4)


# ---------- reading ----------


def _document_events(conn: sqlite3.Connection, profile_id: str, since: Optional[str] = None,
                     until: Optional[str] = None) -> List[sqlite3.Row]:
    marks = ",".join("?" * len(DOCUMENT_KINDS))
    sql = "SELECT id, kind, ref_id, data_json, created_at FROM events WHERE profile_id = ? AND kind IN (%s)" % marks
    args: List[Any] = [profile_id, *DOCUMENT_KINDS]
    if since is not None:
        sql += " AND created_at >= ? AND created_at < ?"
        args += [since, until]
    with db.LOCK:
        return conn.execute(sql + " ORDER BY created_at, rowid", args).fetchall()


def _sent(conn: sqlite3.Connection, profile_id: str) -> List[sqlite3.Row]:
    """Every application sent, newest first."""
    with db.LOCK:
        return conn.execute(
            "SELECT company, role, industry, language, status, sent_on FROM applications "
            "WHERE profile_id = ? AND status != 'draft' AND sent_on IS NOT NULL "
            "ORDER BY sent_on DESC, created_at DESC, rowid DESC",
            (profile_id,),
        ).fetchall()


def _notes(profile_id: str) -> Dict[str, int]:
    try:
        from . import notes

        topics = notes.overview(profile_id)
    except Exception as exc:  # no notes module, or a folder that cannot be read
        _logger.warning("notes not counted: %s", exc)
        return {"count": 0, "topics": 0}
    counts = [int(t.get("blocks") or 0) for t in topics]
    return {"count": sum(counts), "topics": sum(1 for c in counts if c)}


# ---------- figures ----------


def _ranking(values: Iterable[Optional[str]], size: int) -> Dict[str, Any]:
    values = list(values)
    groups = applications.group_labels(values)
    filled = sum(g["count"] for g in groups)
    return {
        "items": [
            {"label": g["label"], "count": g["count"], "share": _ratio(g["count"], size)} for g in groups[:TOP]
        ],
        "not_set": len(values) - filled,
    }


def _runs(days: Set[date], today: date) -> Tuple[int, int]:
    """(current, longest) runs of consecutive active days. The current run ends today, or
    yesterday when nothing happened yet today."""
    longest = 0
    for day in days:
        if day - timedelta(days=1) in days:
            continue  # not the start of a run
        length = 1
        while day + timedelta(days=length) in days:
            length += 1
        longest = max(longest, length)
    end = today if today in days else today - timedelta(days=1)
    current = 0
    while end - timedelta(days=current) in days:
        current += 1
    return current, longest


def _by_industry(window: List[sqlite3.Row]) -> List[Dict[str, Any]]:
    answered: Dict[str, int] = {}
    for row in window:
        if row["industry"] and row["status"] in ANSWERED:
            key = applications.label_key(row["industry"])
            answered[key] = answered.get(key, 0) + 1
    rows = [
        {"label": g["label"], "count": g["count"], "replied": answered.get(g["key"], 0),
         "rate": _ratio(answered.get(g["key"], 0), g["count"])}
        for g in applications.group_labels([r["industry"] for r in window])
        if g["count"] >= MIN_FOR_RATE
    ]
    rows.sort(key=lambda r: (-r["rate"], -r["count"], r["label"].casefold()))
    return rows


def compute(conn: sqlite3.Connection, profile_id: str, today: date, tz: Optional[tzinfo] = None) -> Dict[str, Any]:
    start = calendar_start(today)

    # documents produced: (day, document) pairs, each counted once
    produced: Set[Tuple[date, str]] = set()
    documents_ever: Set[str] = set()
    for row in _document_events(conn, profile_id):
        day = local_day(row["created_at"], tz)
        if day is None:
            continue
        ref = row["ref_id"] or "event:" + row["id"]
        produced.add((day, ref))
        documents_ever.add(ref)
    doc_days: Dict[date, int] = {}
    for day, _ in produced:
        doc_days[day] = doc_days.get(day, 0) + 1

    sent = _sent(conn, profile_id)
    app_days: Dict[date, int] = {}
    for row in sent:
        try:
            day = date.fromisoformat(row["sent_on"])
        except ValueError:
            continue
        app_days[day] = app_days.get(day, 0) + 1

    def in_range(counts: Dict[date, int]) -> Dict[str, int]:
        return {d.isoformat(): n for d, n in sorted(counts.items()) if start <= d <= today}

    cal_docs = in_range(doc_days)
    cal_apps = in_range(app_days)

    week_start = monday(today)
    month_start = today.replace(day=1)
    weekly = []
    for i in range(WEEKS - 1, -1, -1):
        first = week_start - timedelta(weeks=i)
        weekly.append({
            "week_start": first.isoformat(),
            "count": sum(n for d, n in app_days.items() if first <= d < first + timedelta(days=7)),
        })

    window = sent[:WINDOW]
    size = len(window)
    statuses = [r["status"] for r in window]
    answered = sum(statuses.count(s) for s in ANSWERED)
    languages = {"en": 0, "fr": 0, "other": 0}
    for row in window:
        languages[row["language"] if row["language"] in ("en", "fr") else "other"] += 1

    weekdays = [0] * 7
    for counts in (cal_docs, cal_apps):
        for iso, n in counts.items():
            weekdays[date.fromisoformat(iso).weekday()] += n
    busiest = weekdays.index(max(weekdays)) if any(weekdays) else None

    current, longest = _runs(set(doc_days) | set(app_days), today)

    return {
        "calendar": {
            "start": start.isoformat(),
            "end": today.isoformat(),
            "documents": cal_docs,
            "applications": cal_apps,
            "max_documents": max(cal_docs.values(), default=0),
            "max_applications": max(cal_apps.values(), default=0),
        },
        "window": {"size": size},
        "top_industries": _ranking((r["industry"] for r in window), size),
        "top_roles": _ranking((r["role"] for r in window), size),
        "top_companies": _ranking((r["company"] for r in window), size),
        "totals": {
            "week": sum(n for d, n in app_days.items() if week_start <= d <= today),
            "month": sum(n for d, n in app_days.items() if month_start <= d <= today),
            "all_time": len(sent),
            "documents": len(documents_ever),
        },
        "streak": {"current": current, "longest": longest},
        "weekly": weekly,
        "outcomes": {
            "reply": statuses.count("reply"),
            "interview": statuses.count("interview"),
            "offer": statuses.count("offer"),
            "rejected": statuses.count("rejected"),
            "no_answer": statuses.count("sent"),
            "reply_rate": _ratio(answered, size) if size else None,
        },
        "reply_rate_by_industry": _by_industry(window),
        "languages": languages,
        "busiest_weekday": busiest,
        "notes": _notes(profile_id),
    }


# ---------- one day ----------


def _bounds(day: date) -> Tuple[str, str]:
    """A UTC range wide enough to hold every moment of a local day in any zone."""
    since = datetime(day.year, day.month, day.day, tzinfo=timezone.utc) - timedelta(days=1)
    return since.isoformat(), (since + timedelta(days=3)).isoformat()


def _title(data_json: Optional[str]) -> Optional[str]:
    try:
        data = json.loads(data_json or "{}")
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    for key in ("title", "file"):
        if isinstance(data.get(key), str) and data[key]:
            return data[key]
    return None


def day(conn: sqlite3.Connection, profile_id: str, day: date, measure: str,
        tz: Optional[tzinfo] = None) -> List[Dict[str, Any]]:
    """The records behind one calendar cell: the documents produced that day (with what
    happened to each, in order) or the applications sent that day."""
    if measure not in MEASURES:
        raise ValueError("unknown measure: %r" % (measure,))
    if measure == "applications":
        return applications.on_day(conn, profile_id, day)
    since, until = _bounds(day)
    items: Dict[str, Dict[str, Any]] = {}
    for row in _document_events(conn, profile_id, since, until):
        if local_day(row["created_at"], tz) != day:
            continue
        ref = row["ref_id"] or "event:" + row["id"]
        item = items.get(ref)
        if item is None:
            item = items[ref] = {
                "document_id": row["ref_id"], "title": _title(row["data_json"]), "kind": None,
                "removed": True, "actions": [], "at": row["created_at"],
            }
        action = ACTIONS[row["kind"]]
        if action not in item["actions"]:
            item["actions"].append(action)
    ids = [i["document_id"] for i in items.values() if i["document_id"]]
    if ids:
        with db.LOCK:
            found = conn.execute(
                "SELECT id, title, kind FROM documents WHERE profile_id = ? AND id IN (%s)" % ",".join("?" * len(ids)),
                [profile_id, *ids],
            ).fetchall()
        for row in found:
            items[row["id"]].update(title=row["title"], kind=row["kind"], removed=False)
    return list(items.values())
