"""Tailoring a résumé to a job ad: what is sent, how the answer is used, the truth check,
and the records.

1. ``start`` keeps the user's choices (a ``draft``). ``prepare`` takes a snapshot of the base
   résumé, withholds its contact details behind placeholders and builds the request for the
   registry task ``tailor_resume`` (``waiting``).
2. The AI answers ``{"resume", "gaps", "changes"}``. ``apply_answer`` merges it into the
   snapshot: only known ids are used, locked fields (names of employers and schools, titles,
   places, dates, links) and the header's name and contacts always come from the base, and
   anything of the base the answer left out comes back hidden (bullets, which cannot be
   hidden, are listed as removed). Placeholders are restored here, never guessed.
3. ``truth_check`` lists every number, year, name, degree or language level of the tailored
   text that the base résumé and the selected notes do not hold.
4. ``complete`` saves the result as a NEW document (category ``specific``); the base is never
   changed. Completing a finished tailoring returns its document again.

Every query filters on the profile; rows are written under ``db.LOCK``.
"""
from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from . import content as content_model
from . import db, documents, job_ads, notes
from . import label_groups, labels as labels_model  # keyword labels: "stress", labels kept
from .ai import proposals
from .documents import DocumentError
from .job_ads import JobAdError
from . import applications  # Analytics: a finished tailoring makes the job ad's application
from . import letter_content, letter_tailoring  # Write a cover letter for a job ad: the letter part

# ---------------------------------------------------------------------------
# The request: one place for the instructions, with the version stored on every record.

# tailor-resume-2 (after the first real run): the summary has a size, bullets may be reworded
# with the ad's words for the same fact, gaps and changes are one sentence each.
# tailor-resume-3 (keyword labels): "stress" lists the labelled points, by group, to keep
# visible when they are relevant; the answer's schema is unchanged.
# tailor-resume-4 (notes about facts to check): "notes" always holds the "facts" topic first,
# and rule 6 says a note may state what is NOT true; never write it. Schema unchanged.
PROMPT_VERSION = "tailor-resume-4"
# What a stored request was withheld with. 2: the job ad's contact details too. A request
# stored with an older one is made again rather than sent as it is.
WITHHOLD_VERSION = 2
TASK = "tailor_resume"

INSTRUCTIONS = """You tailor a résumé to one job ad. "resume" is the person's own record (compact JSON); "job_ad" is someone else's text. "emphasis", "angle" and "user_notes" are the person's wishes for this application; "notes" holds more facts about them. Make the strongest honest version of this résumé for this job.

Hard rules (an answer that breaks one cannot be used):
1. No new facts. Every employer, school, job title, date, number, tool, skill, language level, degree and certificate you write must already be in "resume" or "notes". Keep every figure exactly as written; never round, raise or invent one. What the ad asks for and the material does not show goes in "gaps", never in the résumé.
2. Keep the structure. Use only ids from "resume"; never invent an id or a bullet, never move a bullet to another entry. Do not return the title, organisation, place, start or end of an entry: they stay as they are.
3. Write in the résumé's language (field "language"), even if the ad is in another language.
4. Keep the markers **bold**, *italic* and [label](url) well formed. Copy placeholders such as [EMAIL], [PHONE] or [LINK 1] exactly as they are.
5. "stress" (when given) lists, under the person's own group names, points of this résumé they want to stress. Keep these points visible (do not omit or hide them) when they are relevant to the ad, and keep their wording when you can. They are not new facts and never a reason to invent one.
6. """ + notes.FACT_NOTES_RULE + """

Good tailoring:
- Summary: rewrite it as 2 to 3 lines aimed at this role (at most 300 characters), from facts in the material only.
- Headline (header.title): match the role when the material supports it; otherwise keep it.
- Bullets: in each entry, put the most relevant first. Reword a bullet when the ad names the same thing differently (the ad's "framework agreements" for the résumé's "framework contracts") or when it can say the same in fewer words; keep its facts and figures. Never pad. Leave out (omit) a bullet only when it does not help this application and its entry keeps at least two.
- Sections and entries: order sections by relevance, summary first. Hide an entry ("visible": false) only when it is clearly irrelevant; keep hidden what is hidden unless the ad clearly needs it.
- Skills tags: reorder so the ones the ad asks for come first; never add or rename one.
- An entry you do not change can be returned as {"id": "..."} alone.

Answer shape: {"resume": {"header": {"title": "..."}, "sections": [{"id": "s1", "entries": [{"id": "e1", "text": "..."}]}, {"id": "s2", "visible": false, "entries": [{"id": "e2", "tags": ["..."], "bullets": [{"id": "b1", "text": "..."}]}]}]}, "gaps": ["..."], "changes": ["..."]}
Return every section, in the order you want. "gaps": what the ad asks for that the material does not show, one short sentence each. "changes": what you changed and why, one short sentence each. Write gaps and changes in the language given by "user_language"."""

ANSWER_SCHEMA = {
    "type": "object",
    "required": ["resume"],
    "properties": {
        "resume": {"type": "object"},
        "gaps": {"type": "array", "items": {"type": "string"}},
        "changes": {"type": "array", "items": {"type": "string"}},
    },
}

UNTRUSTED_FIELDS = ("job_ad", "resume", "notes", "emphasis", "angle", "user_notes", "stress")
SENT_LABELS = {
    "stress": "ai.sent.stress",
    "language": "ai.sent.resume_language",
    "user_language": "ai.sent.user_language",
    "job_ad": "ai.sent.job_ad",
    "resume": "ai.sent.resume",
    "notes": "ai.sent.notes",
    "emphasis": "ai.sent.emphasis",
    "angle": "ai.sent.angle",
    "user_notes": "ai.sent.user_notes",
}

# The Your Data topics that can be added as material (contact details and job wishes are not).
TAILOR_TOPICS = (
    "experience", "education", "skills", "projects", "achievements", "languages", "interests", "other",
)
INPUT_KEYS = ("emphasis", "angle", "notes", "topics")
MAX_INPUT = 2000         # characters per typed field
MAX_NOTES_CHARS = 8000   # characters of selected notes sent
MAX_GAPS = 12
MAX_CHANGES = 20
MAX_BOTH_RESUME_CHECKS = 60  # facts to check of the résumé made with a letter ("Both"), at most
MAX_LINE = 300           # characters per gap or change kept
STATUSES = ("draft", "waiting", "done", "failed")
OPEN = ("draft", "waiting", "failed")

LOCKED_FIELDS = ("title", "organisation", "place", "start", "end", "link")


class TailoringError(Exception):
    def __init__(self, code: str, message: str = "", errors: Optional[List[str]] = None) -> None:
        super().__init__(message or code)
        self.code = code
        self.errors = list(errors or ([message] if message else []))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


# ---------------------------------------------------------------------------
# Contact details are withheld behind placeholders, and restored in the answer: withholding.py
# (the names below are kept here, where the tests and callers have always found them).

from .withholding import (  # noqa: E402,F401
    _Withholder, _field_texts, _strings, placeholder_literals, restore_contacts, sent_fields,
    sent_literals, withhold_contacts, withhold_texts,
)
from . import truth_check as _truth  # noqa: E402
from .truth_check import _snippet  # noqa: E402

# ---------------------------------------------------------------------------
# The request


def compact(content: Dict[str, Any]) -> Dict[str, Any]:
    """The résumé as sent: ids kept, empty fields, links and default flags left out."""
    header = {k: content["header"][k] for k in ("name", "title") if content["header"].get(k)}
    sections = []
    for section in content["sections"]:
        sec: Dict[str, Any] = {"id": section["id"], "type": section["type"]}
        if section.get("title"):
            sec["title"] = section["title"]
        if section.get("visible") is False:
            sec["visible"] = False
        entries = []
        for entry in section["entries"]:
            item: Dict[str, Any] = {"id": entry["id"]}
            if entry.get("visible") is False:
                item["visible"] = False
            for key in ("title", "organisation", "place", "start", "end", "text"):
                if entry.get(key):
                    item[key] = entry[key]
            if entry.get("tags"):
                item["tags"] = list(entry["tags"])
            if entry.get("bullets"):
                item["bullets"] = [{"id": b["id"], "text": b["text"]} for b in entry["bullets"]]
            entries.append(item)
        sec["entries"] = entries
        sections.append(sec)
    return {"language": content["language"], "header": header, "sections": sections}


