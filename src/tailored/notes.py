"""Notes about the user's life: one Markdown file per topic, in the profile's folder.

The files are the source of truth and what the user downloads. Each starts with
``# <Topic title>`` and holds blocks the app appends::

    <!-- note id=<8 hex> date=2026-12-07 source=add_info -->
    The user's text, verbatim.

The comment line is the only thing the app parses; anything the user typed (``##``, ``---``,
fences, tags) stays inside its block. A line of the user's own that looks like a separator is
written with one more leading backslash and read back without it, so it round-trips.

A file edited by hand still reads: a byte order mark, Windows line endings, a missing header,
and text before the first block (which becomes a block with source ``manual_edit``).

Every path is built here from a fixed topic key; writes are atomic (temporary file, then
``os.replace``) under a per-profile lock.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import tempfile
import threading
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from . import paths

TOPICS: Tuple[Tuple[str, str], ...] = tuple(
    (key, "data.topic.%s" % key)
    for key in (
        "identity", "experience", "education", "skills", "projects", "achievements",
        "languages", "interests", "motivations", "stories", "preferences", "facts", "other",
    )
)
TOPIC_KEYS = tuple(key for key, _ in TOPICS)
INBOX = "_inbox"

# The title written at the top of each file (the file is the user's: one fixed language).
TITLES = {
    "identity": "Identity and contact",
    "experience": "Work experience",
    "education": "Education and training",
    "skills": "Skills and tools",
    "projects": "Projects",
    "achievements": "Achievements and results",
    "languages": "Languages",
    "interests": "Interests",
    "motivations": "Motivations and values",
    "stories": "Stories and hooks",
    "preferences": "Job preferences",
    "facts": "Facts checked (true or not)",
    "other": "Other",
    INBOX: "Inbox (notes not sorted yet)",
}

SOURCES = ("add_info", "hook", "angle", "notes", "emphasis", "import", "manual_edit", "fact_check")
CAPTURE_SOURCES = ("hook", "angle", "notes", "emphasis")

MAX_INPUT = 30000  # characters per Add info, per capture, per inbox round
MAX_PIECES = 400
MAX_PIECE = 5000  # characters per note in a topic
MAX_FILE = 2 * 1024 * 1024  # bytes per topic file, for appends
MAX_READ = 8 * 1024 * 1024  # a bigger file (put there by hand) is not read
SPLIT_AT = 600  # a paragraph longer than this is cut between sentences

_PROFILE_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SEP_RE = re.compile(r"^<!--\s*note\s+(id=[^\s>]*(?:\s+[A-Za-z_]+=[^\s>]*)*)\s*-->[ \t]*$")
_ATTR_RE = re.compile(r"([A-Za-z_]+)=([^\s>]*)")
_ID_RE = re.compile(r"^[0-9a-f]{8}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_FENCE_RE = re.compile(r"^\s{0,3}(```|~~~)")
_SENTENCE_END_RE = re.compile(r"(?<=[.!?…])\s+|\n")


class NotesError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


# ---------- paths and locks ----------

_locks: Dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


def _lock(profile_id: str) -> threading.RLock:
    with _locks_guard:
        return _locks.setdefault(profile_id, threading.RLock())


def _check_key(key: Any) -> str:
    if not isinstance(key, str) or (key not in TOPIC_KEYS and key != INBOX):
        raise NotesError("bad_topic", "Unknown topic")
    return key


def notes_dir(profile_id: str) -> Path:
    if not isinstance(profile_id, str) or not _PROFILE_RE.match(profile_id):
        raise NotesError("not_found", "Profile not found")
    return paths.data_dir() / "files" / profile_id / "notes"


def topic_path(profile_id: str, key: str) -> Path:
    """``files/<profile_id>/notes/<key>.md``; only a key of TOPICS or the inbox is accepted."""
    clean = _check_key(key)
    return notes_dir(profile_id) / ("%s.md" % clean)


# ---------- text ----------


def _newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def clean_text(text: Any) -> str:
    """The text as stored: LF line endings, no control characters but tabs, no outer blanks."""
    if not isinstance(text, str):
        raise NotesError("bad_request", "The text must be a string")
    return _CONTROL_RE.sub("", _newlines(text).replace("﻿", "")).strip()


def normalise(text: str) -> str:
    """For comparisons: Unicode NFC and every run of whitespace as one space."""
    return " ".join(unicodedata.normalize("NFC", text).split())


def _escape(text: str) -> str:
    out = []
    for line in text.split("\n"):
        if _SEP_RE.match(line.lstrip("\\")):
            line = "\\" + line
        out.append(line)
    return "\n".join(out)


def _unescape(line: str) -> str:
    if line.startswith("\\") and _SEP_RE.match(line.lstrip("\\")):
        return line[1:]
    return line


# ---------- parse and write ----------


def _derived_id(text: str, taken: set) -> str:
    seed = text
    while True:
        candidate = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:8]
        if candidate not in taken:
            return candidate
        seed += "+"


def parse(raw: str, key: str, fallback_date: str) -> List[Dict[str, str]]:
    """Blocks of a topic file's text, in file order."""
    text = _newlines(raw.replace("﻿", ""))
    lines = text.split("\n")
    # The header: the first non-blank line, only when it is the topic's own title.
    title = "# " + TITLES[key]
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        if line.strip().casefold() == title.casefold():
            lines = lines[index + 1:]
        break

    chunks: List[Tuple[Optional[Dict[str, str]], List[str]]] = [(None, [])]
    for line in lines:
        match = _SEP_RE.match(line)
        if match:
            attrs = dict(_ATTR_RE.findall(match.group(1)))
            chunks.append((attrs, []))
        else:
            chunks[-1][1].append(_unescape(line))

    blocks: List[Dict[str, str]] = []
    taken: set = set()
    for attrs, body in chunks:
        body_text = _CONTROL_RE.sub("", "\n".join(body)).strip()
        if not body_text:
            continue
        if attrs is None:  # text before the first block: typed by hand
            attrs = {"source": "manual_edit"}
        block_id = attrs.get("id", "").lower()
        if not _ID_RE.match(block_id) or block_id in taken:
            block_id = _derived_id(block_id + "\n" + body_text, taken)
            source = "manual_edit"
        else:
            source = attrs.get("source", "")
            source = source if source in SOURCES else "manual_edit"
        day = attrs.get("date", "")
        taken.add(block_id)
        blocks.append(
            {
                "id": block_id,
                "date": day if _DATE_RE.match(day) else fallback_date,
                "source": source,
                "text": body_text,
            }
        )
    return blocks


