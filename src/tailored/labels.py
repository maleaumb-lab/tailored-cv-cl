"""Keyword labels inside a document: the optional top-level ``labels`` list of a résumé or a
cover letter, checked and repaired here (content.py and letter_content.py call in).

    "labels": [{"id", "group_id", "path", "start", "end", "text"}]

- ``path`` names one text field with the editor's path syntax (``header.title``,
  ``sections.<id>.entries.<id>.bullets.<id>.text``, ``paragraphs.<id>.text``...). Only the
  fields of LABELABLE_* can carry labels (never a name, a contact, a link or an address).
- ``start`` and ``end`` are offsets in the field's STORED text (inline markers included), in
  UTF-16 code units as JavaScript counts them, so the editor and Python agree on every text.
- ``text`` is a copy of the labelled text: when the field changed, the label moves to the
  nearest place where its text still is (re-anchor), or goes.
- A label never starts or ends inside a marker (``**``, ``*``, ``[``, ``](url)``): it is
  widened to the marker's edge. It covers at least one visible character.
- Nor inside a character (a surrogate pair, a letter and its accents, an emoji sequence, a flag:
  ``splits``), and its text never holds a lone half of a surrogate pair.
- In one field, labels do not overlap: the earlier one (by position) stays.
- ``group_id`` is opaque here (the groups are the profile's, label_groups.py).

The same rules are in ui/js/doc/labels.js (tests compare them on hostile texts).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

MAX_LABELS = 300
MAX_LABEL_TEXT = 200
LABEL_KEYS = ("id", "group_id", "path", "start", "end", "text")

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}\Z")

_RESUME_PATHS = (
    re.compile(r"^header\.title\Z"),
    re.compile(r"^sections\.[^.]+\.title\Z"),
    re.compile(r"^sections\.[^.]+\.entries\.[^.]+\.(?:title|organisation|place|start|end|text)\Z"),
    re.compile(r"^sections\.[^.]+\.entries\.[^.]+\.bullets\.[^.]+\.text\Z"),
    re.compile(r"^sections\.[^.]+\.entries\.[^.]+\.tags\.\d+\Z"),
)
_LETTER_PATHS = (
    re.compile(r"^sender\.title\Z"),
    re.compile(r"^(?:subject|greeting|closing)\Z"),
    re.compile(r"^paragraphs\.[^.]+\.text\Z"),
)


def labelable(path: Any, kind: str) -> bool:
    """Whether a field of a document of ``kind`` can carry labels."""
    if not isinstance(path, str):
        return False
    rules = _LETTER_PATHS if kind == "letter" else _RESUME_PATHS
    return any(r.match(path) for r in rules)


def field_texts(content: Dict[str, Any], kind: str) -> Dict[str, str]:
    """path -> stored text of every field of ``content`` that can carry labels."""
    out: Dict[str, str] = {}

    def put(path: str, value: Any) -> None:
        if isinstance(value, str):
            out[path] = value

    if kind == "letter":
        sender = content.get("sender")
        if isinstance(sender, dict):
            put("sender.title", sender.get("title"))
        for key in ("subject", "greeting", "closing"):
            put(key, content.get(key))
        for p in content.get("paragraphs") or []:
            if isinstance(p, dict) and isinstance(p.get("id"), str):
                put("paragraphs.%s.text" % p["id"], p.get("text"))
        return out
    header = content.get("header")
    if isinstance(header, dict):
        put("header.title", header.get("title"))
    for s in content.get("sections") or []:
        if not isinstance(s, dict) or not isinstance(s.get("id"), str):
            continue
        base = "sections.%s" % s["id"]
        put(base + ".title", s.get("title"))
        for e in s.get("entries") or []:
            if not isinstance(e, dict) or not isinstance(e.get("id"), str):
                continue
            ebase = "%s.entries.%s" % (base, e["id"])
            for key in ("title", "organisation", "place", "start", "end", "text"):
                put("%s.%s" % (ebase, key), e.get(key))
            for i, tag in enumerate(e.get("tags") or []):
                put("%s.tags.%d" % (ebase, i), tag)
            for b in e.get("bullets") or []:
                if isinstance(b, dict) and isinstance(b.get("id"), str):
                    put("%s.bullets.%s.text" % (ebase, b["id"]), b.get("text"))
    return {k: v for k, v in out.items() if labelable(k, kind)}


# ---------------------------------------------------------------------------
# UTF-16 offsets (as JavaScript counts): astral characters count two.


def u16(text: str) -> str:
    """``text`` with each character above U+FFFF written as its two surrogates."""
    if all(ord(c) < 0x10000 for c in text):
        return text
    out = []
    for c in text:
        n = ord(c)
        if n < 0x10000:
            out.append(c)
        else:
            n -= 0x10000
            out.append(chr(0xD800 + (n >> 10)))
            out.append(chr(0xDC00 + (n & 0x3FF)))
    return "".join(out)


def from_u16(text: str) -> Optional[str]:
    """Back from ``u16``; None when a surrogate pair was cut."""
    try:
        return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le")
    except UnicodeDecodeError:
        return None


# ---------------------------------------------------------------------------
# Which characters of a stored text are visible: a port of ui/js/doc/inline.js's parser.

# JavaScript's \s
_JS_SPACE = set(
    "\t\n\x0b\x0c\r            "
    "      　﻿"
)
_URL_START = re.compile(r"^(?:https?://|mailto:)", re.IGNORECASE)


class _SafeUrl:
    """inline.js's SAFE_URL (/^(https?:\\/\\/|mailto:)[^\\s]+$/i) with JavaScript's \\s: Python's
    differs (\\x1c-\\x1f, \\x85), and a link drawn by one must be drawn by the other."""

    @staticmethod
    def match(url: str) -> bool:
        m = _URL_START.match(url)
        return bool(m) and len(url) > m.end() and not any(c in _JS_SPACE for c in url)


_SAFE_URL = _SafeUrl()


def _space(text: str, i: int) -> bool:
    return i < 0 or i >= len(text) or text[i] in _JS_SPACE


class _Closers:
    def __init__(self, text: str) -> None:
        n = len(text)
        run = [0] * (n + 3)
        bold = [-1] * (n + 3)
        italic = [-1] * (n + 3)
        for p in range(n - 1, -1, -1):
            run[p] = run[p + 1] + 1 if text[p] == "*" else 0
        for p in range(n - 1, -1, -1):
            r = run[p]
            if r == 0:
                bold[p] = bold[p + 1]
            elif r >= 2 and not _space(text, p - 1):
                bold[p] = p + 1 if r == 3 else p
            else:
                bold[p] = bold[p + r]
        self.text = text
        self.run = run
        self.bold = bold
        for p in range(n - 1, -1, -1):
            r = run[p]
            if r == 0:
                italic[p] = italic[p + 1]
            elif r in (1, 3):
                italic[p] = italic[p + r] if _space(text, p - 1) else p
            elif r == 2:
                end = self.close_bold(p + 2)
                italic[p] = italic[p + 2 if end < 0 else end + 2]
            else:
                italic[p] = italic[p + r]
        self.italic = italic

    def close_bold(self, at: int) -> int:
        return -1 if _space(self.text, at) else self.bold[at + 1]

    def close_italic(self, at: int) -> int:
        return -1 if _space(self.text, at) else self.italic[at + 1]


def _match_link(text: str, at: int) -> Optional[Tuple[str, str, int]]:
    depth = 0
    close = -1
    for j in range(at + 1, len(text)):
        ch = text[j]
        if ch == "[":
            depth += 1
        elif ch == "]":
            if depth == 0:
                close = j
                break
            depth -= 1
        elif ch == "\n":
            return None
    if close <= at + 1 or close + 1 >= len(text) or text[close + 1] != "(":
        return None
    parens = 0
    for j in range(close + 2, len(text)):
        ch = text[j]
        if ch in _JS_SPACE:
            return None
        if ch == "(":
            parens += 1
        elif ch == ")":
            if parens == 0:
                return text[at + 1:close], text[close + 2:j], j + 1
            parens -= 1
    return None


def _parse(text: str, allow_links: bool, base: int, out: List[int]) -> None:
    marks: Optional[_Closers] = None
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "[" and allow_links:
            link = _match_link(text, i)
            if link is not None and _SAFE_URL.match(link[1]):
                _parse(link[0], False, base + i + 1, out)
                i = link[2]
                continue
        if ch == "*":
            if marks is None:
                marks = _Closers(text)
            run = marks.run[i]
            if run >= 2:
                end = marks.close_bold(i + 2)
                if end > 0:
                    _parse(text[i + 2:end], allow_links, base + i + 2, out)
                    i = end + 2
                    continue
            else:
                end = marks.close_italic(i + 1)
                if end > 0:
                    _parse(text[i + 1:end], allow_links, base + i + 1, out)
                    i = end + 1
                    continue
            out.extend(range(base + i, base + i + run))
            i += run
            continue
        out.append(base + i)
        i += 1


def visible_positions(text16: str) -> List[int]:
    """The offsets (in ``text16``, a ``u16`` text) of the characters the renderer shows."""
    out: List[int] = []
    try:
        _parse(text16, True, 0, out)
    except RecursionError:  # markers nested beyond reason: every character counts as shown
        return list(range(len(text16)))
    return out


_RICH = re.compile(r"(?:\.entries\.[^.]+\.text|\.bullets\.[^.]+\.text|^paragraphs\.[^.]+\.text)\Z")


def is_rich(path: str) -> bool:
    """Whether the field's markers are drawn as formatting (entry text, bullets, a letter's
    paragraphs); every other field shows its stored text as it is."""
    return bool(_RICH.search(path))


def shown_positions(path: str, text16: str) -> List[int]:
    """The offsets of the characters the page shows for the field at ``path``."""
    return visible_positions(text16) if is_rich(path) else list(range(len(text16)))


def visible_text(text: str) -> str:
    t = u16(text)
    return from_u16("".join(t[i] for i in visible_positions(t))) or ""


# ---------------------------------------------------------------------------
# Characters: a label edge never cuts one (labels.js's splits is the same rule)
#
# What the reader sees as one character may be several UTF-16 units: a surrogate pair, a letter
# and its combining marks (e + U+0301), emoji joined by U+200D, a skin tone, a variation
# selector or tag characters after an emoji, a flag (two regional indicators).


def _high(c: str) -> bool:
    return "\ud800" <= c <= "\udbff"


def _low(c: str) -> bool:
    return "\udc00" <= c <= "\udfff"


def _cp_at(text16: str, p: int) -> int:
    if _high(text16[p]) and p + 1 < len(text16) and _low(text16[p + 1]):
        return 0x10000 + ((ord(text16[p]) - 0xD800) << 10) + (ord(text16[p + 1]) - 0xDC00)
    return ord(text16[p])


def _cp_before(text16: str, p: int) -> int:
    if _low(text16[p - 1]) and p >= 2 and _high(text16[p - 2]):
        return _cp_at(text16, p - 2)
    return ord(text16[p - 1])


def _extends(cp: int) -> bool:
    if cp == 0x200D or 0x1F3FB <= cp <= 0x1F3FF or 0xE0020 <= cp <= 0xE007F:
        return True
    return unicodedata.category(chr(cp)).startswith("M")  # a lone surrogate is "Cs"


def _regional(cp: int) -> bool:
    return 0x1F1E6 <= cp <= 0x1F1FF


def splits(text16: str, p: int) -> bool:
    """Whether offset ``p`` of ``text16`` (a ``u16`` text) falls inside one character."""
    if not 0 < p < len(text16):
        return False
    if _high(text16[p - 1]) and _low(text16[p]):
        return True
    nxt = _cp_at(text16, p)
    if _extends(nxt):
        return True
    prev = _cp_before(text16, p)
    if prev == 0x200D:
        return True
    if _regional(nxt) and _regional(prev):
        # flags pair up from the start of the run: an odd number before p means p is inside one
        n = 0
        q = p
        while q >= 2 and _regional(_cp_before(text16, q)):
            n += 1
            q -= 2
        return n % 2 == 1
    return False


def snap(text16: str, start: int, end: int, shown: Optional[List[int]] = None) -> Optional[Tuple[int, int]]:
    """(start, end) widened so neither edge is inside a marker or a character, or None when the
    range shows no character. Offsets in ``text16``."""
    seen = set(visible_positions(text16) if shown is None else shown)
    n = len(text16)

    def edge(p: int) -> bool:
        return p <= 0 or p >= n or (((p - 1) in seen or p in seen) and not splits(text16, p))

    while start > 0 and not edge(start):
        start -= 1
    while end < n and not edge(end):
        end += 1
    if not any(p in seen for p in range(start, end)):
        return None
    return start, end


# ---------------------------------------------------------------------------
# validate and repair


def check(add: Any, value: Any, content: Dict[str, Any], kind: str) -> None:
    """Report each problem of ``value`` (a ``labels`` list) through ``add(path, message)``."""
    if not isinstance(value, list):
        add("labels", "must be a list")
        return
    if len(value) > MAX_LABELS:
        add("labels", "must have at most %d items (found %d)" % (MAX_LABELS, len(value)))
    texts = field_texts(content, kind)
    ids = set()
    spans: Dict[str, List[Tuple[int, int, int]]] = {}
    shown_cache: Dict[str, List[int]] = {}
    for i, label in enumerate(value):
        here = "labels[%d]" % i
        if not isinstance(label, dict):
            add(here, "must be an object")
            continue
        for key in label:
            if key not in LABEL_KEYS:
                add(here, "unknown key %r" % (key,))
        missing = [k for k in LABEL_KEYS if k not in label]
        for key in missing:
            add("%s.%s" % (here, key), "missing")
        if missing:
            continue
        lid = label["id"]
        if not isinstance(lid, str) or not _ID_RE.match(lid):
            add(here + ".id", "must be 1 to 32 letters, digits, - or _")
        elif lid in ids:
            add(here + ".id", "duplicate label id %r" % (lid,))
        else:
            ids.add(lid)
        if not isinstance(label["group_id"], str) or not _ID_RE.match(label["group_id"]):
            add(here + ".group_id", "must be 1 to 32 letters, digits, - or _")
        path = label["path"]
        if not labelable(path, kind):
            add(here + ".path", "names a field that cannot carry labels")
            continue
        if path not in texts:
            add(here + ".path", "names no field of this document")
            continue
        text = label["text"]
        if not isinstance(text, str) or not 1 <= len(u16(text)) <= MAX_LABEL_TEXT:
            add(here + ".text", "must be 1 to %d characters" % MAX_LABEL_TEXT)
            continue
        if from_u16(u16(text)) is None:
            add(here + ".text", "must not hold half of a character (a lone surrogate)")
            continue
        start, end = label["start"], label["end"]
        field16 = u16(texts[path])
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(field16):
            add(here, "start and end must be whole numbers inside the field, start before end")
            continue
        if field16[start:end] != u16(text):
            add(here + ".text", "is not the text at start..end of the field")
            continue
        shown = shown_cache.get(path)
        if shown is None:
            shown = shown_cache[path] = shown_positions(path, field16)
        if snap(field16, start, end, shown) != (start, end):
            add(here, "must not start or end inside a formatting marker or a character, and must cover shown text")
            continue
        spans.setdefault(path, []).append((start, end, i))
    for path, items in spans.items():
        items.sort()
        last_end = -1
        for start, end, i in items:
            if start < last_end:
                add("labels[%d]" % i, "overlaps another label of the same field")
            last_end = max(last_end, end)


def _nearest(field16: str, needle16: str, near: int) -> int:
    """Start of the occurrence of ``needle16`` nearest to ``near``, or -1."""
    best = -1
    at = field16.find(needle16)
    while at >= 0:
        if best < 0 or abs(at - near) < abs(best - near):
            best = at
        at = field16.find(needle16, at + 1)
    return best


def repair(raw: Any, content: Dict[str, Any], kind: str, notes: Any, new_id: Any) -> Optional[List[Dict[str, Any]]]:
    """Usable labels built from ``raw``; what was changed goes to ``notes.add(kind, n)``
    ("labels" dropped, "relabelled" moved). ``new_id()`` makes a fresh id. None when ``raw``
    is not a list (the key is then left out)."""
    if not isinstance(raw, list):
        notes.add("labels")
        return None
    if len(raw) > MAX_LABELS:
        notes.add("labels", len(raw) - MAX_LABELS)
        raw = raw[:MAX_LABELS]
    texts = field_texts(content, kind)
    seen_ids = set()
    kept: List[Tuple[int, Dict[str, Any]]] = []
    for i, label in enumerate(raw):
        fixed = _repair_one(label, texts, kind, notes)
        if fixed is None:
            notes.add("labels")
            continue
        lid = fixed["id"]
        if lid is None or lid in seen_ids:
            lid = new_id()
            while lid in seen_ids:
                lid = new_id()
            fixed["id"] = lid
        seen_ids.add(lid)
        kept.append((i, fixed))
    # Overlaps in one field: the earlier (by position) stays.
    by_path: Dict[str, List[Tuple[int, int, int]]] = {}
    for i, label in kept:
        by_path.setdefault(label["path"], []).append((label["start"], label["end"], i))
    dropped = set()
    for items in by_path.values():
        items.sort()
        last_end = -1
        for start, end, i in items:
            if start < last_end:
                dropped.add(i)
            else:
                last_end = end
    notes.add("labels", len(dropped))
    return [label for i, label in kept if i not in dropped]


def _repair_one(label: Any, texts: Dict[str, str], kind: str, notes: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(label, dict):
        return None
    if any(k not in LABEL_KEYS for k in label):
        notes.add("unknown_key", len([k for k in label if k not in LABEL_KEYS]))
    group = label.get("group_id")
    path = label.get("path")
    text = label.get("text")
    if not isinstance(group, str) or not _ID_RE.match(group):
        return None
    if not labelable(path, kind) or path not in texts:
        return None
    if not isinstance(text, str) or not text:
        return None
    field16 = u16(texts[path])
    text16 = u16(text)
    start = label.get("start")
    end = label.get("end")
    ints = type(start) is int and type(end) is int
    if not (ints and 0 <= start < end <= len(field16) and field16[start:end] == text16):
        at = _nearest(field16, text16, start if type(start) is int else 0)
        if at < 0:
            return None
        start, end = at, at + len(text16)
        notes.add("relabelled")
    snapped = snap(field16, start, end, shown_positions(path, field16))
    if snapped is None:
        return None
    start, end = snapped
    if end - start > MAX_LABEL_TEXT:
        return None
    copied = from_u16(field16[start:end])
    if copied is None:
        return None
    lid = label.get("id")
    return {
        "id": lid if isinstance(lid, str) and _ID_RE.match(lid) else None,
        "group_id": group,
        "path": path,
        "start": start,
        "end": end,
        "text": copied,
    }


def labelled_texts(content: Dict[str, Any], kind: str = "resume") -> List[Tuple[str, str]]:
    """(group_id, the text as the page shows it) of each usable label of ``content``, in the
    order of the list (markers left out, as the renderer draws them)."""
    out = []
    texts = field_texts(content, kind)
    shown_cache: Dict[str, List[int]] = {}
    for label in content.get("labels") or []:
        if not isinstance(label, dict) or label.get("path") not in texts:
            continue
        start, end = label.get("start"), label.get("end")
        if type(start) is not int or type(end) is not int:
            continue
        field16 = u16(texts[label["path"]])
        shown = shown_cache.get(label["path"])
        if shown is None:
            shown = shown_cache[label["path"]] = shown_positions(label["path"], field16)
        words = from_u16("".join(field16[p] for p in shown if start <= p < end)) or ""
        words = " ".join(words.split())
        if words:
            out.append((label.get("group_id"), words))
    return out
