"""Job Spotter: job offers kept per profile, scored against what the user wants, ranked, and
followed from New to Applied and beyond.

Offers come in through one function, ``add_offers(conn, profile_id, offers, source)``: pasting
and dropping files use it now; a mailbox reader or a search could call it later (neither is
built: this app never searches job sites by itself and makes no network call here).

Every query filters on the profile; rows are read and written under ``db.LOCK``. Offer text is
someone else's text: it is kept as plain text, capped, and never treated as an instruction.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import uuid
from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import applications, db, documents, job_ads, label_groups
from . import spotter_score as scoring
from . import spotter_text as text_rules
from .applications import ApplicationError
from .documents import DocumentError
from .job_ads import JobAdError
from .withholding import restore_contacts

STAGES = ("new", "shortlisted", "applied", "interview", "offer", "rejected", "archived")
BEFORE_APPLIED = ("new", "shortlisted")
PREFERENCES = ("liked", "disliked", "none")
SOURCES = ("paste", "file", "mailbox", "search", "import")
VIEWS = ("table", "cards")
FIELDS = text_rules.FIELDS  # title, company, city, country, contract, start_date, language
EDITABLE = FIELDS + ("link", "note")
SCORED_FIELDS = ("title", "company", "city", "country", "contract", "language")
MAX_FIELD = text_rules.MAX_FIELD
MAX_NOTE = 2000
MAX_SOURCE_NAME = 200
MAX_BATCH = 200  # offers added by one call
MAX_IDS = 2000  # offers one bulk call may name
EXCERPT = 180
MAX_DUPLICATE_TITLES = 20  # names of refused repeats given back (the count is always exact)
MAX_IMPORT_OFFERS = 5000  # offers one archive import may add
PAGE_SIZE = 500  # offers per page of spotter_list

_SUMMARY = (
    "id, title, company, city, country, contract, start_date, link, language, source, source_name, "
    "stage, stage_dates, quick_score, quick_reasons, ai_score, ai_reasons, preference, note, job_ad_id, "
    "application_id, created_at, updated_at, substr(description, 1, %d) AS excerpt" % EXCERPT
)


class SpotterError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _load(raw: Any, default: Any) -> Any:
    try:
        return json.loads(raw) if raw else default
    except (TypeError, ValueError):
        return default


def _public(row: sqlite3.Row, with_text: bool = False) -> Dict[str, Any]:
    out = {key: row[key] for key in row.keys() if key not in ("description",)}
    out["stage_dates"] = _load(row["stage_dates"], {})
    out["quick_reasons"] = _load(row["quick_reasons"], [])
    out["ai_reasons"] = _load(row["ai_reasons"], None)
    if "excerpt" in out:
        out["excerpt"] = " ".join(str(out["excerpt"] or "").split())
    if with_text:
        out["description"] = row["description"]
    return out


def _norm(value: Any) -> str:
    return " ".join(text_rules.fold(str(value or "")).split())


_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)


def _source_key(fields: Dict[str, Any], description: str) -> str:
    """The same offer twice gives the same key: its title, company, city, country and its WHOLE
    text, with case, accents, spacing and web addresses aside. The link field is left out and
    the addresses in the text too: the same offer pasted again with its link filled in, or
    arriving in two alert emails that differ only by a tracking parameter, is one offer. The
    same title at the same company in another city, or with any other difference in the
    words of the text, is another offer.
    (Rows kept before this version have other keys; they are not rewritten, so pasting one of
    those offers again adds it once more, and from then on the new key catches repeats.)"""
    parts = [
        "v3",
        _norm(fields.get("title")), _norm(fields.get("company")), _norm(fields.get("city")),
        _norm(fields.get("country")),
        _norm(_URL.sub(" ", str(description or ""))),
    ]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:32]


def _check_profile(conn: sqlite3.Connection, profile_id: str) -> None:
    if conn.execute("SELECT 1 FROM profiles WHERE id = ?", (profile_id,)).fetchone() is None:
        raise SpotterError("not_found", "Profile not found")


def _fetch(conn: sqlite3.Connection, profile_id: str, offer_id: Any) -> sqlite3.Row:
    row = None
    if isinstance(offer_id, str):
        with db.LOCK:
            row = conn.execute(
                "SELECT *, substr(description, 1, %d) AS excerpt FROM job_offers WHERE id = ? AND profile_id = ?" % EXCERPT,
                (offer_id, profile_id),
            ).fetchone()
    if row is None:
        raise SpotterError("not_found", "Offer not found")
    return row


def _clean_field(key: str, value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise SpotterError("bad_request", "%s must be text" % key)
    if key == "note":
        clean = value.replace("\r\n", "\n").replace("\r", "\n").strip()
        clean = "".join(c for c in clean if c in "\n\t" or ord(c) >= 32)
        if len(clean) > MAX_NOTE:
            raise SpotterError("too_long", "The note must be at most %d characters" % MAX_NOTE)
        return clean or None
    clean = " ".join(value.split())
    if key == "link":
        if not clean:
            return None
        link = text_rules.clean_link(clean)
        if link is None:
            raise SpotterError("bad_link", "The link must start with https:// or http://")
        return link
    if len(clean) > MAX_FIELD:
        raise SpotterError("too_long", "%s must be at most %d characters" % (key, MAX_FIELD))
    if key == "language" and clean and clean not in scoring.LANGUAGES:
        raise SpotterError("bad_request", "language must be en or fr")
    return clean or None


def _ids(value: Any) -> List[str]:
    if not isinstance(value, list) or not value or len(value) > MAX_IDS:
        raise SpotterError("bad_request", "Give a list of 1 to %d offers" % MAX_IDS)
    out: List[str] = []
    for item in value:
        if not isinstance(item, str):
            raise SpotterError("bad_request", "Offer ids must be text")
        if item not in out:
            out.append(item)
    return out


# ---------- settings: targets, the résumé compared with, the view ----------


def settings(conn: sqlite3.Connection, profile_id: str) -> Dict[str, Any]:
    with db.LOCK:
        row = conn.execute(
            "SELECT targets_json, resume_id, view FROM job_spotter_settings WHERE profile_id = ?", (profile_id,)
        ).fetchone()
    if row is None:
        return {"targets": scoring.empty_targets(), "resume_id": None, "view": "table"}
    return {"targets": scoring.load_targets(row["targets_json"]), "resume_id": row["resume_id"], "view": row["view"]}


def _write_settings(conn: sqlite3.Connection, profile_id: str, **changes: Any) -> None:
    current = settings(conn, profile_id)
    current.update(changes)
    with db.LOCK:
        _check_profile(conn, profile_id)
        conn.execute(
            "INSERT INTO job_spotter_settings (profile_id, targets_json, resume_id, view, updated_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(profile_id) DO UPDATE SET targets_json = excluded.targets_json, "
            "resume_id = excluded.resume_id, view = excluded.view, updated_at = excluded.updated_at",
            (profile_id, json.dumps(current["targets"], ensure_ascii=False), current["resume_id"], current["view"], _now()),
        )


def set_view(conn: sqlite3.Connection, profile_id: str, view: Any) -> str:
    if view not in VIEWS:
        raise SpotterError("bad_request", "The view must be table or cards")
    _write_settings(conn, profile_id, view=view)
    return str(view)


def _resume(conn: sqlite3.Connection, profile_id: str, resume_id: Any) -> Optional[Dict[str, Any]]:
    """The content of this profile's résumé ``resume_id``, or None (none chosen, or deleted)."""
    if not isinstance(resume_id, str) or not resume_id:
        return None
    try:
        doc = documents.get(conn, profile_id, resume_id)
    except DocumentError:
        return None
    return doc["content"] if doc.get("kind") == "resume" else None


