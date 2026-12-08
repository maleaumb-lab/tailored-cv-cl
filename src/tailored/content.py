"""The résumé content model: ids, a blank résumé, validation and repair.

(A cover letter has its own model in letter_content.py; ``validate_kind`` and ``repair_kind``
at the end of this module choose the model from the document's kind.)

A résumé is plain JSON (header, sections, entries, bullets; every part has a stable id).
Text is plain text; the only inline formatting is ``**bold**``, ``*italic*`` and
``[label](url)`` markers that the renderer turns into elements. ``validate`` says what is
wrong with a value; ``repair`` turns old or damaged content into valid content.
"""
from __future__ import annotations

import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

from . import labels as labels_model  # keyword labels: the optional "labels" list

SCHEMA = 1
KIND = "resume"
LANGUAGES = ("en", "fr")
SECTION_TYPES = (
    "summary", "experience", "education", "projects", "skills", "languages",
    "certificates", "achievements", "interests", "references", "custom",
)
CONTACT_TYPES = ("email", "phone", "city", "linkedin", "github", "website", "other")

MAX_SECTIONS = 40
MAX_ENTRIES = 60
MAX_BULLETS = 30
MAX_TAGS = 20
MAX_CONTACTS = 12
MAX_TEXT = 2000  # text fields: bullets, entry text, links
MAX_TITLE = 200  # title-like fields: names, titles, dates, tags

TOP_KEYS = ("schema", "kind", "language", "header", "sections", "style", "labels")
# photo_visible is optional (absent = shown): false keeps the photo but leaves it off the page.
HEADER_KEYS = ("name", "title", "contacts", "photo", "photo_visible")
CONTACT_KEYS = ("id", "type", "label", "url")
SECTION_KEYS = ("id", "type", "title", "visible", "entries")
ENTRY_KEYS = (
    "id", "visible", "title", "organisation", "place", "start", "end", "link", "tags",
    "text", "bullets",
)
BULLET_KEYS = ("id", "text")
ENTRY_TITLE_FIELDS = ("title", "organisation", "place", "start", "end")
ENTRY_TEXT_FIELDS = ("link", "text")

# Both patterns end in \Z, not $: "$" also matches before a trailing newline.
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}\Z")
# A photo is a bare file name inside the profile's photos folder: no folders, not hidden.
_PHOTO_RE = re.compile(r"^[^/\\\x00-\x1f.][^/\\\x00-\x1f]{0,%d}\Z" % (MAX_TITLE - 1))

# Typography: the optional ``style`` object, ``{"fonts": {part: {"family", "size", "weight"}}}``
# with every field optional (no ``style`` = the template's own fonts). The same lists, with
# the CSS of each family, are in ui/js/doc/typography.js (tests/test_typography.py compares).
# Families: only those macOS 11 (Big Sur) installs, so the PDF matches the screen everywhere.
FONT_FAMILIES = (
    "helvetica_neue", "helvetica", "avenir", "avenir_next", "optima", "gill_sans", "futura",
    "arial", "verdana", "trebuchet_ms", "new_york", "georgia", "times_new_roman", "palatino",
    "baskerville", "didot", "hoefler_text", "charter", "menlo", "courier_new",
)
# Part -> (smallest, largest) size in points, in steps of 0.5.
FONT_PARTS = {
    "name": (16, 36),
    "headline": (9, 16),
    "contacts": (8, 11),
    "section_title": (9, 16),
    "entry_title": (9, 13),
    "organisation": (8, 12),
    "meta": (8, 11),
    "body": (8, 12),
    "tags": (8, 11),
}
FONT_WEIGHTS = (400, 500, 700)
STYLE_KEYS = ("fonts",)
FONT_KEYS = ("family", "size", "weight")

