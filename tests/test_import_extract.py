"""Reading Word, PDF and Pages files (import_extract.py): text, styles, order, limits, hostile files."""
from __future__ import annotations

import socket
import zipfile

import pytest

import import_fixtures as F
from tailored import import_extract as X


def texts(result):
    return [line["text"] for line in result["lines"]]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Reading a file never opens a connection (external links and images stay unfetched)."""

    def refuse(*args, **kwargs):
        raise AssertionError("network access during import")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


# ---------- Word ----------


def test_docx_resume_lines_styles_and_order(tmp_path):
    result = X.extract(F.resume_en_docx(tmp_path / "cv.docx"))
    assert result["file_type"] == "docx"
    assert texts(result)[0] == "Jordan Blake"
    for text in F.RESUME_EN_LINES:
        assert any(text in t for t in texts(result)), text
    numbers = [line["n"] for line in result["lines"]]
    assert numbers == list(range(1, len(numbers) + 1))
    name = result["lines"][0]
    assert name["bold"] and name["size"] and name["size"] > 14
    assert any(line["list"] for line in result["lines"])
    assert all(line["page"] == 1 for line in result["lines"])


def test_docx_photo_is_offered_when_png_or_jpeg(tmp_path):
    assert X.extract(F.resume_en_docx(tmp_path / "a.docx"))["photo"] is None
    photo = X.extract(F.resume_en_docx(tmp_path / "b.docx", photo=True))["photo"]
    assert photo["mime"] == "image/png" and photo["data"].startswith(b"\x89PNG")


def test_docx_tables_are_read_row_then_cell(tmp_path):
    result = X.extract(F.resume_fr_two_columns_docx(tmp_path / "cv.docx"))
    lines = texts(result)
    assert "Camille Durand" in lines
    assert any(line["source"] == "table" for line in result["lines"])
    assert len(lines) == len(set(lines)) or lines.count("Lyon") <= 1


def test_docx_header_and_footer_are_read(tmp_path):
    result = X.extract(F.resume_header_footer_docx(tmp_path / "cv.docx"))
    sources = {line["source"] for line in result["lines"]}
    assert {"header", "footer"} <= sources
    assert result["lines"][0]["source"] == "header"
    assert result["lines"][-1]["source"] == "footer"
    assert any("linkedin.com/in/jordan-blake-example" in line["text"] for line in result["lines"])


def test_docx_text_box_is_read_once(tmp_path):
    result = X.extract(F.text_box_docx(tmp_path / "box.docx"))
    assert sum("Box text: Leeds" in t for t in texts(result)) == 1


def test_docx_external_relationships_are_never_followed(tmp_path):
    result = X.extract(F.external_rels_docx(tmp_path / "ext.docx"))
    joined = "\n".join(texts(result))
    assert "javascript:" not in joined  # an unsafe link keeps its label only
    assert "click me" in joined
    assert "[portfolio](https://example.com/portfolio)" in joined
    assert result["photo"] is None


def test_docx_with_macros_is_refused(tmp_path):
    with pytest.raises(X.ImportError) as exc:
        X.extract(F.macro_docx(tmp_path))
    assert exc.value.code == "import_macros"


def test_zip_bomb_is_refused(tmp_path):
    with pytest.raises(X.ImportError) as exc:
        X.extract(F.zip_bomb_docx(tmp_path))
    assert exc.value.code in ("too_big", "import_unreadable")


def test_ten_thousand_paragraphs_are_refused_without_crashing(tmp_path):
    with pytest.raises(X.ImportError) as exc:
        X.extract(F.many_paragraphs_docx(tmp_path / "many.docx", 10000))
    assert exc.value.code == "import_too_long"


def test_empty_docx_has_no_text(tmp_path):
    with pytest.raises(X.ImportError) as exc:
        X.extract(F.empty_docx(tmp_path / "empty.docx"))
    assert exc.value.code == "import_no_text"


def test_wrong_extension_or_garbage(tmp_path):
    fake = tmp_path / "fake.docx"
    fake.write_bytes(b"%PDF-1.4 this is not a zip")
    with pytest.raises(X.ImportError) as exc:
        X.extract(fake)
    assert exc.value.code in ("import_unreadable", "bad_type")
    other = tmp_path / "notes.txt"
    other.write_text("hello")
    with pytest.raises(X.ImportError) as exc:
        X.extract(other)
    assert exc.value.code == "bad_type"
    empty = tmp_path / "zero.pdf"
    empty.write_bytes(b"")
    with pytest.raises(X.ImportError) as exc:
        X.extract(empty)
    assert exc.value.code == "empty_file"
    with pytest.raises(X.ImportError) as exc:
        X.extract(tmp_path / "missing.docx")
    assert exc.value.code == "not_found"


def test_a_pdf_named_docx_is_read_by_its_content_or_refused_cleanly(tmp_path):
    pdf = F.resume_pdf(tmp_path / "cv.pdf")
    renamed = tmp_path / "cv.docx"
    renamed.write_bytes(pdf.read_bytes())
    try:
        result = X.extract(renamed)
    except X.ImportError as exc:
        assert exc.code in ("import_unreadable", "bad_type")
    else:
        assert result["file_type"] == "pdf"


# ---------- PDF ----------


def test_pdf_lines_sizes_and_bold(tmp_path):
    result = X.extract(F.resume_pdf(tmp_path / "cv.pdf"))
    assert result["file_type"] == "pdf" and result["pages"] == 1
    lines = result["lines"]
    assert lines[0]["text"] == "Jordan Blake"
    assert lines[0]["size"] and lines[0]["size"] >= 20 and lines[0]["bold"]
    for text, _, _ in F.RESUME_PDF_ROWS:
        assert any(text.strip() in line["text"] or line["text"] in text for line in lines), text


def test_pdf_two_columns_read_left_column_first(tmp_path):
    lines = texts(X.extract(F.resume_pdf_two_columns(tmp_path / "cv.pdf")))
    assert lines.index("COMPÉTENCES") < lines.index("EXPÉRIENCE")
    assert lines.index("LANGUES") < lines.index("EXPÉRIENCE")
    assert not any("COMPÉTENCES" in t and "EXPÉRIENCE" in t for t in lines)


def test_scanned_pdf_is_refused(tmp_path):
    with pytest.raises(X.ImportError) as exc:
        X.extract(F.blank_pdf(tmp_path / "scan.pdf"))
    assert exc.value.code == "import_no_text"


def test_pdf_over_twenty_pages_is_refused(tmp_path):
    with pytest.raises(X.ImportError) as exc:
        X.extract(F.long_pdf(tmp_path / "long.pdf", 21))
    assert exc.value.code == "import_too_long"
    assert X.extract(F.long_pdf(tmp_path / "ok.pdf", 3))["pages"] == 3


def test_encrypted_pdf_with_a_password_is_refused(tmp_path):
    path = F.write_text_pdf(tmp_path / "locked.pdf", [[(72, 700, 12, "Jordan Blake export sales", False)]],
                            encrypt="secret")
    with pytest.raises(X.ImportError) as exc:
        X.extract(path)
    assert exc.value.code in ("import_encrypted", "import_unreadable")


# ---------- Pages ----------


def test_pages_uses_its_preview_pdf(tmp_path):
    preview = F.resume_pdf(tmp_path / "preview.pdf")
    result = X.extract(F.pages_file(tmp_path / "cv.pages", preview))
    assert result["file_type"] == "pages"
    assert texts(result)[0] == "Jordan Blake"


def test_pages_without_preview_gives_the_export_steps(tmp_path):
    with pytest.raises(X.ImportError) as exc:
        X.extract(F.pages_file(tmp_path / "cv.pages"))
    assert exc.value.code == "import_pages_export"
    assert "Export To" in str(exc.value)


def test_pages_stored_zipped_by_the_app_is_read(tmp_path):
    """Kept files store a Pages package as a zip; a zip named .pages reads the same."""
    preview = F.resume_pdf(tmp_path / "preview.pdf")
    path = F.pages_file(tmp_path / "cv.pages", preview)
    assert zipfile.is_zipfile(str(path))
    assert X.extract(path, "pages")["file_type"] == "pages"


# ---------- Text helpers ----------


def test_clean_text_and_long_lines():
    assert X.clean_text("a b​ c\x07") == "a b c"
    parts = X._cut_long("word " * 1000, 100)
    assert all(len(p) <= 100 for p in parts)
    assert " ".join(parts).split() == ("word " * 1000).split()