def _block_text(block: Dict[str, str]) -> str:
    return "<!-- note id=%s date=%s source=%s -->\n%s\n\n" % (
        block["id"], block["date"], block["source"], _escape(block["text"]),
    )


def serialise(key: str, blocks: List[Dict[str, str]]) -> str:
    return "# %s\n\n" % TITLES[key] + "".join(_block_text(b) for b in blocks)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".%s." % path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_raw(path: Path) -> Tuple[str, str]:
    """(text with LF and no BOM, date of the last change); ("", today) when missing."""
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return "", date.today().isoformat()
    if size > MAX_READ:
        raise NotesError("file_too_big", "This notes file is too big to read")
    data = path.read_bytes()
    day = datetime.fromtimestamp(path.stat().st_mtime).date().isoformat()
    text = data.decode("utf-8", errors="replace")
    return _newlines(text.replace("﻿", "")), day


def read_topic(profile_id: str, key: str) -> Dict[str, Any]:
    path = topic_path(profile_id, key)
    with _lock(profile_id):
        raw, day = _read_raw(path)
    return {"key": key, "blocks": parse(raw, key, day), "raw": raw}


def _new_id(blocks: List[Dict[str, str]]) -> str:
    taken = {b["id"] for b in blocks}
    while True:
        candidate = secrets.token_hex(4)
        if candidate not in taken:
            return candidate


def check_source(source: Any, allowed: Tuple[str, ...] = SOURCES) -> str:
    if source not in allowed:
        raise NotesError("bad_source", "Unknown source")
    return source


def check_piece(text: Any, limit: int = MAX_PIECE) -> str:
    clean = clean_text(text)
    if not clean:
        raise NotesError("empty_text", "The note is empty")
    if len(clean) > limit:
        if limit == MAX_INPUT:
            raise NotesError("notes_too_long", "Add at most %d characters at a time" % MAX_INPUT)
        raise NotesError("note_too_long", "A note can be at most %d characters" % limit)
    return clean


def append(
    profile_id: str, key: str, text: Any, source: str, limit: int = MAX_PIECE
) -> Optional[Dict[str, str]]:
    """Add one block at the end of the topic; None when the same text is already there."""
    return append_many(profile_id, key, [(text, source)], limit)[0]