DEFAULT_TITLES = {
    "en": {
        "summary": "Summary", "experience": "Experience", "education": "Education",
        "projects": "Projects", "skills": "Skills", "languages": "Languages",
        "certificates": "Certificates", "achievements": "Achievements",
        "interests": "Interests", "references": "References", "custom": "",
    },
    "fr": {
        "summary": "Profil", "experience": "Expérience", "education": "Formation",
        "projects": "Projets", "skills": "Compétences", "languages": "Langues",
        "certificates": "Certifications", "achievements": "Réalisations",
        "interests": "Centres d'intérêt", "references": "Références", "custom": "",
    },
}


class ContentError(Exception):
    """The value cannot be used as résumé content at all."""


def new_id() -> str:
    return uuid.uuid4().hex[:8]


def _entry(**over: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "id": new_id(), "visible": True, "title": "", "organisation": "", "place": "",
        "start": "", "end": "", "link": "", "tags": [], "text": "", "bullets": [],
    }
    base.update(over)
    return base


def new_resume(language: str, name: str = "") -> Dict[str, Any]:
    if language not in LANGUAGES:
        raise ContentError("language must be one of: %s" % ", ".join(LANGUAGES))
    titles = DEFAULT_TITLES[language]
    kinds = ("summary", "experience", "education", "skills")
    return {
        "schema": SCHEMA,
        "kind": KIND,
        "language": language,
        "header": {"name": name, "title": "", "contacts": [], "photo": None},
        "sections": [
            {"id": new_id(), "type": t, "title": titles[t], "visible": True, "entries": []}
            for t in kinds
        ],
    }


# ---------------------------------------------------------------------------
# validate


def _join(path: str, key: Any) -> str:
    if isinstance(key, int):
        return "%s[%d]" % (path, key)
    return key if not path else "%s.%s" % (path, key)


class _Check:
    def __init__(self) -> None:
        self.errors: List[str] = []
        self.ids: Dict[str, str] = {}

    def add(self, path: str, message: str) -> None:
        self.errors.append("%s: %s" % (path, message))

    def unknown(self, path: str, value: Dict[str, Any], allowed: Tuple[str, ...]) -> None:
        for key in value:
            if key not in allowed:
                self.add(path, "unknown key %r" % (key,))

    def obj(self, path: str, value: Any) -> bool:
        if not isinstance(value, dict):
            self.add(path, "must be an object")
            return False
        return True

    def text(self, path: str, parent: Dict[str, Any], key: str, limit: int) -> None:
        here = _join(path, key)
        if key not in parent:
            self.add(here, "missing")
            return
        self.text_value(here, parent[key], limit)

    def text_value(self, path: str, value: Any, limit: int) -> None:
        if not isinstance(value, str):
            self.add(path, "must be text")
        elif len(value) > limit:
            self.add(path, "must be at most %d characters (found %d)" % (limit, len(value)))

    def flag(self, path: str, parent: Dict[str, Any], key: str) -> None:
        here = _join(path, key)
        if key not in parent:
            self.add(here, "missing")
        elif not isinstance(parent[key], bool):
            self.add(here, "must be true or false")

    def ident(self, path: str, parent: Dict[str, Any]) -> None:
        here = _join(path, "id")
        if "id" not in parent:
            self.add(here, "missing")
            return
        value = parent["id"]
        if not isinstance(value, str) or not _ID_RE.match(value):
            self.add(here, "must be 1 to 32 letters, digits, - or _")
        elif value in self.ids:
            self.add(here, "duplicate id %r (also used at %s)" % (value, self.ids[value]))
        else:
            self.ids[value] = here

    def items(self, path: str, parent: Dict[str, Any], key: str, limit: int) -> Optional[list]:
        here = _join(path, key)
        if key not in parent:
            self.add(here, "missing")
            return None
        value = parent[key]
        if not isinstance(value, list):
            self.add(here, "must be a list")
            return None
        if len(value) > limit:
            self.add(here, "must have at most %d items (found %d)" % (limit, len(value)))
        return value