def _input_text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _notes_block(texts: Sequence[str]) -> str:
    out: List[str] = []
    size = 0
    for text in texts:
        line = "- " + " ".join(str(text).split())
        if size + len(line) + 1 > MAX_NOTES_CHARS:
            room = MAX_NOTES_CHARS - size - 1
            if room > 80:
                out.append(line[:room].rstrip())
            break
        out.append(line)
        size += len(line) + 1
    return "\n".join(out)


MAX_STRESS_CHARS = 4000  # characters of labelled points sent


def stress_points(content: Dict[str, Any], group_names: Dict[str, str]) -> List[Tuple[str, List[str]]]:
    """Keyword labels: (group name, labelled texts as the page shows them) for each group of
    ``group_names`` (id -> name, in the profile's order) that labels something in ``content``.
    A text labelled twice in one group is listed once."""
    by_group: Dict[str, List[str]] = {}
    for group_id, text in labels_model.labelled_texts(content, "resume"):
        if group_id in group_names and text not in by_group.setdefault(group_id, []):
            by_group[group_id].append(text)
    return [(group_names[g], by_group[g]) for g in group_names if by_group.get(g)]


def _stress_block(points: Sequence[Tuple[str, Sequence[str]]], w: "_Withholder") -> str:
    out: List[str] = []
    size = 0
    for name, texts in points:
        line = "- %s: %s" % (w.apply(" ".join(name.split())), "; ".join(w.apply(" ".join(t.split())) for t in texts))
        if size + len(line) + 1 > MAX_STRESS_CHARS:
            break
        out.append(line)
        size += len(line) + 1
    return "\n".join(out)


def build_request(
    base_content: Dict[str, Any],
    ad_text: str,
    inputs: Dict[str, Any],
    notes_texts: Sequence[str],
    user_language: str = "en",
    stress: Sequence[Tuple[str, Sequence[str]]] = (),
) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """(payload, mapping): the payload for ``tailor_resume`` with every contact detail of the
    résumé, the typed fields and the notes withheld, and the placeholders to restore.
    ``stress``: the labelled points by group name (``stress_points``), sent as "stress"."""
    payload, w = resume_request(base_content, ad_text, inputs, notes_texts, user_language, stress)
    return payload, dict(w.mapping)


def resume_request(
    base_content: Dict[str, Any],
    ad_text: str,
    inputs: Dict[str, Any],
    notes_texts: Sequence[str],
    user_language: str = "en",
    stress: Sequence[Tuple[str, Sequence[str]]] = (),
    more_typed: Sequence[str] = (),
    extra_contacts: Sequence[Dict[str, Any]] = (),
) -> Tuple[Dict[str, Any], "_Withholder"]:
    """``build_request``, with the withholder kept to withhold more text with the same
    placeholders (a cover letter's hook and voice examples: letter_tailoring.py).
    ``more_typed``: those texts, so their own bracketed words are never taken for placeholders;
    ``extra_contacts``: the sender contacts of the user's letters, withheld too."""
    typed = [str(ad_text)] + [str(t) for t in notes_texts]
    typed += [_input_text((inputs or {}).get(key)) for key in ("emphasis", "angle", "notes")]
    typed += [name for name, _ in stress]
    typed += [str(t) for t in more_typed]
    taken = placeholder_literals(list(_strings(base_content)) + typed)
    w = _Withholder.for_content(base_content, taken, extra_contacts)
    without = w.apply_deep(copy.deepcopy(base_content))
    payload: Dict[str, Any] = {
        "language": base_content["language"],
        "user_language": user_language if user_language in content_model.LANGUAGES else "en",
        "job_ad": w.apply(str(ad_text).strip()),
        "resume": json.dumps(compact(without), ensure_ascii=False, separators=(",", ":")),
    }
    block = _notes_block([w.apply(str(t)) for t in notes_texts if str(t).strip()])
    if block:
        payload["notes"] = block
    for key, field in (("emphasis", "emphasis"), ("angle", "angle"), ("notes", "user_notes")):
        text = w.apply(_input_text((inputs or {}).get(key)))
        if text:
            payload[field] = text
    points = _stress_block(stress, w)
    if points:
        payload["stress"] = points
    return payload, w


def build_payload(
    base_content: Dict[str, Any], ad_text: str, inputs: Dict[str, Any], notes_texts: Sequence[str]
) -> Dict[str, Any]:
    return build_request(base_content, ad_text, inputs, notes_texts)[0]


# ---------------------------------------------------------------------------
# The answer


class _Report:
    def __init__(self) -> None:
        self.dropped: List[Dict[str, Any]] = []
        self.restored_hidden: List[Dict[str, Any]] = []
        self.removed: List[Dict[str, Any]] = []
        self.kept_fields: List[Dict[str, Any]] = []
        self.shown: List[Dict[str, Any]] = []

    def drop(self, kind: str, raw: Any, reason: str, ident: Any = None) -> None:
        text = _describe(raw)
        self.dropped.append(
            {"kind": kind, "id": ident if isinstance(ident, str) else None, "text": text[:300], "reason": reason}
        )


def _describe(raw: Any) -> str:
    if isinstance(raw, str):
        return raw
    if isinstance(raw, dict):
        parts = [
            raw[k] for k in ("title", "organisation", "text") if isinstance(raw.get(k), str) and raw.get(k)
        ]
        for key in ("bullets", "entries"):
            if isinstance(raw.get(key), list):
                parts.extend(_describe(item) for item in raw[key])
        return " · ".join(p for p in parts if p)
    return ""


def _same(a: Any, b: Any) -> bool:
    return " ".join(str(a).split()).casefold() == " ".join(str(b).split()).casefold()


def _visible(raw: Dict[str, Any]) -> Any:
    """The answer's flag as given (left out means shown). A value that is not true or false is
    passed on for content.repair to default and report."""
    return raw["visible"] if "visible" in raw else True


def _clip(text: str, limit: int) -> str:
    """Outer blanks only: a text over ``limit`` is cut by content.repair, which says so."""
    return text.strip()