def append_many(
    profile_id: str, key: str, items: List[Tuple[Any, str]], limit: int = MAX_PIECE
) -> List[Optional[Dict[str, str]]]:
    """Add blocks ``(text, source)`` at the end of one topic, in one write (an old Mac adding
    400 notes writes each topic file once). For each item: its block, or None when the same
    text is already in the topic or earlier in ``items``. Every item is checked first; when
    the file would pass MAX_FILE nothing is written."""
    path = topic_path(profile_id, key)
    checked = []
    for text, source in items:
        clean = check_piece(text, limit)
        checked.append((clean, check_source(source)))
    out: List[Optional[Dict[str, str]]] = []
    with _lock(profile_id):
        raw, day = _read_raw(path)
        blocks = parse(raw, key, day)
        seen = {normalise(b["text"]) for b in blocks}
        today = date.today().isoformat()
        new_blocks: List[Dict[str, str]] = []
        for clean, source in checked:
            wanted = normalise(clean)
            if wanted in seen:
                out.append(None)
                continue
            seen.add(wanted)
            block = {"id": _new_id(blocks + new_blocks), "date": today, "source": source, "text": clean}
            new_blocks.append(block)
            out.append(block)
        if not new_blocks:
            return out
        if raw.strip():
            new = raw.rstrip("\n") + "\n\n" + "".join(_block_text(b) for b in new_blocks)
        else:
            new = serialise(key, new_blocks)
        if len(new.encode("utf-8")) > MAX_FILE:
            raise NotesError("topic_full", "This topic file is full (2 MB)")
        _write(path, new)
    return out


def _rewrite(profile_id: str, key: str, block_id: Any, text: Optional[str]) -> Optional[Dict[str, str]]:
    path = topic_path(profile_id, key)
    with _lock(profile_id):
        raw, day = _read_raw(path)
        blocks = parse(raw, key, day)
        index = next((i for i, b in enumerate(blocks) if b["id"] == block_id), None)
        if index is None:
            raise NotesError("not_found", "This note no longer exists")
        if text is None:
            del blocks[index]
            changed = None
        else:
            changed = dict(blocks[index], text=text)
            blocks[index] = changed
        new = serialise(key, blocks)
        if len(new.encode("utf-8")) > MAX_FILE:
            raise NotesError("topic_full", "This topic file is full (2 MB)")
        _write(path, new)
    return changed


def replace_block(profile_id: str, key: str, block_id: Any, text: Any) -> Dict[str, str]:
    clean = check_piece(text, MAX_INPUT if key == INBOX else MAX_PIECE)
    changed = _rewrite(profile_id, key, block_id, clean)
    assert changed is not None
    return changed


def delete_block(profile_id: str, key: str, block_id: Any) -> None:
    _rewrite(profile_id, key, block_id, None)


def overview(profile_id: str) -> List[Dict[str, Any]]:
    out = []
    for key in TOPIC_KEYS:
        path = topic_path(profile_id, key)
        item: Dict[str, Any] = {"key": key, "blocks": 0, "characters": 0, "updated_at": None}
        try:
            blocks = read_topic(profile_id, key)["blocks"]
            mtime = path.stat().st_mtime
        except FileNotFoundError:
            out.append(item)
            continue
        except NotesError as exc:
            item["error"] = exc.code
            out.append(item)
            continue
        item["blocks"] = len(blocks)
        item["characters"] = sum(len(b["text"]) for b in blocks)
        item["updated_at"] = datetime.fromtimestamp(mtime, timezone.utc).isoformat(timespec="seconds")
        out.append(item)
    return out


def capture(profile_id: str, text: Any, source: str) -> Optional[Dict[str, str]]:
    """Keep text the user typed while making a document, in the inbox, to sort later.

    Empty text is not an error (an empty field is simply not kept): it returns None, as does
    text that is already in the inbox.
    """
    check_source(source, CAPTURE_SOURCES)
    if not clean_text(text):
        return None
    return append(profile_id, INBOX, text, source, limit=MAX_INPUT)


# ---------- a note about a fact to check ----------
# After a tailoring, the user can answer a fact the truth check flagged: it is true, not true or
# partly true, with their own details. The note goes to the "facts" topic, which every later
# tailoring sends (tailoring.selected_notes). Its first line is the app's, in the interface
# language: "<verdict>: “<fact>”"; the user's details follow, as typed (plain text).

