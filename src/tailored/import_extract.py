"""Read the text of a résumé or cover letter file, locally, with no AI: Word, PDF or Pages.

``extract(path)`` returns ``{"file_type", "pages", "lines", "photo"}``:

- ``lines``: every line of text in reading order, numbered from 1 (the numbers are stable: the
  review screen and the AI refer to lines by them). A line is
  ``{"n", "page", "text", "size", "bold", "italic", "heading", "list", "align", "source"}``
  plus ``"rich"`` when part of it is bold or italic (the same text with ``**`` / ``*``
  markers). ``text`` is the text as the file shows it; a Word hyperlink with an allowed
  address (https, http, mailto) is written ``[label](address)``. ``size`` is in points or
  None; ``heading`` is 0 (title), 1 to 9, or None; ``source`` is "body", "table", "header",
  "footer" or "textbox". No line is longer than ``MAX_LINE`` characters: a longer paragraph
  is cut at spaces into several lines, so no text is lost.
- ``photo``: the first PNG or JPEG image of a Word file (``{"mime", "data"}``, at most 2 MB),
  or None.

Every file is untrusted. Nothing here runs macros, follows an external link or relationship,
or reads outside the file. A file that is too big, too long, protected, or has no text is
refused with an ``ImportError`` carrying a code and a plain message; nothing else escapes.
"""
from __future__ import annotations

import io
import logging
import re
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

log = logging.getLogger(__name__)

MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_UNPACKED = 80 * 1024 * 1024  # all the members of a .docx (or a .pages) together, unpacked
MAX_MEMBERS = 4000
MAX_XML_PART = 30 * 1024 * 1024  # word/document.xml unpacked
MAX_PAGES = 20
MAX_PARAGRAPHS = 3000
MAX_LINES = 3000
MAX_CHARS = 200000
MAX_LINE = 2000  # a line never holds more (content.MAX_TEXT)
MAX_PHOTO_BYTES = 2 * 1024 * 1024
MIN_TEXT = 20  # fewer letters and digits than this in a whole PDF: a scan

LINK_SCHEMES = ("https://", "http://", "mailto:")
PHOTO_TYPES = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"))

PAGES_EXPORT_STEPS = (
    "This Pages file has no preview inside it. Open it in Pages, choose File, Export To, Word, "
    "and import the Word file."
)
NO_TEXT = (
    "This PDF has no text in it (it may be a scan or a picture). This version cannot read "
    "scans: import a Word file instead."
)

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​﻿]")
_SPACES = re.compile(r"[   -   　]+")


class ImportError(Exception):  # noqa: A001 - the module's own error, used as import_extract.ImportError
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


# ---------------------------------------------------------------------------
# Lines


def clean_text(text: str) -> str:
    """One line of text: control characters dropped, runs of spaces made one (tabs kept)."""
    text = _CONTROL.sub("", text.replace("\r", " ").replace("\n", " "))
    parts = [(_SPACES.sub(" ", p)).strip(" ") for p in text.split("\t")]
    return "\t".join(parts).strip("\t ")


def _cut_long(text: str, limit: int = MAX_LINE) -> List[str]:
    """``text`` in pieces of at most ``limit`` characters, cut at spaces when possible."""
    pieces = []
    while len(text) > limit:
        at = text.rfind(" ", 0, limit + 1)
        if at <= limit // 2:
            at = limit
        pieces.append(text[:at].rstrip())
        text = text[at:].lstrip()
    if text:
        pieces.append(text)
    return pieces


class _Lines:
    """Collects the lines, numbers them and keeps the limits."""

    def __init__(self) -> None:
        self.items: List[Dict[str, Any]] = []
        self.chars = 0

    def add(self, text: str, page: int = 1, rich: Optional[str] = None, **style: Any) -> None:
        text = clean_text(text)
        if not text:
            return
        rich = clean_text(rich) if rich else None
        pieces = _cut_long(text)
        for i, piece in enumerate(pieces):
            if len(self.items) >= MAX_LINES:
                raise ImportError("import_too_long", "This document has more than %d lines of text." % MAX_LINES)
            self.chars += len(piece)
            if self.chars > MAX_CHARS:
                raise ImportError("import_too_long", "This document has more than %d characters of text." % MAX_CHARS)
            line: Dict[str, Any] = {
                "n": len(self.items) + 1,
                "page": page,
                "text": piece,
                "size": style.get("size"),
                "bold": bool(style.get("bold")),
                "italic": bool(style.get("italic")),
                "heading": style.get("heading"),
                "list": bool(style.get("list")),
                "align": style.get("align") or "left",
                "source": style.get("source") or "body",
            }
            if style.get("column"):
                line["column"] = style["column"]  # a PDF read in two columns: 1 left, 2 right
            if rich and rich != text and len(pieces) == 1:
                line["rich"] = rich
            self.items.append(line)


def _check_size(path: Path) -> None:
    try:
        size = path.stat().st_size
    except OSError:
        raise ImportError("not_found", "The stored file is missing")
    if size > MAX_FILE_BYTES:
        raise ImportError("too_big", "The file is larger than 25 MB")
    if size == 0:
        raise ImportError("empty_file", "The file is empty")


def extract(path: Path, extension: Optional[str] = None, stop: Optional[Any] = None) -> Dict[str, Any]:
    """The lines (and a photo) of the file at ``path``; ``extension`` overrides the name's.
    ``stop()``, when given, is asked now and then during a PDF: true cancels the reading."""
    source = Path(path)
    ext = (extension or source.suffix).lower()
    ext = ext if ext.startswith(".") else "." + ext
    _check_size(source)
    try:
        if ext == ".docx":
            result = _docx(source)
        elif ext == ".pdf":
            with open(str(source), "rb") as handle:
                result = _pdf(handle.read(), stop)
        elif ext == ".pages":
            result = _pages(source, stop)
        else:
            raise ImportError("bad_type", "Only Word (.docx), PDF and Pages files can be imported")
    except ImportError:
        raise
    except RecursionError:
        raise ImportError("import_unreadable", "This file is nested too deeply to be read.")
    except MemoryError:
        raise ImportError("import_too_long", "This file is too large to be read.")
    except Exception:
        log.warning("import: the file could not be read", exc_info=True)
        raise ImportError("import_unreadable", "This file could not be read. Check that it opens on your Mac.")
    if not result["lines"]:
        if ext == ".docx":
            raise ImportError("import_no_text", "This Word file has no text in it.")
        raise ImportError("import_no_text", NO_TEXT)
    return result


# ---------------------------------------------------------------------------
# Zip packages (.docx, .pages): checked before anything is unpacked


