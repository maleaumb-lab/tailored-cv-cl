"""Turn the lines of an imported file into an editable résumé or cover letter, locally.

``parse(lines, kind, language)`` places every line (import_extract.py's line dicts) somewhere
in the content model and says where: nothing is ever dropped. A line it cannot place goes to
"To sort" ("À classer"): a section at the end of a résumé, a hidden paragraph at the end of a
letter. The result is::

    {"kind", "language", "content",
     "placement": {line number: [data-path, ...]},   # the renderer's data-path of each field
     "to_sort": [line numbers],
     "added": [texts the app wrote that are not in the file (the "To sort" title)],
     "separators": [words that only joined two parts ("to" in "2019 to 2021", "at")],
     "notes": [what repair changed, if anything],
     "check": {"ok", "missing", "extra"}}           # the words of the file against the document

``build_resume`` and ``build_letter`` build the same result from an assignment of lines to
roles (the AI's answer, import_ai.py): the text always comes from the lines themselves.

Heuristics, English and French: section titles, date ranges ("2019 - 2021", "Jan 2019 to
present", "depuis 09/2020", "03/2018 – 06/2020"), bullets, entry title / organisation / place,
the header (the name is the largest line; contacts are found by pattern). A letter: sender,
recipient, place and date, subject, greeting, paragraphs, closing, signature.
"""
from __future__ import annotations

import copy
import re
import unicodedata
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import content as model
from . import letter_content, withholding
from .job_ads import guess_language

TO_SORT_TITLE = {"en": "To sort", "fr": "À classer"}
MAX_HEAD_LINES = 3

# ---------------------------------------------------------------------------
# Text helpers


def plain(text: str) -> str:
    """Lower case, accents and punctuation gone, spaces single: for comparing titles."""
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^\w]+", " ", text.replace("’", "'"))
    return " ".join(text.split())


_WORD = re.compile(r"\w+")


def words(text: str) -> List[str]:
    return _WORD.findall(text)


_BULLET = re.compile(r"^\s*(?:[•●▪◦‣∙·○■□➢➤►▸✓✔–—\-\*](?=\s)|[•●▪◦‣∙○■□➢➤►▸✓✔])\s*")


def strip_bullet(text: str) -> Tuple[str, bool]:
    match = _BULLET.match(text)
    if match and match.end() < len(text):
        return text[match.end():], True
    return text, False


def _ends_sentence(text: str) -> bool:
    return text.rstrip().endswith((".", "!", "?", ":", ";", "…"))


def _starts_lower(text: str) -> bool:
    first = text.lstrip()[:1]
    return bool(first) and first.isalpha() and first.islower()


# ---------------------------------------------------------------------------
# Section titles

_TITLES = {
    "summary": (
        "summary", "profile", "professional summary", "professional profile", "about me", "about",
        "objective", "career objective", "personal statement", "profil", "profil professionnel",
        "resume", "a propos", "a propos de moi", "objectif", "objectif professionnel", "presentation",
        "summary of qualifications",
    ),
    "experience": (
        "experience", "experiences", "work experience", "professional experience", "employment",
        "employment history", "work history", "career", "career history", "experience professionnelle",
        "experiences professionnelles", "parcours", "parcours professionnel", "emplois", "internships",
        "stages", "relevant experience",
    ),
    "education": (
        "education", "academic background", "qualifications", "training", "formation", "formations",
        "etudes", "diplomes", "cursus", "parcours academique", "education and training",
        "formation et diplomes", "diplomes et formations",
    ),
    "projects": ("projects", "key projects", "projets", "personal projects", "projets personnels"),
    "skills": (
        "skills", "key skills", "technical skills", "core skills", "competences", "competences cles",
        "competences techniques", "savoir faire", "expertise", "tools", "outils", "it skills",
        "informatique", "hard skills", "soft skills", "qualites", "atouts", "skills and tools",
    ),
    "languages": ("languages", "langues", "language skills", "competences linguistiques"),
    "certificates": ("certifications", "certificates", "certificats", "licences", "licenses", "certification"),
    "achievements": ("achievements", "awards", "honours", "honors", "distinctions", "prix", "realisations",
                     "accomplishments", "key achievements"),
    "interests": ("interests", "hobbies", "centres d interet", "centres d interets", "loisirs", "activites",
                  "passions", "activities", "interets"),
    "references": ("references", "referees"),
    "contact": ("contact", "contacts", "coordonnees", "personal details", "informations personnelles",
                "details", "personal information", "contact details", "kontakt", "kontaktdaten",
                "contatti", "contacto", "contato", "contactgegevens"),
}
_TITLE_TYPE = {title: kind for kind, titles in _TITLES.items() for title in titles}
_KEYWORDS = (
    ("experience", "experience"), ("expérience", "experience"), ("employment", "experience"),
    ("education", "education"), ("formation", "education"), ("skill", "skills"), ("competence", "skills"),
    ("language", "languages"), ("langue", "languages"), ("project", "projects"), ("projet", "projects"),
    ("certif", "certificates"), ("interest", "interests"), ("interet", "interests"), ("hobb", "interests"),
    ("award", "achievements"), ("achievement", "achievements"), ("reference", "references"),
    ("summary", "summary"), ("profil", "summary"), ("contact", "contact"),
)


def title_type(text: str) -> Optional[str]:
    """The section type a heading names ("contact" for a contact block), or None."""
    key = plain(text)
    if not key or len(key) > 50:
        return None
    if key in _TITLE_TYPE:
        return _TITLE_TYPE[key]
    if len(key.split()) <= 4:
        for word, kind in _KEYWORDS:
            if plain(word) in key:
                return kind
    return None


# ---------------------------------------------------------------------------
# Dates

_MONTH = (
    r"(?:jan(?:uary|v(?:ier)?)?|feb(?:ruary)?|f[ée]v(?:r(?:ier)?)?|mar(?:ch|s)?|apr(?:il)?|avr(?:il)?|"
    r"may|mai|june?|juin|july?|juil(?:let)?|aug(?:ust)?|ao[uû]t|sep(?:t(?:ember|embre)?)?|"
    r"oct(?:ober|obre)?|nov(?:ember|embre)?|d[ée]c(?:ember|embre)?)\.?"
)
_YEAR = r"(?:19|20)\d\d"
_DATE = r"(?:%s\s+%s|\d{1,2}[/.]\d{1,2}[/.]%s|\d{1,2}[/.]%s|%s(?:[/.-]\d{1,2})?)" % (_MONTH, _YEAR, _YEAR, _YEAR, _YEAR)
_NOW = (
    r"(?:present|current|now|today|ongoing|aujourd['’]hui|ce jour|[àa] ce jour|en cours|actuel(?:lement)?|"
    r"maintenant)"
)
_JOIN = r"(?:\s*[-–—>→]\s*|\s+(?:to|until|till|[àa]|au|jusqu['’][àa]|-)\s+)"
_PREFIX = r"(?:(?:from|since|de|du|depuis|dès|des)\s+)"
_RANGE = re.compile(
    r"(?<![\w/])(?P<prefix>%s)?(?P<start>%s)(?:(?P<join>%s)(?P<end>%s|%s))?(?![\w/])" % (_PREFIX, _DATE, _JOIN, _DATE, _NOW),
    re.IGNORECASE,
)