def validate(value: Any) -> List[str]:
    """Readable problems with ``value``, each starting with the path; empty when valid."""
    check = _Check()
    if not check.obj("content", value):
        return check.errors
    check.unknown("content", value, TOP_KEYS)
    if "schema" not in value:
        check.add("schema", "missing")
    elif type(value["schema"]) is not int or value["schema"] != SCHEMA:
        check.add("schema", "must be %d" % SCHEMA)
    if value.get("kind", None) != KIND:
        check.add("kind", "must be %r" % KIND)
    if value.get("language", None) not in LANGUAGES:
        check.add("language", "must be one of: %s" % ", ".join(LANGUAGES))
    _check_header(check, value)
    sections = check.items("", value, "sections", MAX_SECTIONS)
    for i, section in enumerate(sections or []):
        _check_section(check, _join("sections", i), section)
    if "style" in value:
        _check_style(check, value["style"])
    if "labels" in value:
        labels_model.check(check.add, value["labels"], value, KIND)
    return check.errors


def font_size_ok(part: str, size: Any, parts: Optional[Dict[str, Tuple[int, int]]] = None) -> bool:
    """A size in points inside the part's range, in steps of 0.5 (``parts``: a letter's)."""
    if isinstance(size, bool) or not isinstance(size, (int, float)) or size != size:
        return False
    low, high = (parts or FONT_PARTS)[part]
    return low <= size <= high and float(size * 2).is_integer()


def _font_problems(
    part: str, setting: Dict[str, Any], parts: Dict[str, Tuple[int, int]] = FONT_PARTS
) -> List[Tuple[str, str]]:
    """(key, message) for each unusable field of one part's setting ("" = the whole key)."""
    out = []
    for key in setting:
        if key not in FONT_KEYS:
            out.append((key, "unknown key %r" % (key,)))
    if "family" in setting and not (isinstance(setting["family"], str) and setting["family"] in FONT_FAMILIES):
        out.append(("family", "must be one of the font keys"))
    if "size" in setting and not font_size_ok(part, setting["size"], parts):
        low, high = parts[part]
        out.append(("size", "must be a number of points from %g to %g in steps of 0.5" % (low, high)))
    weight = setting.get("weight")
    if "weight" in setting and not (type(weight) is int and weight in FONT_WEIGHTS):
        out.append(("weight", "must be one of: %s" % ", ".join(str(w) for w in FONT_WEIGHTS)))
    return out


def _check_style(check: _Check, style: Any, parts: Dict[str, Tuple[int, int]] = FONT_PARTS) -> None:
    if not check.obj("style", style):
        return
    check.unknown("style", style, STYLE_KEYS)
    if "fonts" not in style or not check.obj("style.fonts", style["fonts"]):
        return
    for part, setting in style["fonts"].items():
        path = "style.fonts.%s" % part
        if part not in parts:
            check.add(path, "unknown part")
        elif check.obj(path, setting):
            for key, message in _font_problems(part, setting, parts):
                check.add(path if key not in FONT_KEYS else _join(path, key), message)


def _check_header(check: _Check, value: Dict[str, Any]) -> None:
    if "header" not in value:
        check.add("header", "missing")
        return
    header = value["header"]
    if not check.obj("header", header):
        return
    check.unknown("header", header, HEADER_KEYS)
    check.text("header", header, "name", MAX_TITLE)
    check.text("header", header, "title", MAX_TITLE)
    if "photo" not in header:
        check.add("header.photo", "missing")
    elif header["photo"] is not None and not (
        isinstance(header["photo"], str) and _PHOTO_RE.match(header["photo"])
    ):
        check.add("header.photo", "must be null or a plain file name")
    if "photo_visible" in header and not isinstance(header["photo_visible"], bool):
        check.add("header.photo_visible", "must be true or false")
    contacts = check.items("header", header, "contacts", MAX_CONTACTS)
    for i, contact in enumerate(contacts or []):
        path = _join("header.contacts", i)
        if not check.obj(path, contact):
            continue
        check.unknown(path, contact, CONTACT_KEYS)
        check.ident(path, contact)
        if contact.get("type", None) not in CONTACT_TYPES:
            check.add(_join(path, "type"), "must be one of: %s" % ", ".join(CONTACT_TYPES))
        check.text(path, contact, "label", MAX_TITLE)
        check.text(path, contact, "url", MAX_TEXT)