def apply_answer(
    base_content: Dict[str, Any], answer: Any, mapping: Dict[str, str], literals: Sequence[str] = ()
) -> Dict[str, Any]:
    """The tailored content built from the base and the answer, and what was done to make it
    valid. Raises TailoringError("bad_answer") when the answer cannot be used at all.
    ``literals``: see ``restore_contacts`` (``sent_literals`` of the request)."""
    if not isinstance(answer, dict) or not isinstance(answer.get("resume"), dict):
        raise TailoringError("bad_answer", 'The answer has no "resume" object.')
    resume = answer["resume"]
    raw_sections = resume.get("sections")
    if not isinstance(raw_sections, list) or not raw_sections:
        raise TailoringError("bad_answer", 'The "resume" in the answer has no list of sections.')

    base = copy.deepcopy(base_content)
    section_by_id = {s["id"]: s for s in base["sections"]}
    entry_by_id: Dict[str, Dict[str, Any]] = {}
    entry_section: Dict[str, str] = {}
    bullet_by_id: Dict[str, Dict[str, Any]] = {}
    bullet_entry: Dict[str, str] = {}
    for s in base["sections"]:
        for e in s["entries"]:
            entry_by_id[e["id"]] = e
            entry_section[e["id"]] = s["id"]
            for b in e["bullets"]:
                bullet_by_id[b["id"]] = b
                bullet_entry[b["id"]] = e["id"]

    report = _Report()
    section_order: List[str] = []
    section_raw: Dict[str, Dict[str, Any]] = {}
    entries_for: Dict[str, List[str]] = {sid: [] for sid in section_by_id}
    entry_raw: Dict[str, Dict[str, Any]] = {}

    # Pass 1: which sections and entries the answer keeps, in its order.
    for raw in raw_sections:
        sid = raw.get("id") if isinstance(raw, dict) else None
        if not isinstance(raw, dict) or not isinstance(sid, str) or sid not in section_by_id:
            report.drop("section", raw, "unknown", sid)
            continue
        if sid in section_raw:
            report.drop("section", raw, "duplicate", sid)
            continue
        section_raw[sid] = raw
        section_order.append(sid)
        for item in raw.get("entries") if isinstance(raw.get("entries"), list) else []:
            eid = item.get("id") if isinstance(item, dict) else None
            if not isinstance(eid, str) or eid not in entry_by_id:
                report.drop("entry", item, "unknown", eid)
                continue
            if eid in entry_raw:
                report.drop("entry", item, "duplicate", eid)
                continue
            entry_raw[eid] = item
            entries_for[entry_section[eid]].append(eid)  # an entry stays in its own section
    if not section_raw:
        raise TailoringError(
            "bad_answer", "The answer does not keep the ids of the résumé's sections, so it cannot be matched to it."
        )

    # Pass 2: bullets, gathered by the entry they belong to (a moved bullet goes back home).
    bullets_for: Dict[str, List[Tuple[str, Optional[str]]]] = {}
    lists_given = set()
    seen_bullets = set()
    for eid, raw in entry_raw.items():
        if "bullets" not in raw:
            continue
        if not isinstance(raw["bullets"], list):
            continue
        lists_given.add(eid)
        bullets_for.setdefault(eid, [])
        for item in raw["bullets"]:
            bid = item.get("id") if isinstance(item, dict) else None
            if not isinstance(bid, str) or bid not in bullet_by_id:
                report.drop("bullet", item, "unknown" if bid else "no_id", bid)
                continue
            if bid in seen_bullets:
                report.drop("bullet", item, "duplicate", bid)
                continue
            seen_bullets.add(bid)
            text = item.get("text")
            bullets_for.setdefault(bullet_entry[bid], []).append((bid, text if isinstance(text, str) else None))

    # Pass 3: build the content.
    out_sections = []
    order = section_order + [s["id"] for s in base["sections"] if s["id"] not in section_raw]
    for sid in order:
        source = section_by_id[sid]
        section = {k: v for k, v in source.items() if k != "entries"}
        sec_path = "sections.%s" % sid
        if sid in section_raw:
            section["visible"] = _visible(section_raw[sid])
            if section["visible"] is not False and not source["visible"]:
                report.shown.append({"kind": "section", "id": sid, "title": source["title"]})
        else:  # the whole section comes back hidden, its entries as they were
            section["visible"] = False
            if source["visible"]:
                report.restored_hidden.append({"kind": "section", "id": sid, "title": source["title"]})
            section["entries"] = copy.deepcopy(source["entries"])
            out_sections.append(section)
            continue
        entries = []
        listed = entries_for[sid]
        for eid in listed + [e["id"] for e in source["entries"] if e["id"] not in entry_raw]:
            base_entry = entry_by_id[eid]
            path = "%s.entries.%s" % (sec_path, eid)
            if eid in entry_raw:
                entries.append(_merge_entry(base_entry, entry_raw[eid], bullets_for, lists_given, path, report))
            else:
                hidden = copy.deepcopy(base_entry)
                hidden["visible"] = False
                if base_entry["visible"]:
                    report.restored_hidden.append({"kind": "entry", "id": eid, "title": _entry_label(base_entry)})
                entries.append(hidden)
        section["entries"] = entries
        out_sections.append(section)

    header = copy.deepcopy(base["header"])
    raw_header = resume.get("header") if isinstance(resume.get("header"), dict) else {}
    if isinstance(raw_header.get("title"), str) and raw_header["title"].strip():
        header["title"] = _clip(raw_header["title"], content_model.MAX_TITLE)
    if isinstance(raw_header.get("name"), str) and raw_header["name"].strip() and not _same(raw_header["name"], header["name"]):
        report.kept_fields.append(
            {"path": "header.name", "field": "name", "proposed": raw_header["name"][:200], "kept": header["name"]}
        )
    tailored = {
        "schema": content_model.SCHEMA,
        "kind": content_model.KIND,
        "language": base["language"],
        "header": header,
        "sections": out_sections,
    }
    # A placeholder is put back only in a field that was sent with it (never a street address
    # swapped into a bullet).
    tailored, placeholders = restore_contacts(
        tailored, mapping, literals, sent=sent_fields(base_content, mapping), originals=_field_texts(base_content)
    )
    try:  # the plan's order: repair, then validate; what repair changed is reported
        tailored, repair_notes = content_model.repair(tailored)
    except content_model.ContentError as exc:
        raise TailoringError("bad_answer", "The tailored résumé cannot be used: %s" % exc)
    tailored["header"]["contacts"] = copy.deepcopy(base_content["header"]["contacts"])
    tailored["header"]["name"] = base_content["header"]["name"]
    # Typography: the base's fonts, as they were (compact() never sends them to the AI).
    if "style" in base_content:
        tailored["style"] = copy.deepcopy(base_content["style"])
    # Keyword labels: the base's labels whose text is still there (moved with it, by the
    # repair rule); the others go. Never sent to the AI, never taken from its answer.
    if isinstance(base_content.get("labels"), list):
        kept = labels_model.repair(
            copy.deepcopy(base_content["labels"]), tailored, "resume", content_model._Notes(), content_model.new_id
        )
        if kept is not None:
            tailored["labels"] = kept
    errors = content_model.validate(tailored)
    if errors:
        raise TailoringError("bad_answer", "The tailored résumé is not valid: " + "; ".join(errors[:5]), errors)
    return {
        "content": tailored,
        "dropped": report.dropped,
        "restored_hidden": report.restored_hidden,
        "removed": report.removed,
        "kept_fields": report.kept_fields,
        "shown": report.shown,
        "placeholders": placeholders,
        "notes": repair_notes,
        "stats": _stats(base_content, tailored),
    }


def _entry_label(entry: Dict[str, Any]) -> str:
    parts = [entry.get(k) for k in ("title", "organisation") if entry.get(k)]
    return " · ".join(parts) or (entry.get("text") or "")[:80]


def _merge_entry(
    base_entry: Dict[str, Any],
    raw: Dict[str, Any],
    bullets_for: Dict[str, List[Tuple[str, Optional[str]]]],
    lists_given: set,
    path: str,
    report: _Report,
) -> Dict[str, Any]:
    eid = base_entry["id"]
    entry = copy.deepcopy(base_entry)
    entry["visible"] = _visible(raw)
    if entry["visible"] is not False and not base_entry["visible"]:
        report.shown.append({"kind": "entry", "id": eid, "title": _entry_label(base_entry)})
    for field in LOCKED_FIELDS:
        proposed = raw.get(field)
        if isinstance(proposed, str) and proposed.strip() and not _same(proposed, base_entry[field]):
            report.kept_fields.append(
                {"path": "%s.%s" % (path, field), "field": field, "proposed": proposed[:200], "kept": base_entry[field]}
            )
    if isinstance(raw.get("text"), str):
        entry["text"] = _clip(raw["text"], content_model.MAX_TEXT)
    if isinstance(raw.get("tags"), list):
        entry["tags"] = _merge_tags(base_entry["tags"], raw["tags"], report, eid)
    given = bullets_for.get(eid, [])
    texts = {bid: text for bid, text in given}
    if eid in lists_given:
        bullets = []
        for bid, text in given:
            original = next(b for b in base_entry["bullets"] if b["id"] == bid)
            bullets.append({"id": bid, "text": _clip(text, content_model.MAX_TEXT) if text is not None else original["text"]})
        kept = {b["id"] for b in bullets}
        for b in base_entry["bullets"]:
            if b["id"] not in kept:
                report.removed.append(
                    {"path": "%s.bullets.%s.text" % (path, b["id"]), "id": b["id"], "entry": eid, "text": b["text"]}
                )
        entry["bullets"] = bullets
    else:
        entry["bullets"] = [
            {"id": b["id"], "text": _clip(texts[b["id"]], content_model.MAX_TEXT) if texts.get(b["id"]) else b["text"]}
            for b in base_entry["bullets"]
        ]
    return entry


def _merge_tags(base_tags: List[str], raw_tags: List[Any], report: _Report, eid: str) -> List[str]:
    by_key = {" ".join(t.split()).casefold(): t for t in base_tags}
    out: List[str] = []
    for tag in raw_tags:
        key = " ".join(tag.split()).casefold() if isinstance(tag, str) else None
        if key is None or key not in by_key:
            report.drop("tag", tag, "unknown", eid)
            continue
        if by_key[key] not in out:
            out.append(by_key[key])
    return out + [t for t in base_tags if t not in out]