def _open_zip(path: Path) -> zipfile.ZipFile:
    if not zipfile.is_zipfile(str(path)):
        raise ImportError("import_unreadable", "This file is not a Word document that can be read.")
    archive = zipfile.ZipFile(str(path))
    infos = archive.infolist()
    if len(infos) > MAX_MEMBERS:
        archive.close()
        raise ImportError("import_unreadable", "This file holds too many parts to be a document.")
    if sum(max(0, i.file_size) for i in infos) > MAX_UNPACKED:
        archive.close()
        raise ImportError("too_big", "This file unpacks to more than 80 MB: it cannot be a résumé.")
    return archive


def _read_member(archive: zipfile.ZipFile, name: str, limit: int) -> bytes:
    """A member's bytes, never more than ``limit`` (the size in the directory can lie)."""
    with archive.open(name) as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ImportError("too_big", "A part of this file is too large to read.")
    return data


# ---------------------------------------------------------------------------
# Word (.docx)

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
V = "urn:schemas-microsoft-com:vml"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"


def _w(tag: str) -> str:
    return "{%s}%s" % (W, tag)


_P, _TBL, _TR, _TC, _SDT, _SDT_CONTENT = _w("p"), _w("tbl"), _w("tr"), _w("tc"), _w("sdt"), _w("sdtContent")
_R, _T, _TAB, _PTAB, _BR, _CR = _w("r"), _w("t"), _w("tab"), _w("ptab"), _w("br"), _w("cr")
_SYM, _NB_HYPHEN, _SOFT_HYPHEN = _w("sym"), _w("noBreakHyphen"), _w("softHyphen")
_HYPERLINK, _TXBX = _w("hyperlink"), _w("txbxContent")
_FALLBACK = "{%s}Fallback" % MC
_DRAWING, _PICT, _OBJECT, _ALT_CHUNK = _w("drawing"), _w("pict"), _w("object"), _w("altChunk")
_DEL, _MOVE_FROM = _w("del"), _w("moveFrom")
_ALT_CONTENT, _CHOICE = "{%s}AlternateContent" % MC, "{%s}Choice" % MC
_RUBY, _RUBY_BASE, _RUBY_TEXT = _w("ruby"), _w("rubyBase"), _w("rt")
_MATH_T, _MATH, _MATH_PARA = "{%s}t" % M, "{%s}oMath" % M, "{%s}oMathPara" % M
# Text that is not in the document as it reads now: deleted, moved away (it is read at its new
# place), field codes, the fallback copy of a drawing, and properties.
_SKIP_TEXT = {
    _DEL, _MOVE_FROM, _w("instrText"), _w("delText"), _w("rPr"), _w("pPr"), _w("sdtPr"), _w("sdtEndPr"),
    _w("tblPr"), _w("tblGrid"), _w("trPr"), _w("tcPr"), _FALLBACK, _RUBY_TEXT,
}
# Elements that only wrap other content (content controls, custom XML, smart tags, insertions
# and moved-to text of tracked changes): their content is read as if they were not there.
_WRAPPERS = {_SDT_CONTENT, _w("customXml"), _w("smartTag"), _w("ins"), _w("moveTo"), _w("fldSimple")}
_MACRO_TYPES = ("macroenabled", "vbaproject", "activex")
NB_HYPHEN = "‑"
_LITERAL_MARKS = ("*", "[", "]")
_WORDS = re.compile(r"\w+")

Run = Tuple[str, bool, bool, Optional[float], Optional[str]]  # text, bold, italic, size, link


def _sym_text(node: Any) -> Optional[str]:
    """A w:sym character, or None for a symbol-font icon (a telephone, an envelope...)."""
    try:
        code = int(str(node.get(_w("char")) or ""), 16)
    except ValueError:
        return None
    if 0xF000 <= code <= 0xF0FF or code < 0x20:
        return None
    try:
        return chr(code)
    except ValueError:
        return None


def _special_text(tag: str, node: Any) -> Optional[str]:
    """The text a special run element stands for, or None when it is not one."""
    if tag in (_TAB, _PTAB):
        return "\t"
    if tag == _NB_HYPHEN:
        return NB_HYPHEN
    if tag == _SOFT_HYPHEN:
        return ""
    if tag == _SYM:
        return _sym_text(node) or ""
    return None


def _choice(alternate: Any) -> Any:
    """The first mc:Choice of an mc:AlternateContent (the content read; never a Fallback too)."""
    return next((c for c in alternate if c.tag == _CHOICE), None)


def _hidden(run: Any, styles: Any = None, para_sid: Optional[str] = None) -> bool:
    """A run marked hidden (w:vanish), in its own properties or else through its character
    style, then its paragraph's style (each with the styles it is based on): not shown, so not
    imported. The reader and the cross-check both ask here."""
    props = run.find(_w("rPr"))
    node = props.find(_w("vanish")) if props is not None else None
    if node is None and styles is not None:
        rs = props.find(_w("rStyle")) if props is not None else None
        char_sid = rs.get(_w("val")) if rs is not None else None
        node = styles.run_prop(char_sid, "vanish") if char_sid else None
        if node is None:
            node = styles.run_prop(para_sid or styles.default_para, "vanish")
    return bool(_on(node))


def _para_sid(p: Any) -> Optional[str]:
    ppr = p.find(_w("pPr"))
    ps = ppr.find(_w("pStyle")) if ppr is not None else None
    return ps.get(_w("val")) if ps is not None else None


def _math_text(node: Any) -> str:
    return "".join(t.text or "" for t in node.iter(_MATH_T))


def _deleted_row(row: Any) -> bool:
    props = row.find(_w("trPr"))
    return props is not None and props.find(_DEL) is not None


def _children(node: Any, wanted: str) -> Iterator[Any]:
    """The ``wanted`` elements (rows of a table, cells of a row) directly in ``node`` or inside
    the wrappers around them (a repeating section, custom XML, a tracked insertion)."""
    for child in node:
        tag = child.tag
        if not isinstance(tag, str) or tag in _SKIP_TEXT:
            continue
        if tag == wanted:
            if wanted == _TR and _deleted_row(child):
                continue
            yield child
        elif tag == _SDT:
            content = child.find(_SDT_CONTENT)
            if content is not None:
                yield from _children(content, wanted)
        elif tag in _WRAPPERS:
            yield from _children(child, wanted)



def _on(element: Any) -> Optional[bool]:
    """A w:b / w:i style switch: True, False, or None when absent."""
    if element is None:
        return None
    value = element.get(_w("val"))
    return value not in ("0", "false", "off")