def find_dates(text: str) -> Optional[Dict[str, Any]]:
    """The last date range in ``text``: {"start", "end", "span", "dropped"} (``dropped``: the
    joining words, such as "to" or "de", which the template's dash replaces), or None."""
    found = None
    for match in _RANGE.finditer(text):
        found = match
    if found is None:
        return None
    prefix = (found.group("prefix") or "").strip()
    start = found.group("start").strip()
    end = (found.group("end") or "").strip()
    dropped = words(found.group("join") or "")
    if end:
        dropped = words(prefix) + dropped
    elif prefix:
        start = "%s %s" % (prefix, start)  # "depuis 09/2020" stays as written
    return {"start": start, "end": end, "span": found.span(), "dropped": dropped}


def only_dates(text: str) -> bool:
    found = find_dates(text)
    if not found:
        return False
    rest = text[: found["span"][0]] + text[found["span"][1]:]
    return not words(rest)


# ---------------------------------------------------------------------------
# Contacts

_EMAIL = re.compile(r"^(?:mailto:)?[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")
_EMAIL_IN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_PHONE = re.compile(r"^(?:\+|00)?[\d\s().\-/ ]{8,22}$")
_URL = re.compile(r"^(?:https?://)?(?:www\.)?[\w-]+(?:\.[\w-]+)+(?:/\S*)?$", re.IGNORECASE)
_MD_LINK = re.compile(r"\[([^\]]*)\]\(((?:https?://|mailto:)[^\s)]+)\)")
_LINK_ONLY = re.compile(r"^\[([^\]]*)\]\(((?:https?://|mailto:)[^\s)]+)\)$")
_SPLIT_CONTACTS = re.compile(r"\s*(?:\t|\||•|·|◦|▪|;|\s[–—-]\s)\s*|(?<=\))(?=\[)|(?<=\S)(?=\[[^\]]*\]\((?:https?|mailto))")
_STREET = re.compile(
    r"\b(?:rue|avenue|av\.|boulevard|bd|chemin|all[ée]e|impasse|place|route|quai|cours|street|st\.|road|rd\.|"
    r"lane|drive|way|close|square)\b", re.IGNORECASE)
_POSTCODE = re.compile(r"\b\d{5}\b|\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b")
_LABELLED = re.compile(r"^(?:e-?mail|courriel|mail|t[ée]l(?:[ée]phone)?\.?|phone|mobile|portable|tel)\s*:\s*", re.IGNORECASE)


_YEARS_ONLY = re.compile(r"^\s*(?:\d{1,2}[/.])?(?:19|20)\d\d\s*[/\-–—]\s*(?:\d{1,2}[/.])?(?:(?:19|20)\d\d|\d\d)\s*$")


def _digits(text: str) -> int:
    return sum(c.isdigit() for c in text)


def contact_type(piece: str) -> Optional[Tuple[str, str, str]]:
    """(type, label, url) when ``piece`` is one contact detail, else None. A place is "city"
    (weak: only taken where contact details are expected)."""
    piece = piece.strip().strip(",")
    if not piece:
        return None
    link = _LINK_ONLY.match(piece)
    if link:
        label, url = link.group(1).strip(), link.group(2)
        low = url.lower()
        if low.startswith("mailto:"):
            return ("email", label, url)
        if "linkedin." in low:
            return ("linkedin", label, url)
        if "github." in low:
            return ("github", label, url)
        return ("website", label, url)
    bare = _LABELLED.sub("", piece)
    if _EMAIL.match(bare):
        return ("email", piece, "")
    if find_dates(bare) or _YEARS_ONLY.match(bare):  # "2019-2021", "09/2019-06/2021", "2015/2016"
        return None
    if _PHONE.match(bare) and 8 <= _digits(bare) <= 15:
        return ("phone", piece, "")
    low = piece.lower()
    if " " not in piece and _URL.match(piece):
        if "linkedin." in low:
            return ("linkedin", piece, "")
        if "github." in low:
            return ("github", piece, "")
        if "." in piece and not piece.replace(".", "").isdigit():
            return ("website", piece, "")
    if len(piece) <= 80 and len(piece.split()) <= 8 and (piece[:1].isupper() or piece[:1].isdigit()):
        if (_STREET.search(piece) or _POSTCODE.search(piece)) and _digits(piece) >= 1 and len(piece) <= 80:
            return ("other", piece, "")
        if _city_like(piece):
            return ("city", piece, "")
    return None


_PLACE_JOINS = ("de", "du", "des", "la", "le", "les", "sur", "en", "upon", "on", "am", "im", "d", "l")
_NOT_PLACE = re.compile(r"\b(?:at|chez|for|pour|with|avec|and|et|in|of)\b", re.IGNORECASE)


def _city_like(piece: str) -> bool:
    """A place name: at most three words (four with a country after a comma), each capitalised
    (joining words aside), no digits, no sentence and no "at" / "chez" ("Analyst at Acme")."""
    if _digits(piece) or _ends_sentence(piece) or _NOT_PLACE.search(piece) or title_type(piece) or _JOB_WORDS.search(piece):
        return False
    words_ = re.split(r"[\s,\-']+", piece.strip())
    words_ = [w for w in words_ if w]
    if not words_ or len(words_) > (4 if "," in piece else 3):
        return False
    return all(w[:1].isupper() or w.lower() in _PLACE_JOINS for w in words_) and words_[0][:1].isupper()


def contact_pieces(text: str) -> Optional[List[Tuple[str, str, str]]]:
    """The contacts on a line, when the whole line is contact details (a place counts only next
    to a stronger detail), else None."""
    pieces = [p for p in _SPLIT_CONTACTS.split(text) if p and p.strip(" ,")]
    found = [contact_type(p) for p in pieces]
    if not found or any(f is None for f in found):
        return None
    if all(f[0] == "city" for f in found):  # type: ignore[index]
        return None
    return found  # type: ignore[return-value]


def strong_contact(text: str) -> bool:
    return contact_pieces(text) is not None


def address_like(text: str) -> bool:
    return bool((_STREET.search(text) or _POSTCODE.search(text)) and _digits(text) >= 1 and len(text) <= 80)


def name_like(text: str) -> bool:
    parts = text.split()
    if not 1 < len(parts) <= 5 or len(text) > 60:
        return False
    if _digits(text) or "@" in text or "http" in text.lower() or _ends_sentence(text) or ":" in text:
        return False
    return all(p[:1].isupper() or p.lower() in ("de", "du", "van", "von", "der", "da", "di", "le", "la") for p in parts)


# ---------------------------------------------------------------------------
# The kind and the language


_GREETING = re.compile(
    r"^(?:dear\b|to whom it may concern|hello\b|hi\b|madame|monsieur|messieurs|mesdames|bonjour|ch[èe]re?\b)",
    re.IGNORECASE)
_CLOSING = re.compile(
    r"^(?:(?:yours )?(?:sincerely|faithfully|truly)|(?:best|kind|warm|with best)(?: regards| wishes)?|regards|"
    r"respectfully|thank you(?: for your (?:time|consideration))?|cordialement|bien cordialement|"
    r"(?:je vous prie|veuillez|recevez|dans l['’]attente|en vous remerciant|je vous remercie).{0,250}|"
    r"respectueusement|salutations)[,.!]?$", re.IGNORECASE)
_SUBJECT = re.compile(r"^(?:objet|subject|re|ref|r[ée]f[ée]rence|concerne)\s*:", re.IGNORECASE)
_LETTER_DATE = re.compile(
    r"(?:^|,\s*|\ble\s+)(?:\d{1,2}(?:er)?\s+%s\s+%s|%s\s+\d{1,2}(?:st|nd|rd|th)?,?\s+%s|\d{1,2}/\d{1,2}/%s)\s*$"
    % (_MONTH, _YEAR, _MONTH, _YEAR, _YEAR), re.IGNORECASE)


