"""Ask the AI to tidy an imported document's structure (and, if asked, to recreate its layout).

The request carries the extracted lines with their numbers (contact details withheld with the
same placeholders as tailoring). The answer only assigns line numbers to parts of a résumé or
a letter: it never carries text. The document is then built from the user's own lines
(import_parse.build_resume / build_letter), so the AI cannot invent or change a fact. A line
number the answer leaves out goes to "To sort"; an unknown one or one given twice is reported
and ignored. The words of the file are compared with the words of the result, as for the
local parser.

``recreate the layout`` adds a choice among what the app can draw: the template (Classic or
Modern) and the fonts and sizes of the typography allow-list. Anything else is dropped.
"""
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import content as model
from . import import_parse, letter_content, tailoring

TASK = "import_structure"
LAYOUT_TASK = "import_layout"
TASKS = (TASK, LAYOUT_TASK)
PROMPT_VERSION = "import-1"
TEMPLATES = ("classic", "modern")
# The model asked for in Connected mode when the layout is recreated: the most capable one the
# user's `claude` program offers (ai/service.py falls back to its default when it is refused).
LAYOUT_MODEL = "opus"

_LINE_INT = {"type": "integer"}
_LINES = {"type": "array", "maxItems": 3000, "items": _LINE_INT}

_RESUME_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "name": _LINE_INT,
        "headline": _LINES,
        "contacts": _LINES,
        "sections": {
            "type": "array",
            "maxItems": model.MAX_SECTIONS,
            "items": {
                "type": "object",
                "required": ["type", "entries"],
                "additionalProperties": False,
                "properties": {
                    "type": {"type": "string", "enum": list(model.SECTION_TYPES)},
                    "title": _LINE_INT,
                    "entries": {
                        "type": "array",
                        "maxItems": 200,
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {
                                "head": _LINES,
                                "text": _LINES,
                                "bullets": {"type": "array", "maxItems": 200, "items": _LINES},
                                "tags": _LINES,
                            },
                        },
                    },
                },
            },
        },
    },
}

_LETTER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "sender": _LINES,
        "recipient": _LINES,
        "place_date": _LINES,
        "subject": _LINES,
        "greeting": _LINES,
        "paragraphs": {"type": "array", "maxItems": 200, "items": _LINES},
        "closing": _LINES,
        "signature": _LINES,
    },
}

ANSWER_SCHEMA = {
    "type": "object",
    "required": ["kind", "language"],
    "additionalProperties": False,
    "properties": {
        "kind": {"type": "string", "enum": ["resume", "letter"]},
        "language": {"type": "string", "enum": list(model.LANGUAGES)},
        "resume": _RESUME_SCHEMA,
        "letter": _LETTER_SCHEMA,
    },
}

_FONT = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "family": {"type": "string", "enum": list(model.FONT_FAMILIES)},
        "size": {"type": "number"},
        "weight": {"type": "integer", "enum": list(model.FONT_WEIGHTS)},
    },
}
_PARTS = sorted(set(model.FONT_PARTS) | set(letter_content.FONT_PARTS))
LAYOUT_SCHEMA = copy.deepcopy(ANSWER_SCHEMA)
LAYOUT_SCHEMA["required"] = ["kind", "language", "layout"]
LAYOUT_SCHEMA["properties"]["layout"] = {
    "type": "object",
    "required": ["template"],
    "additionalProperties": False,
    "properties": {
        "template": {"type": "string", "enum": list(TEMPLATES)},
        "fonts": {"type": "object", "additionalProperties": False, "properties": {p: _FONT for p in _PARTS}},
    },
}

UNTRUSTED_FIELDS = ("lines",)
SENT_LABELS = {
    "kind": "import.sent.kind",
    "language": "import.sent.language",
    "file_type": "import.sent.file_type",
    "line_count": "import.sent.line_count",
    "lines": "import.sent.lines",
}

