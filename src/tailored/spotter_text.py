"""Job Spotter: the text side of offers that come in. Local rules only, no network.

- ``split_offers(text)``: one pasted block (a whole alert email, a results page copied by hand)
  cut into offers when its shape is clear (separator lines, a repeated "Job title:" label, or
  repeated "View job" / "Voir l'offre" lines); otherwise the whole text is one offer.
- ``extract(text)``: title, company, city, country, contract, start date and language, guessed
  in English and French. Any of them may be "". The user corrects them in the offer sheet.
- ``file_text(path)``: the plain text of a .txt, .md, .eml, .pdf or .docx file. An .eml gives
  its text parts only: no remote content is loaded, attachments are ignored.
- ``find_link(text)``: the first http(s) address in a text (stored, never opened by the app).

Offer text is someone else's text: it is kept as plain text, never markup, never an instruction.
"""
from __future__ import annotations

import codecs
import re
import unicodedata
from email.message import Message
from email.parser import BytesParser
from email.policy import compat32
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional

from . import job_ads
from .job_ads import JobAdError

MAX_TEXT = job_ads.MAX_TEXT  # characters kept per offer
MAX_PASTE = 400000  # characters of one pasted block or one file's text
MAX_OFFERS = 100  # offers taken from one block
MAX_FILE_BYTES = job_ads.MAX_FILE_BYTES
MAX_LINK = 2000
MAX_EMAIL_PARTS = 200
MAX_EMAIL_DEPTH = 20
MAX_EMAIL_HEADERS = 500  # header lines of one part
MAX_EMAIL_HEADER_BYTES = 64 * 1024  # characters of one part's header block
MAX_HEADER_VALUE = 4096  # characters of a header value ever looked at
MIN_PIECE = 40  # characters: a shorter piece is a footer or a stray line, not an offer
FILE_TYPES = (".txt", ".md", ".eml", ".pdf", ".docx")
FIELDS = ("title", "company", "city", "country", "contract", "start_date", "language")
MAX_FIELD = job_ads.MAX_FIELD

NO_TEXT_EMAIL = "This email has no text in it. Paste the offer instead."

# ---------- splitting ----------

_SEPARATOR = re.compile(r"^[ \t]*(?:[-=*_~#•·+][ \t]*){3,}$", re.MULTILINE)
_TITLE_LABEL = re.compile(
    r"^[ \t]*(?:job title|title|position|role|poste|intitul[ée](?: du poste)?|titre du poste)[ \t]*:",
    re.IGNORECASE | re.MULTILINE,
)
_ACTION_LINE = re.compile(
    r"^[ \t]*(?:view (?:the )?(?:job|offer)|see (?:the )?(?:job|offer)|apply(?: now)?|more details|"
    r"voir l['’]offre|voir l['’]annonce|postuler|candidater|en savoir plus)\b[^\n]{0,300}$",
    re.IGNORECASE | re.MULTILINE,
)
_BLANKS = re.compile(r"\n[ \t]*\n+")


def _paragraphs(text: str) -> List[str]:
    return [p.strip() for p in _BLANKS.split(text) if p.strip()]


def _kept(pieces: List[str]) -> List[str]:
    return [p.strip() for p in pieces if len(p.strip()) >= MIN_PIECE]


