"""Move a line of an imported file to another part of the document, by hand (no AI needed).

The document of an import is always built from its lines and a role map (which line is the
name, which lines make an entry's heading, a bullet, a paragraph...): the local parser's map,
the AI's, or this one. A move takes the line out of every role, puts it in the chosen one and
the document is built again by the same builder, so a line is never reworded or lost: a line
in no role is in "To sort".

Targets (``target`` dicts):
- résumé: {"to": "name" | "headline" | "contacts" | "summary" | "skills" | "to_sort"},
  {"to": "section_title", "section": i}, {"to": "new_section", "type": t},
  {"to": "new_entry", "section": i}, {"to": "entry_field", "section": i, "entry": j,
  "field": "title" | "organisation" | "place" | "dates"}, {"to": "entry_text" | "bullet" |
  "tags", "section": i, "entry": j}
- letter: {"to": "sender" | "recipient" | "place_date" | "subject" | "greeting" | "closing" |
  "signature" | "new_paragraph" | "to_sort"}, {"to": "paragraph", "paragraph": k}
"""
from __future__ import annotations

import copy
from typing import Any, Dict, List

from . import content as model

ENTRY_FIELDS = ("title", "organisation", "place", "dates")
RESUME_SIMPLE = ("name", "headline", "contacts", "summary", "skills", "to_sort")
LETTER_LISTS = ("sender", "recipient", "place_date", "subject", "greeting", "closing", "signature")


class MoveError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.code = "bad_request"