FACT_TOPIC = "facts"
FACT_SOURCE = "fact_check"
FACT_VERDICTS = ("true", "untrue", "partly")
MAX_FACT = 300  # characters of the quoted fact
# None: no verdict chosen, the details say it all.
FACT_LABELS: Dict[str, Dict[Optional[str], str]] = {
    "en": {"true": "True", "untrue": "Not true", "partly": "Partly true", None: "About"},
    "fr": {"true": "Vrai", "untrue": "Faux", "partly": "En partie vrai", None: "À propos de"},
}
_FACT_FORMAT = {"en": "%s: “%s”", "fr": "%s : « %s »"}
_FACT_LINE_RE = re.compile(
    r"^(%s)\s*:\s*[“«\"]\s*(.+?)\s*[”»\"]\s*$"
    % "|".join(re.escape(label) for labels in FACT_LABELS.values() for label in labels.values())
)
_VERDICT_OF = {label: verdict for labels in FACT_LABELS.values() for verdict, label in labels.items()}

# Told to the AI with the tailoring rules (tailoring.INSTRUCTIONS, letter_tailoring.LETTER_PART).
FACT_NOTES_RULE = (
    'A note may also say what is NOT true about the person. A note that answers a fact flagged '
    'earlier starts with "True:", "Not true:", "Partly true:" or "About:" (in French "Vrai :", '
    '"Faux :", "En partie vrai :", "À propos de :") and the quoted claim; the lines after it are '
    "the person's own details. Never write, imply or reword a claim a note says is not true, nor "
    "the part of a claim a note says is not true: treat it as a limit of the profile (a gap when "
    "the ad asks for it). The person's details in these notes are facts you may use."
)


def fact_note_text(fact: Any, verdict: Any, detail: Any, language: str = "en") -> str:
    """The text of a note about a fact to check: the app's first line, then the details.
    A verdict (``FACT_VERDICTS``) or details are needed; both may be given."""
    if not isinstance(fact, str):
        raise NotesError("bad_request", "The fact must be text")
    quoted = " ".join(clean_text(fact).replace("“", "").replace("”", "").replace("«", "").replace("»", "").split())
    if not quoted:
        raise NotesError("empty_text", "The fact is empty")
    if len(quoted) > MAX_FACT:
        quoted = quoted[:MAX_FACT].rstrip() + "…"
    if verdict in ("", None):
        verdict = None
    elif verdict not in FACT_VERDICTS:
        raise NotesError("bad_request", "Unknown verdict")
    details = "" if detail is None else clean_text(detail)
    if verdict is None and not details:
        raise NotesError("empty_text", "The note is empty")
    language = language if language in FACT_LABELS else "en"
    line = _FACT_FORMAT[language] % (FACT_LABELS[language][verdict], quoted)
    return check_piece(line + ("\n" + details if details else ""))


def truth_source(text: str) -> str:
    """What of a note may vouch for a fact the AI writes (the truth check's sources): all of an
    ordinary note or of a "True" one; only the user's details of a "Partly true" or "About"
    one (never the quoted claim); nothing of a "Not true" one."""
    first, _, rest = text.partition("\n")
    match = _FACT_LINE_RE.match(first.strip())
    if not match:
        return text
    verdict = _VERDICT_OF[match.group(1)]
    if verdict == "true":
        return text
    if verdict == "untrue":
        return ""
    return rest.strip()


# ---------- cutting into pieces ----------


def _paragraphs(text: str) -> Iterator[str]:
    """Split on blank lines, never inside a fenced code block."""
    current: List[str] = []
    fenced = False
    for line in text.split("\n"):
        if _FENCE_RE.match(line):
            fenced = not fenced
        if not fenced and not line.strip():
            if current:
                yield "\n".join(current)
                current = []
            continue
        current.append(line)
    if current:
        yield "\n".join(current)


def _hard_cut(text: str, limit: int) -> List[str]:
    pieces = []
    while len(text) > limit:
        cut = max(text.rfind(" ", 0, limit + 1), text.rfind("\n", 0, limit + 1))
        if cut <= 0:
            cut = limit
        pieces.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        pieces.append(text)
    return [p for p in pieces if p]


def _sentences(paragraph: str) -> List[str]:
    """Cut a long paragraph between sentences (or lines), in groups of at most SPLIT_AT."""
    bounds = [0] + [m.end() for m in _SENTENCE_END_RE.finditer(paragraph)] + [len(paragraph)]
    pieces: List[str] = []
    start = 0
    for prev, end in zip(bounds, bounds[1:]):
        if end <= prev:
            continue
        if end - start > SPLIT_AT and prev > start:
            pieces.append(paragraph[start:prev])
            start = prev
    pieces.append(paragraph[start:])
    out: List[str] = []
    for piece in pieces:
        piece = piece.strip()
        if piece:
            out.extend(_hard_cut(piece, MAX_PIECE))
    return out


