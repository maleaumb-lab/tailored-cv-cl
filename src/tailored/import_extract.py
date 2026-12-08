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


def extract(path: Path, extension: Optional[str] = None) -> Dict[str, Any]:
    """The lines (and a photo) of the file at ``path``; ``extension`` overrides the name's."""
    source = Path(path)
    ext = (extension or source.suffix).lower()
    ext = ext if ext.startswith(".") else "." + ext
    _check_size(source)
    try:
        if ext == ".docx":
            result = _docx(source)
        elif ext == ".pdf":
            with open(str(source), "rb") as handle:
                result = _pdf(handle.read())
        elif ext == ".pages":
            result = _pages(source)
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


def _w(tag: str) -> str:
    return "{%s}%s" % (W, tag)


_P, _TBL, _TR, _TC, _SDT, _SDT_CONTENT = _w("p"), _w("tbl"), _w("tr"), _w("tc"), _w("sdt"), _w("sdtContent")
_R, _T, _TAB, _PTAB, _BR, _CR = _w("r"), _w("t"), _w("tab"), _w("ptab"), _w("br"), _w("cr")
_HYPERLINK, _TXBX = _w("hyperlink"), _w("txbxContent")
_FALLBACK = "{%s}Fallback" % MC
_DRAWING, _PICT = _w("drawing"), _w("pict")
_SKIP_TEXT = {_w("del"), _w("instrText"), _w("delText"), _w("rPr"), _w("pPr"), _FALLBACK}
_MACRO_TYPES = ("macroenabled", "vbaproject", "activex")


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
        segments: List[List[Tuple[str, bool, bool, Optional[float]]]] = [[]]
        boxes: List[Any] = []

        def walk(node: Any, link: Optional[str]) -> None:
            for child in node:
                tag = child.tag
                if not isinstance(tag, str) or tag in _SKIP_TEXT:
                    continue
                if tag == _TXBX:
                    boxes.append(child)
                    continue
                if tag in (_DRAWING, _PICT):
                    boxes.extend(_text_boxes(child))
                    continue
                if tag == _HYPERLINK:
                    target = self.link_target(part, child.get("{%s}id" % R))
                    before = len(segments[-1])
                    walk(child, target)
                    if target:
                        _wrap_link(segments[-1], before, target)
                    continue
                if tag == _R:
                    bold, italic, size = self.run_style(child, sid)
                    for item in child:
                        itag = item.tag
                        if itag == _T:
                            segments[-1].append((item.text or "", bold, italic, size))
                        elif itag in (_TAB, _PTAB):
                            segments[-1].append(("\t", bold, italic, size))
                        elif itag in (_BR, _CR):
                            segments.append([])
                        elif itag in (_DRAWING, _PICT) or (isinstance(itag, str) and itag.endswith("}AlternateContent")):
                            boxes.extend(_text_boxes(item))
                    continue
                walk(child, link)

        walk(p, None)
        for runs in segments:
            self.add_runs(runs, source=source, heading=heading, listed=listed, align=align)
        for box in boxes:
            self.container(box, part, "textbox")

    def add_runs(self, runs: List[Tuple[str, bool, bool, Optional[float]]], **style: Any) -> None:
        text = "".join(r[0] for r in runs)
        if not clean_text(text):
            return
        visible = [r for r in runs if r[0].strip()]
        bold = bool(visible) and all(r[1] for r in visible)
        italic = bool(visible) and all(r[2] for r in visible)
        sizes = [r[3] for r in visible if r[3]]
        rich = None
        if not bold or not italic:
            rich = _rich(runs, whole_bold=bold, whole_italic=italic)
        self.lines.add(
            text, rich=rich, size=max(sizes) if sizes else None, bold=bold, italic=italic,
            heading=style["heading"], list=style["listed"], align=style["align"], source=style["source"],
        )

    # ---- containers: the body, table cells, text boxes, headers and footers ----

    def container(self, node: Any, part: Any, source: str) -> None:
        for child in node:
            tag = child.tag
            if tag == _P:
                self.paragraph(child, part, source)
            elif tag == _TBL:
                self.table(child, part)
            elif tag == _SDT:
                content = child.find(_SDT_CONTENT)
                if content is not None:
                    self.container(content, part, source)
            elif tag == _SDT_CONTENT or (isinstance(tag, str) and tag.endswith("}customXml")):
                self.container(child, part, source)

    def table(self, tbl: Any, part: Any) -> None:
        # Row by row, cell by cell: a one-row, two-column résumé reads its left column, then
        # its right column.
        for row in tbl.iter(_TR):
            if row.getparent() is not tbl and row.getparent().getparent() is not tbl:
                continue  # a nested table's row: read when its own table is
            for cell in row:
                if cell.tag == _TC:
                    self.container(cell, part, "table")
                elif cell.tag == _SDT:
                    content = cell.find(_SDT_CONTENT)
                    for inner in content if content is not None else []:
                        if inner.tag == _TC:
                            self.container(inner, part, "table")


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


