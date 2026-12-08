"""Ask the AI to tidy an imported document's structure (and, if asked, to recreate its layout).

The request carries the extracted lines with their numbers (contact details withheld with the
same placeholders as tailoring). The answer only assigns line numbers to parts of a résumé or
a letter: it never carries text. The document is then built from the user's own lines
(import_parse.build_resume / build_letter), so the AI cannot invent or change a fact. A line
number the answer leaves out goes to "To sort"; an unknown one or one given twice is reported
and ignored. The words of the file are compared with the words of the result, as for the
local parser.

``recreate the layout`` adds a choice among what the app can draw: a built-in template and the fonts and sizes of the typography allow-list. Anything else is dropped.
"""
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import content as model
from . import import_parse, letter_content, withholding  # the withholding rules shared with tailoring
from .doc_templates import TEMPLATE_DESCRIPTIONS, TEMPLATES

TASK = "import_structure"
LAYOUT_TASK = "import_layout"
TASKS = (TASK, LAYOUT_TASK)
PROMPT_VERSION = "import-1"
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
- "template": choose from %s.
- "fonts" (optional): for each part that clearly differs from a plain document, a "family" among %s, a "size" in points (in steps of 0.5) and a "weight" (400, 500 or 700). Résumé parts and their sizes: %s. Letter parts: %s.
- Put the sections in the order the file shows them.""" % (
    ", ".join('"%s" (%s)' % item for item in TEMPLATE_DESCRIPTIONS.items()),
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
    """The emails, phone numbers and links the parser read in the header (a letter's sender).
    Its places and "other" details are left to the rules on each line (an "other" detail may
    be "10000 hours of flight")."""
    content = result["content"]
    contacts = content["sender"]["contacts"] if result["kind"] == "letter" else content["header"]["contacts"]
    return [c for c in contacts if c.get("type") not in ("other", "city")]


# ---------------------------------------------------------------------------
# What is withheld from the AI request. The rules are kept together here (they may later join
# withholding.py's): the local contacts and email addresses and phone numbers (withholding's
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
_NOT_DOMAINS = {"asp.net", "vb.net", "ado.net", "ext.net", "socket.io"}  # tech names, sent
# Any bare domain, whatever its case ("Camille-Durand.fr"): withheld in the contact zone and in
# a letter only (labels of 2 characters or more, so "e.g" or "U.S" never match).
_DOMAIN_ANY = re.compile(r"(?<![\w@./-])(?:[A-Za-z0-9][A-Za-z0-9-]+\.)+%s(?![\w@/-])" % _TLD, re.IGNORECASE)

# Bare years are excluded below. A Dutch postcode can start with one, so recognise its
# two letters first and keep the common prose phrase "AB Testing" out of that branch.
_POSTCODE = re.compile(
    r"(?<![\w.,/-])(?:[A-Z]{1,2}-)?"
    r"(?:\d{5}-\d{4}|(?P<dutch>\d{4} ?(?!AB\s+(?i:testing)\b)[A-Z]{2})(?=\s+(?:[A-ZÀ-Ý]|['’]s-)|\s*$)"
    r"|\d{4,5})(?![\w.,%/-])")
_ZIP4 = re.compile(r"^\d{5}-\d{4}$")
_DUTCH_PROSE_CODES = frozenset("AG AI BI BV EU FC HR IT NL QA SA UK US".split())
# Words that follow a year and two capitals in a résumé ("2023 PR Campaign", "2022 PR Manager")
# and are no town: the two capitals are then not the letters of a Dutch postcode.
_NOT_TOWN_WORDS = frozenset("""
    account accounts agency analyst assistant award awards brief budget campaign campaigns
    consultant coordinator department director event events executive firm intern internship
    launch lead leader management manager officer plan programme program project projects report
    role specialist strategy team work workshop
""".split())
# A postscript after the closing ("P.S.", "PS:", "P.-S."): the letter's text again, not its
# signature block.
# "PS" alone must be followed by punctuation or a lower-case word: "PS Media Group" is a name.
_POSTSCRIPT = re.compile(r"^\s*(?:P\.\s*-?\s*S\b\.?|PS\s*[:.,\-–]|PS\s+(?=[a-zà-ÿ]))")
_DUTCH_TOWNS = frozenset({
    "alkmaar", "almere", "amersfoort", "amsterdam", "apeldoorn", "arnhem", "assen", "breda",
    "delft", "den bosch", "den haag", "deventer", "dordrecht", "eindhoven", "enschede", "gouda",
    "groningen", "haarlem", "heerlen", "hilversum", "leeuwarden", "leiden", "lelystad", "maastricht",
    "middelburg", "nijmegen", "rotterdam", "sittard", "the hague", "tilburg", "utrecht", "venlo",
    "zaandam", "zoetermeer", "zwolle",
    # Towns in the 19xx and 20xx postcode districts of Noord-Holland.
    "akersloot", "bentveld", "beverwijk", "bloemendaal", "castricum", "driehuis", "driehuis nh",
    "egmond", "egmond aan den hoef", "egmond aan zee", "egmond-binnen", "haarlemmerliede", "heemskerk",
    "heemstede", "ijmuiden", "limmen", "overveen", "santpoort", "santpoort-noord", "santpoort-zuid",
    "spaarndam", "spaarndam-west", "uitgeest", "velsen", "velsen-noord", "velsen-zuid", "velserbroek",
    "wijk aan zee", "zandvoort",
})
_PLACE_WORD = re.compile(
    r"^(?:['’]s-)?(?:(?:IJ|[A-ZÀ-Ý])[a-zà-ÿ'’]+(?:-[A-ZÀ-Ýa-zà-ÿ'’-]+)*"
    r"|de|du|des|la|le|les|sur|en|am|im|upon|on|aan|den)$")
_CAPS_WORD = re.compile(r"^[A-ZÀ-Ý][A-ZÀ-Ý'’-]*$")
_US_STATES = set(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK "
    "OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split())
_ROW_SPLIT = re.compile(r"\s*[|•·;,]\s*|:\s+")
_ZONE_LINES = 8  # maximum number of lines in the fallback zone at the top
_ZONE_END = re.compile(r"^sections\.[^.]+\.(?:title$|entries\.[^.]+\.(?:bullets\.|dates))")


def _year(token: str) -> bool:
    return len(token) == 4 and token[:2] in ("19", "20")


def _place(words: List[str]) -> bool:
    """A town name: 1 to 4 words, "Paris", "Saint-Étienne", "Aix en Provence"."""
    return 1 <= len(words) <= 4 and any(c.islower() for c in words[0]) and all(_PLACE_WORD.match(w) for w in words)


def _caps_town(words: List[str]) -> bool:
    """A town in capitals, as French addresses write it ("PARIS", "AIX-EN-PROVENCE"): 1 to 4
    words, the first of 4 letters or more ("EUR", "ISO" or "USD" are not towns)."""
    return 1 <= len(words) <= 4 and all(_CAPS_WORD.match(w) for w in words) and len(words[0].replace("-", "")) >= 4


def _postcode_shape(segment: str, match: "re.Match[str]") -> bool:
    """A postcode beside a town and nothing else, outside the contact zone: "75011 Paris",
    "Paris 75011", "75011 PARIS", "CH-1003 Lausanne", "1012 AB Amsterdam", "CA 94105", "San
    Francisco CA 94105-1234", or a ZIP+4 alone. "Managed 15000 customers", "ISO 9001", "Top 1000
    Paris" or "Lyon 2024" are not."""
    token = match.group(0)
    digits = token.split("-", 1)[1] if re.match(r"^[A-Z]{1,2}-", token) else token
    if _ZIP4.match(digits):
        return True
    before, after = segment[: match.start()].split(), segment[match.end():].split()
    if before and after:
        return False
    if after:
        return _place(after) or _caps_town(after)
    if before and before[-1] in _US_STATES and re.match(r"^\d{5}$", digits):
        return not before[:-1] or _place(before[:-1])
    return bool(before) and _place(before)


def _zone_sign(text: str, segment: str, match: "re.Match[str]", has_contact: bool) -> bool:
    """In the contact zone, a 4- or 5-digit number is a postcode only with another sign of an
    address on its line: a town beside it ("Lausanne 1003", "1003 LAUSANNE"), a street word, an
    email, a phone or a web address, or the number alone in one cell of a row ("Lyon, 69002",
    "69002 | Lyon"). "10000 hours of flight" or "Managed 15000 customers" are not."""
    if has_contact or withholding.import_street_like(text) or _postcode_shape(segment, match):
        return True
    cells = [c for c in _ROW_SPLIT.split(text) if c.strip()]
    return len(cells) >= 2 and segment.strip() == match.group(0)


def _street(segment: str) -> str:
    """Outside the contact zone: the street of a segment that starts with its house number ("4
    Chemin du Moulin 69002 Lyon" gives "4 Chemin du Moulin", "221B Baker Street"), or ""."""
    if not (withholding.import_street_like(segment) and any(c.isdigit() for c in segment)):
        return ""
    street = re.split(r"\s+(?=(?:[A-Z]{1,2}-)?\d{4,5}(?:\s|$))", segment.strip())[0]
    return street if re.match(r"^\d+\s*(?:bis|ter|[A-Za-z])?\b", street) and withholding.import_street_like(street) else ""


def _zone_street(piece: str) -> str:
    """In the contact zone: a piece that names a street, wherever its number stands ("rue des
    Lilas", "Calle Mayor 5", "Hauptstraße 12", "Résidence Les Pins", "bât. B"), without a
    postcode and town that follow it."""
    if not withholding.import_street_like(piece, in_contact_zone=True):
        return ""
    return re.split(r"\s+(?=(?:[A-Z]{1,2}-)?\d{4,5}(?:\s|$))", piece.strip())[0].strip()


def address_pieces(text: str, in_contact_zone: bool) -> Tuple[List[str], List[Tuple[int, int]]]:
    """(streets, postcode spans) to withhold in one line; nothing else of the line is withheld.

    In the contact zone (see ``contact_zone``): every piece of the line that names a street, and
    a postcode when its line shows another sign of an address (``_zone_sign``). Outside it: a
    street that starts with its house number, a postcode in a piece that names such a street,
    or a postcode beside a town and nothing else (``_postcode_shape``); a UK postcode anywhere."""
    streets: List[str] = []
    spans: List[Tuple[int, int]] = []
    # Digits of a phone number, an email address or a web address are never a postcode.
    taken = [m.span() for m in withholding._PHONE_RE.finditer(text)]
    taken += [m.span() for m in withholding._EMAIL_RE.finditer(text)]
    taken += [m.span() for p in (_URL, _DOMAIN_PATH, _DOMAIN_HOST, _DOMAIN_LOWER, _DOMAIN_ANY) for m in p.finditer(text)]
    has_contact = bool(taken)
    offset = 0
    for piece in re.split(r"(\s*[|•·;]\s*|:\s+)", text):
        start = text.find(piece, offset) if piece else offset
        offset = start + len(piece)
        if not piece.strip() or re.fullmatch(r"\s*[|•·;]\s*|:\s+", piece):
            continue
        found = import_parse.contact_type(piece.strip())
        if found and found[0] not in ("city", "other") and not _ZIP4.match(piece.strip()):
            continue  # a phone number, an email or a link ("94105-1234" alone is a ZIP code)
        segments = piece.split(",")
        if in_contact_zone:
            named = [_zone_street(segment) for segment in segments]
        else:
            named = [_street(segment) for segment in segments]
        streets.extend(street for street in named if street and len(street) >= 3)
        seg_at = start
        for segment in segments:
            for match in _POSTCODE.finditer(segment):
                token = match.group(0)
                if _year(token):
                    continue
                dutch = match.group("dutch")
                following = segment[match.end():].split()
                if dutch and following and following[0].casefold() in _NOT_TOWN_WORDS:
                    continue  # "2023 PR Campaign": a year and an acronym
                if dutch and _year(dutch[:4]):
                    town = segment[match.end():].strip()
                    needs_known_town = not in_contact_zone or dutch[-2:] in _DUTCH_PROSE_CODES
                    if town and needs_known_town and not (
                            has_contact or withholding.import_street_like(text) or town.casefold() in _DUTCH_TOWNS):
                        continue
                if in_contact_zone:
                    keep = (dutch and not segment[match.end():].strip()) or _zone_sign(text, segment, match, has_contact)
                else:
                    if dutch:
                        town = segment[match.end():].split()
                        if not (_place(town) or _caps_town(town)):
                            continue
                    keep = any(named) or _postcode_shape(segment, match)
                if keep:
                    spans.append((seg_at + match.start(), seg_at + match.end()))
            for match in withholding._UK_POSTCODE.finditer(segment):
                spans.append((seg_at + match.start(), seg_at + match.end()))
            seg_at += len(segment) + 1
    spans = [(a, b) for a, b in set(spans) if not any(x <= a and b <= y for x, y in taken)]
    return streets, sorted(spans)


def _domains(text: str, any_case: bool = False) -> List[str]:
    """The web addresses of a line: with https or www, a lower-case domain, a domain with a path,
    a known profile host; with ``any_case`` (the contact zone, a letter) any bare domain."""
    out = []
    patterns = (_URL, _DOMAIN_PATH, _DOMAIN_HOST, _DOMAIN_LOWER) + ((_DOMAIN_ANY,) if any_case else ())
    for pattern in patterns:
        for match in pattern.finditer(text):
            found = match.group(0).rstrip(".,;:!?")
            if found.lower() not in _NOT_DOMAINS:
                out.append(found)
    return out


def contact_zone(extracted: Dict[str, Any], local: Dict[str, Any]) -> set:
    """Include page headers and footers, structured contact blocks and up to 8 lines at the top."""
    order = [line["n"] for line in extracted["lines"]]
    margins = {line["n"] for line in extracted["lines"] if line.get("source") in ("header", "footer")}
    placement = local.get("placement", {})
    paths = {n: placement.get(str(n), []) for n in order}
    if local.get("kind") == "letter":
        greeting = next((i for i, n in enumerate(order) if "greeting" in paths[n]), None)
        top = order[: min(len(order) if greeting is None else greeting, _ZONE_LINES)]
        contacts = {n for n in order if any(p.startswith(("sender.", "recipient.")) for p in paths[n])}
        closing = set(local.get("roles", {}).get("closing", []))
        after = next((i + 1 for i in range(len(order) - 1, -1, -1)
                      if order[i] in closing or "closing" in paths[order[i]]), len(order))
        texts = {line["n"]: str(line.get("text") or "") for line in extracted["lines"]}
        end = next((i for i in range(after, len(order)) if _POSTSCRIPT.match(texts[order[i]])), len(order))
        return set(top) | margins | contacts | set(order[after:end])
    end = next((i for i, n in enumerate(order) if any(_ZONE_END.match(p) for p in paths[n])), len(order))
    zone = set(order[: min(end, _ZONE_LINES)]) | margins
    zone.update(n for n in order if any(p.startswith("header.") for p in paths[n]))
    roles = local.get("roles", {})
    contact_titles = set(roles.get("contact_titles", []))
    section_titles = {section["title"] for section in roles.get("sections", []) if section["title"] is not None}
    in_contact = False
    for line in extracted["lines"]:
        n = line["n"]
        if n in contact_titles or n in section_titles:
            in_contact = n in contact_titles
        if in_contact:
            zone.add(n)
    return zone


class _Held:
    """The withholder and the postcodes withheld where they stand (a 4-digit postcode would
    otherwise be replaced in every line that holds the same number)."""

    def __init__(self, w: "withholding._Withholder") -> None:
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
    (withholding.py's rules), and patterns on every line: email addresses, phone numbers, web
    addresses (see ``_domains``), streets and postcodes (see ``address_pieces``). Each gets a
    placeholder; the document is always built from the file's own lines, so nothing has to be
    restored in it."""
    lines = extracted["lines"]
    texts = [line["text"] for line in lines]
    holder = {"header": {"contacts": _local_contacts(local)}, "lines": texts}
    w = withholding._Withholder.for_content(holder, withholding.placeholder_literals(texts))
    held = _Held(w)
    zone = contact_zone(extracted, local)
    letter = local.get("kind") == "letter"
    for line in lines:
        text = line["text"]
        for found in _domains(text, any_case=letter or line["n"] in zone):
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
