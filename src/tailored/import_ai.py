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


# ---------------------------------------------------------------------------
# What is withheld from the AI request. The rules are kept together here (they may later join
# tailoring's): the local contacts and email addresses and phone numbers (tailoring's
# _Withholder), web addresses, streets and postcodes.

_URL = re.compile(r"(?<![\w@])(?:https?://|www\.)[^\s<>()\[\]]+", re.IGNORECASE)
_TLDS = ("com", "fr", "org", "net", "io", "co", "uk", "de", "ch", "be", "lu", "eu", "me", "dev", "app", "ai",
         "info", "biz", "us", "ca", "es", "it", "nl", "pt", "pl", "se", "no", "dk", "fi", "at", "ie", "cn",
         "jp", "in", "au", "nz", "sg", "hk", "br", "mx", "xyz", "tech", "site", "online", "page", "pro")
_LABELS = r"(?:[A-Za-z0-9][A-Za-z0-9-]*\.)+"
_TLD = r"(?:%s)" % "|".join(_TLDS)
_END = r"(?![\w@-])"
# A bare domain is withheld when it is written in lower case ("camille.dev"), when a path
# follows ("GitHub.com/cdurand42"), or when it is a known profile host ("LinkedIn.com").
# "Node.js", "Vue.js" or "ASP.NET" are not web addresses and are sent.
_DOMAIN_LOWER = re.compile(r"(?<![\w@./-])(?:[a-z0-9][a-z0-9-]*\.)+%s(?:/[^\s<>()\[\]]*)?%s" % (_TLD, _END))
_DOMAIN_PATH = re.compile(r"(?<![\w@./-])%s%s/[^\s<>()\[\]]*" % (_LABELS, _TLD), re.IGNORECASE)
_HOSTS = ("linkedin", "github", "gitlab", "bitbucket", "behance", "dribbble", "medium", "twitter", "x", "instagram",
          "facebook", "youtube", "vimeo", "tiktok", "stackoverflow", "kaggle", "substack", "malt", "xing", "viadeo")
_DOMAIN_HOST = re.compile(r"(?<![\w@./-])(?:[A-Za-z0-9-]+\.)?(?:%s)\.%s(?![\w@/-])" % ("|".join(_HOSTS), _TLD), re.IGNORECASE)  # with a path: _DOMAIN_PATH
_NOT_DOMAINS = {"asp.net", "vb.net", "ado.net"}
# A postcode: 4 or 5 digits (a year 1900 to 2099 is not one), or a UK postcode.
_POSTCODE = re.compile(r"(?<![\w.,/-])\d{4,5}(?![\w.,%/-])")
_PLACE_WORD = re.compile(r"^(?:[A-ZÀ-Ý][a-zà-ÿ'’-]+(?:-[A-ZÀ-Ýa-zà-ÿ'’-]+)*|de|du|des|la|le|les|sur|en|am|im|upon|on)$")


def _year(token: str) -> bool:
    return len(token) == 4 and token[:2] in ("19", "20")


def _postcode_shape(segment: str, match: "re.Match[str]") -> bool:
    """A postcode beside a place name only, at the start or the end of the segment: "75011 Paris",
    "Paris 75011", "1003 Lausanne". "Team of 1200 people in Lyon" or "ISO 9001" are not."""
    before, after = segment[: match.start()].strip(), segment[match.end():].strip()
    if before and after:
        return False
    place = (before or after).split()
    return 1 <= len(place) <= 4 and any(c.islower() for c in place[0]) and all(_PLACE_WORD.match(w) for w in place)


def _street(segment: str) -> str:
    """The street of a segment that names one with a number ("4 Chemin du Moulin 69002 Lyon" gives
    "4 Chemin du Moulin"), or ""."""
    if not (tailoring._street_like(segment) and any(c.isdigit() for c in segment)):
        return ""
    street = re.split(r"\s+(?=\d{4,5}(?:\s|$))", segment.strip())[0]
    # It starts with its house number ("12 rue des Lilas", "221B Baker Street").
    return street if re.match(r"^\d+\s*(?:bis|ter|[A-Za-z])?\b", street) and tailoring._street_like(street) else ""


def address_pieces(text: str, in_contact_zone: bool) -> Tuple[List[str], List[Tuple[int, int]]]:
    """(streets, postcode spans) to withhold in one line. A street is a segment that names a street
    with a house number. A 4- or 5-digit number is a postcode only in the contact zone (the top of
    a résumé, a letter's sender and recipient), in a segment that names a street, or beside a
    place name alone ("75011 Paris", "Paris 75011"); a UK postcode is always one. Nothing else
    of the line is withheld."""
    streets: List[str] = []
    spans: List[Tuple[int, int]] = []
    # Digits of a phone number, an email address or a web address are never a postcode.
    taken = [m.span() for m in tailoring._PHONE_RE.finditer(text)]
    taken += [m.span() for m in tailoring._EMAIL_RE.finditer(text)]
    taken += [m.span() for pattern in (_URL, _DOMAIN_PATH, _DOMAIN_HOST, _DOMAIN_LOWER) for m in pattern.finditer(text)]
    offset = 0
    for piece in re.split(r"(\s*[|•·;]\s*|:\s+)", text):
        start = text.find(piece, offset) if piece else offset
        offset = start + len(piece)
        if not piece.strip() or re.fullmatch(r"\s*[|•·;]\s*|:\s+", piece):
            continue
        found = import_parse.contact_type(piece.strip())
        if found and found[0] not in ("city", "other"):
            continue  # a phone number, an email or a link
        segments = piece.split(",")
        named = [_street(segment) for segment in segments]
        streets.extend(street for street in named if street)
        seg_at = start
        for segment in segments:
            for match in _POSTCODE.finditer(segment):
                if _year(match.group(0)):
                    continue
                if in_contact_zone or any(named) or _postcode_shape(segment, match):
                    spans.append((seg_at + match.start(), seg_at + match.end()))
            for match in tailoring._UK_POSTCODE.finditer(segment):
                spans.append((seg_at + match.start(), seg_at + match.end()))
            seg_at += len(segment) + 1
    spans = [(a, b) for a, b in set(spans) if not any(x <= a and b <= y for x, y in taken)]
    return streets, sorted(spans)


