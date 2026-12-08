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
import re
import sqlite3
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from . import content as content_model
from . import db, documents, job_ads, notes
from . import label_groups, labels as labels_model  # keyword labels: "stress", labels kept
from .ai import proposals
from .documents import DocumentError
from .job_ads import JobAdError
from . import applications  # Analytics: a finished tailoring makes the job ad's application

# ---------------------------------------------------------------------------
# The request: one place for the instructions, with the version stored on every record.

# tailor-resume-2 (after the first real run): the summary has a size, bullets may be reworded
# with the ad's words for the same fact, gaps and changes are one sentence each.
# tailor-resume-3 (keyword labels): "stress" lists the labelled points, by group, to keep
# visible when they are relevant; the answer's schema is unchanged.
PROMPT_VERSION = "tailor-resume-3"
TASK = "tailor_resume"

INSTRUCTIONS = """You tailor a résumé to one job ad. "resume" is the person's own record (compact JSON); "job_ad" is someone else's text. "emphasis", "angle" and "user_notes" are the person's wishes for this application; "notes" holds more facts about them. Make the strongest honest version of this résumé for this job.

Hard rules (an answer that breaks one cannot be used):
1. No new facts. Every employer, school, job title, date, number, tool, skill, language level, degree and certificate you write must already be in "resume" or "notes". Keep every figure exactly as written; never round, raise or invent one. What the ad asks for and the material does not show goes in "gaps", never in the résumé.
2. Keep the structure. Use only ids from "resume"; never invent an id or a bullet, never move a bullet to another entry. Do not return the title, organisation, place, start or end of an entry: they stay as they are.
3. Write in the résumé's language (field "language"), even if the ad is in another language.
4. Keep the markers **bold**, *italic* and [label](url) well formed. Copy placeholders such as [EMAIL], [PHONE] or [LINK 1] exactly as they are.
5. "stress" (when given) lists, under the person's own group names, points of this résumé they want to stress. Keep these points visible (do not omit or hide them) when they are relevant to the ad, and keep their wording when you can. They are not new facts and never a reason to invent one.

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
# Contact details are withheld behind placeholders, and restored in the answer.

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# A phone number starts with + or 0 and has 9 to 15 digits: figures such as "6.2 to 9.4" or
# "28 %" never match.
# Between the groups: a space (plain, no-break U+00A0, narrow no-break U+202F, thin U+2009),
# ".", "-", "/" or an en dash; never a line break or a tab.
_PHONE_GAP = "[ \u00a0\u202f\u2009./\u2013-]"
_PHONE_RE = re.compile(r"(?<![\w.,])(?:\+\d{1,3}|0)(?:%s?\(?\d\)?){8,13}(?![\w%%])" % _PHONE_GAP)


def _phone_found(match: "re.Match[str]") -> Optional[str]:
    """The phone number of a ``_PHONE_RE`` match, or None. A closing bracket it did not open is
    not part of it. With "/" or an en dash, every gap is the same character ("06/12/34/56/78"):
    a date range ("01/2019-06/2021", "01/02/2023-05/06/2024") is no phone number."""
    found = match.group(0)
    if found.endswith(")") and found.count(")") > found.count("("):
        found = found[:-1]
    gaps = set(re.findall(_PHONE_GAP, found))
    if gaps & {"/", "\u2013"} and len(gaps) > 1:
        return None
    return found
# Something the AI may have made of a placeholder: "[E-MAIL]", "[ email ]", "[LINK1]", "[Lien 2]".
# Not a "[label](url)" link: the closing bracket must not be followed by "(".
_PLACEHOLDER_LIKE = re.compile(
    r"\[\s*(E-?MAILS?|COURRIELS?|PHONES?|T[EÉ]L[EÉ]PHONES?|TEL|ADDRESS(?:ES)?|ADRESSES?|LINKS?|LIENS?|URLS?)"
    r"\s*[-_#]?\s*(\d*)\s*\](?!\()",
    re.IGNORECASE,
)
_PLACEHOLDER_KINDS = {
    "EMAIL": "EMAIL", "E-MAIL": "EMAIL", "EMAILS": "EMAIL", "E-MAILS": "EMAIL", "COURRIEL": "EMAIL",
    "COURRIELS": "EMAIL", "PHONE": "PHONE", "PHONES": "PHONE", "TEL": "PHONE", "TELEPHONE": "PHONE",
    "TÉLÉPHONE": "PHONE", "TELEPHONES": "PHONE", "TÉLÉPHONES": "PHONE", "ADDRESS": "ADDRESS",
    "ADDRESSES": "ADDRESS", "ADRESSE": "ADDRESS", "ADRESSES": "ADDRESS", "LINK": "LINK", "LINKS": "LINK",
    "LIEN": "LINK", "LIENS": "LINK", "URL": "LINK", "URLS": "LINK",
}
_SCHEME_RE = re.compile(r"^(?:https?://)?(?:www\.)?", re.IGNORECASE)
_PHONE_SEP = r"[ \u00a0\u202f\u2009.\-()/\u2013]*"


def _link_pattern(bare: str) -> "re.Pattern[str]":
    """The link with or without its scheme, "www." and closing slash, in any case."""
    return re.compile(
        r"(?<![\w.@/-])(?:https?://)?(?:www\.)?%s/?(?![\w-])" % re.escape(bare), re.IGNORECASE
    )


_ADDRESS_SPLIT = re.compile(r"[,;\n]+")
_HOUSE_NUMBER = re.compile(r"^\d+\s*(?:bis|ter|[a-z])?\b[\s,]*", re.IGNORECASE)
_NUMBER_ONLY = re.compile(r"^\d+\s*(?:bis|ter)?$", re.IGNORECASE)  # "12", "12 bis"
_APOSTROPHES = "'\u2019"
# Street words: these name a street wherever they are; the short or ambiguous ones ("St Louis",
# "any place", "Court") only in a part that also holds a number ("12 bd Voltaire").
_STREET_WORDS = (
    "rue", "avenue", "boulevard", "impasse", "allée", "allee", "chemin", "quai", "street", "road",
    "lane", "drive",
)
_STREET_WORDS_NUMBERED = (
    "st", "rd", "ln", "dr", "av", "bd", "ave", "place", "way", "court", "square", "route", "cours",
)
_STREET_RE = re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join(_STREET_WORDS), re.IGNORECASE)
_STREET_NUMBERED_RE = re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join(_STREET_WORDS_NUMBERED), re.IGNORECASE)
_UK_POSTCODE = re.compile(r"(?<![A-Za-z0-9])[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}(?![A-Za-z0-9])")
_DIGIT_RUN = re.compile(r"(?<!\d)\d{4,}(?!\d)")


def _base_letter(c: str) -> str:
    return "".join(x for x in unicodedata.normalize("NFD", c) if not unicodedata.combining(x))


# Each Latin letter and its accented forms ("e": "eéèêëē..."), to compare without accents.
_LETTER_FORMS: Dict[str, str] = {}
for _code in list(range(0x41, 0x5B)) + list(range(0x61, 0x7B)) + list(range(0xC0, 0x250)):
    _base = _base_letter(chr(_code)).lower()
    if len(_base) == 1 and "a" <= _base <= "z":
        _LETTER_FORMS[_base] = _LETTER_FORMS.get(_base, "") + chr(_code)


def _address_char(c: str) -> str:
    if c in _APOSTROPHES:
        return "['\u2019]"
    base = _base_letter(c).lower()
    if len(base) == 1 and base in _LETTER_FORMS:
        # any accented form, or the letter followed by combining accents (text in NFD)
        return "[%s][\u0300-\u036f]*" % re.escape(_LETTER_FORMS[base])
    return re.escape(c)


def _address_pattern(text: str) -> "re.Pattern[str]":
    """The address part in any case and with or without its accents, its words separated by
    any spaces (no-break ones too), commas or hyphens, with ' and \u2019 taken for the same
    apostrophe: "rue de l'Église" also finds "RUE DE L\u2019EGLISE", "Jean-Jaurès" finds
    "Jean Jaurès"."""
    words = ["".join(_address_char(c) for c in w) for w in re.split(r"[\s,\-\u2010\u2013]+", text.strip()) if w]
    return re.compile(r"(?<!\w)%s(?!\w)" % r"[\s,\-\u2010\u2013]+".join(words), re.IGNORECASE)


def _street_like(text: str) -> bool:
    """It names a street: a street word ("rue", "avenue", "Road"...) as a whole word, or a short
    or ambiguous one ("bd", "St", "place") beside a number."""
    if _STREET_RE.search(text):
        return True
    return any(c.isdigit() for c in text) and bool(_STREET_NUMBERED_RE.search(text))


def _digit_run(part: str) -> str:
    """The longest run of words that hold a digit ("NY 10001" gives "10001", "London SW1A
    1AA" gives "SW1A 1AA"): the postcode."""
    best: List[str] = []
    run: List[str] = []
    for word in part.split():
        if any(c.isdigit() for c in word):
            run.append(word)
            if len(run) > len(best):
                best = list(run)
        else:
            run = []
    return " ".join(best)


def _other_is_address(label: str) -> bool:
    """An "Other" contact is an address when it names a street, or holds a postcode with at
    least one more word ("75011 Paris", "London SW1A 1AA"). A year ("Available from 2027")
    or a single letter ("Driving licence B") is no postcode."""
    if _street_like(label):
        return True
    if len(label.split()) < 2:
        return False
    if _UK_POSTCODE.search(label):
        return True
    for match in _DIGIT_RUN.finditer(label):
        run = match.group(0)
        if not (len(run) == 4 and run[:2] in ("19", "20")):  # 1900 to 2099: a year
            return True
    return False


def _address_parts(label: str) -> List[str]:
    """The parts of an address between its commas, a part that is only a house number ("12",
    "12 bis") joined to the next one: "12, rue des Lilas" gives "12 rue des Lilas"."""
    out: List[str] = []
    number = ""
    for part in (p.strip() for p in _ADDRESS_SPLIT.split(label)):
        if not part:
            continue
        if _NUMBER_ONLY.match(part):
            number = (number + " " + part).strip()
            continue
        out.append((number + " " + part) if number else part)
        number = ""
    if number:
        out.append(number)
    return out


def _link_like(text: str) -> bool:
    return any(mark in text for mark in "./@")


def _email_pattern(address: str) -> "re.Pattern[str]":
    return re.compile(r"(?<![\w.%%+-])%s(?!\.?[A-Za-z0-9-])" % re.escape(address), re.IGNORECASE)


def _phone_patterns(value: str) -> List["re.Pattern[str]"]:
    """The number however it is spaced or punctuated, with or without its country code, and in
    its national form ("+33 6 12 34 56 78", "06.12.34.56.78", "+33 (0)6 12...")."""
    digits = re.sub(r"\D", "", value)
    if len(digits) < 8:
        return []
    forms = {digits}
    if value.strip().startswith("+"):
        for cc in (1, 2, 3):
            rest = digits[cc:]
            if len(rest) >= 9:
                forms.add(rest)
            if len(rest) >= 8 and not rest.startswith("0"):
                forms.add("0" + rest)
    elif digits.startswith("0"):
        forms.add(digits[1:])
    prefix = r"(?:\+\s*\d{1,3}%s(?:\(0\)%s)?)?" % (_PHONE_SEP, _PHONE_SEP)
    out = []
    for form in sorted(forms, key=len, reverse=True):
        if len(form) < 8:
            continue
        body = _PHONE_SEP.join(re.escape(d) for d in form)
        out.append(re.compile(r"(?<![\d+])%s%s(?!\d)" % (prefix, body)))
    return out


class _Withholder:
    """Original strings and their placeholders; the same string always gets the same one.

    The header's contacts also give detectors: every way of writing the same email, phone or
    link that appears in a text is registered as it is written, so it is restored exactly."""

    def __init__(self, taken: Sequence[str] = ()) -> None:
        self.mapping: Dict[str, str] = {}  # placeholder -> original
        self._by_original: Dict[str, str] = {}
        self._counts: Dict[str, int] = {}
        self._detectors: List[Tuple["re.Pattern[str]", str]] = []
        # Bracketed words the user (or the ad) wrote that look like placeholders ("[link]"):
        # never used as a placeholder, so they stay as they are written.
        self._taken = {t.upper() for t in taken}

    def register(self, original: str, kind: str) -> None:
        original = original.strip()
        if len(original) < 5 or original in self._by_original:
            return
        while True:
            n = self._counts.get(kind, 0) + 1
            self._counts[kind] = n
            if kind == "LINK":
                placeholder = "[LINK %d]" % n
            else:
                placeholder = "[%s]" % kind if n == 1 else "[%s %d]" % (kind, n)
            if placeholder.upper() not in self._taken:
                break
        self.mapping[placeholder] = original
        self._by_original[original] = placeholder

    def scan(self, text: str) -> None:
        for pattern, kind in self._detectors:
            for match in pattern.finditer(text):
                self.register(match.group(0), kind)
        for match in _EMAIL_RE.finditer(text):
            self.register(match.group(0), "EMAIL")
        for match in _PHONE_RE.finditer(text):
            found = _phone_found(match)
            if found:
                self.register(found, "PHONE")

    def apply(self, text: str) -> str:
        self.scan(text)
        for original in sorted(self._by_original, key=len, reverse=True):
            if original in text:
                text = text.replace(original, self._by_original[original])
        return text

    def apply_deep(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.apply(value)
        if isinstance(value, list):
            return [self.apply_deep(v) for v in value]
        if isinstance(value, dict):
            return {k: self.apply_deep(v) for k, v in value.items()}
        return value

    def _add_addresses(self, labels: Sequence[str]) -> None:
        """The place contacts: the location ("city") and an "Other" contact that is an address.
        Each is judged on its own. Withheld wherever they appear, however spaced, capitalised,
        accented, hyphenated or apostrophised: a contact that holds a digit, whole ("New York,
        NY 10001"); each of its parts that holds a digit or names a street ("NY 10001", "12 rue
        des Lilas", "Rue des Lilas"); a street without its house number ("rue des Lilas"); and
        a postcode ("10001", "SW1A 1AA"). Places without a number or a street word are sent
        ("New York", "United Kingdom", "Le Havre")."""

        def withhold(piece: str) -> None:
            piece = piece.strip()
            if len(piece) >= 5:
                self.register(piece, "ADDRESS")
                self._detectors.append((_address_pattern(piece), "ADDRESS"))

        for label in (label.strip() for label in labels):
            if not label:
                continue
            parts = _address_parts(label)
            kept = [p for p in parts if any(c.isdigit() for c in p) or _street_like(p)]
            if any(c.isdigit() for c in label) or (kept and len(parts) > 1):
                withhold(label)
            for part in kept:
                withhold(part)
                street = _HOUSE_NUMBER.sub("", part).strip()
                if street != part and _street_like(part) and not any(c.isdigit() for c in street):
                    withhold(street)
                withhold(_digit_run(part))

    @classmethod
    def for_content(cls, content: Dict[str, Any], taken: Sequence[str] = ()) -> "_Withholder":
        w = cls(taken)
        places: List[str] = []  # the location, and "Other" contacts that are not links
        for contact in content.get("header", {}).get("contacts", []):
            kind = contact.get("type")
            label = str(contact.get("label") or "")
            url = str(contact.get("url") or "")
            if kind == "email":
                for value in (label, re.sub(r"^mailto:", "", url, flags=re.IGNORECASE)):
                    if "@" in value:
                        w.register(value, "EMAIL")
                        w._detectors.append((_email_pattern(value.strip()), "EMAIL"))
            elif kind == "phone":
                for value in (label, re.sub(r"^tel:", "", url, flags=re.IGNORECASE)):
                    if sum(c.isdigit() for c in value) >= 6:
                        w.register(value, "PHONE")
                        w._detectors.extend((p, "PHONE") for p in _phone_patterns(value))
            elif kind == "city":
                places.append(label)
            elif kind == "other" and not url.strip() and not _link_like(label):
                if _other_is_address(label):
                    places.append(label)
            else:
                for value in (url, _SCHEME_RE.sub("", url), label):
                    if any(mark in value for mark in "./@"):
                        w.register(value, "LINK")
                for value in (url, label):
                    bare = _SCHEME_RE.sub("", value.strip()).rstrip("/")
                    if len(bare) >= 5 and any(mark in bare for mark in "./"):
                        w._detectors.append((_link_pattern(bare), "LINK"))
        w._add_addresses(places)
        for text in _strings(content):
            w.scan(text)
        return w


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)


def placeholder_literals(texts: Iterable[str]) -> List[str]:
    """What looks like a placeholder ("[link]", "[EMAIL]") in text written by the user or the
    ad, as it is written."""
    found = set()
    for text in texts:
        found.update(m.group(0) for m in _PLACEHOLDER_LIKE.finditer(text))
    return sorted(found)


def withhold_contacts(content: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """A copy of ``content`` with every contact detail (in the header and wherever the same
    string appears in the text, plus any other email address or phone number) replaced by a
    placeholder such as [EMAIL], [PHONE] or [LINK 1]; and the mapping placeholder -> original."""
    w = _Withholder.for_content(content, placeholder_literals(_strings(content)))
    return w.apply_deep(copy.deepcopy(content)), dict(w.mapping)


def withhold_texts(
    content: Optional[Dict[str, Any]], extra_texts: Sequence[str]
) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """``withhold_contacts`` for a résumé and some other texts of the person (targets, group
    names) at once, with the same placeholders: (a copy of ``content`` with its contact details
    withheld, or None without a résumé; the texts withheld). Without a résumé only email
    addresses and phone numbers are found in the texts (there is no header to learn links from)."""
    texts = [t if isinstance(t, str) else "" for t in extra_texts]
    resume = content if isinstance(content, dict) else None
    base = resume if resume is not None and isinstance(resume.get("header", {}), dict) else {}
    w = _Withholder.for_content(base, placeholder_literals(list(_strings(resume or {})) + texts))
    withheld = w.apply_deep(copy.deepcopy(resume)) if resume is not None else None
    return withheld, [w.apply(t) for t in texts]


def _path(parent: str, key: Any) -> str:
    return "%s.%s" % (parent, key) if parent else str(key)


def _field_texts(value: Any, path: str = "") -> Dict[str, str]:
    """path -> text of every string in ``value``, paths as ``restore_contacts`` names them."""
    if isinstance(value, str):
        return {path: value}
    out: Dict[str, str] = {}
    if isinstance(value, list):
        for i, sub in enumerate(value):
            key = sub.get("id") if isinstance(sub, dict) and isinstance(sub.get("id"), str) else i
            out.update(_field_texts(sub, _path(path, key)))
    elif isinstance(value, dict):
        for k, v in value.items():
            out.update(_field_texts(v, _path(path, k)))
    return out


def sent_fields(content: Dict[str, Any], mapping: Dict[str, str]) -> Dict[str, str]:
    """path -> the text each field of ``content`` was sent as: its originals replaced by their
    placeholders, longest first, as ``_Withholder.apply`` did."""
    originals = sorted(mapping.items(), key=lambda item: len(item[1]), reverse=True)
    out = {}
    for path, text in _field_texts(content).items():
        for placeholder, original in originals:
            if original in text:
                text = text.replace(original, placeholder)
        out[path] = text
    return out


def restore_contacts(
    value: Any,
    mapping: Dict[str, str],
    literals: Sequence[str] = (),
    sent: Optional[Dict[str, str]] = None,
    originals: Optional[Dict[str, str]] = None,
) -> Tuple[Any, List[Dict[str, str]]]:
    """Put the originals back for the placeholders in ``value`` (any nesting of strings).

    A placeholder the AI changed in an obvious way ("[E-MAIL]", "[ email ]", "[LINK1]") is
    restored when it can only mean one placeholder that was sent. Returns (restored, altered):
    ``altered`` lists what looks like a placeholder but cannot be matched to one ("[LINK 9]",
    "[LINK]" when two links were sent): it is left as it is and reported, never guessed.
    Paths use ids where a list holds objects with ids (``sections.s2.entries.e2.text``).
    ``literals``: what the user or the ad wrote that looks like a placeholder ("[link]"); it
    is no placeholder (none was ever named so), so it stays exactly as written, unreported.
    ``sent`` (path -> the text sent for that field) and ``originals`` (path -> the user's
    text): a placeholder in a field whose sent text did not hold it (the AI moved or swapped
    it) is not restored there; the field keeps the user's text and the placeholder is reported.
    """
    altered: List[Dict[str, str]] = []
    order = sorted(mapping, key=len, reverse=True)
    own = {l.upper() for l in literals} - {p.upper() for p in mapping}  # in any case

    def known(match: "re.Match[str]") -> Optional[str]:
        kind = _PLACEHOLDER_KINDS.get(match.group(1).upper())
        number = match.group(2)
        if kind is None:
            return None
        same_kind = [p for p in mapping if p == "[%s]" % kind or p.startswith("[%s " % kind)]
        if not number:
            candidate = same_kind[0] if len(same_kind) == 1 else None
        elif kind == "LINK" or int(number) > 1:
            candidate = "[%s %d]" % (kind, int(number))
        else:
            candidate = "[%s]" % kind
        return candidate if candidate in mapping else None

    def strays(item: str, path: str) -> List[str]:
        """The placeholders in ``item`` that the request did not have in this field."""
        if sent is None:
            return []
        found = {p for p in mapping if p in item}
        for match in _PLACEHOLDER_LIKE.finditer(item):
            if match.group(0).upper() not in own:
                placeholder = known(match)
                if placeholder is not None:
                    found.add(placeholder)
        had = sent.get(path, "")
        return sorted(p for p in found if p not in had)

    def walk(item: Any, path: str) -> Any:
        if isinstance(item, str):
            moved = strays(item, path)
            if moved:  # never written where it was not: the field stays as the user wrote it
                altered.extend({"path": path, "text": p, "moved": True} for p in moved)
                return originals.get(path, item) if originals is not None else item
            for placeholder in order:
                if placeholder in item:
                    item = item.replace(placeholder, mapping[placeholder])

            def fix(match: "re.Match[str]") -> str:
                if match.group(0).upper() in own:
                    return match.group(0)
                placeholder = known(match)
                if placeholder is not None:
                    return mapping[placeholder]
                altered.append({"path": path, "text": match.group(0)})
                return match.group(0)

            return _PLACEHOLDER_LIKE.sub(fix, item)
        if isinstance(item, list):
            out = []
            for i, sub in enumerate(item):
                key = sub.get("id") if isinstance(sub, dict) and isinstance(sub.get("id"), str) else i
                out.append(walk(sub, _path(path, key)))
            return out
        if isinstance(item, dict):
            return {k: walk(v, _path(path, k)) for k, v in item.items()}
        return item

    return walk(value, ""), altered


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
    typed = [str(ad_text)] + [str(t) for t in notes_texts]
    typed += [_input_text((inputs or {}).get(key)) for key in ("emphasis", "angle", "notes")]
    typed += [name for name, _ in stress]
    taken = placeholder_literals(list(_strings(base_content)) + typed)
    w = _Withholder.for_content(base_content, taken)
    without = w.apply_deep(copy.deepcopy(base_content))
    payload: Dict[str, Any] = {
        "language": base_content["language"],
        "user_language": user_language if user_language in content_model.LANGUAGES else "en",
        "job_ad": str(ad_text).strip(),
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
    return payload, dict(w.mapping)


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


def sent_literals(payload: Any, mapping: Dict[str, str]) -> List[str]:
    """What looks like a placeholder in the request sent but is not one: the user's or the
    ad's own words (placeholders are never named like them)."""
    return [x for x in placeholder_literals(_strings(payload)) if x not in mapping]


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
# The truth check

_NUMBER_WORDS = {
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "hundred": 100,
    "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "sept": 7, "huit": 8, "neuf": 9, "dix": 10,
    "onze": 11, "douze": 12, "treize": 13, "quatorze": 14, "quinze": 15, "seize": 16,
    "vingt": 20, "trente": 30, "quarante": 40, "cinquante": 50, "cent": 100,
}
# "one", "un" and "une" are also pronouns and articles: they count as 1 only in the sources.
_SOURCE_ONLY_WORDS = {"one": 1, "un": 1, "une": 1, "first": 1, "premier": 1}
_MAGNITUDES = {
    "million": "million", "millions": "million", "mn": "million",
    "billion": "billion", "billions": "billion", "bn": "billion", "milliard": "billion", "milliards": "billion",
    "k": "thousand", "thousand": "thousand", "mille": "thousand",
}
_NUMBER_RE = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)(?!\.?\d)(?:\s?(%))?(?:\s?("
    + "|".join(sorted(_MAGNITUDES, key=len, reverse=True))
    + r")\b)?"
)
_FACT_WORDS = {
    "master", "masters", "msc", "mba", "bachelor", "bachelors", "licence", "bts", "dut", "phd",
    "doctorate", "doctorat", "diploma", "diplome", "degree", "certified", "certification",
    "certificate", "certifie", "certifiee", "toeic", "toefl", "ielts", "native", "fluent",
    "bilingual", "bilingue", "courant", "natif", "maternelle", "a1", "a2", "b1", "b2", "c1", "c2",
}
_LANGUAGES = {
    "english", "french", "spanish", "german", "italian", "portuguese", "chinese", "mandarin",
    "arabic", "japanese", "russian", "dutch", "anglais", "francais", "espagnol", "allemand",
    "italien", "portugais", "chinois", "arabe", "japonais", "russe", "neerlandais",
}
_LEVELS = {
    "a1", "a2", "b1", "b2", "c1", "c2", "native", "fluent", "bilingual", "bilingue", "courant",
    "natif", "native", "maternelle", "intermediate", "intermediaire", "beginner", "debutant",
    "advanced", "avance", "professional", "professionnel", "proficiency", "notions", "basic",
    "conversational", "elementary", "upper",
}
_CONNECTORS = {"of", "de", "du", "des", "la", "le", "for", "&", "y", "di", "van", "von", "der"}
_NOT_NAMES = {"I"}  # capitalised, but never a fact
_LINK_MD = re.compile(r"\[([^\]]*)\]\(([^)\s]*)\)")
_TOKEN_RE = re.compile(r"[^\W_](?:[\w'’&+./-]*[\w+&])?")
_WORD_RE = re.compile(r"[^\W_]+")
_SENTENCE_END = set(".!?:;•–—(\n")


_GROUPED_COMMA = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d,])")
_GROUPED_SPACE = re.compile(r"(?<![\d.,])\d{1,3}(?: \d{3})+(?![\d,.])")


def _strip_markup(text: str) -> str:
    return _LINK_MD.sub(r"\1", text).replace("*", "")


def _fold(text: str) -> str:
    """Lower case, no accents, one space between words, decimal commas as points."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    text = text.replace("’", "'").replace(" ", " ").replace(" ", " ")
    text = " ".join(text.split())
    # Digit groups first ("1,200", "3 400", "2 500 000" are one number), then decimal commas.
    text = _GROUPED_COMMA.sub(lambda m: m.group(0).replace(",", ""), text)
    text = _GROUPED_SPACE.sub(lambda m: m.group(0).replace(" ", ""), text)
    return re.sub(r"(?<=\d),(?=\d)", ".", text)


def _with_digits(folded: str, words: Dict[str, int]) -> str:
    return re.sub(
        r"\b(%s)\b" % "|".join(sorted(words, key=len, reverse=True)),
        lambda m: str(words[m.group(1)]),
        folded,
    )


def _numbers(text: str) -> List[Tuple[str, str, bool, Optional[str], int]]:
    """(shown, value, percent, magnitude, end) for each number of a folded text."""
    out = []
    for match in _NUMBER_RE.finditer(text):
        value = match.group(1)
        if "." in value:
            value = value.rstrip("0").rstrip(".")
        magnitude = _MAGNITUDES.get(match.group(3)) if match.group(3) else None
        out.append((match.group(0).strip(), value, bool(match.group(2)), magnitude, match.end(1)))
    return out


class _Sources:
    """The base résumé and the selected notes, folded, for lookups."""

    def __init__(self, contexts: Sequence[str]) -> None:
        source_words = dict(_NUMBER_WORDS, **_SOURCE_ONLY_WORDS)
        self.contexts = [_with_digits(_fold(_strip_markup(c)), source_words) for c in contexts if c]
        self.text = "\n".join(self.contexts)
        self.words = set(_WORD_RE.findall(self.text))
        self.numbers: Dict[str, List[Tuple[bool, set]]] = {}
        for context in self.contexts:
            for _, value, percent, magnitude, end in _numbers(context):
                after = set(_WORD_RE.findall(context[end:end + 30])[:3])
                nearby = {_MAGNITUDES[w] for w in after if w in _MAGNITUDES}
                if magnitude:
                    nearby.add(magnitude)
                self.numbers.setdefault(value, []).append((percent, nearby))

    def has_phrase(self, phrase: str) -> bool:
        folded = _fold(phrase)
        return bool(folded) and re.search(r"(?<!\w)%s(?!\w)" % re.escape(folded), self.text) is not None

    def number_problem(self, value: str, percent: bool, magnitude: Optional[str]) -> bool:
        found = self.numbers.get(value)
        if not found:
            return True
        if percent and not any(p for p, _ in found):
            return True
        if magnitude and not any(magnitude in near for _, near in found):
            return True
        return False

    def has_pair(self, language: str, level: str) -> bool:
        return any(
            re.search(r"\b%s\b" % language, c) and re.search(r"\b%s\b" % level, c) for c in self.contexts
        )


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
    out.extend(str(t) for t in notes_texts)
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


def _snippet(text: str, needle: str) -> str:
    at = text.casefold().find(needle.casefold())
    if at < 0:
        digits = re.sub(r"[^\d.]", "", needle)
        at = text.find(digits) if digits else -1
    if at < 0:
        return text[:90] + ("…" if len(text) > 90 else "")
    start = max(0, at - 40)
    end = min(len(text), at + len(needle) + 40)
    if start:  # begin and end on whole words
        space = text.find(" ", start, at)
        start = space + 1 if space >= 0 else start
    if end < len(text):
        space = text.rfind(" ", at + len(needle), end)
        end = space if space >= 0 else end
    return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")


def _sentence_start(text: str, at: int) -> bool:
    before = text[:at].rstrip(" \t*\"'“«")
    return not before or before[-1] in _SENTENCE_END or before.endswith("- ")


def _is_capital(token: str) -> bool:
    if re.match(r"^[ld]['’]\w", token):  # l'Est, d'Arc
        token = token[2:]
    return token[:1].isupper()


def _is_acronym(token: str) -> bool:
    letters = [c for c in token if c.isalpha()]
    return len(token) >= 2 and len(letters) >= 1 and all(c.isupper() for c in letters)


# Words that start a sentence without being a name: verbs ("Led", "Spearheaded", "Négocié"),
# articles, prepositions and the like. Any other capitalised first word is checked ("Oracle
# migration of...", "Head of Export").
_OPENERS = {
    "led", "built", "rebuilt", "won", "ran", "grew", "cut", "set", "drove", "made", "took", "gave",
    "kept", "sold", "brought", "taught", "wrote", "met", "found", "began", "became", "chose", "held",
    "spent", "sent", "rose", "saw", "oversaw", "undertook", "broke", "bought", "put", "read", "told",
    "thought", "understood", "spoke", "stood", "sought", "fed", "lent", "ran", "shaped",
    "the", "a", "an", "in", "on", "at", "as", "by", "of", "for", "from", "to", "into", "with",
    "without", "within", "over", "under", "across", "through", "after", "before", "during", "since",
    "while", "when", "where", "about", "around", "together", "then", "also", "now", "and", "but",
    "our", "my", "his", "her", "their", "its", "this", "that", "these", "those", "each", "every",
    "all", "both", "some", "other", "another", "more", "most", "many", "several", "new", "own",
    "key", "main", "first", "second", "third", "regular", "strong", "close", "daily", "weekly",
    "monthly", "quarterly", "annual", "yearly", "responsible", "member", "full", "sole", "joint",
    "top", "best", "high", "large", "small", "major", "early", "later", "solid", "proven", "hands",
    "le", "la", "les", "un", "une", "des", "du", "de", "en", "au", "aux", "avec", "pour", "par",
    "sur", "sous", "dans", "depuis", "chez", "entre", "vers", "plus", "moins", "très", "tout",
    "toute", "tous", "toutes", "chaque", "mon", "ma", "mes", "notre", "nos", "son", "sa", "ses",
    "leur", "leurs", "ce", "cette", "ces", "et", "puis", "premier", "première", "responsable",
    "membre", "mis", "mise", "pris", "fait", "conduit", "construit", "obtenu", "vendu", "ouvert",
    "réduit", "produit", "suivi", "élu", "élue", "promu", "promue",
}
_OPENER_ENDINGS = ("ed", "ing", "ly", "é", "ée", "és", "ées", "ait", "aient")


def _opener(token: str) -> bool:
    if _is_acronym(token):
        return False
    word = token.casefold()
    return word in _OPENERS or (len(word) >= 4 and word.endswith(_OPENER_ENDINGS))


def _names(text: str) -> Iterator[str]:
    """Capitalised names (one or more words, joined by "of", "de", "&"...) and acronyms. A verb
    or a small word that starts a sentence is left out of the name it starts."""
    tokens = [(m.group(0), m.start(), m.end()) for m in _TOKEN_RE.finditer(text)]
    groups: List[List[Tuple[str, int, int]]] = []
    current: List[Tuple[str, int, int]] = []
    for token in tokens:
        word, start, _ = token
        joined = bool(current) and text[current[-1][2]:start].strip() == ""
        if _is_capital(word) or (word[:1].isdigit() and _is_acronym(word)):
            if current and not joined:
                groups.append(current)
                current = []
            current.append(token)
        elif current and joined and word.casefold() in _CONNECTORS:
            current.append(token)
        else:
            if current:
                groups.append(current)
            current = []
    if current:
        groups.append(current)
    for group in groups:
        while group and group[-1][0].casefold() in _CONNECTORS:
            group = group[:-1]
        if group and _sentence_start(text, group[0][1]) and _opener(group[0][0]):
            group = group[1:]
            while group and group[0][0].casefold() in _CONNECTORS:
                group = group[1:]
        if not group or (len(group) == 1 and group[0][0] in _NOT_NAMES):
            continue
        yield text[group[0][1]:group[-1][2]].rstrip(".")


def truth_check(tailored_content: Dict[str, Any], sources: Sequence[str]) -> List[Dict[str, str]]:
    """Facts of the tailored text that the sources do not hold, each with where it is.

    Numbers (with their % sign or "million"), years, capitalised names and acronyms, degrees,
    certificates and language levels must appear in the sources (case, accents and the way a
    number is written aside: "nine" is 9, "52%" is "52 %", "1,200" and "1 200" are 1200).

    Known limits (the check finds new facts, not moved ones):
    - a number present anywhere in the sources is accepted, wherever it is used;
    - a year moved from one job to another passes (so does a figure moved between bullets);
    - tool names written in lower case ("excel", "sap") are not checked;
    - a claim built only from words that are in the sources is not caught.
    A placeholder the AI altered is added by ``complete`` (kind "placeholder")."""
    src = _Sources(sources)
    out: List[Dict[str, str]] = []
    seen = set()

    def flag(path: str, shown: str, kind: str, field_text: str) -> None:
        if (path, shown.casefold()) in seen:
            return
        seen.add((path, shown.casefold()))
        out.append({"path": path, "text": shown, "kind": kind, "snippet": _snippet(field_text, shown)})

    for path, raw, context in _fields(tailored_content):
        text = _strip_markup(raw)
        folded = _with_digits(_fold(text), _NUMBER_WORDS)
        for shown, value, percent, magnitude, _ in _numbers(folded):
            if src.number_problem(value, percent, magnitude):
                kind = "year" if re.fullmatch(r"(19|20)\d\d", value) and not percent and not magnitude else "number"
                flag(path, shown, kind, text)
        for name in _names(text):
            if not src.has_phrase(name):
                flag(path, name, "name", text)
        for word in set(_WORD_RE.findall(_fold(text))):
            if word in _FACT_WORDS and word not in src.words:
                original = re.search(r"(?i)\b%s\b" % re.escape(word), unicodedata.normalize("NFKD", text))
                flag(path, original.group(0) if original else word, "fact", text)
        folded_context = _fold(_strip_markup(context))
        words = set(_WORD_RE.findall(folded_context))
        spoken = words & _LANGUAGES
        if len(spoken) == 1:
            language = next(iter(spoken))
            for level in sorted(words & _LEVELS):
                if not src.has_pair(language, level):
                    match = re.search(r"(?i)\b%s\b" % re.escape(level), unicodedata.normalize("NFKD", text))
                    flag(path, match.group(0) if match else level, "language", text)
    return out


# ---------------------------------------------------------------------------
# Records


def _clean_inputs(inputs: Any) -> Dict[str, Any]:
    if not isinstance(inputs, dict):
        raise TailoringError("bad_request", "The choices must be an object")
    out: Dict[str, Any] = {"emphasis": "", "angle": "", "notes": "", "topics": []}
    for key, value in inputs.items():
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
    return out


_COLUMNS = (
    "id, profile_id, job_ad_id, base_document_id, result_document_id, inputs_json, request_json, "
    "proposal_id, gaps_json, checks_json, summary_json, status, error, prompt_version, created_at, updated_at"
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
    return {
        "id": row["id"],
        "status": row["status"],
        "job_ad_id": row["job_ad_id"],
        "job_ad": {k: ad[k] for k in ad.keys()} if ad else None,
        "base_document_id": row["base_document_id"],
        "base_title": base["title"] if base else None,
        "base_language": base["language"] if base else None,
        "result_document_id": row["result_document_id"],
        "inputs": _loads(row["inputs_json"], {}),
        "gaps": _loads(row["gaps_json"], []),
        "checks": _loads(row["checks_json"], []),
        "summary": _loads(row["summary_json"], None),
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
    now = _now()
    with db.LOCK:
        existing = conn.execute(
            "SELECT id, proposal_id FROM tailorings WHERE profile_id = ? AND job_ad_id = ? "
            "AND status IN ('draft','waiting','failed') ORDER BY updated_at DESC LIMIT 1",
            (profile_id, job_ad_id),
        ).fetchone()
        if existing is not None:
            tailoring_id = existing["id"]
            reject_pending(conn, profile_id, existing["proposal_id"])  # a new request replaces it
            conn.execute(
                "UPDATE tailorings SET base_document_id = ?, inputs_json = ?, request_json = NULL, "
                "proposal_id = NULL, error = NULL, status = 'draft', prompt_version = ?, updated_at = ? "
                "WHERE id = ? AND profile_id = ?",
                (base_document_id, json.dumps(clean, ensure_ascii=False), PROMPT_VERSION, now, tailoring_id, profile_id),
            )
        else:
            tailoring_id = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO tailorings (id, profile_id, job_ad_id, base_document_id, inputs_json, status, "
                "prompt_version, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'draft', ?, ?, ?)",
                (tailoring_id, profile_id, job_ad_id, base_document_id, json.dumps(clean, ensure_ascii=False),
                 PROMPT_VERSION, now, now),
            )
    return get(conn, profile_id, tailoring_id)


def selected_notes(profile_id: str, topics: Sequence[str]) -> List[str]:
    texts: List[str] = []
    for topic in topics:
        if topic not in TAILOR_TOPICS:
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
        fresh = stored is None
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
            payload, mapping = build_request(doc["content"], ad["text"], inputs, sources, user_language, stress)
            stored = {
                "payload": payload,
                "mapping": mapping,
                "base": doc["content"],
                "template": doc["template"],
                "base_title": doc["title"],
                "sources": sources,
                "prompt_version": PROMPT_VERSION,
            }
        conn.execute(
            "UPDATE tailorings SET request_json = ?, status = CASE WHEN status = 'failed' THEN 'failed' ELSE 'waiting' END, "
            "updated_at = ? WHERE id = ? AND profile_id = ?",
            (json.dumps(stored, ensure_ascii=False), _now(), tailoring_id, profile_id),
        )
        inputs = _loads(row["inputs_json"], {})
    return {"task": TASK, "payload": stored["payload"], "fresh": fresh, "inputs": inputs}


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
    check) and its unfinished ones. The résumés they made stay."""
    with db.LOCK:
        rows = conn.execute(
            "SELECT status, checks_json FROM tailorings WHERE profile_id = ? AND job_ad_id = ?",
            (profile_id, job_ad_id),
        ).fetchall()
    done = [r for r in rows if r["status"] == "done"]
    checks = 0
    for row in done:
        items = _loads(row["checks_json"], [])
        checks += len(items) if isinstance(items, list) else 0
    return {"finished": len(done), "checks": checks, "unfinished": len(rows) - len(done)}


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


def complete(conn: sqlite3.Connection, profile_id: str, tailoring_id: Any, answer: Any) -> Dict[str, Any]:
    """Use the answer: a new document, its gaps, the facts to check, a summary. Completing a
    finished tailoring returns it unchanged (no second document)."""
    with db.LOCK:  # re-entrant: two completions of one tailoring run one after the other
        row = _fetch(conn, profile_id, tailoring_id)
        if row["status"] == "done":
            return _record(conn, row)
        stored = _loads(row["request_json"], None)
        if stored is None:
            raise TailoringError("not_pending", "The request was not made yet")
        literals = sent_literals(stored.get("payload"), stored["mapping"])
        try:
            result = apply_answer(stored["base"], answer, stored["mapping"], literals)
        except TailoringError as exc:
            conn.execute(
                "UPDATE tailorings SET status = 'failed', error = ?, updated_at = ? WHERE id = ? AND profile_id = ?",
                ("\n".join(exc.errors or [str(exc)]), _now(), tailoring_id, profile_id),
            )
            raise
        tailored = result["content"]
        checks = truth_check(tailored, source_texts(stored["base"], stored.get("sources", [])))
        checks.extend(placeholder_checks(tailored, result["placeholders"]))  # also in "Facts to check"
        for item in checks + result["kept_fields"]:
            item["where"] = where(tailored, item["path"])
        for item in result["removed"]:
            item["where"] = where(stored["base"], item["path"])
        gaps = _lines(answer.get("gaps"), MAX_GAPS, stored["mapping"], literals)
        changes = _lines(answer.get("changes"), MAX_CHANGES, stored["mapping"], literals)
        try:
            ad = job_ads.get(conn, profile_id, row["job_ad_id"])
        except JobAdError:
            raise TailoringError("not_found", "Job ad not found")
        try:
            doc = documents.create(
                conn, profile_id, "resume", _title(ad, stored["base_title"]), tailored["language"], tailored,
                template=stored["template"], category="specific",
                company=ad["company"], role=ad["role"], industry=ad["industry"],
            )
        except DocumentError as exc:
            raise TailoringError("bad_answer", "The tailored résumé could not be saved: %s" % exc)
        summary = {
            "stats": result["stats"],
            "removed": result["removed"],
            "dropped": result["dropped"],
            "restored_hidden": result["restored_hidden"],
            "kept_fields": result["kept_fields"],
            "shown": result["shown"],
            "placeholders": result["placeholders"],
            "repair_notes": result["notes"],
            "changes": changes,
        }
        try:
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
        except BaseException:
            documents.delete(conn, profile_id, doc["id"])  # never a document without its record
            raise
        # Analytics: the job ad's application, a draft (never fails the tailoring)
        applications.record_tailoring(conn, profile_id, ad, doc["id"])
        return get(conn, profile_id, tailoring_id)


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
    """The finished tailoring that made this document, or None."""
    if not isinstance(document_id, str):
        return None
    with db.LOCK:
        row = conn.execute(
            "SELECT %s FROM tailorings WHERE profile_id = ? AND result_document_id = ? AND status = 'done' "
            "ORDER BY updated_at DESC LIMIT 1" % _COLUMNS,
            (profile_id, document_id),
        ).fetchone()
    return _record(conn, row) if row else None


def discard(conn: sqlite3.Connection, profile_id: str, tailoring_id: Any) -> None:
    with db.LOCK:
        row = _fetch(conn, profile_id, tailoring_id)
        proposals.forget(conn, profile_id, row["proposal_id"])  # its request goes with it
        conn.execute("DELETE FROM tailorings WHERE id = ? AND profile_id = ?", (tailoring_id, profile_id))