class _Styles:
    """The document's styles, read once: what a paragraph or run inherits."""

    def __init__(self, styles_root: Any) -> None:
        self.by_id: Dict[str, Any] = {}
        self.default_size: Optional[float] = None
        self.default_para: Optional[str] = None
        if styles_root is None:
            return
        for style in styles_root.findall(_w("style")):
            sid = style.get(_w("styleId"))
            if sid:
                self.by_id[sid] = style
                if style.get(_w("type")) == "paragraph" and style.get(_w("default")) in ("1", "true"):
                    self.default_para = sid
        size = styles_root.find("%s/%s/%s/%s" % (_w("docDefaults"), _w("rPrDefault"), _w("rPr"), _w("sz")))
        if size is not None:
            self.default_size = _half_points(size.get(_w("val")))

    def chain(self, sid: Optional[str]) -> Iterator[Any]:
        seen = set()
        while sid and sid in self.by_id and sid not in seen and len(seen) < 20:
            seen.add(sid)
            style = self.by_id[sid]
            yield style
            based = style.find(_w("basedOn"))
            sid = based.get(_w("val")) if based is not None else None

    def name(self, sid: Optional[str]) -> str:
        if not sid or sid not in self.by_id:
            return ""
        node = self.by_id[sid].find(_w("name"))
        return (node.get(_w("val")) if node is not None else "") or sid

    def run_prop(self, sid: Optional[str], tag: str) -> Any:
        for style in self.chain(sid):
            rpr = style.find(_w("rPr"))
            if rpr is not None and rpr.find(_w(tag)) is not None:
                return rpr.find(_w(tag))
        return None

    def para_prop(self, sid: Optional[str], tag: str) -> Any:
        for style in self.chain(sid):
            ppr = style.find(_w("pPr"))
            if ppr is not None and ppr.find(_w(tag)) is not None:
                return ppr.find(_w(tag))
        return None


def _half_points(value: Any) -> Optional[float]:
    try:
        return float(value) / 2.0
    except (TypeError, ValueError):
        return None


_HEADING_NAME = re.compile(r"^(?:heading|titre|überschrift|titulo|título)\s*(\d)$", re.IGNORECASE)


class _Docx:
    def __init__(self, document: Any) -> None:
        self.doc = document
        part = document.part
        styles_root = None
        try:
            styles_root = part.styles.element if hasattr(part, "styles") else None
        except Exception:
            styles_root = None
        self.styles = _Styles(styles_root)
        self.lines = _Lines()
        self.paragraphs = 0
        self.warnings: Dict[str, int] = {}
        self.link_words: List[str] = []  # the words of link addresses written into the lines

    def warn(self, code: str, count: int = 1) -> None:
        self.warnings[code] = self.warnings.get(code, 0) + count

    # ---- relationships: only the document's own, never fetched ----

    def link_target(self, part: Any, rid: Optional[str]) -> Optional[str]:
        if not rid:
            return None
        rel = part.rels.get(rid) if hasattr(part.rels, "get") else None
        if rel is None or not getattr(rel, "is_external", False):
            return None
        target = str(getattr(rel, "target_ref", "") or "").strip()
        if not target or any(c.isspace() for c in target) or "(" in target or ")" in target:
            return None
        if not target.lower().startswith(LINK_SCHEMES):
            return None
        return target

    # ---- paragraphs ----

    def para_style(self, p: Any) -> Tuple[Optional[str], Any]:
        ppr = p.find(_w("pPr"))
        sid = None
        if ppr is not None:
            ps = ppr.find(_w("pStyle"))
            if ps is not None:
                sid = ps.get(_w("val"))
        return sid or self.styles.default_para, ppr

    def heading_of(self, sid: Optional[str], ppr: Any) -> Optional[int]:
        name = self.styles.name(sid)
        if name.lower() in ("title", "titre"):
            return 0
        match = _HEADING_NAME.match(name.strip())
        if match:
            return int(match.group(1))
        node = ppr.find(_w("outlineLvl")) if ppr is not None else None
        if node is None:
            node = self.styles.para_prop(sid, "outlineLvl")
        if node is not None:
            try:
                level = int(node.get(_w("val")))
            except (TypeError, ValueError):
                return None
            return level + 1 if 0 <= level < 9 else None
        return None

    def run_style(self, r: Any, para_sid: Optional[str]) -> Tuple[bool, bool, Optional[float]]:
        rpr = r.find(_w("rPr"))
        char_sid = None
        if rpr is not None:
            rs = rpr.find(_w("rStyle"))
            char_sid = rs.get(_w("val")) if rs is not None else None
        out = []
        for tag in ("b", "i"):
            node = rpr.find(_w(tag)) if rpr is not None else None
            if node is None:
                node = self.styles.run_prop(char_sid, tag)
            if node is None:
                node = self.styles.run_prop(para_sid, tag)
            out.append(bool(_on(node)))
        size_node = rpr.find(_w("sz")) if rpr is not None else None
        if size_node is None:
            size_node = self.styles.run_prop(char_sid, "sz")
        if size_node is None:
            size_node = self.styles.run_prop(para_sid, "sz")
        size = _half_points(size_node.get(_w("val"))) if size_node is not None else self.styles.default_size
        return out[0], out[1], size

    def embedded(self, node: Any) -> None:
        """What a drawing or an object holds that is not text the app can read: counted."""
        for child in node.iter():
            tag = child.tag
            if not isinstance(tag, str):
                continue
            if tag == _OBJECT or tag.endswith("}OLEObject"):
                self.warn("embedded_object")
            elif tag.endswith("}graphicData"):
                uri = str(child.get("uri") or "")
                if "chart" in uri:
                    self.warn("chart")
                elif "diagram" in uri:
                    self.warn("diagram")

    def paragraph(self, p: Any, part: Any, source: str) -> None:
        self.paragraphs += 1
        if self.paragraphs > MAX_PARAGRAPHS:
            raise ImportError("import_too_long", "This document has more than %d paragraphs." % MAX_PARAGRAPHS)
        sid, ppr = self.para_style(p)
        heading = self.heading_of(sid, ppr)
        listed = (ppr is not None and ppr.find(_w("numPr")) is not None) or self.styles.para_prop(sid, "numPr") is not None
        if "list" in self.styles.name(sid).lower() or "liste" in self.styles.name(sid).lower():
            listed = True
        jc = ppr.find(_w("jc")) if ppr is not None else None
        if jc is None:
            jc = self.styles.para_prop(sid, "jc")
        align = {"center": "center", "right": "right", "end": "right", "both": "justify"}.get(
            jc.get(_w("val")) if jc is not None else "", "left")

        # Text runs, in order; a line break inside the paragraph starts a new line.
        segments: List[List[Run]] = [[]]
        boxes: List[Any] = []

        def items(run: Any, nodes: Any, link: Optional[str]) -> None:
            bold, italic, size = self.run_style(run, sid)
            for item in nodes:
                itag = item.tag
                if not isinstance(itag, str) or itag in _SKIP_TEXT:
                    continue
                if itag == _T:
                    segments[-1].append((item.text or "", bold, italic, size, link))
                elif itag in (_BR, _CR):
                    segments.append([])
                elif itag == _ALT_CONTENT:
                    choice = _choice(item)
                    if choice is not None:
                        items(run, choice, link)
                elif itag == _RUBY:
                    base = item.find(_RUBY_BASE)  # the text; its annotation (w:rt) is left out
                    if base is not None:
                        walk(base, link)
                elif itag in (_DRAWING, _PICT, _OBJECT):
                    boxes.extend(_text_boxes(item))
                    self.embedded(item)
                else:
                    special = _special_text(itag, item)
                    if special is not None:
                        if itag == _SYM and not special:
                            self.warn("symbols")
                        segments[-1].append((special, bold, italic, size, link))

        def walk(node: Any, link: Optional[str]) -> None:
            for child in node:
                tag = child.tag
                if not isinstance(tag, str) or tag in _SKIP_TEXT:
                    continue
                if tag == _TXBX:
                    boxes.append(child)
                    continue
                if tag == _ALT_CONTENT:
                    choice = _choice(child)
                    if choice is not None:
                        walk(choice, link)
                    continue
                if tag in (_DRAWING, _PICT, _OBJECT):
                    boxes.extend(_text_boxes(child))
                    self.embedded(child)
                    continue
                if tag in (_MATH, _MATH_PARA):
                    text = _math_text(child)  # an equation: its characters, as plain text
                    if text:
                        segments[-1].append((text, False, False, None, link))
                        self.warn("equations")
                    continue
                if tag == _HYPERLINK:
                    walk(child, self.link_target(part, child.get("{%s}id" % R)))
                    continue
                if tag == _R:
                    if _hidden(child, self.styles, sid):
                        if "".join(t.text or "" for t in child.iter(_T)).strip():
                            self.warn("hidden")
                        continue
                    items(child, child, link)
                    continue
                walk(child, link)

        walk(p, None)
        for runs in segments:
            self.add_runs(runs, source=source, heading=heading, listed=listed, align=align)
        for box in boxes:
            self.blocks(box, part, "textbox")

    def add_runs(self, runs: List[Run], **style: Any) -> None:
        visible_text = "".join(r[0] for r in runs)
        if not clean_text(visible_text):
            return
        shown = [r for r in runs if r[0].strip()]
        bold = bool(shown) and all(r[1] for r in shown)
        italic = bool(shown) and all(r[2] for r in shown)
        sizes = [r[3] for r in shown if r[3]]
        # A line holding a literal "*", "[" or "]" is imported exactly as written: no bold or
        # italic markers and no link syntax, so nothing in it can be read as a marker it is not.
        literal = any(mark in visible_text for mark in _LITERAL_MARKS)
        if literal:
            if any(r[4] for r in runs):
                self.warn("links_as_text")
            text, rich = visible_text, None
        else:
            text, targets = _compose(runs, False, False, marks=False)
            rich = _compose(runs, bold, italic, marks=True)[0]
            for target in targets:
                self.link_words.extend(_WORDS.findall(target))
        self.lines.add(
            text, rich=rich, size=max(sizes) if sizes else None, bold=bold, italic=italic,
            heading=style["heading"], list=style["listed"], align=style["align"], source=style["source"],
        )

    # ---- containers: the body, table cells, text boxes, headers, footers and notes ----

    def blocks(self, node: Any, part: Any, source: str) -> None:
        for child in node:
            tag = child.tag
            if not isinstance(tag, str) or tag in _SKIP_TEXT:
                continue
            if tag == _P:
                self.paragraph(child, part, source)
            elif tag == _TBL:
                self.table(child, part)
            elif tag == _SDT:
                content = child.find(_SDT_CONTENT)
                if content is not None:
                    self.blocks(content, part, source)
            elif tag == _ALT_CHUNK:
                self.warn("alt_chunk")  # a whole other document pasted in: not read
            elif tag == _ALT_CONTENT:
                choice = _choice(child)
                if choice is not None:
                    self.blocks(choice, part, source)
            elif tag in _WRAPPERS:
                self.blocks(child, part, source)

    # (kept for the callers of the first version)
    container = blocks

    def table(self, tbl: Any, part: Any) -> None:
        # Row by row, cell by cell: a one-row, two-column résumé reads its left column, then
        # its right column. Rows and cells inside content controls are read too.
        for row in _children(tbl, _TR):
            for cell in _children(row, _TC):
                self.blocks(cell, part, "table")