def guess_kind(lines: Sequence[Dict[str, Any]]) -> str:
    """"letter" when the text has a greeting and a closing and few section titles."""
    texts = [strip_bullet(line["text"])[0] for line in lines]
    greeting = any(_GREETING.match(t) and len(t) <= 80 for t in texts)
    closing = any(_CLOSING.match(t) for t in texts)
    subject = any(_SUBJECT.match(t) for t in texts)
    titles = sum(1 for t in texts if title_type(t) not in (None, "contact", "summary"))
    if (greeting and (closing or subject)) and titles <= 1:
        return "letter"
    return "resume"


def guess_language_of(lines: Sequence[Dict[str, Any]], fallback: str = "en") -> str:
    text = "\n".join(line["text"] for line in lines)
    found = guess_language(text)
    if found:
        return found
    titles = [plain(line["text"]) for line in lines]
    fr = sum(1 for t in titles if t in ("experience professionnelle", "formation", "competences", "langues",
                                        "centres d interet", "profil"))
    en = sum(1 for t in titles if t in ("experience", "education", "skills", "languages", "interests",
                                        "summary", "profile"))
    if fr != en:
        return "fr" if fr > en else "en"
    return fallback if fallback in model.LANGUAGES else "en"


# ---------------------------------------------------------------------------
# Results shared by both kinds


class TooLong(ValueError):
    """The file holds more text than the kind of document can (the user is told; nothing is cut)."""

    code = "import_too_long"


class _Result:
    def __init__(self, lines: Sequence[Dict[str, Any]], language: str) -> None:
        self.lines = {line["n"]: line for line in lines}
        self.order = [line["n"] for line in lines]
        self.language = language
        self.placement: Dict[int, List[str]] = {}
        self.to_sort: List[int] = []
        self.added: List[str] = []
        self.separators: List[str] = []
        self.hyphen_joins = 0  # PDF lines ending "manage-" joined to "ment" without a space

    def wrap_join(self, texts: Sequence[str]) -> str:
        """Wrapped lines of one paragraph, joined with a space; a line that ends with a hyphen
        after a letter and is followed by a lower-case word is joined without one."""
        out = ""
        for i, text in enumerate(texts):
            if i == 0:
                out = text
            elif re.search(r"[^\W\d_]-$", out) and text[:1].islower():
                out += text
                self.hyphen_joins += 1
            else:
                out += " " + text
        return out

    def text(self, n: int) -> str:
        return strip_bullet(self.lines[n]["text"])[0]

    def rich(self, n: int) -> str:
        """The line with its bold and italic marks (and links), or plain when that is too long."""
        line = self.lines[n]
        text = strip_bullet(line.get("rich") or line["text"])[0]
        return text if len(text) <= model.MAX_TEXT else self.text(n)[: model.MAX_TEXT]

    def place(self, n: int, path: str) -> None:
        paths = self.placement.setdefault(n, [])
        if path not in paths:
            paths.append(path)

    def sort_later(self, n: int) -> None:
        if n not in self.to_sort and n not in self.placement:
            self.to_sort.append(n)

    def unplaced(self) -> List[int]:
        return [n for n in self.order if n not in self.placement and n not in self.to_sort]

    def out(self, kind: str, content: Dict[str, Any]) -> Dict[str, Any]:
        fixed, notes = model.repair_kind(content, kind)
        errors = model.validate_kind(fixed, kind)
        if errors:  # never expected: the builder keeps every limit
            raise ValueError("the imported content is not valid: %s" % "; ".join(errors[:5]))
        result = {
            "kind": kind,
            "language": self.language,
            "content": fixed,
            "placement": {str(n): paths for n, paths in sorted(self.placement.items())},
            "to_sort": sorted(self.to_sort, key=self.order.index),
            "added": list(self.added),
            "separators": list(self.separators),
            "notes": notes,
            "hyphen_joins": self.hyphen_joins,
        }
        result["check"] = word_check([self.lines[n] for n in self.order], result)
        return result


def content_texts(content: Dict[str, Any]) -> List[str]:
    """Every text of a document a person can read (and the addresses of its links)."""
    out: List[str] = []
    skip = {"id", "type", "visible", "hidden", "schema", "kind", "language", "photo", "style", "hidden_blocks"}

    def walk(value: Any) -> None:
        if isinstance(value, str):
            out.append(value)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            for key, item in value.items():
                if key not in skip:
                    walk(item)

    walk(content)
    return out


def word_check(lines: Sequence[Dict[str, Any]], result: Dict[str, Any]) -> Dict[str, Any]:
    """The words of the file against the words of the document: what the app added (the
    "To sort" title) is taken out, the joining words a date range lost are put back."""
    source = Counter(w for line in lines for w in words(line["text"]))
    built = Counter(w for text in content_texts(result["content"]) for w in words(text))
    built.subtract(Counter(w for text in result["added"] for w in words(text)))
    built.update(Counter(result["separators"]))
    missing = sorted((source - built).elements())
    extra = sorted((+built - source).elements())
    return {"ok": not missing and not extra, "missing": missing[:40], "extra": extra[:40]}


# ---------------------------------------------------------------------------
# Résumé: entries


_SPLIT_HEAD = re.compile(r"\s*(?:\t|\s\|\s|\s[–—]\s|\s-\s|•|·)\s*")
_AT = re.compile(r"\s+(at|chez|@)\s+", re.IGNORECASE)


class _Entry:
    def __init__(self, head: Optional[List[int]] = None, text: Optional[List[int]] = None,
                 bullets: Optional[List[List[int]]] = None, tags: Optional[List[int]] = None,
                 fields: Optional[Dict[str, int]] = None) -> None:
        self.fields: Dict[str, int] = dict(fields or {})  # a line given whole to one field (a move)
        self.head: List[int] = list(head or [])
        self.text: List[int] = list(text or [])
        self.bullets: List[List[int]] = [list(b) for b in bullets or []]  # a wrapped bullet has several lines
        self.tags: List[int] = list(tags or [])


def _split_head(text: str) -> Tuple[List[str], List[str]]:
    """The parts of an entry's heading line, and the joining words dropped ("at")."""
    dropped: List[str] = []
    parts = [p for p in _SPLIT_HEAD.split(text) if p.strip(" ,")]
    if len(parts) == 1:
        at = _AT.search(parts[0])
        if at:
            dropped.append(at.group(1))
            parts = [parts[0][: at.start()], parts[0][at.end():]]
        elif ", " in parts[0]:
            first, rest = parts[0].split(", ", 1)
            parts = [first, rest]
    return [p.strip(" ,") for p in parts if p.strip(" ,")], [d for d in dropped if words(d)]