def _domains(text: str) -> List[str]:
    out = []
    for pattern in (_URL, _DOMAIN_PATH, _DOMAIN_HOST, _DOMAIN_LOWER):
        for match in pattern.finditer(text):
            found = match.group(0).rstrip(".,;:!?")
            if found.lower() not in _NOT_DOMAINS:
                out.append(found)
    return out


def contact_zone(extracted: Dict[str, Any], local: Dict[str, Any]) -> set:
    """The lines of the contact zone: a résumé's top (before its first section title, and the
    header's lines), a letter's sender and recipient (and the lines above the greeting)."""
    order = [line["n"] for line in extracted["lines"]]
    placement = local.get("placement", {})
    paths = {n: placement.get(str(n), []) for n in order}
    if local.get("kind") == "letter":
        zone = {n for n in order if any(p.startswith(("sender.", "recipient.")) for p in paths[n])}
        greeting = next((i for i, n in enumerate(order) if "greeting" in paths[n]), None)
        return zone | (set(order[:greeting]) if greeting is not None else set())
    zone = {n for n in order if any(p.startswith("header.") for p in paths[n])}
    first = next((i for i, n in enumerate(order) if any(re.match(r"^sections\.[^.]+\.title$", p) for p in paths[n])),
                 len(order))
    return zone | set(order[:first])


class _Held:
    """The withholder and the postcodes withheld where they stand (a 4-digit postcode would
    otherwise be replaced in every line that holds the same number)."""

    def __init__(self, w: "tailoring._Withholder") -> None:
        self.w = w
        self.mapping = w.mapping
        self._spans: Dict[int, List[Tuple[int, int]]] = {}
        self._names: Dict[str, str] = {}

    def postcode(self, n: int, spans: List[Tuple[int, int]]) -> None:
        self._spans[n] = spans

    def _name(self, original: str) -> str:
        if original not in self._names:
            key = "\0postcode %d %s" % (len(self._names), original)  # named by the withholder, then unhooked
            self.w.register(key, "ADDRESS")
            placeholder = self.w._by_original.pop(key)
            self.w.mapping[placeholder] = original
            self._names[original] = placeholder
        return self._names[original]

    def apply(self, n: int, text: str) -> str:
        for a, b in reversed(self._spans.get(n, [])):
            text = text[:a] + self._name(text[a:b]) + text[b:]
        return self.w.apply(text)


def withholder(extracted: Dict[str, Any], local: Dict[str, Any]) -> _Held:
    """The contact details of the file, found two ways: the contacts the local parser read
    (tailoring's rules), and patterns on every line: email addresses, phone numbers, web
    addresses, streets with a house number and postcodes (see ``address_pieces``). Each gets a
    placeholder; the document is always built from the file's own lines, so nothing has to be
    restored in it."""
    lines = extracted["lines"]
    texts = [line["text"] for line in lines]
    holder = {"header": {"contacts": _local_contacts(local)}, "lines": texts}
    w = tailoring._Withholder.for_content(holder, tailoring.placeholder_literals(texts))
    held = _Held(w)
    zone = contact_zone(extracted, local)
    for line in lines:
        text = line["text"]
        for found in _domains(text):
            w.register(found, "LINK")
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
        streets, spans = address_pieces(text, line["n"] in zone)
        for street in streets:
            w.register(street, "ADDRESS")
        held.postcode(line["n"], spans)
    for text in texts:
        w.scan(text)
    return held


def build_payload(
    extracted: Dict[str, Any], local: Dict[str, Any], kind: str, language: str
) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """The request's data (contact details replaced by placeholders) and the placeholder
    mapping (placeholder -> original). See ``withholder``."""
    lines = extracted["lines"]
    held = withholder(extracted, local)
    rows = []
    for line in lines:
        hints = _hints(line)
        text = held.apply(line["n"], line["text"])
        rows.append("%d| %s%s" % (line["n"], hints + " " if hints else "", text.replace("\n", " ")))
    payload = {
        "kind": kind,
        "language": language,
        "file_type": extracted.get("file_type", ""),
        "line_count": len(lines),
        "lines": "\n".join(rows),
    }
    sent = payload["lines"]
    return payload, {p: o for p, o in held.mapping.items() if p in sent}  # only what was replaced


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