def _check_section(check: _Check, path: str, section: Any) -> None:
    if not check.obj(path, section):
        return
    check.unknown(path, section, SECTION_KEYS)
    check.ident(path, section)
    if section.get("type", None) not in SECTION_TYPES:
        check.add(_join(path, "type"), "must be one of: %s" % ", ".join(SECTION_TYPES))
    check.text(path, section, "title", MAX_TITLE)
    check.flag(path, section, "visible")
    entries = check.items(path, section, "entries", MAX_ENTRIES)
    for i, entry in enumerate(entries or []):
        _check_entry(check, _join(_join(path, "entries"), i), entry)


def _check_entry(check: _Check, path: str, entry: Any) -> None:
    if not check.obj(path, entry):
        return
    check.unknown(path, entry, ENTRY_KEYS)
    check.ident(path, entry)
    check.flag(path, entry, "visible")
    for key in ENTRY_TITLE_FIELDS:
        check.text(path, entry, key, MAX_TITLE)
    for key in ENTRY_TEXT_FIELDS:
        check.text(path, entry, key, MAX_TEXT)
    tags = check.items(path, entry, "tags", MAX_TAGS)
    for i, tag in enumerate(tags or []):
        check.text_value(_join(_join(path, "tags"), i), tag, MAX_TITLE)
    bullets = check.items(path, entry, "bullets", MAX_BULLETS)
    for i, bullet in enumerate(bullets or []):
        bpath = _join(_join(path, "bullets"), i)
        if not check.obj(bpath, bullet):
            continue
        check.unknown(bpath, bullet, BULLET_KEYS)
        check.ident(bpath, bullet)
        check.text(bpath, bullet, "text", MAX_TEXT)


# ---------------------------------------------------------------------------
# repair


class _Notes:
    """Counts what repair changed and words it once per kind."""

    def __init__(self) -> None:
        self.counts: Dict[str, int] = {}

    def add(self, kind: str, n: int = 1) -> None:
        if n > 0:
            self.counts[kind] = self.counts.get(kind, 0) + n

    def lines(self) -> List[str]:
        words = {
            "missing_id": "Added %d missing id(s)",
            "bad_id": "Replaced %d invalid id(s)",
            "duplicate_id": "Replaced %d duplicate id(s)",
            "unknown_key": "Dropped %d unknown key(s)",
            "truncated": "Truncated %d text(s) that were over the limit",
            "dropped_items": "Dropped %d item(s) over the list limit",
            "unusable": "Dropped %d item(s) that could not be used",
            "custom": "Changed %d section(s) of unknown type to 'custom'",
            "defaulted": "Filled %d missing or invalid field(s) with defaults",
            "style": "Dropped %d font setting(s) that could not be used",
            "labels": "Dropped %d label(s) whose text is gone or that could not be used",
            "relabelled": "Moved %d label(s) to where their text now is",
        }
        return [words[k] % n for k, n in self.counts.items()]


class _Fixer:
    def __init__(self) -> None:
        self.notes = _Notes()
        self.seen: set = set()

    def ident(self, raw: Any) -> str:
        if isinstance(raw, str) and _ID_RE.match(raw):
            if raw not in self.seen:
                self.seen.add(raw)
                return raw
            self.notes.add("duplicate_id")
        elif raw is None:
            self.notes.add("missing_id")
        else:
            self.notes.add("bad_id")
        fresh = new_id()
        while fresh in self.seen:
            fresh = new_id()
        self.seen.add(fresh)
        return fresh

    def unknown(self, value: Dict[str, Any], allowed: Tuple[str, ...]) -> None:
        self.notes.add("unknown_key", len([k for k in value if k not in allowed]))

    def text(self, parent: Dict[str, Any], key: str, limit: int, default: str = "") -> str:
        raw = parent.get(key, None)
        if isinstance(raw, str):
            out = raw
        elif isinstance(raw, (int, float)) and not isinstance(raw, bool):
            out = str(raw)
        else:
            self.notes.add("defaulted")
            return default
        if len(out) > limit:
            self.notes.add("truncated")
            out = out[:limit]
        return out

    def flag(self, parent: Dict[str, Any], key: str) -> bool:
        raw = parent.get(key, None)
        if isinstance(raw, bool):
            return raw
        self.notes.add("defaulted")
        return True

    def items(self, parent: Dict[str, Any], key: str, limit: int) -> list:
        raw = parent.get(key, None)
        if not isinstance(raw, list):
            self.notes.add("defaulted")
            return []
        if len(raw) > limit:
            self.notes.add("dropped_items", len(raw) - limit)
            raw = raw[:limit]
        return raw