class _ResumeBuilder:
    def __init__(self, res: _Result, wrapped: bool) -> None:
        self.res = res
        self.wrapped = wrapped  # a PDF: lines are wrapped, a paragraph can span several

    # ---- one entry from its lines ----

    def entry(self, sid: str, raw: _Entry, section_type: str) -> Optional[Dict[str, Any]]:
        res = self.res
        e = model._entry()
        base = "sections.%s.entries.%s" % (sid, e["id"])
        fields = ["title", "organisation", "place"]
        texts: List[Tuple[int, str]] = []
        for field, n in raw.fields.items():
            text = res.text(n)
            if len(text) > model.MAX_TITLE:
                texts.append((n, text))
            elif field == "dates":
                dates = find_dates(text)
                if dates and only_dates(text):
                    e["start"], e["end"] = dates["start"], dates["end"]
                    res.place(n, base + ".start")
                    if dates["end"]:
                        res.place(n, base + ".end")
                    res.separators.extend(dates["dropped"])
                else:
                    e["start"] = text
                    res.place(n, base + ".start")
            elif field in fields:
                e[field] = text
                res.place(n, "%s.%s" % (base, field))
        for n in raw.head:
            text = res.text(n)
            dates = find_dates(text)
            if dates and not e["start"] and not e["end"]:
                a, b = dates["span"]
                text = (text[:a] + " " + text[b:]).strip(" \t,|–—-()")
                if len(dates["start"]) <= model.MAX_TITLE and len(dates["end"]) <= model.MAX_TITLE:
                    e["start"], e["end"] = dates["start"], dates["end"]
                    res.place(n, base + ".start")
                    if dates["end"]:
                        res.place(n, base + ".end")
                    res.separators.extend(dates["dropped"])
                else:
                    text = res.text(n)
            if not words(text) and text.strip():
                continue
            if not text.strip():
                continue
            parts, dropped = _split_head(text)
            if not parts:
                continue
            free = [f for f in fields if not e[f]]
            if free and len(parts) > len(free):
                # The last free field takes the rest of the line, as written.
                spans, pos = [], 0
                for part in parts:
                    at = text.find(part, pos)
                    spans.append(at)
                    pos = at + len(part)
                rest = text[spans[len(free) - 1]:].strip(" ,")
                parts = parts[: len(free) - 1] + [rest]
                dropped = []
            if not free or any(len(p) > model.MAX_TITLE for p in parts):
                texts.append((n, text))  # no field left for it: kept whole as text
                continue
            res.separators.extend(dropped)
            for field, part in zip(free, parts):
                e[field] = part
                res.place(n, "%s.%s" % (base, field))
        body = [(n, res.rich(n)) for n in raw.text]
        joined = self.join(texts + body)
        if joined:
            if len(joined[1]) > model.MAX_TEXT:
                for n in [n for n, _ in texts] + list(raw.text):
                    res.sort_later(n)
            else:
                e["text"] = joined[1]
                for n in joined[0]:
                    res.place(n, base + ".text")
        for lines in raw.bullets[: model.MAX_BULLETS]:
            text = res.wrap_join([res.rich(n) for n in lines])
            if len(text) > model.MAX_TEXT:
                for n in lines:
                    res.sort_later(n)
                continue
            bullet = {"id": model.new_id(), "text": text}
            e["bullets"].append(bullet)
            for n in lines:
                res.place(n, "%s.bullets.%s.text" % (base, bullet["id"]))
        for lines in raw.bullets[model.MAX_BULLETS:]:
            for n in lines:
                res.sort_later(n)
        for n in raw.tags:
            self.tags(e, base, n)
        if not any(e[f] for f in ("title", "organisation", "place", "start", "end", "text", "bullets", "tags")):
            return None
        return e

    def tags(self, e: Dict[str, Any], base: str, n: int) -> None:
        res = self.res
        text = res.text(n)
        label, rest = "", text
        if ":" in text[:50] and not text.startswith("["):
            label, rest = text.split(":", 1)
            label = label.strip()
        pieces = [p.strip() for p in re.split(r"\s*(?:,|;|•|·|\|)\s*", rest) if p.strip()]
        if label and not e["title"] and len(label) <= model.MAX_TITLE:
            e["title"] = label
            res.place(n, base + ".title")
        elif label:
            pieces = [p.strip() for p in re.split(r"\s*(?:,|;|•|·|\|)\s*", text) if p.strip()]
        room = model.MAX_TAGS - len(e["tags"])
        if pieces and len(pieces) <= room and all(len(p) <= model.MAX_TITLE for p in pieces):
            for piece in pieces:
                res.place(n, "%s.tags.%d" % (base, len(e["tags"])))
                e["tags"].append(piece)
        else:
            joined = (e["text"] + "\n" if e["text"] else "") + (rest.strip() if label and e["title"] == label else text)
            if len(joined) <= model.MAX_TEXT:
                e["text"] = joined
                res.place(n, base + ".text")
            else:
                res.sort_later(n)

    def join(self, items: Sequence[Tuple[int, str]]) -> Optional[Tuple[List[int], str]]:
        """Lines of a paragraph: a wrapped PDF line continues the one before (a space), any other
        line starts a new line of the text."""
        if not items:
            return None
        out = ""
        for i, (n, text) in enumerate(items):
            if i == 0:
                out = text
            elif self.wrapped and not _ends_sentence(items[i - 1][1]):
                out = self.res.wrap_join([out, text])
            else:
                out += "\n" + text
        return [n for n, _ in items], out


def _is_bullet(line: Dict[str, Any]) -> bool:
    return bool(line.get("list")) or strip_bullet(line["text"])[1]


def _wrap_width(res: _Result) -> int:
    """How long a full line of the page is (a line about this long was probably wrapped)."""
    lengths = sorted(len(res.text(n)) for n in res.order)
    return lengths[int(len(lengths) * 0.9)] if lengths else 0


def _group_entries(res: _Result, body: Sequence[int], wrapped: bool, section_type: str) -> List[_Entry]:
    """The entries of a section from its lines (titles, dates, text, bullets)."""
    full = _wrap_width(res) * 0.8
    entries: List[_Entry] = []
    cur: Optional[_Entry] = None
    previous: Optional[int] = None
    for n in body:
        line = res.lines[n]
        text = res.text(n)
        bullet = _is_bullet(line)
        prev_text = res.text(previous) if previous is not None else ""
        continues = (
            wrapped and previous is not None and cur is not None and not bullet and not line.get("bold")
            and not find_dates(text) and not _ends_sentence(prev_text)
            and (_starts_lower(text) or (full >= 40 and len(prev_text) >= full))
        )
        if continues and cur is not None:
            if cur.bullets and cur.bullets[-1][-1] == previous:
                cur.bullets[-1].append(n)
            elif cur.text and cur.text[-1] == previous:
                cur.text.append(n)
            elif cur.head and cur.head[-1] == previous:
                cur.head.append(n)
            else:
                cur.text.append(n)
        elif bullet:
            if cur is None:
                cur = _Entry()
                entries.append(cur)
            cur.bullets.append([n])
        else:
            dated = find_dates(text) is not None
            short = len(text) <= 120 and not _ends_sentence(text)
            started = cur is not None and (cur.bullets or cur.text)
            if cur is None or (started and (dated or line.get("bold") or short)) or (
                dated and cur.head and any(find_dates(res.text(h)) for h in cur.head)
            ):
                cur = _Entry()
                entries.append(cur)
                (cur.head if short or dated else cur.text).append(n)
            elif not started and len(cur.head) < MAX_HEAD_LINES and (short or dated):
                cur.head.append(n)
            else:
                cur.text.append(n)
        previous = n
    return entries