INSTRUCTIONS = """You sort the lines of a person's own résumé or cover letter, read from a file, into the parts of a document. "lines" holds the file's text, one numbered line per row: "<number>| <hints> <text>". The hints say how the line looked in the file: [h1]..[h9] a heading style, [title] the title style, [bold], [italic], [list] a bullet, [12pt] the size, [right] or [center] the alignment, [p2] the page, [header] or [footer] the page header or footer, [box] a text box, [table] a table cell. Contact details are hidden behind placeholders such as [EMAIL], [PHONE], [ADDRESS] or [LINK 1].

Rules:
- Answer with line numbers only. Never write, correct, translate or shorten any text: the app builds the document from the lines themselves.
- Use each line number at most once. A line that fits nowhere: leave it out (the app puts it in a "To sort" section for the person).
- Keep the order of the file unless the file's reading order is clearly broken (two columns read across).
- "kind": "resume" or "letter". "language": "en" or "fr", the document's language.

For a résumé, fill "resume":
- "name": the person's name line. "headline": the line(s) under the name that say what the person does. "contacts": every line of contact details (email, phone, address, city, links).
- "sections": in reading order. Each has "type" (summary, experience, education, projects, skills, languages, certificates, achievements, interests, references, custom), "title" (the line of the section's title; leave it out when there is none) and "entries".
- An entry: "head" = its heading lines (job title, employer, place, dates; the app splits them itself), "text" = its paragraph lines, "bullets" = a list of bullets, each a list of the lines it spans (a bullet wrapped over two lines is [12, 13]), "tags" = lines that list skills or keywords.
- Skills and interests: one entry per line or group; languages: one entry per language line (in "head").

For a letter, fill "letter": "sender" (the writer's name first, then their address and contacts), "recipient", "place_date", "subject", "greeting", "paragraphs" (a list of paragraphs, each a list of its lines), "closing", "signature"."""

LAYOUT_INSTRUCTIONS = INSTRUCTIONS + """

Also recreate the layout, as closely as the app can draw it, in "layout":
- If the original file is attached to this conversation, look at it; otherwise judge from the hints.
- "template": "classic" (one column, centred or left header) or "modern" (a tinted side column with contacts, skills, languages and interests).
- "fonts" (optional): for each part that clearly differs from a plain document, a "family" among %s, a "size" in points (in steps of 0.5) and a "weight" (400, 500 or 700). Résumé parts and their sizes: %s. Letter parts: %s.
- Put the sections in the order the file shows them.""" % (
    ", ".join(model.FONT_FAMILIES),
    ", ".join("%s %g to %g" % (p, lo, hi) for p, (lo, hi) in model.FONT_PARTS.items()),
    ", ".join("%s %g to %g" % (p, lo, hi) for p, (lo, hi) in letter_content.FONT_PARTS.items()),
)


_ROLE_IDS = re.compile(r"\.[A-Za-z0-9_-]{1,32}\.(?=(?:title|entries|bullets|text|label|organisation|place|start|end|tags|link)\b)")


class ImportAnswerError(Exception):
    def __init__(self, errors: List[str]) -> None:
        super().__init__("; ".join(errors))
        self.code = "bad_answer"
        self.errors = errors


# ---------------------------------------------------------------------------
# The request


def _hints(line: Dict[str, Any]) -> str:
    out = []
    heading = line.get("heading")
    if heading == 0:
        out.append("[title]")
    elif heading:
        out.append("[h%d]" % heading)
    if line.get("bold"):
        out.append("[bold]")
    if line.get("italic"):
        out.append("[italic]")
    if line.get("list"):
        out.append("[list]")
    if line.get("size"):
        out.append("[%gpt]" % line["size"])
    if line.get("align") in ("right", "center"):
        out.append("[%s]" % line["align"])
    if (line.get("page") or 1) > 1:
        out.append("[p%d]" % line["page"])
    source = line.get("source")
    if source in ("header", "footer", "table"):
        out.append("[%s]" % source)
    elif source == "textbox":
        out.append("[box]")
    return " ".join(out)