def _text_boxes(node: Any) -> List[Any]:
    """The text boxes inside a drawing, once each: an mc:Fallback copy is skipped."""
    found = []

    def walk(n: Any) -> None:
        for child in n:
            if child.tag == _FALLBACK:
                continue
            if child.tag == _TXBX:
                found.append(child)
                continue
            walk(child)

    walk(node)
    return found


def _compose(runs: List[Run], whole_bold: bool, whole_italic: bool, marks: bool) -> Tuple[str, List[str]]:
    """The line's text from its runs: a link with an allowed address is ``[label](address)``
    (a label that is the address itself stays plain); with ``marks``, bold and italic parts are
    put between ** and * (formatting of the whole line is a style, not markers). Neighbouring
    runs with the same formatting and link are joined first, so markers never touch. Returns
    the text and the link addresses written into it."""
    groups: List[List[Any]] = []
    for text, bold, italic, _, link in runs:
        key = (bold, italic, link)
        if groups and groups[-1][0] == key and text != "\t":
            groups[-1][1] += text
        else:
            groups.append([key, text])
    out: List[str] = []
    targets: List[str] = []
    for (bold, italic, link), text in groups:
        if not text.strip() or text == "\t":
            out.append(text)
            continue
        lead = text[: len(text) - len(text.lstrip())]
        trail = text[len(text.rstrip()):]
        core = text.strip()
        if link:
            bare = re.sub(r"^(?:https?://|mailto:)", "", link, flags=re.IGNORECASE).rstrip("/")
            shown = re.sub(r"^(?:https?://|mailto:)", "", core, flags=re.IGNORECASE).rstrip("/")
            if shown.lower() != bare.lower():
                core = "[%s](%s)" % (core, link)
                targets.append(link)
        if marks and italic and not whole_italic:
            core = "*%s*" % core
        if marks and bold and not whole_bold:
            core = "**%s**" % core
        out.append(lead + core + trail)
    return "".join(out), targets


def _rich(runs: List[Any], whole_bold: bool, whole_italic: bool) -> str:
    """The text with ** and * around its bold and italic runs (runs without a link)."""
    full = [tuple(r) + (None,) if len(r) == 4 else tuple(r) for r in runs]
    return _compose(full, whole_bold, whole_italic, marks=True)[0]  # type: ignore[arg-type]