def _compact_entries(res: _Result, body: Sequence[int], section_type: str) -> List[_Entry]:
    """Skills, languages, interests: one entry per line; a run of short bullets is one entry
    of tags (a list of skills)."""
    entries: List[_Entry] = []
    run: Optional[_Entry] = None
    for n in body:
        line = res.lines[n]
        text = res.text(n)
        if section_type != "languages" and _is_bullet(line) and len(text) <= 60 and ":" not in text:
            if run is None or len(run.tags) >= model.MAX_TAGS:
                run = _Entry()
                entries.append(run)
            run.tags.append(n)
            continue
        run = None
        e = _Entry()
        if section_type == "languages":
            e.head.append(n)
        elif re.search(r"[,;•·|]", text) or ":" in text[:50]:
            e.tags.append(n)
        else:
            e.head.append(n)
        entries.append(e)
    return entries


def _language_entry(res: _Result, sid: str, n: int) -> Dict[str, Any]:
    e = model._entry()
    base = "sections.%s.entries.%s" % (sid, e["id"])
    text = res.text(n)
    match = re.match(r"^(.{1,60}?)\s*(?::|\s[–—-]\s|\t)\s*(.+)$", text)
    if match and len(match.group(2)) <= model.MAX_TEXT:
        e["title"], e["text"] = match.group(1).strip(), match.group(2).strip()
        res.place(n, base + ".title")
        res.place(n, base + ".text")
    elif len(text) <= model.MAX_TITLE:
        e["title"] = text
        res.place(n, base + ".title")
    else:
        e["text"] = text
        res.place(n, base + ".text")
    return e


# ---------------------------------------------------------------------------
# Résumé: the whole document


def _body_size(lines: Sequence[Dict[str, Any]]) -> Optional[float]:
    sizes = Counter(line["size"] for line in lines if line.get("size"))
    return sizes.most_common(1)[0][0] if sizes else None


def _is_heading(res: _Result, n: int, body: Optional[float]) -> Optional[str]:
    """The section type a line opens ("custom" for an unknown title), or None."""
    line = res.lines[n]
    text = res.text(n)
    if _is_bullet(line) or len(text) > 60 or ":" in text.rstrip(" :") or find_dates(text):
        return None
    if strong_contact(text) or _ends_sentence(text.rstrip(":")) and not text.endswith(":"):
        return None
    kind = title_type(text.rstrip(" :"))
    styled = line.get("heading") is not None and line.get("heading") != 0
    letters = [c for c in text if c.isalpha()]
    caps = len(letters) >= 3 and all(c.isupper() for c in letters)
    bigger = bool(body and line.get("size") and line["size"] > body + 0.4)
    if kind:
        if len(text.split()) <= 5 and (styled or caps or line.get("bold") or bigger or text.endswith(":") or
                                       plain(text.rstrip(" :")) in _TITLE_TYPE):
            return kind
        return None
    if _digits(text) or len(text.split()) > 4 or "," in text:
        return None
    if styled or (bigger and line.get("bold")):
        return "custom"
    if caps and (line.get("bold") or bigger) and _stands_alone(res, n):
        return "custom"
    return None


def _stands_alone(res: _Result, n: int) -> bool:
    """Not one item of a list of short lines that look alike ("SQL" among other skills)."""
    at = res.order.index(n)
    line = res.lines[n]
    for i in (at - 1, at + 1):
        if 0 <= i < len(res.order):
            other = res.lines[res.order[i]]
            text = res.text(res.order[i])
            if len(text) <= 20 and bool(other.get("bold")) == bool(line.get("bold")) and \
                    other.get("size") == line.get("size") and not title_type(text):
                return False
    return True


_BODY_ACTION = re.compile(
    r"^(?:(?:i|we)\s+)?(?:built|created|delivered|designed|developed|grew|implemented|increased|led|managed|moved|"
    r"opened|organised|organized|planned|ran|reduced|shipped|worked)\s", re.IGNORECASE,
)
_CONTACT_LABEL = re.compile(
    r"\b(?:address|adresse|home|office|postal|postcode|phone|telephone|email|e-mail|mail|tel|mobile|"
    r"domicile|bureau|anschrift|direccion|indirizzo|adres|telefono|telefon|wohnort|"
    r"handy|website|site web|codice postale|codigo postal)\b",
)
_CONTACT_POSTCODE = re.compile(r"^(?:(?:[A-Z]{1,2}-)?\d{4,5}(?:[- ]\d{4})?|\d{4} ?[A-Z]{2})(?=\s+|$)")
_EXPLICIT_URL = re.compile(r"\b(?:https?://|www\.)\S+", re.IGNORECASE)


def _contact_block_detail(text: str) -> bool:
    if (withholding._EMAIL_RE.search(text) or withholding._PHONE_RE.search(text)
            or _EXPLICIT_URL.search(text) or _CONTACT_POSTCODE.match(text)):
        return True
    street = withholding.import_street_like(text, in_contact_zone=True)
    if _BODY_ACTION.match(text):
        # A figure or a street mentioned in a work bullet is weak address evidence.
        return street and bool(re.search(r"\b\d+[A-Za-z]?(?:[,?.]|\s*$)", text))
    return street or strong_contact(text)


def _plain_heading_after_contact(res: _Result, n: int, following: int, name: str) -> bool:
    """A plain heading followed by a bullet or a work description can end a Contact block."""
    line, next_line = res.lines[n], res.lines[following]
    if line.get("column") != next_line.get("column") or not (
            _is_bullet(next_line) or _BODY_ACTION.match(res.text(following))):
        return False
    text = res.text(n).rstrip(" :")
    label = plain(text)
    return bool(text and text[0].isupper() and label != name and not _CONTACT_LABEL.search(label)
                and len(text.split()) <= 6
                and re.fullmatch(r"[\w][\w\s'’&-]*", text) and not _digits(text)
                and not (_contact_block_detail(text) or _is_bullet(line)))


_JOB_WORDS = re.compile(
    r"\b(?:manager|engineer|analyst|developer|consultant|director|designer|sales|marketing|product|data|"
    r"senior|junior|lead|head|officer|specialist|student|intern|assistant|executive|president|founder|"
    r"responsable|chef|ing[ée]nieur|charg[ée]e?|directeur|directrice|d[ée]veloppeur|d[ée]veloppeuse|"
    r"commercial|commerciale|[ée]tudiant|[ée]tudiante|stagiaire|conseiller|conseill[eè]re|technicien|"
    r"technicienne|coordinator|coordinateur|coordinatrice|architect|architecte|scientist|accountant|"
    r"comptable|teacher|professeur|nurse|infirmier|infirmi[eè]re|export|account)\b", re.IGNORECASE)


_ASIDE = ("header", "footer", "footnote", "endnote")  # never part of a section: "To sort"


def _find_name(res: _Result, body: Optional[float], first_heading: int) -> Optional[int]:
    """The name: the largest name-like line when it stands out, else the first name-like line
    before the first section that is not a job title ("Product Manager" above the name), else,
    in a PDF read in two columns, a name-like line at the top of a column."""
    candidates = [n for n in res.order if name_like(res.text(n)) and not _is_bullet(res.lines[n])
                  and not title_type(res.text(n))]
    if not candidates:
        return None
    people = [n for n in candidates if not _JOB_WORDS.search(res.text(n))]
    sized = [n for n in candidates if res.lines[n].get("size")]
    if sized and body:
        best = max(sized, key=lambda n: (res.lines[n]["size"], -res.order.index(n)))
        if res.lines[best]["size"] >= body + 3:
            return best
    early = [n for n in candidates if res.order.index(n) < max(first_heading, 1) and res.order.index(n) < 8]
    early_people = [n for n in early if n in people]
    if early_people:
        return early_people[0]
    if early:
        return early[0]
    tops = []
    for column in (1, 2):
        first = next((n for n in res.order if res.lines[n].get("column") == column and res.lines[n].get("page", 1) == 1), None)
        if first is not None and first in people:
            tops.append(first)
    styled = [n for n in tops if res.lines[n].get("bold") or (body and (res.lines[n].get("size") or 0) > body)]
    return (styled or tops or [None])[0]


