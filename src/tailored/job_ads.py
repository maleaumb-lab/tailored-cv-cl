"""Job ads the user brings in: kept per profile as plain text, with company, role, industry
and language guessed by local rules (the user corrects them on the Tailor screen).

An ad is someone else's text: it is stored and later sent to the AI inside a data block, never
treated as an instruction. Text from a file is plain text only (PDF through pypdf, Word through
python-docx, .txt and .md as UTF-8). Every query filters on the profile; rows are read and
written under ``db.LOCK``; reading a file runs outside it.
"""
from __future__ import annotations

import re
import sqlite3
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import db

MAX_TEXT = 20000  # characters kept; a longer ad is cut at a paragraph end
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_FIELD = 120
MAX_SOURCE_NAME = 200
MAX_PDF_PAGES = 40
FILE_TYPES = (".pdf", ".docx", ".txt", ".md")
LANGUAGES = ("en", "fr")
FIELDS = ("company", "role", "industry", "language")

NO_TEXT_PDF = "This PDF has no text in it (it may be a scan). Paste the ad instead."
NO_TEXT_WORD = "This Word file has no text in it (it may hold only pictures). Paste the ad instead."
NO_TEXT_FILE = "This file has no text in it. Paste the ad instead."

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_PUBLIC = "id, company, role, industry, language, source_name, created_at"


class JobAdError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


# ---------- text ----------


def clean_text(text: Any) -> Tuple[str, bool]:
    """The ad as kept: LF line endings, no control characters but tabs, no outer blanks, at
    most MAX_TEXT characters. Returns (text, cut)."""
    if not isinstance(text, str):
        raise JobAdError("empty_text", "Paste the text of the job ad")
    clean = text.replace("\r\n", "\n").replace("\r", "\n").replace("﻿", "")
    clean = _CONTROL_RE.sub("", clean).strip()
    if not clean:
        raise JobAdError("empty_text", "Paste the text of the job ad")
    if len(clean) <= MAX_TEXT:
        return clean, False
    return _cut(clean, MAX_TEXT), True


def _cut(text: str, limit: int) -> str:
    """At most ``limit`` characters, ending at a paragraph end, else a line end, else a space."""
    head = text[:limit]
    for mark in ("\n\n", "\n", " "):
        at = head.rfind(mark)
        if at > limit // 2:
            return head[:at].rstrip()
    return head.rstrip()


def from_file(path: Path) -> str:
    """The plain text of a job ad file. Raises JobAdError (bad_type, too_big, no_text, unreadable)."""
    source = Path(path)
    extension = source.suffix.lower()
    if extension not in FILE_TYPES:
        raise JobAdError("bad_type", "Only PDF, Word (.docx) and text files can be read")
    try:
        if not source.is_file():
            raise JobAdError("unreadable", "The file could not be read")
        size = source.stat().st_size
    except OSError:
        raise JobAdError("unreadable", "The file could not be read")
    if size > MAX_FILE_BYTES:
        raise JobAdError("too_big", "The file is larger than 10 MB")
    if size == 0:
        raise JobAdError("no_text", NO_TEXT_FILE)
    if extension == ".pdf":
        text, empty = _pdf_text(source), NO_TEXT_PDF
    elif extension == ".docx":
        text, empty = _docx_text(source), NO_TEXT_WORD
    else:
        try:
            text = source.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            raise JobAdError("unreadable", "The file could not be read")
        empty = NO_TEXT_FILE
    text = text.replace("﻿", "")
    if not text.strip():
        raise JobAdError("no_text", empty)
    return text


def _pdf_text(path: Path) -> str:
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        if reader.is_encrypted:
            reader.decrypt("")
        parts: List[str] = []
        total = 0
        for page in reader.pages[:MAX_PDF_PAGES]:
            piece = page.extract_text() or ""
            parts.append(piece)
            total += len(piece)
            if total > MAX_TEXT * 3:
                break
        return "\n\n".join(parts)
    except JobAdError:
        raise
    except Exception:
        raise JobAdError("unreadable", "The PDF could not be read")