def label_group_names(conn: sqlite3.Connection, profile_id: str) -> List[str]:
    """The names of the profile's keyword label groups, read through label_groups.py. They are
    the person's own text: spotter_score withholds contact details in them before any use
    (targets_from_resume leaves such a name out; build_ai_payload withholds the targets)."""
    with db.LOCK:
        groups = label_groups.list_groups(conn, profile_id)
    return [g["name"] for g in groups if isinstance(g.get("name"), str)]


def _scoring_context(conn: sqlite3.Connection, profile_id: str) -> Tuple[Dict[str, List[str]], Optional[Dict[str, Any]]]:
    current = settings(conn, profile_id)
    content = _resume(conn, profile_id, current["resume_id"])
    profile = scoring.resume_profile(content, label_group_names(conn, profile_id)) if content else None
    return current["targets"], profile


def set_targets(
    conn: sqlite3.Connection, profile_id: str, targets: Any, resume_id: Any = None, rescore: bool = True
) -> Dict[str, Any]:
    """Save My targets and the résumé to compare with ("" or None: none), then score every
    offer again (unless ``rescore`` is False: the caller then runs ``rescore_all`` itself, in
    the background)."""
    try:
        clean = scoring.clean_targets(targets)
    except ValueError as exc:
        raise SpotterError("bad_request", str(exc))
    if resume_id in ("", None):
        resume_id = None
    elif _resume(conn, profile_id, resume_id) is None:
        raise SpotterError("not_found", "Choose a résumé of this profile")
    _write_settings(conn, profile_id, targets=clean, resume_id=resume_id)
    new_rescore(profile_id)  # a rescore still running for the old targets stops
    if rescore:
        rescore_all(conn, profile_id)
    return settings(conn, profile_id)


def suggest_targets(conn: sqlite3.Connection, profile_id: str, resume_id: Any) -> Dict[str, List[str]]:
    content = _resume(conn, profile_id, resume_id)
    if content is None:
        raise SpotterError("not_found", "Choose a résumé of this profile")
    return scoring.targets_from_resume(content, label_group_names(conn, profile_id))


RESCORE_CHUNK = 50  # offers scored between two short holds of the database lock
_rescore_generation: Dict[str, int] = {}
_generation_lock = threading.Lock()