def split_offers(text: str) -> List[str]:
    """The offers in ``text``, in order (at most MAX_OFFERS). One offer when the shape is unclear."""
    clean = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not clean:
        return []
    # 1. separator lines (---, ===, ***, • • •)
    pieces = _kept(_SEPARATOR.split(clean))
    if len(pieces) >= 2:
        return pieces[:MAX_OFFERS]
    # 2. a repeated "Job title:" label: a new offer starts at each one
    starts = [m.start() for m in _TITLE_LABEL.finditer(clean)]
    if len(starts) >= 2:
        pieces = _kept([clean[a:b] for a, b in zip(starts, starts[1:] + [len(clean)])])
        if len(pieces) >= 2:
            return pieces[:MAX_OFFERS]
    # 3. repeated "View job" lines (alert emails): an offer ends at each one; what follows the
    # last one is the email's footer.
    ends = [m.end() for m in _ACTION_LINE.finditer(clean)]
    if len(ends) >= 2:
        blocks = [clean[a:b].strip() for a, b in zip([0] + ends[:-1], ends)]
        blocks = [b for b in blocks if b]
        if len(blocks) >= 2:
            # The first block also carries the email's opening lines: keep as many of its last
            # paragraphs as the other blocks usually have.
            counts = sorted(len(_paragraphs(b)) for b in blocks[1:])
            usual = max(1, counts[len(counts) // 2])
            first = _paragraphs(blocks[0])
            if len(first) > usual:
                blocks[0] = "\n\n".join(first[-usual:])
            pieces = [b for b in blocks if len(b) >= 10]
            if len(pieces) >= 2:
                return pieces[:MAX_OFFERS]
    return [clean]


# ---------- links ----------

_URL = re.compile(r"https?://[^\s<>\"'()\[\]{}]+", re.IGNORECASE)


def clean_link(value: object) -> Optional[str]:
    """An http(s) address as kept, or None when it is not one: empty, over 2,000 characters,
    another scheme, spaces, backslashes, a user name or password (``user:pass@host``), control
    or invisible format characters."""
    if not isinstance(value, str):
        return None
    link = value.strip()
    if not link or len(link) > MAX_LINK:
        return None
    if any(ord(c) < 32 or ord(c) == 127 or unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in link):
        return None
    if "\\" in link:
        return None
    match = re.match(r"^https?://([^\s/?#]+)[^\s]*$", link, re.IGNORECASE)
    if not match or "@" in match.group(1):
        return None
    return link


def find_link(text: str) -> Optional[str]:
    for match in _URL.finditer(text):
        link = clean_link(match.group(0).rstrip(".,;:!?"))
        if link:
            return link
    return None


# ---------- field guesses ----------

def fold(text: str) -> str:
    """Lower case without accents: "Société Générale" -> "societe generale"."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


_LABELS = {
    "title": r"job title|title|position|role|poste|intitul[ée](?: du poste)?|titre du poste",
    "company": r"company|employer|entreprise|soci[ée]t[ée]|employeur|organisation|organization",
    "place": r"location|place|city|lieu|localisation|ville|lieu de travail|work location",
    "country": r"country|pays",
    "contract": r"contract|contract type|employment type|job type|type de contrat|contrat|type d['’]emploi",
    "start_date": r"start date|start|starting date|date de d[ée]but|d[ée]but|prise de poste|date de prise de poste|disponibilit[ée]",
}
_LABEL_RES = {
    key: re.compile(r"^[ \t]*(?:%s)[ \t]*:[ \t]*(.+)$" % pattern, re.IGNORECASE | re.MULTILINE)
    for key, pattern in _LABELS.items()
}

# Country names as people write them (English and French), folded. A generic list: the user
# corrects anything the guess gets wrong.
COUNTRIES = (
    "france", "belgium", "belgique", "switzerland", "suisse", "luxembourg", "germany", "allemagne",
    "spain", "espagne", "italy", "italie", "portugal", "netherlands", "pays-bas", "united kingdom",
    "royaume-uni", "uk", "ireland", "irlande", "austria", "autriche", "denmark", "danemark",
    "sweden", "suede", "norway", "norvege", "finland", "finlande", "poland", "pologne",
    "czech republic", "republique tcheque", "greece", "grece", "united states", "etats-unis",
    "usa", "canada", "mexico", "mexique", "brazil", "bresil", "argentina", "argentine", "chile",
    "chili", "colombia", "colombie", "china", "chine", "japan", "japon", "south korea",
    "coree du sud", "singapore", "singapour", "india", "inde", "australia", "australie",
    "new zealand", "nouvelle-zelande", "morocco", "maroc", "tunisia", "tunisie", "algeria",
    "algerie", "senegal", "south africa", "afrique du sud", "egypt", "egypte",
    "united arab emirates", "emirats arabes unis", "qatar", "saudi arabia", "arabie saoudite",
    "turkey", "turquie", "israel", "vietnam", "thailand", "thailande", "indonesia", "indonesie",
    "malaysia", "malaisie", "philippines", "hong kong", "taiwan",
)
_COUNTRY_SET = set(COUNTRIES)
_REMOTE = re.compile(r"\b(remote|full remote|t[ée]l[ée]travail(?: complet| total)?|hybrid|hybride)\b", re.IGNORECASE)
# "Lyon, France", "Lyon (69)", "Paris 8e", "Geneva - Switzerland"
_PLACE_LINE = re.compile(r"^[A-ZÀ-Ý][\w'’ .-]{1,40}(?:\s*(?:,|-|–)\s*[A-ZÀ-Ý][\w'’ .-]{1,40}){0,2}(?:\s*\(\d{2,3}\))?$")
_IN_PLACE = re.compile(
    r"\b(?:based in|located in|position in|job in|basé[e]? à|situé[e]? à|poste à|poste basé à)[ \t]+"
    r"([A-ZÀ-Ý][\w'’-]+(?:[ \t-][A-ZÀ-Ý][\w'’-]+){0,2})"
)

_CONTRACTS = (
    (r"\bCDI\b", "CDI"),
    (r"\bCDD\b", "CDD"),
    (r"\bV\.?I\.?E\.?\b", "VIE"),
    (r"\b(?:alternance|apprentissage|apprenticeship|work-study)\b", None),
    (r"\b(?:internship|intern|stage|stagiaire)\b", None),
    (r"\b(?:freelance|independent contractor|ind[ée]pendant)\b", None),
    (r"\b(?:int[ée]rim|temporary|temp contract)\b", None),
    (r"\b(?:fixed[- ]term)\b", None),
    (r"\b(?:permanent(?: contract| position| role)?)\b", None),
    (r"\b(?:part[- ]time|temps partiel)\b", None),
    (r"\b(?:full[- ]time|temps plein)\b", None),
)
_CONTRACT_RES = [(re.compile(p, re.IGNORECASE), label) for p, label in _CONTRACTS]

_START_WORDS = re.compile(
    r"\b(asap|as soon as possible|immediately|immediate start|d[èe]s que possible|imm[ée]diatement|"
    r"d[èe]s maintenant)\b",
    re.IGNORECASE,
)
_MONTHS = (
    r"january|february|march|april|may|june|july|august|september|october|november|december|"
    r"janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[ûu]t|septembre|octobre|novembre|d[ée]cembre"
)
_START_PHRASE = re.compile(
    r"\b(?:starting|start(?:ing)? (?:in|on|from)|from|à partir d[eu']|à compter d[eu']|d[ée]but(?: en| le)?|"
    r"prise de poste(?: en| le)?)[ \t]+((?:\d{1,2}(?:er)?[ \t]+)?(?:%s)(?:[ \t]+\d{4})?|\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{2}-\d{2})"
    % _MONTHS,
    re.IGNORECASE,
)


def _short(value: str) -> str:
    value = " ".join(value.split()).strip(" -–:,.;|")
    return value[:MAX_FIELD]


def _label(text: str, key: str) -> str:
    match = _LABEL_RES[key].search(text)
    return _short(match.group(1)) if match else ""


def _is_country(value: str) -> bool:
    return fold(value).strip(" .") in _COUNTRY_SET


def _split_place(value: str) -> Dict[str, str]:
    """"Lyon, France" -> city Lyon, country France; "France" -> country only."""
    parts = [p.strip() for p in re.split(r"\s*(?:,|\s-\s|\s–\s|/)\s*", value) if p.strip()]
    city, country = "", ""
    for part in parts:
        if not country and _is_country(part):
            country = part
        elif not city and not _REMOTE.fullmatch(part):
            city = part
    if not city and not country and parts:
        city = parts[0]
    city = re.sub(r"\s*\(\d{2,3}\)$", "", city)  # "Paris (75)": the département number goes
    return {"city": _short(city), "country": _short(country)}


def _looks_like_place(line: str) -> bool:
    if len(line) > 70 or ":" in line:
        return False
    folded = fold(line)
    if any(re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(c), folded) for c in _COUNTRY_SET):
        return True
    if _REMOTE.search(line) and len(line.split()) <= 4:
        return True
    return bool(_PLACE_LINE.match(line)) and ("," in line or "(" in line)


def _contract(text: str) -> str:
    label = _label(text, "contract")
    if label:
        return label
    for pattern, name in _CONTRACT_RES:
        match = pattern.search(text)
        if match:
            return name or _short(match.group(0))
    return ""


def _start_date(text: str) -> str:
    label = _label(text, "start_date")
    if label:
        return label[:60]
    match = _START_PHRASE.search(text)
    if match:
        return _short(match.group(1))
    match = _START_WORDS.search(text)
    return _short(match.group(1)) if match else ""


def _place(text: str, lines: List[str]) -> Dict[str, str]:
    label = _label(text, "place")
    if label:
        found = _split_place(label)
        country = _label(text, "country")
        if country and not found["country"]:
            found["country"] = country
        return found
    country = _label(text, "country")
    for line in lines[:12]:
        if _looks_like_place(line):
            found = _split_place(line)
            if country and not found["country"]:
                found["country"] = country
            return found
    match = _IN_PLACE.search(text)
    if match:
        found = _split_place(match.group(1))
        if country and not found["country"]:
            found["country"] = country
        return found
    return {"city": "", "country": _short(country)}


def extract(text: str) -> Dict[str, str]:
    """Title, company, city, country, contract, start date and language; any may be ""."""
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    guessed = job_ads.guess_fields(text)
    title = _label(text, "title") or guessed["role"]
    company = _label(text, "company") or guessed["company"]
    place = _place(text, lines)
    # A short block from an alert ("Title / Company / City / View job"): line 2 is the company.
    if not company and len(text) <= 800 and len(lines) >= 2:
        second = lines[1]
        if (
            len(second) <= 60 and ":" not in second and not _looks_like_place(second)
            and not _ACTION_LINE.match(second) and not _URL.search(second)
            and not second.endswith((".", "!", "?"))
        ):
            company = _short(second)
    if title and _ACTION_LINE.match(title):
        title = ""
    return {
        "title": _short(job_ads._GENDER_RE.sub("", title)) if title else "",
        "company": company,
        "city": place["city"],
        "country": place["country"],
        "contract": _contract(text),
        "start_date": _start_date(text),
        "language": guessed["language"],
    }


# ---------- files ----------


class _HtmlText(HTMLParser):
    """The visible text of an HTML part: no script, style or head; nothing is fetched."""

    _SKIP = {"script", "style", "head", "title", "noscript", "template"}
    _BREAKS = {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "article", "hr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self.skipping = 0
        self.size = 0

    def handle_starttag(self, tag, attrs):  # type: ignore[override]
        if tag in self._SKIP:
            self.skipping += 1
        elif tag in self._BREAKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):  # type: ignore[override]
        if tag in self._SKIP:
            self.skipping = max(0, self.skipping - 1)
        elif tag in self._BREAKS:
            self.parts.append("\n")

    def handle_data(self, data):  # type: ignore[override]
        if self.skipping or self.size > MAX_PASTE:
            return
        self.parts.append(data)
        self.size += len(data)


def html_text(markup: str) -> str:
    parser = _HtmlText()
    try:
        parser.feed(markup[: MAX_PASTE * 4])
        parser.close()
    except Exception:
        pass
    lines = [" ".join(line.split()) for line in "".join(parser.parts).split("\n")]
    out: List[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


_CHARSET = re.compile(r"""charset\s*=\s*["']?([A-Za-z0-9_.:-]{1,40})""", re.IGNORECASE)
_FILENAME = re.compile(r"(?:^|;)\s*(?:file)?name\*?\s*=", re.IGNORECASE)


def _header(part: Message, name: str) -> str:
    """A raw header value, cut short: never handed to the structured header parsers (some of
    them are quadratic on hostile values)."""
    value = part.get(name, "")
    if not isinstance(value, str):
        value = str(value)
    return value[:MAX_HEADER_VALUE]


def _check_headers(part: Message) -> None:
    items = list(part.raw_items())  # the stored strings, nothing parsed or decoded
    if len(items) > MAX_EMAIL_HEADERS or sum(len(k) + len(str(v)) for k, v in items) > MAX_EMAIL_HEADER_BYTES:
        raise JobAdError("unreadable", "The email's headers are too large to be read")


# The only charsets a mail part is decoded with (codecs' own names): the usual Western, Central
# European, Cyrillic and CJK ones, all decoded in C at a steady speed. Any other is read as UTF-8
# with replacement: some codecs (punycode) take minutes on a large part.
_EMAIL_CHARSETS = frozenset(
    ["utf-8", "utf-8-sig", "ascii", "utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le", "utf-32-be",
     "mac-roman", "koi8-r", "koi8-u"]
    + ["iso8859-%d" % n for n in range(1, 17) if n != 12]
    + ["cp125%d" % n for n in range(9)]
    + ["shift_jis", "cp932", "euc_jp", "iso2022_jp", "gb2312", "gbk", "gb18030", "big5", "big5hkscs",
       "euc_kr", "cp949", "iso2022_kr"]
)


def _decoded(part: Message) -> str:
    """A text part's body, decoded by hand: transfer encoding by the standard library, then the
    charset named in Content-Type when it is one of _EMAIL_CHARSETS, else UTF-8."""
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes):
        return ""
    payload = payload[: MAX_PASTE * 4]
    match = _CHARSET.search(_header(part, "Content-Type"))
    charset = match.group(1).lower() if match else "utf-8"
    try:
        charset = codecs.lookup(charset).name
    except LookupError:
        charset = "utf-8"
    if charset not in _EMAIL_CHARSETS:  # punycode, utf-7, idna, base64_codec...: slow or not text
        charset = "utf-8"
    try:
        text = payload.decode(charset, errors="replace")
    except Exception:
        text = payload.decode("utf-8", errors="replace")
    return text if isinstance(text, str) else ""


def _text_parts(part: Message, depth: int, seen: List[int], plain: List[str], html: List[str]) -> None:
    seen[0] += 1
    if seen[0] > MAX_EMAIL_PARTS or depth > MAX_EMAIL_DEPTH:
        raise JobAdError("unreadable", "The email has too many parts to be read")
    _check_headers(part)
    if part.is_multipart():
        children = part.get_payload()
        if isinstance(children, list):
            for child in children:
                if isinstance(child, Message):
                    _text_parts(child, depth + 1, seen, plain, html)
        return
    content_type = _header(part, "Content-Type")
    kind = (content_type.split(";", 1)[0].strip().lower() or "text/plain")
    disposition = _header(part, "Content-Disposition")
    if disposition.split(";", 1)[0].strip().lower() == "attachment":
        return
    if _FILENAME.search(disposition) or re.search(r";\s*name\*?\s*=", content_type, re.IGNORECASE):
        return  # a named part is a file, even shown inline
    if kind not in ("text/plain", "text/html"):
        return
    (plain if kind == "text/plain" else html).append(_decoded(part)[:MAX_PASTE])


def email_text(raw: bytes) -> str:
    """The text of an .eml message: its text/plain parts, else its text/html parts as text.
    Attachments, pictures and remote content are ignored. The message is read with the
    compat32 policy and its headers are only ever looked at as plain strings: the structured
    header parsers of ``policy.default`` take quadratic time and memory on some hostile values.
    A message with a header block over 64 KB, more than 200 parts or parts nested more than
    20 deep is refused."""
    try:
        message = BytesParser(policy=compat32).parsebytes(raw)
    except Exception:
        raise JobAdError("unreadable", "The email could not be read")
    plain: List[str] = []
    html: List[str] = []
    try:
        _text_parts(message, 0, [0], plain, html)
    except JobAdError:
        raise
    except Exception:
        raise JobAdError("unreadable", "The email could not be read")
    if any(p.strip() for p in plain):
        text = "\n\n".join(p for p in plain if p.strip())
    else:
        text = "\n\n".join(html_text(h) for h in html)
    text = text.replace("﻿", "")
    if not text.strip():
        raise JobAdError("no_text", NO_TEXT_EMAIL)
    return text


def file_text(path: Path) -> str:
    """The plain text of an offer file. Raises JobAdError (bad_type, too_big, no_text, unreadable)."""
    source = Path(path)
    extension = source.suffix.lower()
    if extension not in FILE_TYPES:
        raise JobAdError("bad_type", "Only .txt, .md, .eml, PDF and Word (.docx) files can be read")
    if extension != ".eml":
        return job_ads.from_file(source)[:MAX_PASTE]
    try:
        if not source.is_file():
            raise JobAdError("unreadable", "The file could not be read")
        size = source.stat().st_size
        if size > MAX_FILE_BYTES:
            raise JobAdError("too_big", "The file is larger than 10 MB")
        if size == 0:
            raise JobAdError("no_text", NO_TEXT_EMAIL)
        raw = source.read_bytes()
    except OSError:
        raise JobAdError("unreadable", "The file could not be read")
    return email_text(raw)[:MAX_PASTE]