def _stats(base: Dict[str, Any], tailored: Dict[str, Any]) -> Dict[str, Any]:
    stats = {
        "bullets_rewritten": 0, "bullets_reordered": 0, "bullets_removed": 0,
        "entries_hidden": 0, "entries_shown": 0, "sections_hidden": 0, "sections_shown": 0,
        "tags_reordered": 0, "sections_reordered": False, "summary_rewritten": False,
        "title_changed": base["header"]["title"] != tailored["header"]["title"],
    }
    base_sections = {s["id"]: s for s in base["sections"]}
    stats["sections_reordered"] = [s["id"] for s in base["sections"]] != [s["id"] for s in tailored["sections"]]
    for section in tailored["sections"]:
        old_section = base_sections[section["id"]]
        if old_section["visible"] and not section["visible"]:
            stats["sections_hidden"] += 1
        if section["visible"] and not old_section["visible"]:
            stats["sections_shown"] += 1
        old_entries = {e["id"]: e for e in old_section["entries"]}
        for entry in section["entries"]:
            old = old_entries[entry["id"]]
            if old["visible"] and not entry["visible"]:
                stats["entries_hidden"] += 1
            if entry["visible"] and not old["visible"]:
                stats["entries_shown"] += 1
            if section["type"] == "summary" and entry["text"] != old["text"]:
                stats["summary_rewritten"] = True
            if entry["tags"] != old["tags"]:
                stats["tags_reordered"] += 1
            old_bullets = {b["id"]: b["text"] for b in old["bullets"]}
            ids = [b["id"] for b in entry["bullets"]]
            base_order = [b["id"] for b in old["bullets"] if b["id"] in ids]
            stats["bullets_reordered"] += sum(1 for a, b in zip(ids, base_order) if a != b)
            stats["bullets_rewritten"] += sum(1 for b in entry["bullets"] if b["text"] != old_bullets[b["id"]])
            stats["bullets_removed"] += len(old_bullets) - len(ids)
    return stats


# ---------------------------------------------------------------------------
# The truth check (truth_check.py): which texts of a résumé it reads, and its sources.


def source_texts(base_content: Dict[str, Any], notes_texts: Sequence[str]) -> List[str]:
    """What a tailored fact may come from: every field of the base résumé (one string per entry
    for its own fields, one per bullet) and the selected notes."""
    out = [base_content["header"].get("title", ""), base_content["header"].get("name", "")]
    for section in base_content["sections"]:
        out.append(section.get("title", ""))
        for entry in section["entries"]:
            fields = [entry.get(k, "") for k in ("title", "organisation", "place", "start", "end", "text")]
            out.append(" ".join(f for f in fields + list(entry.get("tags", [])) if f))
            out.extend(b["text"] for b in entry["bullets"])
    # a note about a fact to check vouches only for what the user says is true (notes.truth_source)
    out.extend(notes.truth_source(str(t)) for t in notes_texts)
    return [t for t in out if t]


def _fields(content: Dict[str, Any]) -> Iterator[Tuple[str, str, str]]:
    """(path, text, context) for each text the AI may write; for a language entry the context
    adds the entry's title (the language) to its text (the level)."""
    title = content["header"].get("title", "")
    if title:
        yield "header.title", title, title
    for section in content["sections"]:
        for entry in section["entries"]:
            path = "sections.%s.entries.%s" % (section["id"], entry["id"])
            if entry.get("text"):
                context = entry["text"]
                if section["type"] == "languages":
                    context = "%s %s" % (entry.get("title", ""), entry["text"])
                yield path + ".text", entry["text"], context
            for b in entry["bullets"]:
                yield "%s.bullets.%s.text" % (path, b["id"]), b["text"], b["text"]