def _check_docx_package(archive: zipfile.ZipFile) -> None:
    names = {i.filename.lower() for i in archive.infolist()}
    if "word/document.xml" not in names and not any(n.endswith("document.xml") for n in names):
        raise ImportError("import_unreadable", "This file is not a Word document that can be read.")
    if any("vbaproject" in n or n.endswith(".bin") and "activex" in n for n in names):
        raise ImportError("import_macros", "This Word file contains macros. Save it as an ordinary Word document (.docx) and import that copy.")
    if "[content_types].xml" in names:
        real = next(i.filename for i in archive.infolist() if i.filename.lower() == "[content_types].xml")
        types = _read_member(archive, real, 2 * 1024 * 1024).decode("utf-8", "replace").lower()
        if any(word in types for word in _MACRO_TYPES):
            raise ImportError("import_macros", "This Word file contains macros. Save it as an ordinary Word document (.docx) and import that copy.")
    for info in archive.infolist():
        if info.filename.lower().endswith(".xml") and info.file_size > MAX_XML_PART:
            raise ImportError("too_big", "A part of this file is too large to read.")


def _docx(path: Path) -> Dict[str, Any]:
    archive = _open_zip(path)
    try:
        _check_docx_package(archive)
    finally:
        archive.close()
    import docx  # python-docx: lxml without entity expansion or network access

    document = docx.Document(str(path))
    reader = _Docx(document)
    part = document.part
    headers, footers = _header_footer_parts(part)
    notes = _note_parts(part)
    # A header or footer repeated in each section is read once: the same key (the words of the
    # part, as the cross-check reads them) decides for the reader and for the check.
    all_headers = headers  # the photo may be in a header without words
    headers, footers = _unique_parts(headers, reader.styles), _unique_parts(footers, reader.styles)
    for hpart in headers:
        reader.blocks(hpart.element, hpart, "header")
    reader.blocks(document.element.body, part, "body")
    for fpart in footers:
        reader.blocks(fpart.element, fpart, "footer")
    for source, npart, note in notes:
        reader.blocks(note, npart, source)
    if notes:
        reader.warn("notes", len(notes))
    lines = reader.lines.items
    check = source_check(
        [document.element.body] + [h.element for h in headers] + [f.element for f in footers]
        + [note for _, _, note in notes],
        lines, reader.link_words, reader.styles,
    )
    return {
        "file_type": "docx", "pages": 1, "lines": lines, "photo": _docx_photo(document, all_headers),
        "warnings": [{"code": code, "count": count} for code, count in sorted(reader.warnings.items())],
        "source_check": check,
    }


_NOTE_KINDS = (("footnote", "footnotes"), ("endnote", "endnotes"))


def _note_parts(part: Any) -> List[Tuple[str, Any, Any]]:
    """(source, part, note element) for each real footnote and endnote (not the separators)."""
    found: List[Tuple[str, Any, Any]] = []
    for source, reltype in _NOTE_KINDS:
        for rid in sorted(part.rels, key=lambda r: (len(r), r)):
            rel = part.rels[rid]
            if getattr(rel, "is_external", False) or not str(rel.reltype).endswith("/" + reltype):
                continue
            try:
                from lxml import etree

                root = etree.fromstring(rel.target_part.blob, parser=etree.XMLParser(
                    resolve_entities=False, no_network=True, huge_tree=False))
            except Exception:
                continue
            for note in root.findall(_w(source)):
                if note.get(_w("type")) in (None, "normal"):
                    found.append((source, rel.target_part, note))
    return found


def _unique_parts(parts: List[Any], styles: Any = None) -> List[Any]:
    """The header (or footer) parts with different words: a repeated one is read once (an empty
    one is skipped)."""
    out, seen = [], set()
    for part in parts:
        key = tuple(_WORDS.findall(_raw_text(part.element, styles)))
        if key and key not in seen:
            seen.add(key)
            out.append(part)
    return out


def _raw_text(root: Any, styles: Any = None) -> str:
    """Every piece of text in ``root`` as Word stores it, read independently of the line reader:
    all w:t and special characters, minus deleted and moved-away text, field codes and the
    fallback copies of drawings; paragraphs and line breaks separate words."""
    out: List[str] = []

    def walk(node: Any, para_sid: Optional[str] = None) -> None:
        for child in node:
            tag = child.tag
            if not isinstance(tag, str) or tag in _SKIP_TEXT:
                continue
            if tag == _TR and _deleted_row(child):
                continue
            if tag == _R and _hidden(child, styles, para_sid):
                continue
            if tag == _ALT_CONTENT:
                choice = _choice(child)
                if choice is not None:
                    walk(choice, para_sid)
                continue
            if tag in (_T, _MATH_T):
                out.append(child.text or "")
                continue
            if tag in (_BR, _CR):
                out.append("\n")
                continue
            special = _special_text(tag, child)
            if special is not None:
                out.append(special)
                continue
            if tag == _P:
                out.append("\n")
                walk(child, _para_sid(child))
                out.append("\n")
                continue
            walk(child, para_sid)

    walk(root)
    return "".join(out)


def source_check(roots: List[Any], lines: List[Dict[str, Any]], link_words: List[str], styles: Any = None) -> Dict[str, Any]:
    """The words of the file (read straight from its XML) against the words of the lines read
    from it (minus the link addresses the reader wrote in). A difference is shown to the user."""
    from collections import Counter

    source = Counter()
    for root in roots:
        source.update(_WORDS.findall(_raw_text(root, styles)))
    read = Counter(w for line in lines for w in _WORDS.findall(line["text"]))
    read.subtract(Counter(link_words))
    missing = sorted((source - read).elements())
    extra = sorted((+read - source).elements())
    return {"kind": "docx", "ok": not missing and not extra, "missing": missing[:60], "extra": extra[:60],
            "missing_count": len(missing), "extra_count": len(extra)}


def _header_footer_parts(part: Any) -> Tuple[List[Any], List[Any]]:
    headers, footers = [], []
    for rid in sorted(part.rels, key=lambda r: (len(r), r)):
        rel = part.rels[rid]
        if getattr(rel, "is_external", False):
            continue
        kind = str(rel.reltype)
        if kind.endswith("/header"):
            headers.append(rel.target_part)
        elif kind.endswith("/footer"):
            footers.append(rel.target_part)
    return headers, footers


def _image_ids(root: Any) -> Iterator[str]:
    blip = "{%s}blip" % A
    imagedata = "{%s}imagedata" % V
    for node in root.iter(blip, imagedata):
        rid = node.get("{%s}embed" % R) or node.get("{%s}id" % R)
        if rid:
            yield rid


