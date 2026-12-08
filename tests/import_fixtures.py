"""Files for the import tests, built here: Word files with python-docx and PDFs written by hand.

Invented people only (Jordan Blake, Camille Durand). Each builder writes the file at ``path``
and returns it. The hostile files are built the same way.
"""
from __future__ import annotations

import io
import struct
import zipfile
import zlib
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt


# ---------------------------------------------------------------------------
# small helpers


def png_bytes(width: int = 8, height: int = 8, rgb: Tuple[int, int, int] = (120, 90, 60)) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _para(document, text: str = "", style: Optional[str] = None, bold: bool = False, size: Optional[float] = None,
          align=None):
    p = document.add_paragraph(style=style)
    if text:
        run = p.add_run(text)
        run.bold = bold or None
        if size:
            run.font.size = Pt(size)
    if align is not None:
        p.alignment = align
    return p


def _hyperlink(paragraph, url: str, label: str) -> None:
    rid = paragraph.part.relate_to(url, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink", is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), rid)
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = label
    run.append(text)
    link.append(run)
    paragraph._p.append(link)


def _save(document, path: Path) -> Path:
    document.save(str(path))
    return path


# ---------------------------------------------------------------------------
# Word résumés and letters

RESUME_EN_LINES = [
    "Jordan Blake",
    "Export Sales Manager",
    "jordan.blake@example.com | +44 7700 900123 | Leeds, United Kingdom",
    "Profile",
    "Sales manager with nine years of experience opening export markets for industrial equipment.",
    "Experience",
    "Export Sales Manager, Harbourline Logistics\tJan 2019 – present",
    "Leeds, United Kingdom",
    "Built a network of eleven distributors in Southern Europe.",
    "Grew export revenue from 6.2 to 9.4 million euros.",
    "Area Sales Representative, Calvane Pumps\t2015 - 2018",
    "Managed 40 key accounts in the North of England.",
    "Education",
    "MSc International Business, University of Leeds\t2014 – 2015",
    "Skills",
    "Sales: Negotiation, Salesforce, Forecasting",
    "Tools: Excel, Power BI",
    "Languages",
    "English: native",
    "Spanish: fluent (C1)",
    "Interests",
    "Cycling, photography, chess",
]


def resume_en_docx(path: Path, photo: bool = False) -> Path:
    d = docx.Document()
    _para(d, "Jordan Blake", bold=True, size=24)
    _para(d, "Export Sales Manager", size=13)
    p = _para(d, "jordan.blake@example.com | +44 7700 900123 | Leeds, United Kingdom", size=10)
    if photo:
        d.add_picture(io.BytesIO(png_bytes()))
    d.add_heading("Profile", level=1)
    _para(d, "Sales manager with nine years of experience opening export markets for industrial equipment.")
    d.add_heading("Experience", level=1)
    _para(d, "Export Sales Manager, Harbourline Logistics\tJan 2019 – present", bold=True)
    _para(d, "Leeds, United Kingdom")
    _para(d, "Built a network of eleven distributors in Southern Europe.", style="List Bullet")
    _para(d, "Grew export revenue from 6.2 to 9.4 million euros.", style="List Bullet")
    _para(d, "Area Sales Representative, Calvane Pumps\t2015 - 2018", bold=True)
    _para(d, "Managed 40 key accounts in the North of England.", style="List Bullet")
    d.add_heading("Education", level=1)
    _para(d, "MSc International Business, University of Leeds\t2014 – 2015", bold=True)
    d.add_heading("Skills", level=1)
    _para(d, "Sales: Negotiation, Salesforce, Forecasting")
    _para(d, "Tools: Excel, Power BI")
    d.add_heading("Languages", level=1)
    _para(d, "English: native")
    _para(d, "Spanish: fluent (C1)")
    d.add_heading("Interests", level=1)
    _para(d, "Cycling, photography, chess")
    del p
    return _save(d, path)


def resume_fr_two_columns_docx(path: Path) -> Path:
    """A one-row table: the left cell is a side column, the right one the main column."""
    d = docx.Document()
    table = d.add_table(rows=1, cols=2)
    left, right = table.rows[0].cells
    left.paragraphs[0].add_run("Contact").bold = True
    for text in ("camille.durand@example.fr", "06 12 34 56 78", "Lyon"):
        left.add_paragraph(text)
    left.add_paragraph().add_run("Compétences").bold = True
    for text in ("Négociation", "Gestion de distributeurs", "Salesforce"):
        left.add_paragraph(text, style="List Bullet")
    left.add_paragraph().add_run("Langues").bold = True
    left.add_paragraph("Anglais : courant (C1)")
    left.add_paragraph("Espagnol : intermédiaire (B1)")
    name = right.paragraphs[0].add_run("Camille Durand")
    name.bold = True
    name.font.size = Pt(26)
    right.add_paragraph("Responsable export")
    right.add_paragraph().add_run("Expérience professionnelle").bold = True
    right.add_paragraph().add_run("Responsable export, Maison Verlaine\tdepuis 09/2020").bold = True
    right.add_paragraph("Ouverture de douze marchés en Europe du Sud.", style="List Bullet")
    right.add_paragraph("Chiffre d'affaires export passé de 3 à 5 millions d'euros.", style="List Bullet")
    right.add_paragraph().add_run("Chargée d'affaires, Atelier Brunel\t03/2018 – 06/2020").bold = True
    right.add_paragraph("Suivi de 60 clients industriels.", style="List Bullet")
    right.add_paragraph().add_run("Formation").bold = True
    right.add_paragraph().add_run("Master Commerce international, Université Lyon 3\t2016 - 2018").bold = True
    right.add_paragraph().add_run("Centres d'intérêt").bold = True
    right.add_paragraph("Randonnée, photographie")
    return _save(d, path)


def resume_header_footer_docx(path: Path) -> Path:
    d = docx.Document()
    section = d.sections[0]
    section.header.paragraphs[0].text = "Jordan Blake"
    hp = section.header.add_paragraph("jordan.blake@example.com · +44 7700 900123")
    _hyperlink(hp, "https://www.linkedin.com/in/jordan-blake-example", "LinkedIn")
    section.footer.paragraphs[0].text = "References available on request"
    d.add_heading("Experience", level=1)
    _para(d, "Key Account Manager, Nordvik Pumps\t2020 – 2024", bold=True)
    _para(d, "Signed framework agreements with three water utilities.", style="List Bullet")
    d.add_heading("Education", level=1)
    _para(d, "BA Business Studies, Leeds Beckett University\t2012 – 2015", bold=True)
    return _save(d, path)


LETTER_FR_PARAGRAPHS = [
    "Responsable export depuis cinq ans chez Maison Verlaine, j'ai ouvert douze marchés en Europe du Sud et "
    "construit un réseau de distributeurs fidèles.",
    "Votre annonce pour le poste de responsable export Espagne et Italie a retenu toute mon attention : "
    "votre gamme de pompes industrielles correspond à ce que je vends depuis 2018.",
    "Je serais heureuse de vous présenter mes résultats lors d'un entretien.",
]


def letter_fr_docx(path: Path) -> Path:
    d = docx.Document()
    for text in ("Camille Durand", "12 rue des Lilas, 69003 Lyon", "camille.durand@example.fr", "06 12 34 56 78"):
        _para(d, text)
    for text in ("Calvane Pompes", "Service des ressources humaines", "8 avenue Jean Jaurès", "69007 Lyon"):
        _para(d, text, align=WD_ALIGN_PARAGRAPH.RIGHT)
    _para(d, "Lyon, le 8 décembre 2026", align=WD_ALIGN_PARAGRAPH.RIGHT)
    _para(d, "Objet : candidature au poste de responsable export", bold=True)
    _para(d, "Madame, Monsieur,")
    for text in LETTER_FR_PARAGRAPHS:
        _para(d, text)
    _para(d, "Je vous prie d'agréer, Madame, Monsieur, l'expression de mes salutations distinguées.")
    _para(d, "Camille Durand")
    return _save(d, path)


def letter_en_docx(path: Path) -> Path:
    d = docx.Document()
    for text in ("Jordan Blake", "jordan.blake@example.com", "+44 7700 900123"):
        _para(d, text)
    _para(d, "8 December 2026")
    for text in ("Hiring Manager", "Nordvik Pumps", "Leeds"):
        _para(d, text)
    _para(d, "Re: Export Sales Manager, Southern Europe", bold=True)
    _para(d, "Dear Hiring Manager,")
    _para(d, "I am writing to apply for the Export Sales Manager role advertised on your website.")
    _para(d, "At Harbourline Logistics I built a network of eleven distributors and grew export revenue by half.")
    _para(d, "I would welcome the chance to discuss how I could help Nordvik Pumps grow in Spain and Italy.")
    _para(d, "Yours sincerely,")
    _para(d, "Jordan Blake")
    return _save(d, path)


# ---------------------------------------------------------------------------
# PDF, written by hand (pypdf cannot draw text)

Item = Tuple[float, float, float, str, bool]  # x, y (from the bottom), size, text, bold


def _pdf_string(text: str) -> bytes:
    raw = text.encode("cp1252", "replace")
    return b"(" + raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b")"


def write_text_pdf(path: Path, pages: Sequence[Sequence[Item]], encrypt: Optional[str] = None) -> Path:
    """A PDF with Helvetica text placed where each item says (one list of items per page)."""
    objects: List[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog = add(b"")  # filled in below
    pages_id = add(b"")
    regular = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    bold = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    kids = []
    for items in pages:
        stream = b"".join(
            b"BT /%s %s Tf %s %s Td %s Tj ET\n" % (b"F2" if is_bold else b"F1", str(size).encode(), str(x).encode(),
                                                    str(y).encode(), _pdf_string(text))
            for x, y, size, text, is_bold in items
        )
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        page = add(
            b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 595 842] /Contents %d 0 R "
            b"/Resources << /Font << /F1 %d 0 R /F2 %d 0 R >> >> >>" % (pages_id, content, regular, bold)
        )
        kids.append(page)
    objects[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id
    objects[pages_id - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (
        b" ".join(b"%d 0 R" % k for k in kids), len(kids))
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    path.write_bytes(out)
    if encrypt:
        from pypdf import PdfReader, PdfWriter

        writer = PdfWriter(clone_from=PdfReader(str(path)))
        writer.encrypt(encrypt)
        with open(str(path), "wb") as handle:
            writer.write(handle)
    return path


def _column(x: float, top: float, rows: Sequence[Tuple[str, float, bool]], gap: float = 16) -> List[Item]:
    items, y = [], top
    for text, size, is_bold in rows:
        items.append((x, y, size, text, is_bold))
        y -= gap if size < 16 else gap + 10
    return items


RESUME_PDF_ROWS = [
    ("Jordan Blake", 24, True),
    ("Export Sales Manager", 13, False),
    ("jordan.blake@example.com | +44 7700 900123 | Leeds", 10, False),
    ("EXPERIENCE", 13, True),
    ("Export Sales Manager, Harbourline Logistics", 11, True),
    ("Jan 2019 - present", 10, False),
    ("- Built a network of eleven distributors in Southern Europe and the Middle", 10, False),
    ("East, with a yearly review of each one.", 10, False),
    ("- Grew export revenue from 6.2 to 9.4 million euros.", 10, False),
    ("EDUCATION", 13, True),
    ("MSc International Business, University of Leeds", 11, True),
    ("2014 - 2015", 10, False),
    ("SKILLS", 13, True),
    ("Negotiation, Salesforce, Forecasting", 10, False),
]


def resume_pdf(path: Path) -> Path:
    return write_text_pdf(path, [_column(56, 780, RESUME_PDF_ROWS)])


def resume_pdf_two_columns(path: Path) -> Path:
    left = [
        ("CONTACT", 12, True), ("camille.durand@example.fr", 9, False), ("06 12 34 56 78", 9, False),
        ("Lyon", 9, False), ("COMPÉTENCES", 12, True), ("Négociation", 9, False), ("Salesforce", 9, False),
        ("LANGUES", 12, True), ("Anglais : courant", 9, False), ("Espagnol : B1", 9, False),
    ]
    right = [
        ("Camille Durand", 24, True), ("Responsable export", 12, False), ("EXPÉRIENCE", 12, True),
        ("Responsable export, Maison Verlaine", 10, True), ("depuis 09/2020", 9, False),
        ("- Ouverture de douze marchés en Europe du Sud.", 9, False),
        ("- Suivi de 60 clients industriels.", 9, False), ("FORMATION", 12, True),
        ("Master Commerce international, Université Lyon 3", 10, True), ("2016 - 2018", 9, False),
    ]
    return write_text_pdf(path, [_column(40, 790, left, gap=18) + _column(230, 790, right, gap=18)])


def blank_pdf(path: Path, pages: int = 1) -> Path:
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    with open(str(path), "wb") as handle:
        writer.write(handle)
    return path


def long_pdf(path: Path, pages: int) -> Path:
    return write_text_pdf(path, [[(56, 780, 11, "Page %d of a long document" % (i + 1), False)] for i in range(pages)])


# ---------------------------------------------------------------------------
# Pages packages (a zip), with or without the preview PDF


def pages_file(path: Path, preview_pdf: Optional[Path] = None) -> Path:
    with zipfile.ZipFile(str(path), "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Index/Document.iwa", b"\x00\x01binary")
        archive.writestr("preview.jpg", b"\xff\xd8\xff\xe0jpeg")
        if preview_pdf is not None:
            archive.writestr("QuickLook/Preview.pdf", preview_pdf.read_bytes())
    return path


# ---------------------------------------------------------------------------
# Hostile Word files


def _rewrite_zip(source: Path, target: Path, extra: Sequence[Tuple[str, bytes]] = (), replace=None) -> Path:
    with zipfile.ZipFile(str(source)) as old, zipfile.ZipFile(str(target), "w", zipfile.ZIP_DEFLATED) as new:
        for info in old.infolist():
            data = old.read(info.filename)
            if replace and info.filename in replace:
                data = replace[info.filename](data)
            new.writestr(info.filename, data)
        for name, data in extra:
            new.writestr(name, data)
    return target


def zip_bomb_docx(tmp: Path) -> Path:
    """A real Word file plus a member that unpacks to 81 MB of zeros (a few kB packed)."""
    base = resume_en_docx(tmp / "base-bomb.docx")
    return _rewrite_zip(base, tmp / "bomb.docx", extra=[("word/media/filler.bin", b"\x00" * (81 * 1024 * 1024))])


def macro_docx(tmp: Path) -> Path:
    base = resume_en_docx(tmp / "base-macro.docx")

    def types(data: bytes) -> bytes:
        return data.replace(
            b"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
            b"application/vnd.ms-word.document.macroEnabled.main+xml",
        )

    return _rewrite_zip(base, tmp / "macro.docx", extra=[("word/vbaProject.bin", b"VBA macro bytes")],
                        replace={"[Content_Types].xml": types})


def external_rels_docx(path: Path) -> Path:
    """Text plus an image and a template that live outside the file (never to be fetched)."""
    d = docx.Document()
    _para(d, "Jordan Blake", bold=True, size=22)
    p = _para(d, "See my portfolio: ")
    _hyperlink(p, "javascript:alert(1)", "click me")
    _hyperlink(p, "https://example.com/portfolio", "portfolio")
    rid = d.part.relate_to("http://example.invalid/photo.png",
                           "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", is_external=True)
    run = d.add_paragraph().add_run()
    drawing = OxmlElement("w:drawing")
    blip = OxmlElement("a:blip")
    blip.set(qn("r:embed"), rid)
    drawing.append(blip)
    run._r.append(drawing)
    d.part.relate_to("http://example.invalid/template.dotm",
                     "http://schemas.openxmlformats.org/officeDocument/2006/relationships/attachedTemplate",
                     is_external=True)
    return _save(d, path)


def many_paragraphs_docx(path: Path, count: int = 10000) -> Path:
    d = docx.Document()
    body = d.element.body
    sect = body[-1]
    for i in range(count):
        p = OxmlElement("w:p")
        r = OxmlElement("w:r")
        t = OxmlElement("w:t")
        t.text = "Line %d" % i
        r.append(t)
        p.append(r)
        sect.addprevious(p)
    return _save(d, path)


def empty_docx(path: Path) -> Path:
    return _save(docx.Document(), path)


def text_box_docx(path: Path) -> Path:
    """A paragraph whose drawing holds a text box (with its VML fallback copy)."""
    d = docx.Document()
    _para(d, "Jordan Blake", bold=True, size=22)
    p = d.add_paragraph()
    run = p.add_run()
    xml = (
        '<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<mc:Choice Requires="wps"><w:drawing><w:txbxContent><w:p><w:r><w:t>Box text: Leeds</w:t></w:r></w:p>'
        '</w:txbxContent></w:drawing></mc:Choice>'
        '<mc:Fallback><w:pict><w:txbxContent><w:p><w:r><w:t>Box text: Leeds</w:t></w:r></w:p></w:txbxContent>'
        '</w:pict></mc:Fallback></mc:AlternateContent>'
    )
    from lxml import etree

    run._r.append(etree.fromstring(xml))
    _para(d, "Experience")
    return _save(d, path)


# ---------------------------------------------------------------------------
# Fix round 1: the shapes a reviewer found (rebuilt here; invented people only)

W_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
R_NS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def _xml(text: str):
    from docx.oxml import parse_xml

    return parse_xml(text)


def special_characters_docx(path: Path) -> Path:
    """A non-breaking hyphen, a soft hyphen, a symbol-font character, a tab and a line break."""
    d = docx.Document()
    p = d.add_paragraph()
    p._p.append(_xml('<w:r %s><w:t>Jean</w:t><w:noBreakHyphen/><w:t>Pierre Martin</w:t></w:r>' % W_NS))
    p = d.add_paragraph()
    p._p.append(_xml('<w:r %s><w:t>Phone 06</w:t><w:sym w:font="Wingdings" w:char="F028"/><w:t> x</w:t>'
                     '<w:softHyphen/><w:t>y</w:t></w:r>' % W_NS))
    p = d.add_paragraph()
    p._p.append(_xml('<w:r %s><w:t>Left</w:t><w:tab/><w:t>Right</w:t><w:br/><w:t>Below</w:t></w:r>' % W_NS))
    return _save(d, path)


def row_content_control_docx(path: Path) -> Path:
    """A table whose second row sits inside a content control (w:sdt), and a cell inside a
    customXml element."""
    d = docx.Document()
    _para(d, "Camille Durand")
    table = d.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Experience"
    table.cell(0, 1).text = "Analyst at Acme 2019 - 2021"
    table._tbl.append(_xml(
        '<w:sdt %s><w:sdtPr/><w:sdtContent><w:tr><w:tc><w:p><w:r><w:t>Education</w:t></w:r></w:p></w:tc>'
        '<w:customXml w:element="degree"><w:tc><w:p><w:r><w:t>Master of Science Lyon 2018</w:t></w:r></w:p></w:tc>'
        '</w:customXml></w:tr></w:sdtContent></w:sdt>' % W_NS))
    return _save(d, path)


def moved_text_docx(path: Path) -> Path:
    """Tracked changes: text moved away (w:moveFrom) and its new place (w:moveTo), a deletion
    and an insertion."""
    d = docx.Document()
    _para(d, "Camille Durand")
    p = d.add_paragraph()
    p._p.append(_xml('<w:moveFrom %s w:id="1" w:author="x"><w:r><w:t>Oldplace</w:t></w:r></w:moveFrom>' % W_NS))
    p._p.append(_xml('<w:r %s><w:t>Body text here</w:t></w:r>' % W_NS))
    p = d.add_paragraph()
    p._p.append(_xml('<w:moveTo %s w:id="2" w:author="x"><w:r><w:t>Oldplace</w:t></w:r></w:moveTo>' % W_NS))
    p._p.append(_xml('<w:del %s w:id="3" w:author="x"><w:r><w:delText>Gone</w:delText></w:r></w:del>' % W_NS))
    p._p.append(_xml('<w:ins %s w:id="4" w:author="x"><w:r><w:t> Added</w:t></w:r></w:ins>' % W_NS))
    return _save(d, path)


def _add_part(document, name: str, content_type: str, reltype: str, blob: bytes, rel_id: Optional[str] = None) -> str:
    from docx.opc.packuri import PackURI
    from docx.opc.part import Part

    part = Part(PackURI(name), content_type, blob, document.part.package)
    return document.part.relate_to(part, reltype)


_NOTES_XML = (
    '<w:{kind}s %s>'
    '<w:{kind} w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:{kind}>'
    '<w:{kind} w:id="1"><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:{kind}>'
    '</w:{kind}s>'
) % W_NS


def notes_docx(path: Path) -> Path:
    """A résumé with a footnote and an endnote, an altChunk (another document embedded) and an
    embedded object."""
    d = docx.Document()
    _para(d, "Camille Durand", bold=True, size=20)
    _para(d, "EXPERIENCE", bold=True)
    _para(d, "Analyst, Acme")
    base = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
    _add_part(d, "/word/footnotes.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml",
              base + "footnotes", _NOTES_XML.replace("{kind}", "footnote").replace("{text}", "Footnote about Acme figures").encode())
    _add_part(d, "/word/endnotes.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.endnotes+xml",
              base + "endnotes", _NOTES_XML.replace("{kind}", "endnote").replace("{text}", "Endnote with sources").encode())
    rid = _add_part(d, "/word/afchunk.html", "text/html", base + "aFChunk",
                    b"<html><body><p>Embedded text the app cannot read</p></body></html>")
    body = d.element.body
    body.insert(len(body) - 1, _xml('<w:altChunk %s %s r:id="%s"/>' % (W_NS, R_NS, rid)))
    p = d.add_paragraph()
    p._p.append(_xml('<w:r %s><w:object/></w:r>' % W_NS))
    return _save(d, path)


def literal_marks_docx(path: Path) -> Path:
    """Lines that hold "*", "[" or "]" as text, and a link whose label holds brackets."""
    d = docx.Document()
    _para(d, "Camille Durand")
    _para(d, "SKILLS")
    _para(d, "Rated 5* hotel * best * service")
    _para(d, "Rating ****")
    p = d.add_paragraph()
    p.add_run("a ")
    p.add_run("*bold*").bold = True
    _para(d, "Notes [draft] see [x](javascript:alert(1))")
    p = d.add_paragraph()
    _hyperlink(p, "https://example.com/p", "My [best] site")
    return _save(d, path)


def contacts_docx(path: Path) -> Path:
    """Contact details everywhere: header lines, a link, a body line with a web address and a
    phone, a link label, and an address after a colon."""
    d = docx.Document()
    _para(d, "Camille Durand")
    _para(d, "Data Analyst")
    _para(d, "camille.durand@example.com | +33 6 12 34 56 78")
    _para(d, "12 rue des Lilas, 75011 Paris")
    _hyperlink(d.add_paragraph(), "https://www.linkedin.com/in/camille-durand-123", "LinkedIn")
    _para(d, "EXPERIENCE")
    _para(d, "Analyst, Acme\t2019 - 2021")
    _para(d, "Built dashboards; see https://github.com/cdurand42/dash and call 06 98 76 54 32")
    _hyperlink(d.add_paragraph(), "https://cdurand.example.org/portfolio", "Portfolio")
    _para(d, "Personal address for mail: 4 Chemin du Moulin 69002 Lyon")
    _para(d, "Portfolio at cdurand.dev and camille-durand.fr/work, built with Node.js and ASP.NET")
    return _save(d, path)


def repeated_header_pdf(path: Path, pages: int = 4) -> Path:
    """Pages that each start with the same header and end with "Page n / N"."""
    out = []
    for n in range(1, pages + 1):
        rows = [("Camille Durand - Resume", 9, False)] + [
            ("Delivered project %d with measurable results" % (n * 10 + i), 10, False) for i in range(5)
        ] + [("Page %d / %d" % (n, pages), 9, False)]
        out.append(_column(56, 800, rows))
    return write_text_pdf(path, out)


def hyphenated_pdf(path: Path) -> Path:
    rows = [
        ("Camille Durand", 22, True),
        ("SUMMARY", 13, True),
        ("I led the manage-", 10, False),
        ("ment of a team of analysts and a well-", 10, False),
        ("Known data platform for the sales teams.", 10, False),
    ]
    return write_text_pdf(path, [_column(56, 780, rows)])


# ---------------------------------------------------------------------------
# Fix round 2

MC_NS = 'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"'
M_NS = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'


def same_header_twice_docx(path: Path) -> Path:
    """A first-page header and a default header with the same words, one with a line break."""
    d = docx.Document()
    section = d.sections[0]
    section.different_first_page_header_footer = True
    section.header.paragraphs[0].text = "Camille Durand Paris"
    first = section.first_page_header.paragraphs[0]
    first.add_run("Camille Durand")
    first.runs[0].add_break()
    first.add_run("Paris")
    _para(d, "EXPERIENCE")
    _para(d, "Analyst, Acme")
    return _save(d, path)


def special_content_docx(path: Path) -> Path:
    """Text in mc:Choice (paragraph and run level, with a Fallback copy), ruby text, an
    equation and a hidden run."""
    d = docx.Document()
    _para(d, "Camille Durand")
    p = d.add_paragraph()
    p._p.append(_xml(
        '<mc:AlternateContent %s %s><mc:Choice Requires="w14"><w:r><w:t>Chosen words</w:t></w:r></mc:Choice>'
        '<mc:Fallback><w:r><w:t>Fallback words</w:t></w:r></mc:Fallback></mc:AlternateContent>' % (MC_NS, W_NS)))
    p = d.add_paragraph()
    p._p.append(_xml(
        '<w:r %s %s><w:t xml:space="preserve">Run </w:t><mc:AlternateContent><mc:Choice Requires="w14">'
        '<w:t>inside</w:t></mc:Choice><mc:Fallback><w:t>copy</w:t></mc:Fallback></mc:AlternateContent></w:r>'
        % (W_NS, MC_NS)))
    p = d.add_paragraph()
    p._p.append(_xml(
        '<w:r %s><w:ruby><w:rubyPr/><w:rt><w:r><w:t>annotation</w:t></w:r></w:rt>'
        '<w:rubyBase><w:r><w:t>Tokyo</w:t></w:r></w:rubyBase></w:ruby></w:r>' % W_NS))
    p = d.add_paragraph()
    p.add_run("Score ")
    p._p.append(_xml('<m:oMath %s><m:r><m:t>x+y=2</m:t></m:r></m:oMath>' % M_NS))
    p = d.add_paragraph()
    p.add_run("Visible ")
    p._p.append(_xml('<w:r %s><w:rPr><w:vanish/></w:rPr><w:t>secret note</w:t></w:r>' % W_NS))
    return _save(d, path)


def numbers_and_links_docx(path: Path) -> Path:
    """Numbers that are not postcodes, addresses that are, and web addresses in any case."""
    d = docx.Document()
    for text in ["Camille Durand", "Data Analyst", "camille@example.com", "Paris 75011", "EXPERIENCE",
                 "Managed 15000 customers across Europe", "Team of 1200 people in Lyon", "Grew sales by 3500 units",
                 "ISO 9001 audits", "Portfolio: GitHub.com/cdurand42", "See LinkedIn.com/in/camille-d",
                 "Built with Node.js, Vue.js and ASP.NET", "Office: 75011 Paris",
                 "Contact address: 4 Chemin du Moulin 69002 Lyon", "Visited 12 road shows"]:
        _para(d, text)
    return _save(d, path)


def many_pieces_pdf(path: Path, count: int) -> Path:
    """One page drawn with ``count`` one-letter text objects."""
    items = [(20 + (i % 100) * 5.5, 820 - (i // 100) * 1.3, 2, "abcdefghij"[i % 10], False) for i in range(count)]
    return write_text_pdf(path, [items])


# ---------------------------------------------------------------------------
# Fix round 3


def raw_page_pdf(path: Path, content: bytes, forms: Optional[Dict[str, bytes]] = None) -> Path:
    """One page with the given content stream (Flate-compressed) and Form XObjects by name."""
    import zlib

    objects: List[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    def stream(data: bytes, extra: bytes = b"") -> bytes:
        packed = zlib.compress(data, 9)
        return b"<< /Length %d /Filter /FlateDecode %s>>\nstream\n" % (len(packed), extra) + packed + b"\nendstream"

    catalog = add(b"")
    pages_id = add(b"")
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    names = []
    for name, data in (forms or {}).items():
        form = add(stream(data, b"/Type /XObject /Subtype /Form /BBox [0 0 595 842] "
                                b"/Resources << /Font << /F1 %d 0 R >> >> " % font))
        names.append(b"/%s %d 0 R" % (name.encode(), form))
    body = add(stream(content))
    page = add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 595 842] /Contents %d 0 R "
               b"/Resources << /Font << /F1 %d 0 R >> /XObject << %s >> >> >>" % (pages_id, body, font, b" ".join(names)))
    objects[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id
    objects[pages_id - 1] = b"<< /Type /Pages /Kids [%d 0 R] /Count 1 >>" % page
    out = b"%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    path.write_bytes(out)
    return path


_SOME_TEXT = b"".join(b"BT /F1 11 Tf 40 %d Td (Camille Durand line %d) Tj ET\n" % (800 - 14 * i, i) for i in range(40))


def drawing_bomb_pdf(path: Path, megabytes: float) -> Path:
    """A small file whose page unpacks to ``megabytes`` of drawing operators (no text)."""
    line = b"0 0 m 1 1 l S\n"
    return raw_page_pdf(path, _SOME_TEXT + line * int(megabytes * 1024 * 1024 / len(line)))


def form_text_pdf(path: Path, pieces_per_form: int, draws: int) -> Path:
    """A page that draws one form ``draws`` times; the form draws ``pieces_per_form`` text pieces."""
    form = b"".join(b"BT /F1 2 Tf %d %d Td (a) Tj ET\n" % (20 + i % 100 * 5, 800 - i // 100) for i in range(pieces_per_form))
    return raw_page_pdf(path, _SOME_TEXT + b"/Fm1 Do\n" * draws, {"Fm1": form})


def styled_hidden_docx(path: Path) -> Path:
    """Text hidden through a character style (one based on a hidden style too) and through a
    paragraph style; a run of the hidden paragraph that turns hiding off stays visible."""
    from docx.enum.style import WD_STYLE_TYPE

    d = docx.Document()
    secret = d.styles.add_style("Secret", WD_STYLE_TYPE.CHARACTER)
    secret.font.hidden = True
    child = d.styles.add_style("SecretChild", WD_STYLE_TYPE.CHARACTER)
    child.base_style = secret
    para_style = d.styles.add_style("SecretPara", WD_STYLE_TYPE.PARAGRAPH)
    para_style.font.hidden = True
    _para(d, "Camille Durand")
    p = d.add_paragraph()
    p.add_run("Shown ")
    p.add_run("charstyle words").style = "Secret"
    p.add_run(" based words").style = "SecretChild"
    hidden = d.add_paragraph("paragraph style words", style="SecretPara")
    shown = hidden.add_run(" but this")
    shown.font.hidden = False
    _para(d, "EXPERIENCE")
    return _save(d, path)


ZONE_RESUME = [
    "Camille Durand",
    "10000 hours of flight",
    "rue des Lilas, Lyon",
    "Résidence Les Pins, bât. B",
    "CH-1003 Lausanne | camille@example.com",
    "Calle Mayor 5, Madrid",
    "Visit Camille-Durand.fr",
    "EXPERIENCE",
    "Office: 75011 PARIS",
    "F-75011 Paris",
    "L-1234 Luxembourg",
    "San Francisco, CA 94105",
    "Mail stop 94105-1234",
    "1012 AB Amsterdam",
    "Hauptstraße 12, 10115 Berlin",
    "12 Hauptstraße",
    "Managed 15000 customers across Europe",
    "ISO 9001 audits",
    "Top 1000 Paris",
    "Lyon 2024",
    "Budget 5000 EUR",
    "Built with Node.js, Vue.js and ASP.NET",
    "Read Camille-Durand.fr",
]

NO_TITLES = [
    "Camille Durand",
    "camille@example.com | Lyon",
    "Data Analyst",
    "Analyst at Acme",
    "Planned 2500 deliveries",
    "Wrote reports",
    "Led a team",
    "Built dashboards",
    "Managed 15000 customers across Europe",
    "Shipped 12000 parcels to Lyon",
]

ZONE_LETTER = [
    "Camille Durand",
    "Hauptstraße 12",
    "10115 Berlin",
    "Visit Camille-Durand.fr",
    "Acme GmbH",
    "Calle Mayor 5, Madrid",
    "Berlin, 3 March 2026",
    "Dear Ms Blake,",
    "At my last post I served 15000 customers and logged 10000 hours of flight.",
    "My portfolio is at Camille-Durand.fr and I work with Node.js and ASP.NET.",
    "Yours sincerely,",
    "Camille Durand",
]


def lines_docx(path: Path, texts: Sequence[str]) -> Path:
    d = docx.Document()
    for text in texts:
        _para(d, text)
    return _save(d, path)