def resume_roles(lines: Sequence[Dict[str, Any]], wrapped: bool = False) -> Dict[str, Any]:
    """Which line is what in a résumé, by the local rules: {"name", "headline", "contacts",
    "contact_titles", "sections": [{"type", "title", "entries": [{"head", "text", "bullets",
    "tags"}]}]} (line numbers; a bullet is a list of lines). A line in no role goes to
    "To sort" when the résumé is built."""
    res = _Result(lines, "en")
    body_size = _body_size(lines)
    roles: Dict[str, Any] = {"name": None, "headline": [], "contacts": [], "contact_titles": [], "sections": []}

    headings = {n: _is_heading(res, n, body_size) for n in res.order}
    for i, n in enumerate(res.order):  # an entry's title followed by its dates is no section
        if headings[n] == "custom" and i + 1 < len(res.order) and only_dates(res.text(res.order[i + 1])):
            headings[n] = None
    known = next((res.order.index(n) for n in res.order if headings[n] not in (None, "custom")), len(res.order))
    name = _find_name(res, body_size, known)
    name_text = plain(res.text(name)) if name is not None else ""
    # Look ahead to the next recognised heading in each column before inferring an
    # unstyled heading. A contact detail anywhere in that run keeps the block open.
    detail_ahead: Dict[Any, bool] = {}
    still_contact = set()
    for n in reversed(res.order):
        column = res.lines[n].get("column")
        if headings[n]:
            detail_ahead[column] = False
        else:
            if detail_ahead.get(column):
                still_contact.add(n)
            elif _contact_block_detail(res.text(n)):
                detail_ahead[column] = True
    current = None
    for n, following in zip(res.order, res.order[1:]):
        if (current == "contact" and headings[n] is None and n not in still_contact
                and _plain_heading_after_contact(res, n, following, name_text)):
            headings[n] = "custom"
        current = headings[n] or current
    reserved = set()
    if name is not None:
        headings[name] = None
        roles["name"] = name
        reserved.add(name)
        at = res.order.index(name)
        if at + 1 < len(res.order):
            nxt = res.order[at + 1]
            text = res.text(nxt)
            if (headings[nxt] in (None, "custom") and not strong_contact(text) and len(text) <= 100
                    and not _is_bullet(res.lines[nxt]) and not find_dates(text) and not _ends_sentence(text)
                    and res.lines[nxt].get("source") not in ("header", "footer")):
                headings[nxt] = None
                roles["headline"] = [nxt]
                reserved.add(nxt)
        if not roles["headline"] and at >= 1:
            prev = res.order[at - 1]
            text = res.text(prev)
            if (headings[prev] in (None, "custom") and _JOB_WORDS.search(text) and len(text) <= 100
                    and not strong_contact(text) and not find_dates(text) and not _ends_sentence(text)):
                headings[prev] = None
                roles["headline"] = [prev]
                reserved.add(prev)
    first_heading = next((res.order.index(n) for n in res.order if headings[n]), len(res.order))

    # Contact details: in the header zone, in a "Contact" section, in the page header or
    # footer. A place alone counts next to other contact lines.
    contact_zone = set(res.order[:first_heading]) | {
        n for n in res.order if res.lines[n].get("source") in ("header", "footer")}
    current = None
    for n in res.order:
        if headings[n]:
            current = headings[n]
            if current == "contact":
                reserved.add(n)
                roles["contact_titles"].append(n)
            continue
        if current == "contact":
            contact_zone.add(n)
    count = 0
    for n in res.order:
        if n in reserved or n not in contact_zone:
            continue
        pieces = contact_pieces(res.text(n))
        if pieces is not None and count + len(pieces) <= model.MAX_CONTACTS:
            roles["contacts"].append(n)
            reserved.add(n)
            count += len(pieces)
    for n in res.order:  # places and addresses beside contact lines
        if n in reserved or n not in contact_zone or count >= model.MAX_CONTACTS:
            continue
        at = res.order.index(n)
        near = {res.order[i] for i in (at - 1, at + 1) if 0 <= i < len(res.order)}
        found = contact_type(res.text(n))
        if near & set(roles["contacts"]) and found and found[0] in ("city", "other"):
            roles["contacts"].append(n)
            reserved.add(n)
            count += 1
    roles["contacts"].sort(key=res.order.index)

    # Lines before the first section that are not the header: a summary when they read as one.
    groups: List[Tuple[Optional[int], str, List[int]]] = []
    intro = [n for n in res.order[:first_heading] if n not in reserved
             and res.lines[n].get("source") not in _ASIDE]
    if intro and any(len(res.text(n)) > 80 or _ends_sentence(res.text(n)) for n in intro):
        groups.append((None, "summary", intro))
    current_group: Optional[Tuple[Optional[int], str, List[int]]] = None
    for n in res.order[first_heading:]:
        if n in reserved:
            if headings[n] == "contact":
                current_group = None
            continue
        kind = headings[n]
        if kind:
            current_group = (n, kind, [])
            groups.append(current_group)
            continue
        if current_group is None or res.lines[n].get("source") in _ASIDE:
            continue  # not part of a section: "To sort"
        current_group[2].append(n)

    for title_line, kind, body in groups:
        if kind == "languages":
            raw_entries = [_Entry(head=[n]) for n in body]
        elif kind in ("skills", "interests"):
            raw_entries = _compact_entries(res, body, kind)
        else:
            raw_entries = _group_entries(res, body, wrapped, kind)
        if kind == "summary":
            merged = _Entry()
            for raw in raw_entries:
                merged.text.extend(raw.head + raw.text)
                merged.bullets.extend(raw.bullets)
                merged.tags.extend(raw.tags)
            raw_entries = [merged] if body else []
        roles["sections"].append({
            "type": kind,
            "title": title_line,
            "entries": [{"head": r.head, "text": r.text, "bullets": r.bullets, "tags": r.tags} for r in raw_entries],
        })
    return roles


