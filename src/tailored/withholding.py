"""Contact details withheld behind placeholders before anything is sent to the AI, and put
back in its answer (moved out of tailoring.py, unchanged: the résumé tailoring and the cover
letter tailoring share it).

The header's contacts (email, phone, links, a street address and postcode) and any other email
address or phone number found in the text are replaced by placeholders such as [EMAIL],
[PHONE], [ADDRESS] or [LINK 1]; the same string always gets the same one. A placeholder the AI
changed in an obvious way is restored, anything else is reported, never guessed.
"""
from __future__ import annotations

import copy
import re
import unicodedata
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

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
_IMPORT_STREETS = re.compile(
    r"(?<!\w)(?:calle|avenida|paseo|plaza|carrer|viale|piazza|corso|vicolo|straat|laan|plein|gracht|gasse|platz"
    r"|résidence|residence|bât|bâtiment|batiment|appartement|apt)(?!\w)"
    r"|\w(?:straße|strasse|straat|gasse|weg|platz|laan|gracht|plein)(?!\w)", re.IGNORECASE)
_VIA = re.compile(r"(?<!\w)Via(?!\w)")  # "Via Roma", apart from "via LinkedIn"
_CONTACT_STREET_PREFIX = re.compile(r"^\s*(?:place|bd|av|ave|cours)\.?\s+\S", re.IGNORECASE)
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


def import_street_like(text: str, in_contact_zone: bool = False) -> bool:
    """Recognize the street words used by document import."""
    return (_street_like(text) or bool(_IMPORT_STREETS.search(text) or _VIA.search(text))
            or (in_contact_zone and bool(_CONTACT_STREET_PREFIX.match(text))))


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
    def for_content(
        cls, content: Dict[str, Any], taken: Sequence[str] = (), extra_contacts: Sequence[Dict[str, Any]] = ()
    ) -> "_Withholder":
        """``extra_contacts``: more contact items to withhold after the header's (the sender
        contacts of the user's letters, for a cover letter); none for a résumé."""
        w = cls(taken)
        places: List[str] = []  # the location, and "Other" contacts that are not links
        contacts = list(content.get("header", {}).get("contacts", [])) + [c for c in extra_contacts if isinstance(c, dict)]
        for contact in contacts:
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
    content: Optional[Dict[str, Any]], extra_texts: Sequence[str], *, mapping: Optional[Dict[str, str]] = None,
) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """``withhold_contacts`` for a résumé and some other texts of the person (targets, group
    names) at once, with the same placeholders: (a copy of ``content`` with its contact details
    withheld, or None without a résumé; the texts withheld). Without a résumé only email
    addresses and phone numbers are found in the texts (there is no header to learn links from).
    Job Spotter (spotter_score.py, job_spotter.py), through ``tailoring.withhold_texts``."""
    texts = [t if isinstance(t, str) else "" for t in extra_texts]
    resume = content if isinstance(content, dict) else None
    base = resume if resume is not None and isinstance(resume.get("header", {}), dict) else {}
    w = _Withholder.for_content(base, placeholder_literals(list(_strings(resume or {})) + texts))
    withheld = w.apply_deep(copy.deepcopy(resume)) if resume is not None else None
    redacted = [w.apply(t) for t in texts]
    if mapping is not None:
        mapping.update(w.mapping)
    return withheld, redacted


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


def sent_literals(payload: Any, mapping: Dict[str, str]) -> List[str]:
    """What looks like a placeholder in the request sent but is not one: the user's or the
    ad's own words (placeholders are never named like them)."""
    return [x for x in placeholder_literals(_strings(payload)) if x not in mapping]