def _wrap_link(runs: List[Tuple[str, bool, bool, Optional[float]]], start: int, target: str) -> None:
    """The runs added since ``start`` become one ``[label](target)`` run; a label that is the
    address itself stays plain text (the address is already visible)."""
    piece = runs[start:]
    label = "".join(r[0] for r in piece).strip()
    if not label:
        return
    first = piece[0]
    del runs[start:]
    bare = re.sub(r"^(?:https?://|mailto:)", "", target, flags=re.IGNORECASE).rstrip("/")
    shown = re.sub(r"^(?:https?://|mailto:)", "", label, flags=re.IGNORECASE).rstrip("/")
    if shown.lower() == bare.lower():
        runs.append((label, first[1], first[2], first[3]))
        return
    runs.append(("[%s](%s)" % (label.replace("[", "(").replace("]", ")"), target), first[1], first[2], first[3]))


def _rich(runs: List[Tuple[str, bool, bool, Optional[float]]], whole_bold: bool, whole_italic: bool) -> str:
    """The text with ** and * around its bold and italic runs (formatting of the whole line is
    a style, not markers)."""
    out = []
    for text, bold, italic, _ in runs:
        if not text.strip() or text == "\t":
            out.append(text)
            continue
        lead = text[: len(text) - len(text.lstrip())]
        trail = text[len(text.rstrip()):]
        core = text.strip()
        if italic and not whole_italic:
            core = "*%s*" % core
        if bold and not whole_bold:
            core = "**%s**" % core
        out.append(lead + core + trail)
    return "".join(out).replace("****", "")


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
    seen_texts = set()
    for hpart in headers:
        before = len(reader.lines.items)
        reader.container(hpart.element, hpart, "header")
        _drop_repeats(reader.lines, before, seen_texts)
    reader.container(document.element.body, part, "body")
    for fpart in footers:
        before = len(reader.lines.items)
        reader.container(fpart.element, fpart, "footer")
        _drop_repeats(reader.lines, before, seen_texts)
    return {"file_type": "docx", "pages": 1, "lines": reader.lines.items, "photo": _docx_photo(document, headers)}


def _drop_repeats(lines: _Lines, start: int, seen: set) -> None:
    """A header or footer repeated in each section (the same text) is kept once."""
    added = lines.items[start:]
    key = tuple(line["text"] for line in added)
    del lines.items[start:]
    if not key or key in seen:
        return
    seen.add(key)
    for line in added:
        line["n"] = len(lines.items) + 1
        lines.items.append(line)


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


def _pdf(data: bytes) -> Dict[str, Any]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data), strict=False)
    if reader.is_encrypted:
        try:
            ok = reader.decrypt("")
        except Exception:
            ok = 0
        if not ok:
            raise ImportError("import_encrypted", "This PDF is protected by a password. Remove the protection or import a Word file.")
    count = len(reader.pages)
    if count > MAX_PAGES:
        raise ImportError("import_too_long", "This PDF has %d pages; at most %d can be imported." % (count, MAX_PAGES))
    lines = _Lines()
    letters = 0
    for number, page in enumerate(reader.pages, start=1):
        pieces = _pdf_pieces(page)
        try:
            text = page.extract_text(extraction_mode="layout", layout_mode_space_vertically=False)
        except Exception:
            text = page.extract_text() or ""
        for row in _reading_order(text or ""):
            letters += sum(1 for c in row if c.isalnum())
            size, bold = _style_of(row, pieces)
            lines.add(row, page=number, size=size, bold=bold, source="body")
    if letters < MIN_TEXT:
        raise ImportError("import_no_text", NO_TEXT)
    return {"file_type": "pdf", "pages": count, "lines": lines.items, "photo": None}


def _pdf_pieces(page: Any) -> List[List[Any]]:
    """[text, size in points, bold, used] for each piece of text the page draws."""
    found: List[List[Any]] = []

    def visit(text: str, cm: Any, tm: Any, font: Any, size: Any) -> None:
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
    except Exception:
        return []
    return found


def _style_of(row: str, pieces: List[List[Any]]) -> Tuple[Optional[float], bool]:
    """The largest size of the pieces that make the row, and whether they are all bold: a piece
    equal to a cell is taken first (each piece once), else a piece inside the row."""
    matched = []
    for cell in (c.strip() for c in row.split("\t")):
        flat = " ".join(cell.split())
        hit = next((p for p in pieces if not p[3] and p[0] == flat), None)
        if hit is None:
            hit = next((p for p in pieces if not p[3] and len(p[0]) >= 3 and p[0] in flat), None)
        if hit is not None:
            hit[3] = True
            matched.append(hit)
    if not matched:
        return None, False
    return max(p[1] for p in matched), all(p[2] for p in matched)


_DATE_CELL = re.compile(r"(?:19|20)\d\d|\b(?:present|today|now|aujourd|actuel|en cours)", re.IGNORECASE)


def _reading_order(text: str) -> List[str]:
    """Layout text (columns kept as spaces) to lines in reading order: a page in two columns
    (a gutter at the same place on most of its lines) gives its left column, then its right.
    Cells on one line of one column are kept apart by a tab ("Title<tab>2019 - 2021")."""
    rows = [r.rstrip() for r in text.split("\n")]
    rows = [r for r in rows if r.strip()]
    if not rows:
        return []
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
        return ["\t".join(p for _, p in parts) for parts in cells]
    left, right = [], []
    for parts in cells:
        lpart = [p for at, p in parts if at < gutter]
        rpart = [p for at, p in parts if at >= gutter]
        if lpart:
            left.append("\t".join(lpart))
        if rpart:
            right.append("\t".join(rpart))
    return left + right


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


def _pages(path: Path) -> Dict[str, Any]:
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
    result = _pdf(data)
    result["file_type"] = "pages"
    return result