def new_rescore(profile_id: str) -> int:
    """A new generation of scores for the profile: a rescore of an older one stops."""
    with _generation_lock:
        _rescore_generation[profile_id] = _rescore_generation.get(profile_id, 0) + 1
        return _rescore_generation[profile_id]


def current_rescore(profile_id: str) -> int:
    with _generation_lock:
        return _rescore_generation.get(profile_id, 0)


def rescore_all(
    conn: sqlite3.Connection,
    profile_id: str,
    report: Optional[Callable[[str, Optional[float]], None]] = None,
    generation: Optional[int] = None,
) -> int:
    """Score every offer of the profile again, RESCORE_CHUNK offers at a time. The lock is
    held only to read a chunk and to write its scores, never while scoring, so the list stays
    usable meanwhile. Stops early when targets are saved again (``generation`` is then old)."""
    targets, profile = _scoring_context(conn, profile_id)
    with db.LOCK:
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM job_offers WHERE profile_id = ? ORDER BY rowid", (profile_id,)
        )]
    done = 0
    for start in range(0, len(ids), RESCORE_CHUNK):
        if generation is not None and current_rescore(profile_id) != generation:
            break
        chunk = ids[start:start + RESCORE_CHUNK]
        with db.LOCK:
            rows = conn.execute(
                "SELECT id, title, company, city, country, contract, language, description, updated_at FROM job_offers "
                "WHERE profile_id = ? AND id IN (%s)" % ",".join("?" * len(chunk)),
                [profile_id] + chunk,
            ).fetchall()
        updates = []
        for row in rows:
            score, reasons = scoring.quick_score(dict(row), row["description"], targets, profile)
            updates.append((score, json.dumps(reasons, ensure_ascii=False), row["id"], profile_id, row["updated_at"]))
        with db.LOCK:
            changed = []  # saved by the user while the chunk was scored: scored again below
            conn.execute("BEGIN")
            try:
                for update_row in updates:
                    cursor = conn.execute(
                        "UPDATE job_offers SET quick_score = ?, quick_reasons = ? "
                        "WHERE id = ? AND profile_id = ? AND updated_at IS ?", update_row,
                    )
                    if cursor.rowcount == 0:
                        changed.append(update_row[2])
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            for offer_id in changed:  # a few rows at most; under the lock, so nothing comes between
                try:
                    _rescore_one(conn, profile_id, offer_id)
                except SpotterError:
                    pass  # deleted meanwhile
        done += len(rows)
        if report is not None:
            report("spotter.rescore.stage", done / float(len(ids)))
    return done


def _rescore_one(conn: sqlite3.Connection, profile_id: str, offer_id: str) -> None:
    targets, profile = _scoring_context(conn, profile_id)
    row = _fetch(conn, profile_id, offer_id)
    score, reasons = scoring.quick_score(dict(row), row["description"], targets, profile)
    with db.LOCK:
        conn.execute(
            "UPDATE job_offers SET quick_score = ?, quick_reasons = ? WHERE id = ? AND profile_id = ?",
            (score, json.dumps(reasons, ensure_ascii=False), offer_id, profile_id),
        )


# ---------- offers come in ----------


def offers_from_text(text: Any, link: Any = None) -> List[Dict[str, Any]]:
    """The offers in a pasted block (or a file's text), split locally, each with its fields
    guessed. ``link`` goes to the offer when there is one; otherwise each offer keeps the first
    web address found in its own text."""
    if not isinstance(text, str) or not text.strip():
        raise SpotterError("empty_text", "Paste the text of an offer")
    if len(text) > text_rules.MAX_PASTE:
        raise SpotterError("too_long", "The text is longer than %d characters: paste fewer offers at a time" % text_rules.MAX_PASTE)
    given_link = None
    if isinstance(link, str) and link.strip():
        given_link = text_rules.clean_link(link)
        if given_link is None:
            raise SpotterError("bad_link", "The link must start with https:// or http://")
    pieces = text_rules.split_offers(text)
    out = []
    for piece in pieces:
        item: Dict[str, Any] = {"text": piece}
        found = given_link if (given_link and len(pieces) == 1) else text_rules.find_link(piece)
        if found:
            item["link"] = found
        out.append(item)
    return out


def _valid_stamp(value: Any) -> bool:
    """An ISO date-time with a time zone, as ``_now`` writes them (from an archive)."""
    if not isinstance(value, str) or len(value) > 40:
        return False
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def _valid_stage_dates(value: Any) -> Dict[str, str]:
    """The stages of an archived ``stage_dates`` that carry a real date (YYYY-MM-DD). Keys
    that point at this database's applications are not carried."""
    out: Dict[str, str] = {}
    if not isinstance(value, dict):
        return out
    for stage, day in value.items():
        if stage in STAGES and isinstance(day, str) and len(day) == 10:
            try:
                date.fromisoformat(day)
            except ValueError:
                continue
            out[stage] = day
    return out