def _docx_text(path: Path) -> str:
    try:
        import docx

        document = docx.Document(str(path))
        lines = [p.text for p in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                cells = []
                for cell in row.cells:
                    if cell.text not in cells:  # merged cells repeat their text
                        cells.append(cell.text)
                lines.append("\t".join(cells))
        return "\n".join(lines)
    except Exception:
        raise JobAdError("unreadable", "The Word file could not be read")


# ---------- local guesses ----------

_EN_WORDS = {
    "the", "and", "of", "to", "with", "you", "we", "for", "in", "our", "will", "your", "is",
    "are", "a", "an", "on", "as", "be", "experience", "team",
}
_FR_WORDS = {
    "le", "la", "les", "des", "et", "de", "du", "vous", "nous", "pour", "avec", "une", "est",
    "en", "sur", "dans", "votre", "notre", "au", "aux", "expérience", "équipe",
}
_WORD_RE = re.compile(r"[a-zàâäçéèêëîïôöùûüÿœæ']+", re.IGNORECASE)
# A capitalised name of one to four words on one line ("Nordvik Pumps", "Alder & Finch").
_NAME = r"([A-ZÀ-Ý][\w&'’.-]*(?:[ \t]+(?:&[ \t]+)?[A-ZÀ-Ý][\w&'’.-]*){0,3})"
_COMPANY_PATTERNS = (
    re.compile(r"^(?:company|employer|entreprise|société|employeur)\s*:\s*(.+)$", re.IGNORECASE | re.MULTILINE),
    re.compile(_NAME + r"[ \t]+(?:is hiring|is looking for|is recruiting|recrute|recherche)\b"),
    re.compile(r"\b(?:[Cc]hez|[Aa]t|[Jj]oin|[Rr]ejoignez|[Rr]ejoindre)[ \t]+" + _NAME),
    re.compile(r"\b(?:[Aa]bout|[ÀA] propos de)[ \t]+" + _NAME),
    # "Calvane Pumps is a family-owned maker...": only at the start of a line, so that
    # "Fluent English is a plus" in a list is not taken for a company.
    re.compile(r"^" + _NAME + r"[ \t]+(?:is an?|is the|est une?|est le|est la)\b", re.MULTILINE),
)
_ROLE_PATTERNS = (
    re.compile(r"^(?:job title|position|role|poste|intitulé du poste|titre du poste)\s*:\s*(.+)$", re.IGNORECASE | re.MULTILINE),
)
# "(H/F)", "(m/f/d)", "F/H/X", "(m/w/d)" at the end of a title
_GENDER_RE = re.compile(r"\s*[(\[]?\s*[hfmwdx](?:\s*/\s*[hfmwdx]){1,2}\s*[)\]]?\s*$", re.IGNORECASE)
_NOT_COMPANY = {"we", "you", "our", "nous", "vous", "the", "this", "a", "an", "the company", "l'entreprise"}

# (words that suggest it, English label, French label); the first match wins.
_INDUSTRIES = (
    (("agroalimentaire", "food industry", "food processing"), "Food industry", "Agroalimentaire"),
    (("logistics", "logistique", "freight", "transport", "supply chain"), "Logistics", "Logistique"),
    (("software", "saas", "logiciel"), "Software", "Logiciel"),
    (("bank", "banque", "banking", "finance", "fintech"), "Banking and finance", "Banque et finance"),
    (("insurance", "assurance"), "Insurance", "Assurance"),
    (("hospital", "healthcare", "santé", "medical", "médical"), "Healthcare", "Santé"),
    (("pharma", "pharmaceutical", "pharmaceutique"), "Pharmaceuticals", "Pharmacie"),
    (("retail", "commerce de détail", "grande distribution"), "Retail", "Commerce de détail"),
    (("energy", "énergie", "energie"), "Energy", "Énergie"),
    (("consulting", "conseil"), "Consulting", "Conseil"),
    (("industrial", "industriel", "pumps", "pompes", "manufacturing", "machines"), "Industrial equipment", "Équipement industriel"),
    (("hotel", "hôtel", "hospitality", "restaurant"), "Hospitality", "Hôtellerie"),
    (("school", "university", "école", "université", "education"), "Education", "Éducation"),
    (("real estate", "immobilier"), "Real estate", "Immobilier"),
    (("construction", "bâtiment", "btp"), "Construction", "Construction"),
    (("automotive", "automobile"), "Automotive", "Automobile"),
)


def _plain(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def guess_language(text: str) -> str:
    words = _WORD_RE.findall(_plain(text))
    en = sum(1 for w in words if w in _EN_WORDS)
    fr = sum(1 for w in words if w in _FR_WORDS)
    if en + fr < 3:
        return ""
    return "fr" if fr > en else "en"


def _short(value: str) -> str:
    value = " ".join(value.split()).strip(" -–:,.;")
    return value[:MAX_FIELD]


def _guess_company(text: str) -> str:
    last = _COMPANY_PATTERNS[-1]
    for pattern in _COMPANY_PATTERNS:
        for match in pattern.finditer(text):
            name = _short(match.group(1))
            if not name or name.casefold() in _NOT_COMPANY or len(name.split()) > 5:
                continue
            if pattern is last and len(name.split()) < 2 and text.count(name) < 2:
                continue  # "Experience is a plus": one word, said once, is not a company
            return name
    return ""


def _guess_role(text: str) -> str:
    for pattern in _ROLE_PATTERNS:
        match = pattern.search(text)
        if match:
            return _short(_GENDER_RE.sub("", match.group(1)))
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    first = lines[0].lstrip("#*- ").strip() if len(lines) > 1 else ""  # a title, then the ad
    if first and len(first) <= 80 and len(first.split()) <= 10 and not first.endswith((".", "!", "?", ":")):
        return _short(_GENDER_RE.sub("", first))
    return ""


def _guess_industry(text: str, language: str) -> str:
    low = _plain(text)
    for words, english, french in _INDUSTRIES:
        if any(re.search(r"\b%s\b" % re.escape(w), low) for w in words):
            return french if language == "fr" else english
    return ""


def guess_fields(text: str) -> Dict[str, str]:
    """Company, role, industry and language from local rules; any of them may be ""."""
    language = guess_language(text)
    return {
        "company": _guess_company(text),
        "role": _guess_role(text),
        "industry": _guess_industry(text, language),
        "language": language,
    }


# ---------- storage ----------


def _clean_fields(fields: Any, allow_text: bool = False) -> Dict[str, Optional[str]]:
    if not isinstance(fields, dict):
        raise JobAdError("bad_request", "The fields must be an object")
    allowed = FIELDS + (("text",) if allow_text else ())
    out: Dict[str, Optional[str]] = {}
    for key, value in fields.items():
        if key not in allowed:
            raise JobAdError("bad_request", "Unknown field %r" % (key,))
        if value is None:
            continue
        if not isinstance(value, str):
            raise JobAdError("bad_request", "%s must be text" % key)
        if key == "text":
            out["text"] = clean_text(value)[0]
            continue
        clean = " ".join(value.split())
        if len(clean) > MAX_FIELD:
            raise JobAdError("bad_request", "%s must be at most %d characters" % (key, MAX_FIELD))
        if key == "language" and clean and clean not in LANGUAGES:
            raise JobAdError("bad_request", "language must be en or fr")
        out[key] = clean or None
    return out


def _row(row: sqlite3.Row, with_text: bool = True) -> Dict[str, Any]:
    out = {key: row[key] for key in row.keys() if key != "text"}
    if with_text:
        out["text"] = row["text"]
    out["characters"] = len(row["text"])
    return out


def _fetch(conn: sqlite3.Connection, profile_id: str, job_ad_id: Any) -> sqlite3.Row:
    row = None
    if isinstance(job_ad_id, str):
        with db.LOCK:
            row = conn.execute(
                "SELECT %s, text FROM job_ads WHERE id = ? AND profile_id = ?" % _PUBLIC,
                (job_ad_id, profile_id),
            ).fetchone()
    if row is None:
        raise JobAdError("not_found", "Job ad not found")
    return row


def add(
    conn: sqlite3.Connection,
    profile_id: str,
    text: Any,
    source_name: Optional[str] = None,
    **fields: Any,
) -> Dict[str, Any]:
    """Keep an ad. Fields not given are guessed; ``cut`` says the text was shortened."""
    clean, cut = clean_text(text)
    given = _clean_fields({k: v for k, v in fields.items() if v is not None})
    guessed = guess_fields(clean)
    values = {key: given.get(key, guessed[key] or None) for key in FIELDS}
    name = None
    if isinstance(source_name, str) and source_name.strip():
        name = " ".join(_CONTROL_RE.sub(" ", source_name).split())[:MAX_SOURCE_NAME] or None
    job_ad_id = uuid.uuid4().hex
    with db.LOCK:
        if conn.execute("SELECT 1 FROM profiles WHERE id = ?", (profile_id,)).fetchone() is None:
            raise JobAdError("not_found", "Profile not found")
        conn.execute(
            "INSERT INTO job_ads (id, profile_id, company, role, industry, language, text, "
            "source_name, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                job_ad_id, profile_id, values["company"], values["role"], values["industry"],
                values["language"], clean, name, _now(),
            ),
        )
    ad = get(conn, profile_id, job_ad_id)
    ad["cut"] = cut
    if cut:
        ad["original_length"] = len(text.strip())
    return ad


def get(conn: sqlite3.Connection, profile_id: str, job_ad_id: Any) -> Dict[str, Any]:
    return _row(_fetch(conn, profile_id, job_ad_id))


def list_all(conn: sqlite3.Connection, profile_id: str) -> List[Dict[str, Any]]:
    """The profile's ads, newest first, without their text (its length is in ``characters``)."""
    with db.LOCK:
        rows = conn.execute(
            "SELECT %s, text FROM job_ads WHERE profile_id = ? ORDER BY created_at DESC, rowid DESC" % _PUBLIC,
            (profile_id,),
        ).fetchall()
    return [_row(r, with_text=False) for r in rows]


def update_fields(conn: sqlite3.Connection, profile_id: str, job_ad_id: Any, fields: Any) -> Dict[str, Any]:
    """Change company, role, industry, language or text; "" clears a field (not the text)."""
    clean = _clean_fields(fields, allow_text=True)
    with db.LOCK:
        _fetch(conn, profile_id, job_ad_id)
        for key, value in clean.items():  # keys come from FIELDS or "text", never from the caller
            conn.execute(
                "UPDATE job_ads SET %s = ? WHERE id = ? AND profile_id = ?" % key,
                (value, job_ad_id, profile_id),
            )
    return get(conn, profile_id, job_ad_id)


def delete(conn: sqlite3.Connection, profile_id: str, job_ad_id: Any) -> None:
    with db.LOCK:
        _fetch(conn, profile_id, job_ad_id)
        conn.execute("DELETE FROM job_ads WHERE id = ? AND profile_id = ?", (job_ad_id, profile_id))