def split_local(text: str) -> List[str]:
    """Pieces of the user's text, each a verbatim part of it, without any AI."""
    out: List[str] = []
    for paragraph in _paragraphs(_newlines(text)):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if _FENCE_RE.match(paragraph):
            out.extend(_hard_cut(paragraph, MAX_PIECE))
        elif len(paragraph) > SPLIT_AT:
            out.extend(_sentences(paragraph))
        else:
            out.append(paragraph)
    return out


# ---------- suggesting a topic ----------

# English and French words; a trailing * matches any ending. Checked without accents or case.
KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "identity": (
        "email", "e-mail", "phone", "address", "born", "nationality", "citizen", "linkedin",
        "github", "my name", "i live", "telephone", "adresse", "ne le", "nee le", "nationalite",
        "je m'appelle", "j'habite", "mail", "portable",
    ),
    "experience": (
        "worked", "work at", "job", "company", "intern", "internship", "manager", "employer",
        "employed", "position", "role", "colleague*", "led", "managed", "hired", "travaille*",
        "poste", "entreprise", "stage", "stagiaire", "employeur", "cdi", "cdd", "alternance",
        "mission", "equipe", "manage*", "salarie*", "years as", "year as", "analyst", "engineer",
        "consultant*", "developer", "assistant", "director", "ans comme", "an comme", "analyste",
        "ingenieur*", "developpeur*", "directeur*", "directrice", "chez",
    ),
    "education": (
        "degree", "university", "school", "master", "bachelor", "diploma", "studied", "studies",
        "mba", "phd", "course", "graduat*", "certificat*", "training", "diplom*", "universite",
        "ecole", "licence", "formation", "etudes", "etudie*", "bac", "cours",
    ),
    "skills": (
        "skill*", "python", "excel", "sql", "javascript", "java", "tool*", "software",
        "proficient", "expert", "expertise", "figma", "photoshop", "salesforce", "competence*",
        "outil*", "logiciel*", "maitrise*", "savoir-faire",
    ),
    "projects": (
        "project*", "built", "side project", "app", "website", "prototype", "launched",
        "projet*", "cree", "creee", "lance", "developpe*", "site",
    ),
    "achievements": (
        "award*", "won", "increased", "reduced", "saved", "%", "record", "achiev*", "prize",
        "ranked", "promoted", "prix", "gagne", "augmente*", "reduit*", "economise*", "resultat*",
        "classe", "recompense*", "promu*",
    ),
    "languages": (
        "english", "french", "spanish", "german", "italian", "chinese", "mandarin", "arabic",
        "fluent", "native", "bilingual", "toeic", "toefl", "ielts", "anglais", "francais",
        "espagnol", "allemand", "italien", "chinois", "arabe", "courant", "couramment",
        "bilingue", "langue maternelle",
    ),
    "interests": (
        "hobby", "hobbies", "sport*", "music", "travel*", "reading", "piano", "guitar",
        "football", "running", "hiking", "chess", "painting", "loisir*", "voyage*", "lecture",
        "musique", "randonnee", "echecs", "peinture", "passion*",
    ),
    "motivations": (
        "motivat*", "value", "values", "believe", "care about", "purpose", "meaningful", "why i",
        "motive*", "valeur*", "je crois", "sens", "engagement", "envie",
    ),
    "stories": (
        "story", "stories", "once", "remember", "anecdote", "the day", "hook", "histoire",
        "souvenir", "un jour", "anecdote",
    ),
    "preferences": (
        "salary", "remote", "hybrid", "relocate", "relocation", "full-time", "part-time",
        "contract", "freelance", "prefer", "available", "start date", "notice period", "salaire",
        "teletravail", "temps plein", "temps partiel", "demenager", "prefere*", "disponible",
        "remuneration", "preavis",
    ),
}


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold().replace("’", "'"))
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _keyword_pattern(word: str) -> "re.Pattern[str]":
    prefix = word.endswith("*")
    core = re.escape(_plain(word.rstrip("*")))
    if not re.search(r"\w", word):
        return re.compile(core)
    return re.compile(r"(?<!\w)%s%s" % (core, "" if prefix else r"(?!\w)"))


_PATTERNS = {
    topic: tuple(_keyword_pattern(w) for w in words) for topic, words in KEYWORDS.items()
}