def add_offers(
    conn: sqlite3.Connection,
    profile_id: str,
    offers: Sequence[Dict[str, Any]],
    source: str,
    source_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Keep new offers. Each item is ``{"text", "link"?, and optionally any of FIELDS, "stage",
    "note", "preference", "created_at", "stage_dates"}`` (fields not given are guessed from the text). An offer
    already kept (same source key) is not added again. Returns {"added": [summaries],
    "duplicates": n}. The one way in for every source (paste, file, later a mailbox or a search)."""
    if source not in SOURCES:
        raise SpotterError("bad_request", "Unknown source")
    if not isinstance(offers, (list, tuple)) or len(offers) > MAX_BATCH:
        raise SpotterError("too_many", "At most %d offers can be added at a time" % MAX_BATCH)
    name = None
    if isinstance(source_name, str) and source_name.strip():
        name = " ".join("".join(c if ord(c) >= 32 else " " for c in source_name).split())[:MAX_SOURCE_NAME] or None
    targets, profile = _scoring_context(conn, profile_id)
    rows = []
    for index, item in enumerate(offers):
        if not isinstance(item, dict):
            raise SpotterError("bad_request", "Each offer must be an object")
        try:
            description, _cut = job_ads.clean_text(item.get("text"))
        except JobAdError:
            continue  # an empty piece: nothing to keep
        guessed = text_rules.extract(description)
        fields: Dict[str, Optional[str]] = {}
        for key in FIELDS:
            value = item.get(key)
            fields[key] = _clean_field(key, value) if value is not None else (guessed.get(key) or None)
        link = item.get("link")
        fields["link"] = text_rules.clean_link(link) if isinstance(link, str) else None
        stage = item.get("stage") if item.get("stage") in STAGES else "new"
        preference = item.get("preference") if item.get("preference") in PREFERENCES else "none"
        note = _clean_field("note", item.get("note")) if isinstance(item.get("note"), str) else None
        score, reasons = scoring.quick_score(fields, description, targets, profile)
        now = _now()
        created = item.get("created_at") if _valid_stamp(item.get("created_at")) else now
        dates = _valid_stage_dates(item.get("stage_dates"))
        dates.setdefault(stage, date.today().isoformat())
        rows.append({
            "fields": fields, "description": description, "key": _source_key(fields, description),
            "stage": stage, "preference": preference, "note": note, "score": score, "reasons": reasons,
            "created": created, "now": now, "index": index,
            "stage_dates": json.dumps(dates),
        })
    added: List[str] = []
    added_from: List[int] = []  # the position in ``offers`` of each added one
    duplicates = 0
    duplicate_titles: List[str] = []
    with db.LOCK:
        _check_profile(conn, profile_id)
        seen = set()
        conn.execute("BEGIN")
        try:
            for row in rows:
                exists = row["key"] in seen or conn.execute(
                    "SELECT 1 FROM job_offers WHERE profile_id = ? AND source_key = ?", (profile_id, row["key"])
                ).fetchone() is not None
                if exists:
                    duplicates += 1
                    if len(duplicate_titles) < MAX_DUPLICATE_TITLES:
                        f = row["fields"]
                        duplicate_titles.append(" · ".join(x for x in (f["title"], f["company"]) if x) or row["description"][:60])
                    continue
                seen.add(row["key"])
                offer_id = uuid.uuid4().hex
                f = row["fields"]
                conn.execute(
                    "INSERT INTO job_offers (id, profile_id, title, company, city, country, contract, start_date, link, "
                    "language, description, source, source_name, source_key, stage, stage_dates, quick_score, "
                    "quick_reasons, preference, note, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        offer_id, profile_id, f["title"], f["company"], f["city"], f["country"], f["contract"],
                        f["start_date"], f["link"], f["language"], row["description"], source, name, row["key"],
                        row["stage"], row["stage_dates"], row["score"], json.dumps(row["reasons"], ensure_ascii=False),
                        row["preference"], row["note"], row["created"], row["now"],
                    ),
                )
                added.append(offer_id)
                added_from.append(row["index"])
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return {
        "added": [get(conn, profile_id, i, with_text=False) for i in added],
        "duplicates": duplicates,
        "duplicate_titles": duplicate_titles,  # every refused repeat is named to the user
        "added_from": added_from,
    }


def add_text(conn: sqlite3.Connection, profile_id: str, text: Any, link: Any = None, source: str = "paste",
             source_name: Optional[str] = None) -> Dict[str, Any]:
    """Paste: split the block into offers and keep the new ones; ``found`` says how many offers
    the text held."""
    offers = offers_from_text(text, link)
    result = add_offers(conn, profile_id, offers, source, source_name)
    result["found"] = len(offers)
    return result


# ---------- reading ----------


def get(conn: sqlite3.Connection, profile_id: str, offer_id: Any, with_text: bool = True) -> Dict[str, Any]:
    return _public(_fetch(conn, profile_id, offer_id), with_text=with_text)


def list_offers(conn: sqlite3.Connection, profile_id: str) -> List[Dict[str, Any]]:
    """Every offer of the profile without its full text (an excerpt instead), best first."""
    sync_applied(conn, profile_id)
    with db.LOCK:
        rows = conn.execute("SELECT %s FROM job_offers WHERE profile_id = ?" % _SUMMARY, (profile_id,)).fetchall()
    return scoring.rank([_public(r) for r in rows])


def list_page(conn: sqlite3.Connection, profile_id: Any, page: Any = 0) -> Dict[str, Any]:
    """One page of the offers (PAGE_SIZE of them): the interface asks for the pages one after
    the other, so no single answer carries thousands of offers. The pages follow the order the
    offers were stored in, which a rescore never changes, so pages read while scores change
    still hold every offer once; each offer carries its rank_score (ranked on all offers) and
    the interface sorts."""
    if isinstance(page, bool) or not isinstance(page, int) or page < 0:
        raise SpotterError("bad_request", "page must be a whole number from 0")
    sync_applied(conn, profile_id)
    with db.LOCK:
        rows = conn.execute(
            "SELECT %s FROM job_offers WHERE profile_id = ? ORDER BY rowid" % _SUMMARY, (profile_id,)
        ).fetchall()
    stored = [_public(r) for r in rows]
    scoring.rank(stored)  # rank_score and adjustment on every offer; the order stays the stored one
    start = page * PAGE_SIZE
    pages = max(1, (len(stored) + PAGE_SIZE - 1) // PAGE_SIZE)
    return {"offers": stored[start:start + PAGE_SIZE], "total": len(stored), "page": page, "pages": pages}


def counts_by_stage(conn: sqlite3.Connection, profile_id: str) -> Dict[str, int]:
    with db.LOCK:
        rows = conn.execute(
            "SELECT stage, COUNT(*) AS n FROM job_offers WHERE profile_id = ? GROUP BY stage", (profile_id,)
        ).fetchall()
    out = {stage: 0 for stage in STAGES}
    out.update({r["stage"]: r["n"] for r in rows})
    return out


# ---------- changes ----------


def update(conn: sqlite3.Connection, profile_id: str, offer_id: Any, fields: Any) -> Dict[str, Any]:
    """Change fields of the offer sheet; "" clears one. The quick score follows."""
    if not isinstance(fields, dict) or not fields:
        raise SpotterError("bad_request", "The fields must be an object")
    clean: Dict[str, Optional[str]] = {}
    for key, value in fields.items():
        if key not in EDITABLE:
            raise SpotterError("bad_request", "Unknown field %r" % (key,))
        clean[key] = _clean_field(key, value if value is not None else "")
    with db.LOCK:
        _fetch(conn, profile_id, offer_id)
        for key, value in clean.items():  # keys come from EDITABLE, never from the caller
            conn.execute(
                "UPDATE job_offers SET %s = ?, updated_at = ? WHERE id = ? AND profile_id = ?" % key,
                (value, _now(), offer_id, profile_id),
            )
        if any(k in SCORED_FIELDS for k in clean):
            _rescore_one(conn, profile_id, offer_id)
    return get(conn, profile_id, offer_id)


SYNCED_KEY = "_synced_application"  # in stage_dates: the application that moved it to Applied
MANUAL_KEY = "_manual_application"  # in stage_dates: the user set the stage by hand while this
# application was linked AND already sent: that application never moves the offer again (a later
# one still can; a draft linked at the time still moves it once it is sent)


def _set_stage_row(
    conn: sqlite3.Connection, profile_id: str, row: sqlite3.Row, stage: str,
    manual_application: Optional[str] = None, synced_application: Optional[str] = None,
) -> None:
    dates = _load(row["stage_dates"], {})
    if not isinstance(dates, dict):
        dates = {}
    dates[stage] = date.today().isoformat()
    if manual_application:
        dates[MANUAL_KEY] = manual_application
    if synced_application:
        dates[SYNCED_KEY] = synced_application
    conn.execute(
        "UPDATE job_offers SET stage = ?, stage_dates = ?, updated_at = ? WHERE id = ? AND profile_id = ?",
        (stage, json.dumps(dates), _now(), row["id"], profile_id),
    )


def set_stage(conn: sqlite3.Connection, profile_id: str, offer_id: Any, stage: Any) -> Dict[str, Any]:
    if stage not in STAGES:
        raise SpotterError("bad_request", "Unknown stage")
    with db.LOCK:
        row = _fetch(conn, profile_id, offer_id)
        if row["stage"] != stage:
            app = _linked_application(conn, profile_id, row)
            # Only an application already sent is marked: while it is a draft, the move to
            # Applied when it is sent later is still to come.
            sent = app if app is not None and app["status"] != "draft" else None
            _set_stage_row(conn, profile_id, row, str(stage), manual_application=sent["id"] if sent else None)
    return get(conn, profile_id, offer_id)


def set_preference(conn: sqlite3.Connection, profile_id: str, offer_id: Any, preference: Any) -> Dict[str, Any]:
    if preference not in PREFERENCES:
        raise SpotterError("bad_request", "The preference must be liked, disliked or none")
    with db.LOCK:
        _fetch(conn, profile_id, offer_id)
        conn.execute(
            "UPDATE job_offers SET preference = ?, updated_at = ? WHERE id = ? AND profile_id = ?",
            (preference, _now(), offer_id, profile_id),
        )
    return get(conn, profile_id, offer_id)


def archive(conn: sqlite3.Connection, profile_id: str, offer_ids: Any) -> int:
    ids = _ids(offer_ids)
    done = 0
    with db.LOCK:
        for offer_id in ids:
            row = conn.execute(
                "SELECT id, stage, stage_dates FROM job_offers WHERE id = ? AND profile_id = ?", (offer_id, profile_id)
            ).fetchone()
            if row is None:
                continue
            if row["stage"] != "archived":
                _set_stage_row(conn, profile_id, row, "archived")
            done += 1
    return done


def delete(conn: sqlite3.Connection, profile_id: str, offer_ids: Any) -> int:
    """Remove offers. Their job ads, tailored résumés, letters and applications stay."""
    ids = _ids(offer_ids)
    with db.LOCK:
        before = conn.total_changes
        for offer_id in ids:
            conn.execute("DELETE FROM job_offers WHERE id = ? AND profile_id = ?", (offer_id, profile_id))
        return conn.total_changes - before


# ---------- links to job ads and applications ----------


def job_ad_for(conn: sqlite3.Connection, profile_id: str, offer_id: Any) -> Dict[str, Any]:
    """The job ad behind "Tailor my résumé for this offer": the one already made for it, else
    a new one from the offer's text and fields."""
    row = _fetch(conn, profile_id, offer_id)
    if row["job_ad_id"]:
        try:
            return job_ads.get(conn, profile_id, row["job_ad_id"])
        except JobAdError:
            pass  # removed in the meantime: made again below
    fields = {"company": row["company"], "role": row["title"], "language": row["language"]}
    ad = job_ads.add(
        conn, profile_id, row["description"], source_name=row["source_name"],
        **{k: v for k, v in fields.items() if v},
    )
    with db.LOCK:
        conn.execute(
            "UPDATE job_offers SET job_ad_id = ?, updated_at = ? WHERE id = ? AND profile_id = ?",
            (ad["id"], _now(), offer_id, profile_id),
        )
    return ad


def _linked_application(conn: sqlite3.Connection, profile_id: str, row: sqlite3.Row) -> Optional[Dict[str, Any]]:
    if row["application_id"]:
        try:
            return applications.get(conn, profile_id, row["application_id"])
        except ApplicationError:
            pass
    if row["job_ad_id"]:
        with db.LOCK:
            found = conn.execute(
                "SELECT id FROM applications WHERE profile_id = ? AND job_ad_id = ?", (profile_id, row["job_ad_id"])
            ).fetchone()
        if found is not None:
            return applications.get(conn, profile_id, found["id"])
    return None


def mark_applied(conn: sqlite3.Connection, profile_id: str, offer_id: Any) -> Dict[str, Any]:
    """Move the offer to Applied. Its application (linked, or made by tailoring its job ad) is
    marked sent when it was a draft; without one, ``needs_form`` asks the interface to offer the
    Record an application form."""
    with db.LOCK:
        row = _fetch(conn, profile_id, offer_id)
        app = _linked_application(conn, profile_id, row)
        if app is not None and app["status"] == "draft":
            app = applications.set_status(conn, profile_id, app["id"], "sent")
        if app is not None:
            conn.execute(
                "UPDATE job_offers SET application_id = ? WHERE id = ? AND profile_id = ?", (app["id"], offer_id, profile_id)
            )
        row = _fetch(conn, profile_id, offer_id)
        if row["stage"] in BEFORE_APPLIED:
            _set_stage_row(conn, profile_id, row, "applied", synced_application=app["id"] if app else None)
        return {"offer": get(conn, profile_id, offer_id), "application": app, "needs_form": app is None}


def link_application(conn: sqlite3.Connection, profile_id: str, offer_id: Any, application_id: Any) -> Dict[str, Any]:
    with db.LOCK:
        row = _fetch(conn, profile_id, offer_id)
        try:
            app = applications.get(conn, profile_id, application_id)
        except ApplicationError:
            raise SpotterError("not_found", "Application not found")
        conn.execute(
            "UPDATE job_offers SET application_id = ?, updated_at = ? WHERE id = ? AND profile_id = ?",
            (app["id"], _now(), offer_id, profile_id),
        )
        if app["status"] != "draft" and row["stage"] in BEFORE_APPLIED:
            _set_stage_row(conn, profile_id, _fetch(conn, profile_id, offer_id), "applied", synced_application=app["id"])
    return get(conn, profile_id, offer_id)


def sync_applied(conn: sqlite3.Connection, profile_id: str) -> int:
    """Offers still New or Shortlisted whose application was sent (marked in Analytics, the
    editor or the tailoring result) move to Applied, and keep the link to that application.
    Once per application: an offer already moved for that application, or whose stage the
    user set by hand, is left where it is. Interview, Offer and Rejected are never touched."""
    with db.LOCK:
        rows = conn.execute(
            "SELECT o.id, o.stage, o.stage_dates, a.id AS app_id FROM job_offers o JOIN applications a "
            "ON a.profile_id = o.profile_id AND (a.id = o.application_id OR (o.job_ad_id IS NOT NULL AND a.job_ad_id = o.job_ad_id)) "
            "WHERE o.profile_id = ? AND o.stage IN ('new', 'shortlisted') AND a.status != 'draft'",
            (profile_id,),
        ).fetchall()
        done = set()
        for row in rows:
            if row["id"] in done:
                continue
            dates = _load(row["stage_dates"], {})
            dates = dates if isinstance(dates, dict) else {}
            if row["app_id"] in (dates.get(MANUAL_KEY), dates.get(SYNCED_KEY)):
                continue
            done.add(row["id"])
            _set_stage_row(conn, profile_id, row, "applied", synced_application=row["app_id"])
            conn.execute(
                "UPDATE job_offers SET application_id = ? WHERE id = ? AND profile_id = ?", (row["app_id"], row["id"], profile_id)
            )
    return len(done)


# ---------- the AI score ----------


def ai_payload(
    conn: sqlite3.Connection, profile_id: str, offer_ids: Any, user_language: str,
    *, mapping: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    ids = _ids(offer_ids)
    if len(ids) > scoring.MAX_AI_OFFERS:
        raise SpotterError("too_many", "At most %d offers can be rated by the AI at a time" % scoring.MAX_AI_OFFERS)
    current = settings(conn, profile_id)
    content = _resume(conn, profile_id, current["resume_id"])
    if content is None and not scoring.has_targets(current["targets"]):
        raise SpotterError("no_targets", "Choose a résumé or set your targets first")
    offers = [get(conn, profile_id, i) for i in ids]
    return scoring.build_ai_payload(content, current["targets"], offers, user_language, mapping=mapping)


def store_ai(
    conn: sqlite3.Connection, profile_id: str, value: Any, sent: Sequence[str],
    *, contacts: Optional[Dict[str, str]] = None, literals: Sequence[str] = (),
) -> Dict[str, Any]:
    """Keep the AI's scores beside the quick scores. Only the AI fields change: nothing the
    user typed is overwritten."""
    results, problems = scoring.read_ai_answer(value, sent)
    if not results:
        raise SpotterError("bad_answer", "\n".join(problems) or "The answer rated none of the offers sent")
    stamp = _now()
    with db.LOCK:
        for offer_id, item in results.items():
            reasons = {"strengths": item["strengths"], "gaps": item["gaps"], "advice": item["advice"], "at": stamp}
            if contacts:
                reasons, _ = restore_contacts(reasons, contacts, literals)
            conn.execute(
                "UPDATE job_offers SET ai_score = ?, ai_reasons = ?, updated_at = ? WHERE id = ? AND profile_id = ?",
                (item["score"], json.dumps(reasons, ensure_ascii=False), stamp, offer_id, profile_id),
            )
    return {"rated": sorted(results), "problems": problems}


# ---------- Download my data and Import ----------

ARCHIVE_FIELDS = FIELDS + ("link", "source", "source_name", "stage", "stage_dates", "quick_score", "ai_score",
                           "ai_reasons", "preference", "note", "created_at", "description")


def export_data(conn: sqlite3.Connection, profile_id: str) -> Dict[str, Any]:
    """The offers (with their text) and the targets, for the archive. Links to job ads and
    applications are not carried: they belong to this database."""
    with db.LOCK:
        rows = conn.execute(
            "SELECT * FROM job_offers WHERE profile_id = ? ORDER BY created_at, rowid", (profile_id,)
        ).fetchall()
    offers = []
    for row in rows:
        item = {key: row[key] for key in ARCHIVE_FIELDS}
        item["stage_dates"] = _load(row["stage_dates"], {})
        item["ai_reasons"] = _load(row["ai_reasons"], None)
        offers.append(item)
    current = settings(conn, profile_id)
    return {"offers": offers, "targets": current["targets"], "view": current["view"]}


def import_data(conn: sqlite3.Connection, profile_id: str, value: Any) -> Dict[str, int]:
    """Add the archive's offers (the same offer already here is skipped) and, when this profile
    has no targets yet, take the archive's targets."""
    result = {"offers_added": 0, "offers_skipped": 0, "targets_taken": 0, "offers_over_cap": 0}
    if not isinstance(value, dict):
        del result["offers_over_cap"]
        return result
    items = value.get("offers")
    items = items if isinstance(items, list) else []
    if len(items) > MAX_IMPORT_OFFERS:
        result["offers_over_cap"] = len(items) - MAX_IMPORT_OFFERS
        result["offers_skipped"] += len(items) - MAX_IMPORT_OFFERS
        items = items[:MAX_IMPORT_OFFERS]
    offers = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("description"), str):
            result["offers_skipped"] += 1
            continue
        offer: Dict[str, Any] = {"text": item["description"]}
        for key in FIELDS + ("stage", "preference", "created_at"):
            if isinstance(item.get(key), str):
                offer[key] = item[key]
        if isinstance(item.get("note"), str) and len(item["note"]) <= MAX_NOTE:
            offer["note"] = item["note"]
        if isinstance(item.get("link"), str):
            offer["link"] = item["link"]
        if isinstance(item.get("stage_dates"), dict):
            offer["stage_dates"] = item["stage_dates"]
        try:
            for key in FIELDS:
                if key in offer:
                    _clean_field(key, offer[key])
        except SpotterError:
            result["offers_skipped"] += 1
            continue
        offers.append((offer, item))
    for start in range(0, len(offers), MAX_BATCH):
        chunk = offers[start:start + MAX_BATCH]
        added = add_offers(conn, profile_id, [o for o, _ in chunk], "import")
        result["offers_added"] += len(added["added"])
        result["offers_skipped"] += added["duplicates"] + (len(chunk) - len(added["added"]) - added["duplicates"])
        _restore_ai(conn, profile_id, added["added"], [chunk[i][1] for i in added["added_from"]])
    targets = value.get("targets")
    if not scoring.has_targets(settings(conn, profile_id)["targets"]) and isinstance(targets, dict):
        try:
            clean = scoring.clean_targets(targets)
        except ValueError:
            clean = None
        if clean and scoring.has_targets(clean):
            _write_settings(conn, profile_id, targets=clean)
            rescore_all(conn, profile_id)
            result["targets_taken"] = 1
    if not result["offers_over_cap"]:
        del result["offers_over_cap"]  # only said when the cap was reached
    return result


ARCHIVE_FOLDER = "spotter"
ARCHIVE_PER_FILE = 100  # offers per member: each stays well under the archive's 5 MB per file
_ARCHIVE_MEMBER = re.compile(r"^spotter/(?:targets|offers-\d{3})\.json\Z")


def is_archive_member(rel: str) -> bool:
    return bool(_ARCHIVE_MEMBER.match(rel))


def archive_members(conn: sqlite3.Connection, profile_id: str) -> List[Tuple[str, bytes]]:
    """The archive's spotter/ files: targets.json and offers-001.json, offers-002.json... Nothing
    when the profile has neither offers nor targets."""
    data = export_data(conn, profile_id)
    if not data["offers"] and not scoring.has_targets(data["targets"]):
        return []
    members = [("spotter/targets.json", _dump({"targets": data["targets"], "view": data["view"]}))]
    offers = data["offers"]
    for number, start in enumerate(range(0, len(offers), ARCHIVE_PER_FILE), start=1):
        if number > 999:
            break
        members.append(("spotter/offers-%03d.json" % number, _dump({"offers": offers[start:start + ARCHIVE_PER_FILE]})))
    return members


def _dump(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, indent=1).encode("utf-8")


def import_members(
    conn: sqlite3.Connection, profile_id: str, items: Sequence[Tuple[str, bytes]]
) -> Tuple[Dict[str, int], List[Dict[str, str]]]:
    """Read the archive's spotter/ files (already size-checked) and add what they hold."""
    warnings: List[Dict[str, str]] = []
    offers: List[Any] = []
    total = 0
    targets: Any = None
    for name, data in items:
        try:
            value = json.loads(data.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            value = None
        if name.endswith("/targets.json") and isinstance(value, dict):
            targets = value.get("targets")
        elif isinstance(value, dict) and isinstance(value.get("offers"), list):
            offers.extend(value["offers"][: max(0, MAX_IMPORT_OFFERS - len(offers))])
            total += len(value["offers"])
        else:
            warnings.append({"code": "bad_offers", "name": name})
    over = total - len(offers)  # past the cap: never read further
    result = import_data(conn, profile_id, {"offers": offers, "targets": targets})
    if over:
        result["offers_over_cap"] = result.get("offers_over_cap", 0) + over
        result["offers_skipped"] += over
    if result.get("offers_over_cap"):
        warnings.append({"code": "too_many_offers", "name": "spotter"})
    return result, warnings


def _restore_ai(conn: sqlite3.Connection, profile_id: str, added: List[Dict[str, Any]], items: List[Dict[str, Any]]) -> None:
    """An imported offer keeps its AI score when the archive's is well formed. ``items[i]`` is
    the archive's entry of ``added[i]``."""
    with db.LOCK:
        for offer, item in zip(added, items):
            if not isinstance(item, dict):
                continue
            score = item.get("ai_score")
            reasons = item.get("ai_reasons")
            if isinstance(score, int) and not isinstance(score, bool) and 0 <= score <= 100 and isinstance(reasons, dict):
                clean = {
                    "strengths": [scoring._line(s) for s in (reasons.get("strengths") or [])[:3] if isinstance(s, str)],
                    "gaps": [scoring._line(s) for s in (reasons.get("gaps") or [])[:3] if isinstance(s, str)],
                    "advice": scoring._line(reasons.get("advice")),
                    "at": str(reasons.get("at") or "")[:40],
                }
                conn.execute(
                    "UPDATE job_offers SET ai_score = ?, ai_reasons = ? WHERE id = ? AND profile_id = ?",
                    (score, json.dumps(clean, ensure_ascii=False), offer["id"], profile_id),
                )