def repair(value: Any) -> Tuple[Dict[str, Any], List[str]]:
    """Return ``(content, notes)``: valid content built from ``value``, and what was changed.

    Raises ``ContentError`` only when ``value`` is not an object or has no ``sections`` list.
    """
    if not isinstance(value, dict):
        raise ContentError("The content is not an object")
    if not isinstance(value.get("sections"), list):
        raise ContentError("The content has no list of sections")
    fx = _Fixer()
    fx.unknown(value, TOP_KEYS)
    if value.get("schema") != SCHEMA or type(value.get("schema")) is not int:
        fx.notes.add("defaulted")
    if value.get("kind") != KIND:
        fx.notes.add("defaulted")
    language = value.get("language")
    if language not in LANGUAGES:
        fx.notes.add("defaulted")
        language = "en"
    out = {
        "schema": SCHEMA,
        "kind": KIND,
        "language": language,
        "header": _fix_header(fx, value.get("header")),
    }
    sections = []
    for raw in fx.items(value, "sections", MAX_SECTIONS):
        if not isinstance(raw, dict):
            fx.notes.add("unusable")
            continue
        sections.append(_fix_section(fx, raw, language))
    out["sections"] = sections
    if "style" in value:
        style = _fix_style(fx, value["style"])
        if style is not None:
            out["style"] = style
    fix_labels(fx, value, out, KIND)
    return out, fx.notes.lines()


def fix_labels(fx: "_Fixer", value: Dict[str, Any], out: Dict[str, Any], kind: str) -> None:
    """The usable labels of ``value`` for the repaired ``out`` (left out when it had none)."""
    if "labels" not in value:
        return
    fixed = labels_model.repair(value["labels"], out, kind, fx.notes, new_id)
    if fixed is not None:
        out["labels"] = fixed


def _fix_style(fx: _Fixer, raw: Any, parts: Dict[str, Tuple[int, int]] = FONT_PARTS) -> Optional[Dict[str, Any]]:
    """The usable font settings; anything else is dropped (never an error: the document opens)."""
    if not isinstance(raw, dict):
        fx.notes.add("style")
        return None
    fx.notes.add("style", len([k for k in raw if k not in STYLE_KEYS]))
    style: Dict[str, Any] = {}
    if "fonts" not in raw:
        return style
    if not isinstance(raw["fonts"], dict):
        fx.notes.add("style")
        return style
    fonts: Dict[str, Any] = {}
    for part, setting in raw["fonts"].items():
        if part not in parts or not isinstance(setting, dict):
            fx.notes.add("style")
            continue
        bad = {key for key, _ in _font_problems(part, setting, parts)}
        fx.notes.add("style", len(bad))
        kept = {k: v for k, v in setting.items() if k not in bad}
        if kept:  # a part left with nothing is no setting (as the editor stores it)
            fonts[part] = kept
    style["fonts"] = fonts
    return style