def _index(value: Any) -> bool:
    """A list index: a whole number, never a boolean (True is not section 1)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _strip(value: Any, n: int) -> Any:
    """``value`` without line ``n`` anywhere in it (empty bullets and paragraphs dropped)."""
    if isinstance(value, list):
        out = []
        for item in value:
            if item == n and isinstance(item, int):
                continue
            item = _strip(item, n)
            if isinstance(item, list) and not item and isinstance(value, list) and _is_group_list(value):
                continue
            out.append(item)
        return out
    if isinstance(value, dict):
        out_d: Dict[str, Any] = {}
        for key, item in value.items():
            if item == n and isinstance(item, int) and not isinstance(item, bool):
                if key in ("name", "title"):
                    out_d[key] = None
                continue  # a field given this line ("fields": {"title": n})
            out_d[key] = _strip(item, n)
        return out_d
    return value


def _is_group_list(value: List[Any]) -> bool:
    """A list of line groups (bullets, paragraphs): an emptied group is dropped."""
    return any(isinstance(v, list) for v in value)


def _new_entry() -> Dict[str, Any]:
    return {"head": [], "text": [], "bullets": [], "tags": [], "fields": {}}


def _section_of_type(roles: Dict[str, Any], kind: str, at_start: bool) -> Dict[str, Any]:
    for section in roles["sections"]:
        if section.get("type") == kind:
            return section
    section = {"type": kind, "title": None, "entries": []}
    if at_start:
        roles["sections"].insert(0, section)
    else:
        roles["sections"].append(section)
    return section


def _entry(roles: Dict[str, Any], target: Dict[str, Any]) -> Dict[str, Any]:
    sections = roles["sections"]
    i, j = target.get("section"), target.get("entry")
    if not _index(i) or not 0 <= i < len(sections):
        raise MoveError("No such section")
    entries = sections[i].setdefault("entries", [])
    if not _index(j) or not 0 <= j < len(entries):
        raise MoveError("No such entry")
    entry = entries[j]
    for key, empty in (("head", []), ("text", []), ("bullets", []), ("tags", []), ("fields", {})):
        entry.setdefault(key, copy.deepcopy(empty))
    return entry


def _section_index_before(roles: Dict[str, Any], n: int, order: List[int]) -> int:
    """Where a new section opened by line ``n`` goes: after the section holding the nearest
    line before it."""
    before = set(order[: order.index(n)]) if n in order else set()
    best = -1
    for i, section in enumerate(roles["sections"]):
        lines = _lines_of(section)
        if lines & before:
            best = i
    return best + 1


def _lines_of(value: Any) -> set:
    out: set = set()
    if isinstance(value, int) and not isinstance(value, bool):
        out.add(value)
    elif isinstance(value, list):
        for item in value:
            out |= _lines_of(item)
    elif isinstance(value, dict):
        for item in value.values():
            out |= _lines_of(item)
    return out


def move(roles: Dict[str, Any], kind: str, n: int, target: Any, order: List[int]) -> Dict[str, Any]:
    """The role map with line ``n`` moved to ``target`` (a new map; the old one is kept)."""
    if not isinstance(target, dict) or not isinstance(target.get("to"), str):
        raise MoveError("The target must say where the line goes")
    if n not in order:
        raise MoveError("No such line")
    new = _strip(copy.deepcopy(roles), n)
    to = target["to"]
    if to == "to_sort":
        return new
    if kind == "letter":
        if to in LETTER_LISTS:
            new.setdefault(to, []).append(n)
            new[to].sort(key=order.index)
        elif to == "new_paragraph":
            paragraphs = new.setdefault("paragraphs", [])
            at = next((k for k, p in enumerate(paragraphs) if p and order.index(p[0]) > order.index(n)), len(paragraphs))
            paragraphs.insert(at, [n])
        elif to == "paragraph":
            k = target.get("paragraph")
            paragraphs = new.setdefault("paragraphs", [])
            if not _index(k) or not 0 <= k < len(paragraphs):
                raise MoveError("No such paragraph")
            paragraphs[k].append(n)
            paragraphs[k].sort(key=order.index)
        else:
            raise MoveError("Unknown place in a letter")
        return new
    new.setdefault("sections", [])
    if to == "name":
        new["name"] = n  # the former name line, in no role now, goes to "To sort"
    elif to == "headline":
        new["headline"] = sorted(new.get("headline", []) + [n], key=order.index)
    elif to == "contacts":
        new["contacts"] = sorted(new.get("contacts", []) + [n], key=order.index)
    elif to == "summary":
        section = _section_of_type(new, "summary", at_start=True)
        if not section["entries"]:
            section["entries"].append(_new_entry())
        section["entries"][0].setdefault("text", []).append(n)
        section["entries"][0]["text"].sort(key=order.index)
    elif to == "skills":
        section = _section_of_type(new, "skills", at_start=False)
        section["entries"].append(dict(_new_entry(), tags=[n]))
    elif to == "section_title":
        i = target.get("section")
        if not _index(i) or not 0 <= i < len(new["sections"]):
            raise MoveError("No such section")
        new["sections"][i]["title"] = n
    elif to == "new_section":
        kind_ = target.get("type") if target.get("type") in model.SECTION_TYPES else "custom"
        at = _section_index_before(new, n, order)
        new["sections"].insert(at, {"type": kind_, "title": n, "entries": []})
    elif to == "new_entry":
        i = target.get("section")
        if not _index(i) or not 0 <= i < len(new["sections"]):
            raise MoveError("No such section")
        new["sections"][i].setdefault("entries", []).append(dict(_new_entry(), head=[n]))
    elif to == "entry_field":
        field = target.get("field")
        if field not in ENTRY_FIELDS:
            raise MoveError("Unknown field")
        entry = _entry(new, target)
        entry["fields"][field] = n
    elif to == "entry_text":
        entry = _entry(new, target)
        entry["text"] = sorted(entry["text"] + [n], key=order.index)
    elif to == "bullet":
        entry = _entry(new, target)
        entry["bullets"].append([n])
    elif to == "tags":
        entry = _entry(new, target)
        entry["tags"] = sorted(entry["tags"] + [n], key=order.index)
    else:
        raise MoveError("Unknown place in a résumé")
    return new


def outline(roles: Dict[str, Any], kind: str, texts: Dict[int, str]) -> Dict[str, Any]:
    """The places a line can go, for the review screen's "Move to…" menu."""

    def label(numbers: Any) -> str:
        for n in sorted(_lines_of(numbers), key=lambda x: x):
            text = texts.get(n, "")
            if text:
                return text[:60]
        return ""

    if kind == "letter":
        return {"kind": "letter", "paragraphs": [label(p) for p in roles.get("paragraphs", [])]}
    sections = []
    for section in roles.get("sections", []):
        title = texts.get(section.get("title"), "") if isinstance(section.get("title"), int) else ""
        sections.append({
            "type": section.get("type") or "custom",
            "title": title[:60],
            "entries": [label(entry) for entry in section.get("entries", [])],
        })
    return {"kind": "resume", "sections": sections}