def _docx_photo(document: Any, headers: List[Any]) -> Optional[Dict[str, Any]]:
    """The first image of the document (then of its headers) that is a PNG or JPEG of 2 MB or
    less; an image linked from outside the file is never fetched."""
    for part in [document.part] + list(headers):
        root = document.element.body if part is document.part else part.element
        for rid in _image_ids(root):
            rel = part.rels.get(rid) if hasattr(part.rels, "get") else None
            if rel is None or getattr(rel, "is_external", False):
                continue
            try:
                blob = rel.target_part.blob
            except Exception:
                continue
            if not blob or len(blob) > MAX_PHOTO_BYTES:
                continue
            for magic, mime in PHOTO_TYPES:
                if blob.startswith(magic):
                    return {"mime": mime, "data": bytes(blob)}
    return None


# ---------------------------------------------------------------------------
# PDF

_GAP = re.compile(r" {4,}")  # in layout text, a run of spaces this long separates columns


PDF_SECONDS = 60.0  # reading a PDF stops after this long (checked between pages and text pieces)
# Text-drawing operators (Tj, TJ) on one page, counted in its content before pypdf reads it (its
# own passes cannot be interrupted, so their input is bounded). A dense résumé page drawn letter
# by letter has about 4,000; at this cap one page takes about 1.5 s here.
MAX_TEXT_OPS = 15000
# Bound unpacked drawing operators separately from inline image samples. Form XObjects count
# each time they are drawn against both limits.
MAX_PAGE_CONTENT = 1024 * 1024
MAX_PAGE_STREAM_BYTES = 8 * 1024 * 1024
MAX_PAGE_INLINE_BYTES = 6 * 1024 * 1024
_TEXT_OP = re.compile(rb"(?<![A-Za-z])T[Jj](?![A-Za-z])")
_DO_OP = re.compile(rb"/([^\s/\[\]()<>{}%]+)\s*Do(?![A-Za-z])")
_PDF_SPACE = rb"[\x00\t\n\f\r ]"
_INLINE_TOKEN = re.compile(rb"BI|\(\)|\(|%[^\r\n]*")
_STRING_TOKEN = re.compile(rb"[()\\]")
_INLINE_SPACE = re.compile(_PDF_SPACE + rb"+")
_INLINE_SETTING = re.compile(
    rb"(/\w+)" + _PDF_SPACE + rb"+(/[A-Za-z][A-Za-z0-9]*|[0-9]{1,8})" + _PDF_SPACE + rb"+"
)
_INLINE_END = re.compile(_PDF_SPACE + rb"*EI(?=" + _PDF_SPACE + rb"|$)")
_FORM_DEPTH = 8
_CHECK_ROWS = 200  # the clock is asked again after this many rows of one page
_CHECK_INLINE_TOKENS = 4096


class _Clock:
    """Stops a long read: the deadline passed, or the person cancelled (``stop()`` true)."""

    def __init__(self, seconds: float, stop: Optional[Any] = None) -> None:
        self.end = time.monotonic() + seconds
        self.stop = stop

    def check(self) -> None:
        if self.stop is not None and self.stop():
            raise ImportError("import_cancelled", "The import was cancelled.")
        if time.monotonic() > self.end:
            raise ImportError("import_timeout", "Reading this PDF took too long; it was stopped.")


def _pdf(data: bytes, stop: Optional[Any] = None, seconds: float = PDF_SECONDS) -> Dict[str, Any]:
    from pypdf import PdfReader

    clock = _Clock(seconds, stop)
    reader = PdfReader(io.BytesIO(data), strict=False)
    if reader.is_encrypted:
        try:
            ok = reader.decrypt("")
        except Exception:
            ok = 0
        if not ok:
            raise ImportError("import_encrypted", "This PDF is protected by a password. Remove the protection or import a Word file.")
    clock.check()
    count = len(reader.pages)
    if count > MAX_PAGES:
        raise ImportError("import_too_long", "This PDF has %d pages; at most %d can be imported." % (count, MAX_PAGES))
    pages: List[List[Tuple[str, int, Optional[float], bool]]] = []  # per page: (text, column, size, bold)
    letters = 0
    two_columns = 0
    for page in reader.pages:
        clock.check()
        size, ops, stream_bytes = _page_cost(page, clock)
        if ops > MAX_TEXT_OPS:
            raise ImportError("import_too_long", "A page of this PDF draws its text in too many pieces to be read.")
        if (size > MAX_PAGE_CONTENT or stream_bytes > MAX_PAGE_STREAM_BYTES
                or stream_bytes - size > MAX_PAGE_INLINE_BYTES):
            raise ImportError("import_too_long", "A page of this PDF holds too much drawing to be read.")
        clock.check()
        pieces = _pdf_pieces(page, clock)
        clock.check()
        try:
            text = page.extract_text(extraction_mode="layout", layout_mode_space_vertically=False)
        except ImportError:
            raise
        except Exception:
            clock.check()
            text = page.extract_text() or ""
        clock.check()
        rows, split = _reading_order(text or "")
        two_columns += 1 if split else 0
        out = []
        index = _PieceIndex(pieces)
        for i, (row, column) in enumerate(rows):
            if i % _CHECK_ROWS == 0:
                clock.check()
            letters += sum(1 for c in row if c.isalnum())
            size, bold = index.style_of(row)
            out.append((row, column, size, bold))
        pages.append(out)
    clock.check()
    if letters < MIN_TEXT:
        raise ImportError("import_no_text", NO_TEXT)
    repeated = _repeated_rows(pages)
    lines = _Lines()
    for number, rows in enumerate(pages, start=1):
        clock.check()
        for i, (row, column, size, bold) in enumerate(rows):
            if (number - 1, i) in repeated:
                continue
            lines.add(row, page=number, size=size, bold=bold, source="body", column=column)
    clock.check()
    warnings = []
    if two_columns:
        warnings.append({"code": "columns", "count": two_columns})
    if repeated:
        warnings.append({"code": "repeated_lines", "count": len(repeated)})
    return {"file_type": "pdf", "pages": count, "lines": lines.items, "photo": None, "warnings": warnings,
            "source_check": {"kind": "pdf", "ok": None}}


_EDGE_ROWS = 2  # a page header or footer is among the first or last rows of a page


def _repeated_rows(pages: List[List[Tuple[str, int, Optional[float], bool]]]) -> set:
    """(page index, row index) of the copies of a page header or footer: a row at the top or the
    bottom of the page, the same on most pages (numbers aside: "Page 2 / 3"). The first copy is
    kept; the others are left out and counted."""
    if len(pages) < 3:
        return set()
    seen: Dict[Tuple[str, str], List[Tuple[int, int]]] = {}
    for p, rows in enumerate(pages):
        edge = list(range(min(_EDGE_ROWS, len(rows)))) + list(range(max(0, len(rows) - _EDGE_ROWS), len(rows)))
        for i in sorted(set(edge)):
            place = "top" if i < _EDGE_ROWS else "bottom"
            text = rows[i][0].strip().lower()
            key = (place, re.sub(r"\d+", "#", text) if len(text) <= 40 else text)  # "page 2 / 3"
            if key[1]:
                seen.setdefault(key, []).append((p, i))
    out = set()
    for spots in seen.values():
        pages_with = {p for p, _ in spots}
        if len(pages_with) >= max(3, int(len(pages) * 0.6 + 0.5)):
            out.update(spots[1:])
    return out