def _fix_header(fx: _Fixer, raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        fx.notes.add("defaulted")
        raw = {}
    fx.unknown(raw, HEADER_KEYS)
    header: Dict[str, Any] = {
        "name": fx.text(raw, "name", MAX_TITLE),
        "title": fx.text(raw, "title", MAX_TITLE),
    }
    header["contacts"] = _fix_contacts(fx, raw)
    photo = raw.get("photo")
    if photo is not None and not (isinstance(photo, str) and _PHOTO_RE.match(photo)):
        fx.notes.add("defaulted")
        photo = None
    header["photo"] = photo
    if "photo_visible" in raw and photo is not None:  # without a photo there is nothing to hide
        if isinstance(raw["photo_visible"], bool):
            header["photo_visible"] = raw["photo_visible"]
        else:
            fx.notes.add("defaulted")  # not a yes or no: shown, as without the field
    return header


def _fix_contacts(fx: _Fixer, raw: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The usable contact items of ``raw["contacts"]`` (a résumé header or a letter's sender)."""
    contacts = []
    for item in fx.items(raw, "contacts", MAX_CONTACTS):
        if not isinstance(item, dict):
            fx.notes.add("unusable")
            continue
        fx.unknown(item, CONTACT_KEYS)
        kind = item.get("type")
        if kind not in CONTACT_TYPES:
            fx.notes.add("defaulted")
            kind = "other"
        contacts.append(
            {
                "id": fx.ident(item.get("id")),
                "type": kind,
                "label": fx.text(item, "label", MAX_TITLE),
                "url": fx.text(item, "url", MAX_TEXT),
            }
        )
    return contacts


def _fix_section(fx: _Fixer, raw: Dict[str, Any], language: str) -> Dict[str, Any]:
    fx.unknown(raw, SECTION_KEYS)
    kind = raw.get("type")
    if kind not in SECTION_TYPES:
        fx.notes.add("custom")
        kind = "custom"
    section: Dict[str, Any] = {
        "id": fx.ident(raw.get("id")),
        "type": kind,
        "title": fx.text(raw, "title", MAX_TITLE, DEFAULT_TITLES[language][kind]),
        "visible": fx.flag(raw, "visible"),
    }
    entries = []
    for item in fx.items(raw, "entries", MAX_ENTRIES):
        if not isinstance(item, dict):
            fx.notes.add("unusable")
            continue
        entries.append(_fix_entry(fx, item))
    section["entries"] = entries
    return section


def _fix_entry(fx: _Fixer, raw: Dict[str, Any]) -> Dict[str, Any]:
    fx.unknown(raw, ENTRY_KEYS)
    entry: Dict[str, Any] = {"id": fx.ident(raw.get("id")), "visible": fx.flag(raw, "visible")}
    for key in ENTRY_TITLE_FIELDS:
        entry[key] = fx.text(raw, key, MAX_TITLE)
    for key in ENTRY_TEXT_FIELDS:
        entry[key] = fx.text(raw, key, MAX_TEXT)
    tags = []
    for tag in fx.items(raw, "tags", MAX_TAGS):
        if isinstance(tag, str):
            if len(tag) > MAX_TITLE:
                fx.notes.add("truncated")
            tags.append(tag[:MAX_TITLE])
        else:
            fx.notes.add("unusable")
    entry["tags"] = tags
    bullets = []
    for item in fx.items(raw, "bullets", MAX_BULLETS):
        if isinstance(item, str):  # a bare string is a bullet without an id
            item = {"text": item}
        if not isinstance(item, dict):
            fx.notes.add("unusable")
            continue
        fx.unknown(item, BULLET_KEYS)
        bullets.append({"id": fx.ident(item.get("id")), "text": fx.text(item, "text", MAX_TEXT)})
    entry["bullets"] = bullets
    return entry


# ---------------------------------------------------------------------------
# Either kind of document: a résumé (this module) or a cover letter (letter_content.py)

DOCUMENT_KINDS = ("resume", "letter")


def validate_kind(value: Any, kind: str) -> List[str]:
    """``validate`` for a document of ``kind`` ("resume" or "letter")."""
    if kind == "letter":
        from . import letter_content  # imports this module: loaded on first use

        return letter_content.validate(value)
    return validate(value)


def repair_kind(value: Any, kind: str) -> Tuple[Dict[str, Any], List[str]]:
    """``repair`` for a document of ``kind`` ("resume" or "letter")."""
    if kind == "letter":
        from . import letter_content

        return letter_content.repair(value)
    return repair(value)