def suggest_topic(piece: str, language: str = "en") -> str:
    """The topic whose keywords match most; ``other`` when none does (a tie keeps TOPICS order).

    The English and French words are both checked whatever ``language`` says, because people
    mix languages in their notes; the argument is the interface language, kept for later lists.
    """
    plain = _plain(piece)
    best, score = "other", 0
    for topic in TOPIC_KEYS:
        found = sum(1 for p in _PATTERNS.get(topic, ()) if p.search(plain))
        if found > score:
            best, score = topic, found
    return best


# ---------- checking an AI's pieces ----------


def _piece_pattern(piece: str) -> Optional["re.Pattern[str]"]:
    tokens = unicodedata.normalize("NFC", piece).split()
    if not tokens:
        return None
    return re.compile(r"\s+".join(re.escape(t) for t in tokens))


def locate(original: str, piece: str, start: int = 0) -> Optional[Tuple[int, int]]:
    """Where ``piece`` sits in ``original``, whitespace aside (searching from ``start`` first)."""
    pattern = _piece_pattern(piece)
    if pattern is None:
        return None
    text = unicodedata.normalize("NFC", original)
    match = pattern.search(text, start) or (pattern.search(text) if start else None)
    return (match.start(), match.end()) if match else None


def check_verbatim(original: str, pieces: List[str]) -> List[int]:
    """Indexes of the pieces that are not a verbatim part of ``original`` (whitespace aside)."""
    bad = []
    for index, piece in enumerate(pieces):
        if not isinstance(piece, str) or locate(original, piece) is None:
            bad.append(index)
    return bad


def spans(original: str, pieces: List[str]) -> List[Optional[Tuple[int, int]]]:
    """Each piece's place in ``original``, following the order of the pieces where it can."""
    out: List[Optional[Tuple[int, int]]] = []
    cursor = 0
    for piece in pieces:
        span = locate(original, piece, cursor)
        if span:
            cursor = span[1]
        out.append(span)
    return out


def own_words(original: str, pieces: List[str]) -> List[str]:
    """Each (verbatim) piece as the user wrote it: its exact span of ``original``."""
    text = unicodedata.normalize("NFC", original)
    return [text[s[0]:s[1]] if s else "" for s in spans(original, pieces)]


def block_ranges(original: str, blocks: List[Dict[str, str]]) -> Optional[List[Tuple[str, int, int]]]:
    """``(block id, start, end)`` of each inbox block inside ``original`` (NFC, like ``spans``),
    when ``original`` is exactly those blocks joined by a blank line, as the inbox sort builds
    it; None when it is not (the inbox changed since the text was made)."""
    nfc = [unicodedata.normalize("NFC", b["text"]) for b in blocks]
    if not blocks or "\n\n".join(nfc) != unicodedata.normalize("NFC", original):
        return None
    out = []
    position = 0
    for block, text in zip(blocks, nfc):
        out.append((block["id"], position, position + len(text)))
        position += len(text) + 2
    return out


def origins_of(span: Optional[Tuple[int, int]], ranges: Optional[List[Tuple[str, int, int]]]) -> List[str]:
    """Ids of the blocks a piece's span overlaps; [] when either is unknown."""
    if not span or not ranges:
        return []
    return [block_id for block_id, start, end in ranges if span[0] < end and span[1] > start]


def left_out_spans(original: str, pieces: List[str]) -> List[Tuple[str, Tuple[int, int]]]:
    """What the pieces did not cover, cut like a local split (nothing silently dropped), each
    with its place in ``original`` (NFC, like ``spans``)."""
    text = unicodedata.normalize("NFC", original)
    covered = sorted(s for s in spans(original, pieces) if s)
    gaps = []
    cursor = 0
    for start, end in covered:
        if start > cursor:
            gaps.append((cursor, text[cursor:start]))
        cursor = max(cursor, end)
    gaps.append((cursor, text[cursor:]))
    out: List[Tuple[str, Tuple[int, int]]] = []
    for offset, gap in gaps:
        if not re.search(r"\w", gap):
            continue
        inner = 0
        for piece in split_local(gap):
            place = locate(gap, piece, inner)
            if place is None:  # cannot happen: a local piece is a part of its gap
                continue
            inner = place[1]
            out.append((piece, (offset + place[0], offset + place[1])))
    return out


def left_out(original: str, pieces: List[str]) -> List[str]:
    """What the pieces did not cover, cut like a local split (nothing silently dropped)."""
    return [piece for piece, _ in left_out_spans(original, pieces)]