def _pdf_pieces(page: Any, clock: Optional[_Clock] = None) -> List[List[Any]]:
    """[text, size in points, bold, used] for each piece of text the page draws."""
    found: List[List[Any]] = []

    calls = [0]

    def visit(text: str, cm: Any, tm: Any, font: Any, size: Any) -> None:
        calls[0] += 1
        if calls[0] % 200 == 0:
            if clock is not None:
                clock.check()
            if calls[0] > 4 * MAX_TEXT_OPS:  # text drawn from elsewhere (a form) counts too
                raise ImportError("import_too_long", "A page of this PDF draws its text in too many pieces to be read.")
        try:
            scale = abs(float(tm[3])) * abs(float(cm[3])) or 1.0
            points = round(float(size) * scale, 1)
            name = str(font.get("/BaseFont", "")) if font else ""
        except Exception:
            return
        piece = " ".join(str(text).split())
        if piece and points > 0:
            found.append([piece, points, bool(re.search(r"bold|black|heavy|semibold", name, re.IGNORECASE)), False])

    try:
        page.extract_text(visitor_text=visit)
    except ImportError:
        raise
    except Exception:
        return []
    return found


def _text_ops(page: Any) -> int:
    """How many text-drawing operators the page draws, its forms included."""
    return _page_cost(page)[1]