def build_resume(lines: Sequence[Dict[str, Any]], language: str, roles: Dict[str, Any],
                 wrapped: bool = False) -> Dict[str, Any]:
    """A résumé from lines given their roles (``resume_roles``'s shape). Every line in no role,
    or that does not fit the model's limits, goes to "To sort". The roles are trusted to name
    each line once (import_ai.py checks an AI's answer before)."""
    res = _Result(lines, language)
    content = model.new_resume(language)
    content["sections"] = []
    header = content["header"]

    def known(n: Any) -> bool:
        return isinstance(n, int) and n in res.lines and n not in res.placement

    name = roles.get("name")
    if known(name) and len(res.text(name)) <= model.MAX_TITLE:
        header["name"] = res.text(name)
        res.place(name, "header.name")
    headline = [n for n in roles.get("headline", []) if known(n)]
    text = " ".join(res.text(n) for n in headline)
    if headline and len(text) <= model.MAX_TITLE:
        header["title"] = text
        for n in headline:
            res.place(n, "header.title")
    for n in roles.get("contact_titles", []):
        if known(n) and len(words(res.text(n))) <= 3:
            res.place(n, "header.contacts")  # the template draws the contact block's own title
            res.separators.extend(words(res.text(n)))
    for n in roles.get("contacts", []):
        if not known(n):
            continue
        text = res.text(n)
        pieces = contact_pieces(text)
        if pieces is None:
            single = contact_type(text)
            pieces = [single] if single else [("other", text, "")]
        if len(header["contacts"]) + len(pieces) > model.MAX_CONTACTS or any(
                len(label) > model.MAX_TITLE or len(url) > model.MAX_TEXT for _, label, url in pieces):
            continue  # "To sort"
        for kind, label, url in pieces:
            contact = {"id": model.new_id(), "type": kind, "label": label, "url": url}
            header["contacts"].append(contact)
            res.place(n, "header.contacts.%s.label" % contact["id"])

    builder = _ResumeBuilder(res, wrapped)
    for raw_section in roles.get("sections", []):
        if len(content["sections"]) >= model.MAX_SECTIONS - 1:
            break  # the rest: "To sort"
        kind = raw_section.get("type")
        section_type = kind if kind in model.SECTION_TYPES else "custom"
        section = {"id": model.new_id(), "type": section_type, "title": "", "visible": True, "entries": []}
        sid = section["id"]
        title_line = raw_section.get("title")
        if known(title_line) and len(res.text(title_line)) <= model.MAX_TITLE:
            section["title"] = res.text(title_line).rstrip(" :")
            res.place(title_line, "sections.%s.title" % sid)
        for raw in raw_section.get("entries", []):
            entry = _Entry(
                head=[n for n in raw.get("head", []) if known(n)],
                text=[n for n in raw.get("text", []) if known(n)],
                bullets=[[n for n in b if known(n)] for b in raw.get("bullets", [])],
                tags=[n for n in raw.get("tags", []) if known(n)],
                fields={k: v for k, v in (raw.get("fields") or {}).items()
                        if k in ("title", "organisation", "place", "dates") and known(v)},
            )
            entry.bullets = [b for b in entry.bullets if b]
            if section_type == "languages":
                for n in list(entry.fields.values()) + entry.head + entry.text + [m for b in entry.bullets for m in b] + entry.tags:
                    if len(section["entries"]) < model.MAX_ENTRIES:
                        section["entries"].append(_language_entry(res, sid, n))
                continue
            if len(section["entries"]) >= model.MAX_ENTRIES:
                continue
            built = builder.entry(sid, entry, section_type)
            if built is not None:
                section["entries"].append(built)
        content["sections"].append(section)

    for n in res.unplaced():
        res.sort_later(n)
    _to_sort_section(res, content)
    result = res.out("resume", content)
    result["roles"] = copy.deepcopy(dict(roles))  # what was asked: a move changes these and builds again
    return result


def parse_resume(lines: Sequence[Dict[str, Any]], language: str, wrapped: bool = False) -> Dict[str, Any]:
    return build_resume(lines, language, resume_roles(lines, wrapped), wrapped)


def _to_sort_section(res: _Result, content: Dict[str, Any]) -> None:
    """The lines left over, in order, in a "To sort" section at the end (one line of text
    each; a new entry when the text would pass the limit)."""
    if not res.to_sort:
        return
    title = TO_SORT_TITLE[res.language]
    section = {"id": model.new_id(), "type": "custom", "title": title, "visible": True, "entries": []}
    res.added.append(title)
    entry = None
    for n in sorted(res.to_sort, key=res.order.index):
        text = res.rich(n)
        if entry is None or len(entry["text"]) + 1 + len(text) > model.MAX_TEXT:
            if len(section["entries"]) >= model.MAX_ENTRIES:
                raise TooLong("This file holds more text than a résumé can.")
            entry = model._entry()
            section["entries"].append(entry)
        entry["text"] = (entry["text"] + "\n" + text) if entry["text"] else text
        res.placement[n] = ["sections.%s.entries.%s.text" % (section["id"], entry["id"])]
    content["sections"].append(section)


# ---------------------------------------------------------------------------
# Letter


def parse_letter(lines: Sequence[Dict[str, Any]], language: str, wrapped: bool = False) -> Dict[str, Any]:
    res = _Result(lines, language)
    order = [n for n in res.order if res.lines[n].get("source") not in ("footnote", "endnote")]
    texts = {n: res.text(n) for n in order}
    greeting = next((n for n in order if _GREETING.match(texts[n]) and len(texts[n]) <= 80), None)
    g_at = order.index(greeting) if greeting is not None else None
    closing = None
    for n in reversed(order):
        if (g_at is None or order.index(n) > g_at) and _CLOSING.match(texts[n]):
            closing = n
            break
    c_at = order.index(closing) if closing is not None else len(order)
    top_end = g_at if g_at is not None else 0
    subject = next((n for n in order[: max(top_end, 0) or len(order)] if _SUBJECT.match(texts[n])), None)
    date = next((n for n in order[: top_end or len(order)] if _LETTER_DATE.search(texts[n]) and len(texts[n]) <= 80), None)
    roles = {
        "sender": [], "recipient": [], "place_date": [date] if date is not None else [],
        "subject": [subject] if subject is not None else [], "greeting": [greeting] if greeting is not None else [],
        "paragraphs": [], "closing": [closing] if closing is not None else [], "signature": [],
    }
    taken = {n for n in (date, subject, greeting, closing) if n is not None}
    top = [n for n in order[: top_end if g_at is not None else 0] if n not in taken]
    if g_at is None:
        # Without a greeting, look for a short recipient name followed by address details
        # immediately after the sender's details.
        top = []
        i = 0
        while i < c_at and order[i] not in taken and (
                i == 0 or strong_contact(texts[order[i]]) or address_like(texts[order[i]])):
            top.append(order[i])
            i += 1
        if (len(top) >= 2 and i + 1 < c_at and order[i] not in taken
                and name_like(texts[order[i]]) and not _BODY_ACTION.match(texts[order[i]])
                and order[i + 1] not in taken and _contact_block_detail(texts[order[i + 1]])):
            top.append(order[i])
            i += 1
            while i < c_at and order[i] not in taken and _contact_block_detail(texts[order[i]]):
                top.append(order[i])
                i += 1
    # Sender: the first line (a name), then the contact lines that follow it.
    if top:
        roles["sender"].append(top[0])
        rest = top[1:]
        k = 0
        while k < len(rest) and (strong_contact(texts[rest[k]]) or address_like(texts[rest[k]])):
            if res.lines[rest[k]].get("align") == "right" and res.lines[top[0]].get("align") != "right":
                break
            roles["sender"].append(rest[k])
            k += 1
        roles["recipient"] = rest[k:]
    body_start = (g_at + 1) if g_at is not None else len(top)
    body = [n for n in order[body_start:c_at] if n not in taken]
    after = [n for n in order[c_at + 1:]] if closing is not None else []
    if after:
        roles["signature"] = [after[0]]
        for n in after[1:]:
            res.sort_later(n)
    # Paragraphs: a docx paragraph is one; PDF lines join until a sentence ends.
    paragraph: List[int] = []
    for n in body:
        paragraph.append(n)
        if not wrapped or _ends_sentence(texts[n]):
            roles["paragraphs"].append(paragraph)
            paragraph = []
    if paragraph:
        roles["paragraphs"].append(paragraph)
    return build_letter(lines, language, roles, wrapped=wrapped, _res=res)