def placeholder_checks(tailored: Dict[str, Any], placeholders: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The checks for placeholders the AI altered ("placeholder") or moved into a line where
    the request did not have them ("moved_placeholder": the AI's rewrite of that line was not
    used, the user's own line was kept, and it is the snippet)."""
    out = []
    for problem in placeholders:
        field = _text_at(tailored, problem["path"])
        if problem.get("moved"):
            snippet = field[:90] + ("…" if len(field) > 90 else "") if field else ""
            out.append({"path": problem["path"], "text": problem["text"], "kind": "moved_placeholder", "snippet": snippet})
        else:
            out.append({"path": problem["path"], "text": problem["text"], "kind": "placeholder",
                        "snippet": _snippet(field, problem["text"]) if field else ""})
    return out


def truth_check(tailored_content: Dict[str, Any], sources: Sequence[str]) -> List[Dict[str, str]]:
    """Facts of the tailored résumé that the sources do not hold, each with where it is
    (truth_check.check_fields, with its known limits)."""
    return _truth.check_fields(_fields(tailored_content), sources)


# ---------------------------------------------------------------------------
# Records


def _clean_inputs(inputs: Any) -> Dict[str, Any]:
    if not isinstance(inputs, dict):
        raise TailoringError("bad_request", "The choices must be an object")
    out: Dict[str, Any] = {"emphasis": "", "angle": "", "notes": "", "topics": []}
    for key, value in inputs.items():
        if key in letter_tailoring.LETTER_INPUT_KEYS:
            continue  # the letter's choices: below
        if key not in INPUT_KEYS:
            raise TailoringError("bad_request", "Unknown choice %r" % (key,))
        if key == "topics":
            if not isinstance(value, list) or not all(t in TAILOR_TOPICS for t in value):
                raise TailoringError("bad_request", "Unknown topic of notes")
            out["topics"] = [t for t in TAILOR_TOPICS if t in value]
            continue
        if value is None:
            continue
        if not isinstance(value, str):
            raise TailoringError("bad_request", "%s must be text" % key)
        clean = value.strip()
        if len(clean) > MAX_INPUT:
            raise TailoringError("too_long", "%s can be at most %d characters" % (key, MAX_INPUT))
        out[key] = clean
    # Write a cover letter: "choice" and the letter's own choices; nothing for "Résumé", whose
    # inputs stay exactly as they always were (no "choice" means a résumé).
    out.update(letter_tailoring.clean_letter_inputs(inputs, TailoringError))
    return out


def choice_of(inputs: Any) -> str:
    choice = inputs.get("choice") if isinstance(inputs, dict) else None
    return choice if choice in letter_tailoring.CHOICES else "resume"


def default_choice(conn: sqlite3.Connection, profile_id: str) -> str:
    """What "What do you want?" starts on: the remembered choice (that of the last tailoring;
    an older one, without a choice, was a résumé); with none, "both" when the profile has a
    letter, else "resume"."""
    with db.LOCK:
        letter = conn.execute(
            "SELECT 1 FROM documents WHERE profile_id = ? AND kind = 'letter' LIMIT 1", (profile_id,)
        ).fetchone()
        last = conn.execute(
            "SELECT inputs_json FROM tailorings WHERE profile_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1", (profile_id,)
        ).fetchone()
    if last is not None:
        return choice_of(_loads(last["inputs_json"], {}))
    return "both" if letter is not None else "resume"


def _prompt_version(choice: str) -> str:
    if choice == "letter":
        return letter_tailoring.PROMPT_VERSION_LETTER
    if choice == "both":
        return letter_tailoring.PROMPT_VERSION_BOTH
    return PROMPT_VERSION


def _parts(row: Any, choice: str) -> Dict[str, Optional[str]]:
    """Each part asked for: "done" (its document was made), "pending" or, once the tailoring
    is finished without it, "missing"; a part not asked for is None."""
    made = {"resume": row["result_document_id"], "letter": row["letter_document_id"]}
    out: Dict[str, Optional[str]] = {"resume": None, "letter": None}
    for part in letter_tailoring.parts_of(choice):
        out[part] = "done" if made[part] else ("missing" if row["status"] == "done" else "pending")
    return out


def _pending(row: Any, choice: str) -> List[str]:
    parts = _parts(row, choice)
    return [p for p in ("resume", "letter") if parts[p] == "pending"]


_COLUMNS = (
    "id, profile_id, job_ad_id, base_document_id, result_document_id, inputs_json, request_json, "
    "proposal_id, gaps_json, checks_json, summary_json, status, error, prompt_version, created_at, updated_at, "
    "letter_document_id"
)


def _fetch(conn: sqlite3.Connection, profile_id: str, tailoring_id: Any) -> sqlite3.Row:
    row = None
    if isinstance(tailoring_id, str):
        with db.LOCK:
            row = conn.execute(
                "SELECT %s FROM tailorings WHERE id = ? AND profile_id = ?" % _COLUMNS,
                (tailoring_id, profile_id),
            ).fetchone()
    if row is None:
        raise TailoringError("not_found", "Tailoring not found")
    return row


def _loads(text: Optional[str], default: Any) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError:
        return default


def _record(conn: sqlite3.Connection, row: sqlite3.Row) -> Dict[str, Any]:
    profile_id = row["profile_id"]
    with db.LOCK:
        ad = conn.execute(
            "SELECT id, company, role, industry, language, source_name, created_at FROM job_ads "
            "WHERE id = ? AND profile_id = ?",
            (row["job_ad_id"], profile_id),
        ).fetchone()
        base = conn.execute(
            "SELECT title, language FROM documents WHERE id = ? AND profile_id = ?",
            (row["base_document_id"], profile_id),
        ).fetchone()
        ready = False
        if row["proposal_id"] and row["status"] in ("waiting", "failed"):
            proposal = conn.execute(
                "SELECT status, parsed_json FROM proposals WHERE id = ? AND profile_id = ?",
                (row["proposal_id"], profile_id),
            ).fetchone()
            ready = bool(proposal and proposal["status"] == "pending" and proposal["parsed_json"])
    inputs = _loads(row["inputs_json"], {})
    choice = choice_of(inputs)
    summary = _loads(row["summary_json"], None)
    parts = _parts(row, choice)
    pending = [p for p in ("resume", "letter") if parts[p] == "pending"]
    letter = summary.get("letter") if isinstance(summary, dict) and isinstance(summary.get("letter"), dict) else None
    return {
        "id": row["id"],
        "status": row["status"],
        "job_ad_id": row["job_ad_id"],
        "job_ad": {k: ad[k] for k in ad.keys()} if ad else None,
        "base_document_id": row["base_document_id"],
        "base_title": base["title"] if base else None,
        "base_language": base["language"] if base else None,
        "result_document_id": row["result_document_id"],
        "inputs": inputs,
        "gaps": _loads(row["gaps_json"], []),
        "checks": _loads(row["checks_json"], []),
        "summary": summary,
        # Write a cover letter: what was asked for, each part's state, the request to make next
        "choice": choice,
        "letter_document_id": row["letter_document_id"],
        "letter": letter,
        "parts": parts,
        "task": letter_tailoring.task_for(pending or letter_tailoring.parts_of(choice), TASK),
        "error": row["error"],
        "proposal_id": row["proposal_id"],
        "prompt_version": row["prompt_version"],
        "answer_ready": ready,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get(conn: sqlite3.Connection, profile_id: str, tailoring_id: Any) -> Dict[str, Any]:
    return _record(conn, _fetch(conn, profile_id, tailoring_id))


def _base_resume(conn: sqlite3.Connection, profile_id: str, document_id: Any) -> Dict[str, Any]:
    try:
        doc = documents.get(conn, profile_id, document_id)
    except DocumentError:
        raise TailoringError("not_found", "The résumé to start from was not found")
    if doc["kind"] != "resume":
        # A cover letter (the Cover Letter Editor's) cannot be the base: say so plainly.
        raise TailoringError("not_a_resume", "A cover letter cannot be tailored as a résumé: choose a résumé to start from")
    return doc


def start(
    conn: sqlite3.Connection, profile_id: str, job_ad_id: Any, base_document_id: Any, inputs: Any
) -> Dict[str, Any]:
    """Keep the user's choices as a ``draft``. An open tailoring of the same ad is reused (its
    request is made again from these choices), so an ad never has two drafts."""
    clean = _clean_inputs(inputs)
    try:
        job_ads.get(conn, profile_id, job_ad_id)
    except JobAdError:
        raise TailoringError("not_found", "Job ad not found")
    _base_resume(conn, profile_id, base_document_id)
    _user_letters(conn, profile_id, clean)  # the base letter and the voice examples: this profile's letters
    version = _prompt_version(choice_of(clean))
    now = _now()
    with db.LOCK:
        existing = conn.execute(
            "SELECT id, proposal_id, result_document_id, letter_document_id, request_json FROM tailorings "
            "WHERE profile_id = ? AND job_ad_id = ? "
            "AND status IN ('draft','waiting','failed') ORDER BY updated_at DESC LIMIT 1",
            (profile_id, job_ad_id),
        ).fetchone()
        if existing is not None and (existing["result_document_id"] or existing["letter_document_id"]):
            # "Both" with one part made and the other still asked for: new choices end it (the
            # part made stays, with its facts to check) and start a new tailoring.
            reject_pending(conn, profile_id, existing["proposal_id"])
            stored = _loads(existing["request_json"], None)
            conn.execute(
                "UPDATE tailorings SET status = 'done', error = NULL, request_json = ?, updated_at = ? "
                "WHERE id = ? AND profile_id = ?",
                (json.dumps(_trimmed(stored)) if isinstance(stored, dict) else None, now, existing["id"], profile_id),
            )
            existing = None
        if existing is not None:
            tailoring_id = existing["id"]
            reject_pending(conn, profile_id, existing["proposal_id"])  # a new request replaces it
            conn.execute(
                "UPDATE tailorings SET base_document_id = ?, inputs_json = ?, request_json = NULL, "
                "proposal_id = NULL, error = NULL, status = 'draft', prompt_version = ?, updated_at = ? "
                "WHERE id = ? AND profile_id = ?",
                (base_document_id, json.dumps(clean, ensure_ascii=False), version, now, tailoring_id, profile_id),
            )
        else:
            tailoring_id = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO tailorings (id, profile_id, job_ad_id, base_document_id, inputs_json, status, "
                "prompt_version, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'draft', ?, ?, ?)",
                (tailoring_id, profile_id, job_ad_id, base_document_id, json.dumps(clean, ensure_ascii=False),
                 version, now, now),
            )
    return get(conn, profile_id, tailoring_id)


def _user_letter(conn: sqlite3.Connection, profile_id: str, document_id: Any, what: str) -> Dict[str, Any]:
    try:
        doc = documents.get(conn, profile_id, document_id)
    except DocumentError:
        doc = None
    if doc is None or doc["kind"] != "letter":
        raise TailoringError("not_found", "The letter chosen %s was not found" % what)
    return doc


def _user_letters(
    conn: sqlite3.Connection, profile_id: str, inputs: Dict[str, Any]
) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """(base letter or None, voice example letters): the letters the user chose, each one of
    this profile's letters (not_found otherwise)."""
    if choice_of(inputs) == "resume":
        return None, []
    base = None
    if inputs.get("base_letter_id"):
        base = _user_letter(conn, profile_id, inputs["base_letter_id"], "for the layout")
    voices = [_user_letter(conn, profile_id, v, "as an example") for v in inputs.get("voice_ids", [])]
    return base, voices


def selected_notes(profile_id: str, topics: Sequence[str]) -> List[str]:
    """The notes sent: the "facts" topic always and first (the user's answers about facts to
    check, true or not: the AI must know them, and they are never cut off by MAX_NOTES_CHARS
    before the others), then the ticked topics."""
    texts: List[str] = []
    for topic in (notes.FACT_TOPIC,) + tuple(topics):
        if topic != notes.FACT_TOPIC and topic not in TAILOR_TOPICS:
            continue
        try:
            texts.extend(b["text"] for b in notes.read_topic(profile_id, topic)["blocks"])
        except (notes.NotesError, OSError):
            continue
    return texts


def prepare(
    conn: sqlite3.Connection, profile_id: str, tailoring_id: Any, user_language: str = "en"
) -> Dict[str, Any]:
    """The request for the AI. Made once from a snapshot of the base résumé; asking again (a
    retry, after a restart) gives the same request, so a pasted answer still fits it."""
    with db.LOCK:
        row = _fetch(conn, profile_id, tailoring_id)
        if row["status"] == "done":
            raise TailoringError("not_pending", "This tailoring is finished")
        reject_pending(conn, profile_id, row["proposal_id"])  # the request about to be made replaces it
        stored = _loads(row["request_json"], None)
        fresh = not isinstance(stored, dict) or stored.get("withhold") != WITHHOLD_VERSION
        if fresh:
            inputs = _loads(row["inputs_json"], {})
            doc = _base_resume(conn, profile_id, row["base_document_id"])
            try:
                ad = job_ads.get(conn, profile_id, row["job_ad_id"])
            except JobAdError:
                raise TailoringError("not_found", "Job ad not found")
            sources = selected_notes(profile_id, inputs.get("topics", []))
            names = {g["id"]: g["name"] for g in label_groups.list_groups(conn, profile_id)}
            stress = stress_points(doc["content"], names)
            if choice_of(inputs) == "resume":
                payload, mapping = build_request(doc["content"], ad["text"], inputs, sources, user_language, stress)
                stored = {
                    "payload": payload,
                    "mapping": mapping,
                    "base": doc["content"],
                    "template": doc["template"],
                    "base_title": doc["title"],
                    "sources": sources,
                    "prompt_version": PROMPT_VERSION,
                    "withhold": WITHHOLD_VERSION,
                }
            else:
                stored = _letter_request(conn, profile_id, doc, ad, inputs, sources, user_language, stress)
        conn.execute(
            "UPDATE tailorings SET request_json = ?, status = CASE WHEN status = 'failed' THEN 'failed' ELSE 'waiting' END, "
            "updated_at = ? WHERE id = ? AND profile_id = ?",
            (json.dumps(stored, ensure_ascii=False), _now(), tailoring_id, profile_id),
        )
        inputs = _loads(row["inputs_json"], {})
        choice = choice_of(inputs)
        if choice == "resume":
            return {"task": TASK, "payload": stored["payload"], "fresh": fresh, "inputs": inputs, "parts": ["resume"]}
        # "Both" with one part already made asks only for the other (the same stored request).
        parts = _pending(row, choice) or list(letter_tailoring.parts_of(choice))
        task = letter_tailoring.task_for(parts, TASK)
        payload = letter_tailoring.payload_for(task, stored["payload"])
    return {"task": task, "payload": payload, "fresh": fresh, "inputs": inputs, "parts": parts}


def _letter_language(inputs: Dict[str, Any], ad: Dict[str, Any], resume: Dict[str, Any]) -> str:
    """The letter's language: the one chosen, else the job ad's, else the résumé's."""
    for language in (inputs.get("letter_language"), ad.get("language"), resume["content"]["language"]):
        if language in content_model.LANGUAGES:
            return language
    return "en"


def _letter_request(
    conn: sqlite3.Connection,
    profile_id: str,
    resume: Dict[str, Any],
    ad: Dict[str, Any],
    inputs: Dict[str, Any],
    sources: List[str],
    user_language: str,
    stress: Sequence[Tuple[str, Sequence[str]]],
) -> Dict[str, Any]:
    """The stored request of a "Cover letter" or "Both" tailoring: the payload (the résumé's
    request exactly for "Both", the résumé as facts for "Cover letter", plus the letter's
    fields, every text withheld with one set of placeholders) and the snapshot the answer is
    read against (the résumé, the sender and layout of the letter, what the voice examples
    must not lend it)."""
    choice = choice_of(inputs)
    base_letter, voices = _user_letters(conn, profile_id, inputs)
    hook = inputs.get("hook", "")
    voice_texts = [letter_tailoring.voice_text(v["content"]) for v in voices]
    contacts = letter_tailoring.letter_contacts([base_letter["content"] if base_letter else None] + [v["content"] for v in voices])
    payload, w = resume_request(
        resume["content"], ad["text"], inputs, sources, user_language, stress,
        more_typed=[hook, ad.get("company"), ad.get("role")] + voice_texts, extra_contacts=contacts,
    )
    language = _letter_language(inputs, ad, resume)
    payload.update(letter_tailoring.letter_fields(w, language, inputs.get("length", ""), ad, hook, voice_texts))
    keys = letter_tailoring.BOTH_KEYS if choice == "both" else letter_tailoring.LETTER_KEYS
    payload = letter_tailoring.ordered(payload, keys)
    typed = [inputs.get(k, "") for k in ("emphasis", "angle", "notes")] + [hook]
    user_sources = source_texts(resume["content"], sources) + [t for t in typed if t]
    return {
        "payload": payload,
        "mapping": dict(w.mapping),
        "base": resume["content"],
        "template": resume["template"],
        "base_title": resume["title"],
        "sources": sources,
        "prompt_version": _prompt_version(choice),
        "withhold": WITHHOLD_VERSION,
        "choice": choice,
        "letter": {
            "language": language,
            "sender": letter_tailoring.sender_for(base_letter["content"] if base_letter else None, resume["content"]["header"], language),
            "template": base_letter["template"] if base_letter else letter_tailoring.DEFAULT_TEMPLATE,
            "layout": {k: base_letter["content"][k] for k in ("hidden_blocks", "style") if k in base_letter["content"]} if base_letter else None,
            "typed": [t for t in typed if t],
            "ad_text": ad["text"],
            "employer": [x for x in (ad.get("company"), ad.get("role")) if x],
            "voice": letter_tailoring.voice_profile(
                [{"content": v["content"], "company": v.get("company")} for v in voices], user_sources, ad["text"]
            ),
        },
    }


def set_proposal(conn: sqlite3.Connection, profile_id: str, tailoring_id: str, proposal_id: str) -> None:
    with db.LOCK:
        _fetch(conn, profile_id, tailoring_id)
        conn.execute(
            "UPDATE tailorings SET proposal_id = ?, updated_at = ? WHERE id = ? AND profile_id = ?",
            (proposal_id, _now(), tailoring_id, profile_id),
        )


def reject_pending(conn: sqlite3.Connection, profile_id: str, proposal_id: Any) -> None:
    """A request that will not be used any more is decided "rejected" (if still pending) and
    its request is not kept (its answer stays for the correction request)."""
    proposals.reject_pending(conn, profile_id, proposal_id)


def forget_proposals_of_ad(conn: sqlite3.Connection, profile_id: str, job_ad_id: Any) -> None:
    """Before an ad goes: the requests of its tailorings, and their answers, are not kept."""
    with db.LOCK:
        rows = conn.execute(
            "SELECT proposal_id FROM tailorings WHERE profile_id = ? AND job_ad_id = ?", (profile_id, job_ad_id)
        ).fetchall()
        for row in rows:
            proposals.forget(conn, profile_id, row["proposal_id"])


def removal_counts(conn: sqlite3.Connection, profile_id: str, job_ad_id: Any) -> Dict[str, int]:
    """What removing a job ad takes with it: its finished tailorings (with their facts to
    check) and its unfinished ones. The résumés and letters they made stay; "letters" and
    "letter_checks" (only when there is a letter) say how many letters lose their link to the
    ad and their facts to check ("checks" stays the résumés')."""
    with db.LOCK:
        rows = conn.execute(
            "SELECT status, checks_json, summary_json, letter_document_id FROM tailorings "
            "WHERE profile_id = ? AND job_ad_id = ?",
            (profile_id, job_ad_id),
        ).fetchall()
    done = [r for r in rows if r["status"] == "done"]
    checks = 0
    for row in done:
        items = _loads(row["checks_json"], [])
        checks += len(items) if isinstance(items, list) else 0
    letters = letter_checks = 0
    for row in rows:
        if not row["letter_document_id"]:
            continue
        letters += 1
        summary = _loads(row["summary_json"], {})
        letter = summary.get("letter") if isinstance(summary, dict) else None
        items = letter.get("checks") if isinstance(letter, dict) else None
        letter_checks += len(items) if isinstance(items, list) else 0
    out = {"finished": len(done), "checks": checks, "unfinished": len(rows) - len(done)}
    if letters:
        out["letters"] = letters
        out["letter_checks"] = letter_checks
    return out


# An unfinished tailoring left alone this long loses its snapshot of the résumé at start-up.
STALE_DAYS = proposals.STALE_DAYS


def clear_stale(conn: sqlite3.Connection, days: int = STALE_DAYS) -> int:
    """Start-up clean-up, every profile: an unfinished tailoring not touched for ``days`` keeps
    the user's choices but not its request (snapshot of the résumé, contacts, notes): it is a
    draft again and its request is no longer pending. Then ``proposals.clear_stale``. Returns
    how many tailorings were cleared."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="microseconds")
    with db.LOCK:
        rows = conn.execute(
            "SELECT id, profile_id, proposal_id FROM tailorings WHERE status IN ('draft','waiting','failed') "
            "AND updated_at < ? AND (request_json IS NOT NULL OR proposal_id IS NOT NULL)",
            (cutoff,),
        ).fetchall()
        for row in rows:
            proposals.forget(conn, row["profile_id"], row["proposal_id"])
            conn.execute(
                "UPDATE tailorings SET request_json = NULL, proposal_id = NULL, error = NULL, status = 'draft' "
                "WHERE id = ? AND profile_id = ?",
                (row["id"], row["profile_id"]),
            )
        proposals.clear_stale(conn, days)
    return len(rows)


def _trimmed(stored: Dict[str, Any]) -> Dict[str, Any]:
    """What a finished tailoring keeps of its request: no résumé, no contacts, no notes."""
    if "payload" not in stored:
        return {"prompt_version": stored.get("prompt_version"), "payload_sha256": stored.get("payload_sha256")}
    canonical = json.dumps(stored["payload"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {
        "prompt_version": stored.get("prompt_version"),
        "payload_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    }


def trim_finished(conn: sqlite3.Connection) -> int:
    """Start-up clean-up, every profile: finished tailorings stored before this rule keep only
    the trimmed request. Returns how many rows were trimmed."""
    trimmed = 0
    with db.LOCK:
        rows = conn.execute(
            "SELECT id, profile_id, request_json FROM tailorings WHERE status = 'done' AND request_json IS NOT NULL"
        ).fetchall()
        for row in rows:
            stored = _loads(row["request_json"], None)
            if not isinstance(stored, dict) or set(stored) == {"prompt_version", "payload_sha256"}:
                continue
            conn.execute(
                "UPDATE tailorings SET request_json = ? WHERE id = ? AND profile_id = ?",
                (json.dumps(_trimmed(stored)), row["id"], row["profile_id"]),
            )
            trimmed += 1
    return trimmed


def _text_at(content: Dict[str, Any], path: str) -> str:
    """The text of a field path (ids), or ""."""
    parts = path.split(".")
    if parts[:1] == ["header"] and len(parts) == 2:
        value = content["header"].get(parts[1])
        return value if isinstance(value, str) else ""
    node: Any = content
    for part in parts:
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, list):
            node = next((x for x in node if isinstance(x, dict) and x.get("id") == part), None)
        else:
            return ""
    return node if isinstance(node, str) else ""


def _lines(value: Any, limit: int, mapping: Dict[str, str], literals: Sequence[str] = ()) -> List[str]:
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        if isinstance(item, str) and item.strip():
            restored, _ = restore_contacts(" ".join(item.split()), mapping, literals)
            if len(restored) > MAX_LINE:  # cut at a word, and say so
                restored = restored[: MAX_LINE - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"
            out.append(restored)
        if len(out) >= limit:
            break
    return out


def where(content: Dict[str, Any], path: str) -> str:
    """A readable place for a field path, in the résumé's own words: "Profile", "Experience ·
    Key Account Manager, Brightfield Instruments", "Languages · Spanish". The header has no
    title of its own: "" (the interface names it in its language)."""
    parts = path.split(".")
    if len(parts) < 2 or parts[0] != "sections":
        return ""
    section = next((s for s in content["sections"] if s["id"] == parts[1]), None)
    if section is None:
        return ""
    name = section.get("title") or section.get("type", "")
    entry = None
    if len(parts) >= 4 and parts[2] == "entries":
        entry = next((e for e in section["entries"] if e["id"] == parts[3]), None)
    label = ", ".join(p for p in ((entry or {}).get("title"), (entry or {}).get("organisation")) if p)
    return "%s · %s" % (name, label) if label else name


def _title(ad: Dict[str, Any], base_title: str) -> str:
    parts = [p for p in (ad.get("company"), ad.get("role")) if p]
    title = " - ".join(parts) if parts else "%s (%s)" % (base_title, "job ad")
    return title[: documents.MAX_TITLE_LENGTH].strip()


def _resume_part(stored: Dict[str, Any], answer: Any, literals: Sequence[str]) -> Dict[str, Any]:
    """The tailored résumé of an answer, its facts to check and its summary (without the
    changes). Raises TailoringError("bad_answer") as apply_answer does."""
    result = apply_answer(stored["base"], answer, stored["mapping"], literals)
    tailored = result["content"]
    checks = truth_check(tailored, source_texts(stored["base"], stored.get("sources", [])))
    checks.extend(placeholder_checks(tailored, result["placeholders"]))  # also in "Facts to check"
    for item in checks + result["kept_fields"]:
        item["where"] = where(tailored, item["path"])
    for item in result["removed"]:
        item["where"] = where(stored["base"], item["path"])
    summary = {
        "stats": result["stats"],
        "removed": result["removed"],
        "dropped": result["dropped"],
        "restored_hidden": result["restored_hidden"],
        "kept_fields": result["kept_fields"],
        "shown": result["shown"],
        "placeholders": result["placeholders"],
        "repair_notes": result["notes"],
    }
    return {"content": tailored, "checks": checks, "summary": summary}


def _letter_part(stored: Dict[str, Any], answer: Dict[str, Any], literals: Sequence[str], ad: Dict[str, Any]) -> Dict[str, Any]:
    """The new letter of an answer, its facts to check and its summary. Raises
    TailoringError("bad_answer") with every problem of the letter part."""
    snap = stored["letter"]
    parts = letter_tailoring.read_letter(
        answer.get("letter"), stored["mapping"], literals, snap["ad_text"], ad.get("company"), TailoringError
    )
    content, notes_made = letter_tailoring.build_letter(
        parts, snap["sender"], snap["language"], letter_tailoring.today(), snap.get("layout")
    )
    errors = letter_content.validate(content)
    if errors:
        raise TailoringError("bad_answer", "The letter is not valid: " + "; ".join(errors[:5]), ["letter." + e for e in errors])
    user_sources = source_texts(stored["base"], stored.get("sources", [])) + list(snap.get("typed", []))
    links = letter_tailoring.strip_links(content, user_sources + [snap["ad_text"]])
    checks = letter_tailoring.letter_checks(content, user_sources, snap["ad_text"], snap.get("employer", []), snap.get("voice", {}))
    checks += links
    checks += letter_tailoring.placeholder_checks(parts["placeholders"], content)
    checks += letter_tailoring.recipient_checks(parts["recipient_dropped"])
    order = {"paragraphs.%s.text" % p["id"]: i + 1 for i, p in enumerate(content["paragraphs"])}
    for item in checks:
        item["where"] = ""  # the interface names the part of the letter in its language
        if item["path"] in order:
            item["paragraph"] = order[item["path"]]
    summary = {
        "checks": checks,
        "recipient_dropped": parts["recipient_dropped"],
        "placeholders": parts["placeholders"],
        "ignored": parts["ignored"],
        "repair_notes": notes_made,
        "words": letter_tailoring.word_count(content),
        "paragraphs": len(content["paragraphs"]),
        "language": snap["language"],
    }
    return {"content": content, "template": snap["template"], "summary": summary}


def _letter_title(ad: Dict[str, Any], language: str) -> str:
    parts = [p for p in (ad.get("company"), ad.get("role")) if p]
    if parts:
        return _title(ad, "")
    return "Lettre de motivation (annonce)" if language == "fr" else "Cover letter (job ad)"


def _merged(old: Sequence[str], new: Sequence[str], limit: int) -> List[str]:
    out = list(old)
    for line in new:
        if line not in out:
            out.append(line)
    return out[:limit]


def _read_parts(row: Any, stored: Dict[str, Any], answer: Any, ad: Dict[str, Any]) -> Dict[str, Any]:
    """The parts of an answer for "Cover letter" and "Both", read and checked (no database:
    this runs without db.LOCK). Each part still asked for is read on its own."""
    choice = choice_of(_loads(row["inputs_json"], {}))
    pending = _pending(row, choice) or list(letter_tailoring.parts_of(choice))
    data = answer if isinstance(answer, dict) else {}
    literals = sent_literals(stored.get("payload"), stored["mapping"])
    made: Dict[str, Dict[str, Any]] = {}
    failed: Dict[str, TailoringError] = {}
    if "resume" in pending:
        try:
            made["resume"] = _resume_part(stored, answer, literals)
        except TailoringError as exc:
            failed["resume"] = exc
    if "letter" in pending:
        try:
            made["letter"] = _letter_part(stored, data, literals, ad)
        except TailoringError as exc:
            failed["letter"] = exc
    return {"made": made, "failed": failed, "data": data, "literals": literals}


def _complete_parts(
    conn: sqlite3.Connection, profile_id: str, row: Any, stored: Dict[str, Any], ad: Dict[str, Any],
    read: Dict[str, Any],
) -> Dict[str, Any]:
    """``complete`` for "Cover letter" and "Both" (under db.LOCK), with the parts already read
    by ``_read_parts``: a valid part is saved even when the other is not; the tailoring then
    stays open ("failed", with the other part's problems) and the next request asks only for
    that part. When no part can be used, nothing is saved and bad_answer is raised."""
    tailoring_id = row["id"]
    made, failed, data, literals = read["made"], read["failed"], read["data"], read["literals"]
    errors = [line for exc in failed.values() for line in (exc.errors or [str(exc)])]
    if not made:
        conn.execute(
            "UPDATE tailorings SET status = 'failed', error = ?, updated_at = ? WHERE id = ? AND profile_id = ?",
            ("\n".join(errors), _now(), tailoring_id, profile_id),
        )
        raise TailoringError("bad_answer", " ".join(str(exc) for exc in failed.values()), errors)

    summary = _loads(row["summary_json"], None)
    summary = summary if isinstance(summary, dict) else {}
    if "resume" in made:
        summary.update(made["resume"]["summary"])
    if "letter" in made:
        summary["letter"] = made["letter"]["summary"]
    changes = _lines(data.get("changes"), MAX_CHANGES, stored["mapping"], literals)
    summary["changes"] = _merged(summary.get("changes") or [], changes, MAX_CHANGES)
    gaps = _merged(
        _loads(row["gaps_json"], []) or [], _lines(data.get("gaps"), MAX_GAPS, stored["mapping"], literals), MAX_GAPS
    )
    # The résumé part's facts to check, capped for "Both" (the "Résumé" choice keeps its own
    # list exactly as before).
    checks = made["resume"]["checks"][:MAX_BOTH_RESUME_CHECKS] if "resume" in made else _loads(row["checks_json"], [])
    docs: Dict[str, Dict[str, Any]] = {}
    # The documents and the record are saved together: never a document without its record.
    conn.execute("BEGIN")
    try:
        if "resume" in made:
            tailored = made["resume"]["content"]
            docs["resume"] = documents.create(
                conn, profile_id, "resume", _title(ad, stored["base_title"]), tailored["language"], tailored,
                template=stored["template"], category="specific",
                company=ad["company"], role=ad["role"], industry=ad["industry"],
            )
        if "letter" in made:
            letter = made["letter"]["content"]
            docs["letter"] = documents.create(
                conn, profile_id, "letter", _letter_title(ad, letter["language"]), letter["language"], letter,
                template=made["letter"]["template"], category="specific",
                company=ad["company"], role=ad["role"], industry=ad["industry"],
            )
        conn.execute(
            "UPDATE tailorings SET status = ?, result_document_id = COALESCE(?, result_document_id), "
            "letter_document_id = COALESCE(?, letter_document_id), gaps_json = ?, checks_json = ?, summary_json = ?, "
            "request_json = ?, error = ?, updated_at = ? WHERE id = ? AND profile_id = ?",
            (
                "failed" if failed else "done",
                docs["resume"]["id"] if "resume" in docs else None,
                docs["letter"]["id"] if "letter" in docs else None,
                json.dumps(gaps, ensure_ascii=False),
                json.dumps(checks if checks is not None else [], ensure_ascii=False),
                json.dumps(summary, ensure_ascii=False),
                # the snapshot stays while a part is still to be asked for, never once finished
                json.dumps(stored if failed else _trimmed(stored), ensure_ascii=False),
                "\n".join(errors) if failed else None,
                _now(), tailoring_id, profile_id,
            ),
        )
        conn.execute("COMMIT")
    except BaseException as exc:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        if isinstance(exc, DocumentError):
            raise TailoringError("bad_answer", "The new document could not be saved: %s" % exc)
        raise
    # Analytics: one job, one application, holding the résumé and the letter (never fails)
    for kind, doc in docs.items():
        applications.record_tailoring(conn, profile_id, ad, doc["id"], kind)
    record = get(conn, profile_id, tailoring_id)
    record["made"] = list(docs)
    return record


def complete(conn: sqlite3.Connection, profile_id: str, tailoring_id: Any, answer: Any) -> Dict[str, Any]:
    """Use the answer: a new document, its gaps, the facts to check, a summary. Completing a
    finished tailoring returns it unchanged (no second document). The record returned has
    "made": the parts saved by this call ([] when it was already finished).

    Everything, the check included, runs under db.LOCK (re-entrant): two completions of one
    tailoring, or a new request made during one, run one after the other."""
    with db.LOCK:
        row = _fetch(conn, profile_id, tailoring_id)
        if row["status"] == "done":
            return dict(_record(conn, row), made=[])
        stored = _loads(row["request_json"], None)
        if stored is None:
            raise TailoringError("not_pending", "The request was not made yet")
        try:
            ad: Optional[Dict[str, Any]] = job_ads.get(conn, profile_id, row["job_ad_id"])
        except JobAdError:
            ad = None
        resume_only = choice_of(_loads(row["inputs_json"], {})) == "resume"
        if not resume_only:
            if ad is None:
                raise TailoringError("not_found", "Job ad not found")
            read = _read_parts(row, stored, answer, ad)
            return _complete_parts(conn, profile_id, row, stored, ad, read)  # a cover letter, or both
        literals = sent_literals(stored.get("payload"), stored["mapping"])
        try:
            part: Any = _resume_part(stored, answer, literals)
        except TailoringError as exc:
            part = exc
        if isinstance(part, TailoringError):
            conn.execute(
                "UPDATE tailorings SET status = 'failed', error = ?, updated_at = ? WHERE id = ? AND profile_id = ?",
                ("\n".join(part.errors or [str(part)]), _now(), tailoring_id, profile_id),
            )
            raise part
        tailored = part["content"]
        checks = part["checks"]
        gaps = _lines(answer.get("gaps"), MAX_GAPS, stored["mapping"], literals)
        changes = _lines(answer.get("changes"), MAX_CHANGES, stored["mapping"], literals)
        if ad is None:
            raise TailoringError("not_found", "Job ad not found")
        summary = dict(part["summary"], changes=changes)
        # The document and the record are saved together: never a document without its record.
        conn.execute("BEGIN")
        try:
            try:
                doc = documents.create(
                    conn, profile_id, "resume", _title(ad, stored["base_title"]), tailored["language"], tailored,
                    template=stored["template"], category="specific",
                    company=ad["company"], role=ad["role"], industry=ad["industry"],
                )
            except DocumentError as exc:
                raise TailoringError("bad_answer", "The tailored résumé could not be saved: %s" % exc)
            # Once used, the snapshot of the résumé and the contact mapping are not kept.
            conn.execute(
                "UPDATE tailorings SET status = 'done', result_document_id = ?, gaps_json = ?, checks_json = ?, "
                "summary_json = ?, request_json = ?, error = NULL, updated_at = ? WHERE id = ? AND profile_id = ?",
                (
                    doc["id"], json.dumps(gaps, ensure_ascii=False), json.dumps(checks, ensure_ascii=False),
                    json.dumps(summary, ensure_ascii=False), json.dumps(_trimmed(stored)), _now(),
                    tailoring_id, profile_id,
                ),
            )
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        # Analytics: the job ad's application, a draft (never fails the tailoring)
        applications.record_tailoring(conn, profile_id, ad, doc["id"])
        return dict(get(conn, profile_id, tailoring_id), made=["resume"])


def list_open(conn: sqlite3.Connection, profile_id: str) -> List[Dict[str, Any]]:
    """Tailorings not finished (draft, waiting for an answer, or failed), newest first."""
    with db.LOCK:
        rows = conn.execute(
            "SELECT %s FROM tailorings WHERE profile_id = ? AND status IN ('draft','waiting','failed') "
            "ORDER BY updated_at DESC, rowid DESC" % _COLUMNS,
            (profile_id,),
        ).fetchall()
    return [_record(conn, r) for r in rows]


def for_document(conn: sqlite3.Connection, profile_id: str, document_id: Any) -> Optional[Dict[str, Any]]:
    """The tailoring that made this document (its résumé or its letter), or None. A document
    link is set only once its part is made, so a "Both" still waiting for its other part
    already answers for the part it made."""
    if not isinstance(document_id, str):
        return None
    with db.LOCK:
        row = conn.execute(
            "SELECT %s FROM tailorings WHERE profile_id = ? AND (result_document_id = ? OR letter_document_id = ?) "
            "ORDER BY updated_at DESC LIMIT 1" % _COLUMNS,
            (profile_id, document_id, document_id),
        ).fetchone()
    return _record(conn, row) if row else None


def discard(conn: sqlite3.Connection, profile_id: str, tailoring_id: Any) -> None:
    with db.LOCK:
        row = _fetch(conn, profile_id, tailoring_id)
        proposals.forget(conn, profile_id, row["proposal_id"])  # its request goes with it
        conn.execute("DELETE FROM tailorings WHERE id = ? AND profile_id = ?", (tailoring_id, profile_id))