def _raw_inline_length(settings: Dict[str, Any]) -> int:
    """Derive a sample length only for a simple raw image with explicit dimensions."""
    if "/F" in settings or "/Filter" in settings:
        return 0
    width, height = settings.get("/W"), settings.get("/H")
    if not isinstance(width, int) or not isinstance(height, int) or min(width, height) <= 0:
        return 0
    color = settings.get("/CS")
    if color in ("/RGB", "/DeviceRGB"):
        bits = 24
    elif color in ("/CMYK", "/DeviceCMYK"):
        bits = 32
    else:
        bits = settings.get("/BPC", 8 if color in ("/I", "/G", "/Indexed", "/DeviceGray") else 0)
    if not isinstance(bits, int) or bits not in (1, 2, 4, 8, 16, 24, 32):
        return 0
    return ((width * bits + 7) // 8) * height


def _estimated_inline_bytes(data: bytes, clock: Optional[_Clock] = None) -> Optional[int]:
    """Count BI…ID…EI samples, or return None as soon as the drawing or sample budget is spent."""
    if b"BI" not in data:
        return 0
    pos, total, depth = 0, 0, 0
    tokens = 0
    while True:
        if pos - total > MAX_PAGE_CONTENT or total > MAX_PAGE_INLINE_BYTES:
            return None
        match = (_STRING_TOKEN if depth else _INLINE_TOKEN).search(data, pos)
        if match is None:
            return total if len(data) - total <= MAX_PAGE_CONTENT else None
        token = match[0]
        pos = match.end()
        if pos - total > MAX_PAGE_CONTENT:
            return None
        tokens += 1
        if clock is not None and tokens % _CHECK_INLINE_TOKENS == 0:
            clock.check()
        if token == b"(":
            depth += 1
        elif token == b")":
            depth -= 1
        elif token == b"\\":
            pos += 1
        elif token == b"BI" and (match.start() == 0 or data[match.start() - 1] in b"\0\t\n\f\r ])>"):
            header_end = min(pos + 4096, len(data))
            space = _INLINE_SPACE.match(data, pos, header_end)
            if space is None:
                continue
            start = space.end()
            settings: Dict[str, Any] = {}
            while True:
                field = _INLINE_SETTING.match(data, start, header_end)
                if field is None:
                    break
                key, value = field.groups()
                settings[key.decode("ascii")] = int(value) if value.isdigit() else value.decode("ascii")
                start = field.end()
            if data[start:start + 2] != b"ID" or data[start + 2:start + 3] not in (
                    b"\0", b"\t", b"\n", b"\f", b"\r", b" "):
                continue
            size = _raw_inline_length(settings)
            end = start + 3 + size
            marker = _INLINE_END.match(data, end) if size else None
            if marker:
                total += size
                pos = marker.end()


def _inline_image_cost(data: bytes, pdf: Any) -> Optional[Tuple[int, int, List[str]]]:
    """Check the estimated sample sizes using pypdf's actual content parser."""
    from pypdf.generic import ContentStream, DecodedStreamObject

    stream = DecodedStreamObject()
    stream.set_data(data)
    try:
        operations = ContentStream(stream, pdf).operations
    except MemoryError:
        raise
    except Exception:
        return None  # apply the ordinary caps to all bytes if the stream cannot be parsed
    size, ops, draws = len(data), 0, []
    for operands, operator in operations:
        if operator == b"INLINE IMAGE":
            samples = len(operands["data"])
            if samples == _raw_inline_length(operands["settings"]):
                size -= samples
        elif operator in (b"Tj", b"TJ"):
            ops += 1
        elif operator == b"Do" and operands:
            draws.append(str(operands[0]))
    return size, ops, draws


def _page_cost(page: Any, clock: Optional[_Clock] = None) -> Tuple[int, int, int]:
    """(drawing bytes, text operators, total unpacked bytes) for a page and its drawn forms."""
    memo: Dict[Any, Tuple[int, int, int]] = {}
    stream_limit = min(MAX_PAGE_STREAM_BYTES, MAX_PAGE_CONTENT + MAX_PAGE_INLINE_BYTES)

    def cost(data: bytes, resources: Any, depth: int, inside: Tuple[Any, ...]) -> Tuple[int, int, int]:
        raw = len(data)
        if raw > stream_limit:
            return raw, 0, raw
        samples = _estimated_inline_bytes(data, clock)
        if samples is None or raw - samples > MAX_PAGE_CONTENT:
            return raw, 0, raw
        if clock is not None:
            clock.check()
        inline = _inline_image_cost(data, page.pdf) if samples else None
        if inline is None:
            size, ops = raw, len(_TEXT_OP.findall(data))
            draws = ("/" + m.group(1).decode("latin-1") for m in _DO_OP.finditer(data))
        else:
            size, ops, draws = inline
        if depth >= _FORM_DEPTH:
            return size, ops, raw
        forms = {}
        try:
            xobjects = resources.get_object().get("/XObject") if resources is not None else None
            xobjects = xobjects.get_object() if xobjects is not None else {}
        except Exception:
            xobjects = {}
        for name in draws:
            if (size > MAX_PAGE_CONTENT or ops > MAX_TEXT_OPS or raw > MAX_PAGE_STREAM_BYTES
                    or raw - size > MAX_PAGE_INLINE_BYTES):
                break
            if name not in forms:
                forms[name] = (0, 0, 0)
                try:
                    ref = xobjects.get(name)
                    key = getattr(ref, "idnum", None) or id(ref)
                    form = ref.get_object() if ref is not None else None
                    if form is not None and form.get("/Subtype") == "/Form" and key not in inside:
                        if key not in memo:
                            memo[key] = cost(form.get_data(), form.get("/Resources"), depth + 1, inside + (key,))
                        forms[name] = memo[key]
                except (ImportError, MemoryError):
                    raise
                except Exception:
                    pass
            form_size, form_ops, form_raw = forms[name]
            size += form_size
            ops += form_ops
            raw += form_raw
        return size, ops, raw

    try:
        contents = page.get("/Contents")
        if contents is None:
            return 0, 0, 0
        contents = contents.get_object()
        parts = contents if isinstance(contents, list) else [contents]
        streams, raw = [], 0
        for part in parts:
            data = part.get_object().get_data()
            raw += len(data) + bool(streams)
            if raw > stream_limit:
                return raw, 0, raw
            streams.append(data)
        return cost(b"\n".join(streams), page.get("/Resources"), 0, ())
    except (ImportError, MemoryError):
        raise
    except Exception:
        return 0, 0, 0


class _PieceIndex:
    """The page's text pieces by their text and by their first word, so that finding the pieces
    of a row is a lookup, not a scan of the page (each piece is used once, in page order)."""

    def __init__(self, pieces: List[List[Any]]) -> None:
        self.exact: Dict[str, List[List[Any]]] = {}
        self.first: Dict[str, List[List[Any]]] = {}
        for piece in pieces:
            self.exact.setdefault(piece[0], []).append(piece)
            if len(piece[0]) >= 3:
                self.first.setdefault(piece[0].split(" ")[0], []).append(piece)

    @staticmethod
    def _take(found: Optional[List[List[Any]]], fits: Any) -> Optional[List[Any]]:
        while found and found[0][3]:
            found.pop(0)  # already used
        for piece in found or []:
            if not piece[3] and fits(piece):
                return piece
        return None

    def style_of(self, row: str) -> Tuple[Optional[float], bool]:
        """The largest size of the pieces that make the row, and whether they are all bold: a
        piece equal to a cell is taken first, else a piece inside the cell."""
        matched = []
        for cell in (c.strip() for c in row.split("\t")):
            flat = " ".join(cell.split())
            hit = self._take(self.exact.get(flat), lambda p: True)
            if hit is None:
                for word in dict.fromkeys(flat.split(" ")):
                    hit = self._take(self.first.get(word), lambda p: p[0] in flat)
                    if hit is not None:
                        break
            if hit is not None:
                hit[3] = True
                matched.append(hit)
        if not matched:
            return None, False
        return max(p[1] for p in matched), all(p[2] for p in matched)


def _style_of(row: str, pieces: List[List[Any]]) -> Tuple[Optional[float], bool]:
    return _PieceIndex(pieces).style_of(row)


_DATE_CELL = re.compile(r"(?:19|20)\d\d|\b(?:present|today|now|aujourd|actuel|en cours)", re.IGNORECASE)


def _reading_order(text: str) -> Tuple[List[Tuple[str, int]], bool]:
    """Layout text (columns kept as spaces) to lines in reading order: a page in two columns
    (a gutter at the same place on most of its lines) gives its left column, then its right.
    Cells on one line of one column are kept apart by a tab ("Title<tab>2019 - 2021")."""
    rows = [r.rstrip() for r in text.split("\n")]
    rows = [r for r in rows if r.strip()]
    if not rows:
        return [], False
    cells = []  # per row: [(start column, text)]
    for row in rows:
        parts, pos = [], 0
        for piece in _GAP.split(row):
            at = row.find(piece, pos) if piece else pos
            if piece.strip():
                parts.append((at + len(piece) - len(piece.lstrip()), piece.strip()))
            pos = at + len(piece)
        cells.append(parts)
    gutter = _gutter(cells)
    if gutter is None:
        return [("\t".join(p for _, p in parts), 0) for parts in cells], False
    left, right = [], []
    for parts in cells:
        lpart = [p for at, p in parts if at < gutter]
        rpart = [p for at, p in parts if at >= gutter]
        if lpart:
            left.append(("\t".join(lpart), 1))
        if rpart:
            right.append(("\t".join(rpart), 2))
    return left + right, True


def _gutter(cells: List[List[Tuple[int, str]]]) -> Optional[int]:
    """The column where a second column of text starts, or None. A second column starts at the
    same place on most lines that have two cells, and holds real text: cells that are mostly
    dates, or all short (places at a tab stop), are the same line's details, not a column."""
    split_rows = [parts for parts in cells if len(parts) >= 2]
    if len(split_rows) < 4 or len(split_rows) < len(cells) // 4:
        return None
    starts: Dict[int, int] = {}
    for parts in split_rows:
        at = parts[1][0]
        for near in range(at - 2, at + 3):
            starts[near] = starts.get(near, 0) + 1
    column, hits = max(starts.items(), key=lambda kv: (kv[1], -kv[0]))
    if hits < len(split_rows) * 0.6:
        return None
    right = [p for parts in cells for at, p in parts if at >= column - 2 and at > 0]
    if not right:
        return None
    dates = sum(1 for p in right if _DATE_CELL.search(p))
    if dates * 2 > len(right):
        return None
    if max(len(p) for p in right) < 30 and sum(len(p) for p in right) / len(right) < 18:
        return None
    return column - 2


# ---------------------------------------------------------------------------
# Pages (.pages): the preview PDF inside, when there is one

_PREVIEW_NAMES = ("quicklook/preview.pdf", "preview.pdf")


def _pages(path: Path, stop: Optional[Any] = None) -> Dict[str, Any]:
    if not zipfile.is_zipfile(str(path)):
        raise ImportError("import_pages_export", PAGES_EXPORT_STEPS)
    archive = _open_zip(path)
    try:
        names = {i.filename.lower(): i.filename for i in archive.infolist()}
        wanted = None
        for name in _PREVIEW_NAMES:
            for low, real in names.items():
                if low == name or low.endswith("/" + name):
                    wanted = real
                    break
            if wanted:
                break
        if wanted is None:
            raise ImportError("import_pages_export", PAGES_EXPORT_STEPS)
        data = _read_member(archive, wanted, MAX_FILE_BYTES)
    finally:
        archive.close()
    result = _pdf(data, stop)
    result["file_type"] = "pages"
    return result