def build_letter(lines: Sequence[Dict[str, Any]], language: str, roles: Dict[str, Any], wrapped: bool = False,
                 _res: Optional[_Result] = None) -> Dict[str, Any]:
    """A letter from lines given their roles: {"sender", "recipient", "place_date", "subject",
    "greeting", "closing", "signature": [line numbers], "paragraphs": [[line numbers]]}. Lines in
    no role, or that do not fit, go to "To sort" (a hidden paragraph at the end)."""
    asked = roles
    res = _res or _Result(lines, language)
    content = letter_content.new_letter(language)
    content["sender"] = {"name": "", "title": "", "contacts": []}
    content["recipient"] = {"lines": []}
    for key in ("place_date", "subject", "greeting", "closing"):
        content[key] = ""
    content["paragraphs"] = []
    content["signature"] = {"name": ""}

    def free(numbers: Any) -> List[int]:  # a line takes one role: the first that names it
        return [n for n in numbers or [] if n in res.lines and n not in res.placement and n not in res.to_sort]

    sender = free(roles.get("sender"))
    for i, n in enumerate(sender):
        text = res.text(n)
        if i == 0 and not strong_contact(text) and len(text) <= model.MAX_TITLE:
            content["sender"]["name"] = text
            res.place(n, "sender.name")
            continue
        pieces = contact_pieces(text) or ([contact_type(text)] if contact_type(text) else None)
        if pieces and len(content["sender"]["contacts"]) + len(pieces) <= model.MAX_CONTACTS and all(
                len(p[1]) <= model.MAX_TITLE for p in pieces):
            for kind, label, url in pieces:
                contact = {"id": model.new_id(), "type": kind, "label": label, "url": url}
                content["sender"]["contacts"].append(contact)
                res.place(n, "sender.contacts.%s.label" % contact["id"])
        elif not content["sender"]["title"] and len(text) <= model.MAX_TITLE:
            content["sender"]["title"] = text
            res.place(n, "sender.title")
        else:
            res.sort_later(n)
    for n in free(roles.get("recipient")):
        text = res.text(n)
        if len(content["recipient"]["lines"]) < letter_content.MAX_RECIPIENT_LINES and len(text) <= model.MAX_TITLE:
            line = {"id": model.new_id(), "text": text}
            content["recipient"]["lines"].append(line)
            res.place(n, "recipient.lines.%s.text" % line["id"])
        else:
            res.sort_later(n)
    for key in ("place_date", "subject", "greeting", "closing"):
        picked = free(roles.get(key))
        text = " ".join(res.text(n) for n in picked)
        if picked and len(text) <= model.MAX_TITLE:
            content[key] = text
            for n in picked:
                res.place(n, key)
        elif picked and key == "closing":
            roles = dict(roles)
            roles["paragraphs"] = list(roles.get("paragraphs", [])) + [picked]  # a long closing formula
        else:
            for n in picked:
                res.sort_later(n)
    signature = free(roles.get("signature"))
    for n in signature[:1]:
        text = res.text(n)
        if len(text) <= model.MAX_TITLE:
            content["signature"]["name"] = text
            res.place(n, "signature.name")
        else:
            res.sort_later(n)
    for n in signature[1:]:
        res.sort_later(n)
    # Paragraphs: one per group of lines; a group too long for one paragraph is cut between
    # lines. When there are more than the letter holds, the shortest neighbours are joined
    # (with a blank line between them); what still does not fit goes to "To sort".
    chunks: List[List[int]] = []
    for group in roles.get("paragraphs", []):
        group = free(group)
        chunk: List[int] = []
        for n in group:
            if chunk and len(_joined(res, chunk + [n], wrapped)) > model.MAX_TEXT:
                chunks.append(chunk)
                chunk = []
            chunk.append(n)
        if chunk:
            chunks.append(chunk)
    bodies = [[c] for c in chunks]  # a paragraph: its chunks

    def body_text(body: List[List[int]], count: bool = False) -> str:
        return "\n\n".join(_joined(res, c, wrapped, count=count) for c in body)

    in_chunks = {n for c in chunks for n in c}
    waiting = [n for n in res.order if n in res.to_sort or (n not in res.placement and n not in in_chunks)]
    room = letter_content.MAX_PARAGRAPHS - len(_pack(res, waiting))  # kept for "To sort"
    room = max(room, 1) + 1
    while len(bodies) > room - 1:
        pairs = [(len(body_text(bodies[i] + bodies[i + 1])), i) for i in range(len(bodies) - 1)]
        fitting = [p for p in pairs if p[0] <= model.MAX_TEXT]
        if not fitting:
            break
        _, i = min(fitting)
        bodies[i:i + 2] = [bodies[i] + bodies[i + 1]]
    for body in bodies[room - 1:]:
        for c in body:
            for n in c:
                res.sort_later(n)
    for body in bodies[: room - 1]:
        paragraph = {"id": model.new_id(), "text": body_text(body, count=True), "hidden": False}
        content["paragraphs"].append(paragraph)
        for c in body:
            for n in c:
                res.place(n, "paragraphs.%s.text" % paragraph["id"])
    for n in res.unplaced():
        res.sort_later(n)
    # "To sort": hidden paragraphs at the end, one line of the file per line.
    left = [n for n in sorted(res.to_sort, key=res.order.index)]
    hidden = _pack(res, left)
    if len(content["paragraphs"]) + len(hidden) > letter_content.MAX_PARAGRAPHS:
        raise TooLong("This file holds more text than a cover letter can: import it as a résumé.")
    for group in hidden:
        paragraph = {"id": model.new_id(), "text": "\n".join(res.rich(n) for n in group), "hidden": True}
        content["paragraphs"].append(paragraph)
        for n in group:
            res.placement[n] = ["paragraphs.%s.text" % paragraph["id"]]
    if not content["paragraphs"]:
        content["paragraphs"].append({"id": model.new_id(), "text": "", "hidden": False})
    result = res.out("letter", content)
    result["roles"] = copy.deepcopy(dict(asked))
    return result


def _pack(res: _Result, numbers: List[int]) -> List[List[int]]:
    """Lines into as few texts of one line each as the text limit allows, in order."""
    out: List[List[int]] = []
    size = 0
    for n in numbers:
        length = len(res.rich(n))
        if out and size + 1 + length <= model.MAX_TEXT:
            out[-1].append(n)
            size += 1 + length
        else:
            out.append([n])
            size = length
    return out


def _joined(res: _Result, chunk: List[int], wrapped: bool, count: bool = False) -> str:
    if not wrapped:
        return "\n".join(res.rich(n) for n in chunk)
    before = res.hyphen_joins
    text = res.wrap_join([res.rich(n) for n in chunk])
    if not count:
        res.hyphen_joins = before  # a trial join (to measure the length) is not counted
    return text


# ---------------------------------------------------------------------------
# Entry point


def parse(lines: Sequence[Dict[str, Any]], kind: str, language: Optional[str] = None,
          wrapped: bool = False) -> Dict[str, Any]:
    """The document made from ``lines`` (``kind`` "resume" or "letter"); ``language`` (en or
    fr) is guessed from the text when not given; ``wrapped``: the lines come from a PDF."""
    lang = language if language in model.LANGUAGES else guess_language_of(lines)
    if kind == "letter":
        result = parse_letter(lines, lang, wrapped)
    else:
        result = parse_resume(lines, lang, wrapped)
    return result


def stats(result: Dict[str, Any], lines: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    total = sum(1 for _ in lines)
    return {"lines": total, "to_sort": len(result["to_sort"]), "placed": total - len(result["to_sort"])}