def _local_contacts(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    content = result["content"]
    if result["kind"] == "letter":
        return list(content["sender"]["contacts"])
    return list(content["header"]["contacts"])


_URL = re.compile(r"(?<![\w@])(?:https?://|www\.)[^\s<>()\[\]]+", re.IGNORECASE)
# A bare domain ("linkedin.com/in/x", "camille.dev"): lower-case labels and a usual ending;
# "Node.js" or "ASP.NET" are no address.
_TLDS = ("com", "fr", "org", "net", "io", "co", "uk", "de", "ch", "be", "lu", "eu", "me", "dev", "app", "ai",
         "info", "biz", "us", "ca", "es", "it", "nl", "pt", "pl", "se", "no", "dk", "fi", "at", "ie", "cn",
         "jp", "in", "au", "nz", "sg", "hk", "br", "mx", "xyz", "tech", "site", "online", "page", "pro")
_DOMAIN = re.compile(r"(?<![\w@./-])(?:[a-z0-9][a-z0-9-]*\.)+(?:%s)(?:/[^\s<>()\[\]]*)?(?![\w@-])" % "|".join(_TLDS))
_POSTCODE_LINE = 100  # an address is a short line


def _address_like(text: str) -> bool:
    """A line that reads as an address (the résumé tailoring's rules): a street with a number
    ("12 rue des Lilas", "4 Chemin du Moulin"), or a postcode beside a place ("75011 Paris",
    "London SW1A 1AA"); years and plain figures are not postcodes."""
    if len(text) > _POSTCODE_LINE:
        return False
    if tailoring._street_like(text) and any(c.isdigit() for c in text):
        return True
    if tailoring._UK_POSTCODE.search(text):
        return True
    for match in re.finditer(r"(?<![\d,.])\d{4,5}(?![\d,.%])\s+[^\W\d_][\w\-' ]{1,40}", text):
        run = match.group(0).split()[0]
        if not (len(run) == 4 and run[:2] in ("19", "20")):
            return True
    return False


def _addresses_in(text: str) -> List[str]:
    """The address pieces of a line: after a colon ("Address: 4 Chemin du Moulin 69002 Lyon")
    or the whole line."""
    out = []
    for piece in re.split(r"\s*[|•·;]\s*|:\s+", text):
        if piece.strip() and _address_like(piece):
            out.append(piece.strip())
    return out


def withholder(extracted: Dict[str, Any], local: Dict[str, Any]) -> "tailoring._Withholder":
    """The contact details of the file, found two ways: the contacts the local parser read, and
    patterns on every line (email addresses, phone numbers, web addresses and bare domains,
    addresses and postcodes). Each gets a placeholder; the document is always built from the
    file's own lines, so nothing has to be restored in it."""
    texts = [line["text"] for line in extracted["lines"]]
    holder = {"header": {"contacts": _local_contacts(local)}, "lines": texts}
    w = tailoring._Withholder.for_content(holder, tailoring.placeholder_literals(texts))
    places: List[str] = []
    for text in texts:
        for match in _URL.finditer(text):
            w.register(match.group(0).rstrip(".,;:!?"), "LINK")
        for match in _DOMAIN.finditer(text):
            w.register(match.group(0).rstrip(".,;:!?"), "LINK")
        pieces = import_parse.contact_pieces(text) or []
        single = import_parse.contact_type(text)
        for kind, label, url in pieces + ([single] if single else []):
            if kind == "email":
                w.register(label, "EMAIL")
            elif kind == "phone":
                w.register(label, "PHONE")
            elif kind not in ("city", "other") or url:
                for value in (label, url):
                    if value and any(mark in value for mark in "./@"):
                        w.register(value, "LINK")
        places.extend(_addresses_in(text))
    w._add_addresses(places)
    for text in texts:
        w.scan(text)
    return w


def build_payload(
    extracted: Dict[str, Any], local: Dict[str, Any], kind: str, language: str
) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """The request's data (contact details replaced by placeholders) and the placeholder
    mapping (placeholder -> original). See ``withholder``."""
    lines = extracted["lines"]
    w = withholder(extracted, local)
    rows = []
    for line in lines:
        hints = _hints(line)
        text = w.apply(line["text"])
        rows.append("%d| %s%s" % (line["n"], hints + " " if hints else "", text.replace("\n", " ")))
    payload = {
        "kind": kind,
        "language": language,
        "file_type": extracted.get("file_type", ""),
        "line_count": len(lines),
        "lines": "\n".join(rows),
    }
    sent = payload["lines"]
    return payload, {p: o for p, o in w.mapping.items() if p in sent}  # only what was replaced


def withheld_summary(mapping: Dict[str, str]) -> List[Dict[str, str]]:
    """What stays on this Mac, for the "what is sent" sheet: each placeholder and what it stands
    for (shown only here, never sent)."""
    return [{"placeholder": p, "original": o} for p, o in sorted(mapping.items())]


def sent_text(payload: Dict[str, Any]) -> str:
    return str(payload.get("lines", ""))


# ---------------------------------------------------------------------------
# The answer


class _Numbers:
    """Takes each line number once: unknown and repeated numbers are reported and left out."""

    def __init__(self, total: Sequence[int]) -> None:
        self.valid = set(total)
        self.seen: set = set()
        self.unknown: List[Any] = []
        self.duplicates: List[int] = []

    def take(self, value: Any) -> Optional[int]:
        number = value if isinstance(value, int) and not isinstance(value, bool) else None
        if isinstance(value, float) and value.is_integer():
            number = int(value)
        if number is None or number not in self.valid:
            self.unknown.append(value)
            return None
        if number in self.seen:
            self.duplicates.append(number)
            return None
        self.seen.add(number)
        return number

    def many(self, values: Any) -> List[int]:
        out = []
        for value in values if isinstance(values, list) else []:
            number = self.take(value)
            if number is not None:
                out.append(number)
        return out


def _resume_roles(answer: Dict[str, Any], numbers: _Numbers) -> Dict[str, Any]:
    raw = answer.get("resume") if isinstance(answer.get("resume"), dict) else {}
    roles: Dict[str, Any] = {
        "name": numbers.take(raw["name"]) if "name" in raw else None,
        "headline": numbers.many(raw.get("headline")),
        "contacts": numbers.many(raw.get("contacts")),
        "contact_titles": [],
        "sections": [],
    }
    for section in raw.get("sections", []) if isinstance(raw.get("sections"), list) else []:
        if not isinstance(section, dict):
            continue
        out = {
            "type": section.get("type"),
            "title": numbers.take(section["title"]) if "title" in section else None,
            "entries": [],
        }
        for entry in section.get("entries", []) if isinstance(section.get("entries"), list) else []:
            if not isinstance(entry, dict):
                continue
            out["entries"].append({
                "head": numbers.many(entry.get("head")),
                "text": numbers.many(entry.get("text")),
                "bullets": [b for b in (numbers.many(v) for v in entry.get("bullets", []) if isinstance(v, list)) if b],
                "tags": numbers.many(entry.get("tags")),
            })
        roles["sections"].append(out)
    return roles


def _letter_roles(answer: Dict[str, Any], numbers: _Numbers) -> Dict[str, Any]:
    raw = answer.get("letter") if isinstance(answer.get("letter"), dict) else {}
    roles: Dict[str, Any] = {}
    for key in ("sender", "recipient", "place_date", "subject", "greeting", "closing", "signature"):
        roles[key] = numbers.many(raw.get(key))
    roles["paragraphs"] = [
        p for p in (numbers.many(v) for v in raw.get("paragraphs", []) if isinstance(v, list)) if p
    ]
    return roles


def _layout(answer: Dict[str, Any], kind: str) -> Tuple[Optional[str], Optional[Dict[str, Any]], List[str]]:
    """The template and fonts the answer chose that the app can draw, and what was dropped."""
    raw = answer.get("layout")
    if not isinstance(raw, dict):
        return None, None, []
    template = raw.get("template") if raw.get("template") in TEMPLATES else None
    parts = letter_content.FONT_PARTS if kind == "letter" else model.FONT_PARTS
    fonts: Dict[str, Any] = {}
    dropped: List[str] = []
    for part, setting in (raw.get("fonts") or {}).items() if isinstance(raw.get("fonts"), dict) else []:
        if part not in parts or not isinstance(setting, dict):
            dropped.append(str(part))
            continue
        bad = {key for key, _ in model._font_problems(part, setting, parts)}
        kept = {k: v for k, v in setting.items() if k not in bad}
        dropped.extend("%s.%s" % (part, k) for k in sorted(bad))
        if kept:
            fonts[part] = kept
    return template, ({"fonts": fonts} if fonts else None), dropped


def apply_answer(
    extracted: Dict[str, Any], answer: Any, language: Optional[str] = None, wrapped: bool = False
) -> Dict[str, Any]:
    """The document built from the AI's assignment of lines (see the module docstring), with
    ``"ai"``: {"kind", "unknown", "duplicates", "left_out", "template", "fonts", "dropped_fonts"}.
    Raises ``ImportAnswerError`` when the answer has nothing usable."""
    if not isinstance(answer, dict) or answer.get("kind") not in ("resume", "letter"):
        raise ImportAnswerError(["kind: must be \"resume\" or \"letter\""])
    kind = answer["kind"]
    lang = answer.get("language") if answer.get("language") in model.LANGUAGES else (language or "en")
    lines = extracted["lines"]
    numbers = _Numbers([line["n"] for line in lines])
    if kind == "letter":
        if not isinstance(answer.get("letter"), dict):
            raise ImportAnswerError(["letter: is required when kind is \"letter\""])
        roles = _letter_roles(answer, numbers)
        result = import_parse.build_letter(lines, lang, roles, wrapped=wrapped)
    else:
        if not isinstance(answer.get("resume"), dict):
            raise ImportAnswerError(["resume: is required when kind is \"resume\""])
        roles = _resume_roles(answer, numbers)
        result = import_parse.build_resume(lines, lang, roles, wrapped=wrapped)
    if not numbers.seen:
        raise ImportAnswerError(["The answer gives no line number of this file."])
    template, style, dropped_fonts = _layout(answer, kind)
    if style is not None:
        result["content"]["style"] = style
        result["content"], notes = model.repair_kind(result["content"], kind)
        result["notes"] = list(result["notes"]) + notes
    left_out = [line["n"] for line in lines if line["n"] not in numbers.seen]
    result["ai"] = {
        "kind": kind,
        "unknown": [str(v)[:20] for v in numbers.unknown][:50],
        "duplicates": sorted(set(numbers.duplicates))[:50],
        "left_out": left_out,
        "template": template,
        "fonts": sorted((style or {}).get("fonts", {})),
        "dropped_fonts": dropped_fonts[:50],
    }
    return result


def changes(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    """What the AI's version changed against the local one, for the review screen."""

    def sections(result: Dict[str, Any]) -> int:
        return len(result["content"].get("sections", [])) if result["kind"] == "resume" else 0

    def entries(result: Dict[str, Any]) -> int:
        if result["kind"] != "resume":
            return len(result["content"].get("paragraphs", []))
        return sum(len(s["entries"]) for s in result["content"]["sections"])

    def role(paths: Any) -> Tuple[str, ...]:
        return tuple(sorted(_ROLE_IDS.sub(".", p) for p in paths or []))

    moved = sum(
        1 for n, paths in after["placement"].items() if role(before["placement"].get(n)) != role(paths)
    )
    return {
        "kind_changed": before["kind"] != after["kind"],
        "sections": [sections(before), sections(after)],
        "entries": [entries(before), entries(after)],
        "to_sort": [len(before["to_sort"]), len(after["to_sort"])],
        "lines_moved": moved,
    }
