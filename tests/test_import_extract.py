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


# ---------------------------------------------------------------------------
# Fix round 1: text that was dropped, changed or doubled; the independent cross-check


def test_no_break_hyphen_soft_hyphen_symbol_tab_and_break(tmp_path):
    result = X.extract(F.special_characters_docx(tmp_path / "s.docx"))
    assert texts(result) == ["Jean‑Pierre Martin", "Phone 06 xy", "Left\tRight", "Below"]
    assert {"code": "symbols", "count": 1} in result["warnings"]
    assert result["source_check"]["ok"] is True


def test_a_row_inside_a_content_control_and_a_cell_inside_custom_xml_are_read(tmp_path):
    result = X.extract(F.row_content_control_docx(tmp_path / "r.docx"))
    assert texts(result) == ["Camille Durand", "Experience", "Analyst at Acme 2019 - 2021", "Education",
                             "Master of Science Lyon 2018"]
    assert result["source_check"]["ok"] is True


def test_moved_and_deleted_text_is_read_once(tmp_path):
    result = X.extract(F.moved_text_docx(tmp_path / "m.docx"))
    assert texts(result) == ["Camille Durand", "Body text here", "Oldplace Added"]
    assert result["source_check"]["ok"] is True


def test_footnotes_and_endnotes_are_their_own_lines_and_alt_chunks_warn(tmp_path):
    result = X.extract(F.notes_docx(tmp_path / "n.docx"))
    notes = [(line["text"], line["source"]) for line in result["lines"] if line["source"] in ("footnote", "endnote")]
    assert notes == [("Footnote about Acme figures", "footnote"), ("Endnote with sources", "endnote")]
    codes = {w["code"]: w["count"] for w in result["warnings"]}
    assert codes == {"alt_chunk": 1, "embedded_object": 1, "notes": 2}
    assert result["source_check"]["ok"] is True


def test_the_cross_check_is_independent_of_the_reader(tmp_path, monkeypatch):
    """A line the reader loses is reported by the cross-check, which walks the XML itself."""
    original = X._Docx.add_runs

    def lose_education(self, runs, **style):
        if "Education" in "".join(r[0] for r in runs):
            return None
        return original(self, runs, **style)

    monkeypatch.setattr(X._Docx, "add_runs", lose_education)
    result = X.extract(F.row_content_control_docx(tmp_path / "r.docx"))
    check = result["source_check"]
    assert check["ok"] is False and check["missing"] == ["Education"] and check["missing_count"] == 1


def test_literal_marks_are_kept_exactly_as_written(tmp_path):
    result = X.extract(F.literal_marks_docx(tmp_path / "l.docx"))
    lines = {line["text"]: line for line in result["lines"]}
    for text in ("Rated 5* hotel * best * service", "Rating ****", "a *bold*",
                 "Notes [draft] see [x](javascript:alert(1))", "My [best] site"):
        assert text in lines, text
        assert not lines[text].get("rich"), text  # no marker added: imported as written
    assert {"code": "links_as_text", "count": 1} in result["warnings"]
    assert result["source_check"]["ok"] is True


def test_pdf_repeated_page_header_and_footer_are_kept_once(tmp_path):
    result = X.extract(F.repeated_header_pdf(tmp_path / "h.pdf", pages=4))
    all_texts = texts(result)
    assert all_texts.count("Camille Durand - Resume") == 1
    assert len([t for t in all_texts if t.startswith("Page ")]) == 1
    assert {"code": "repeated_lines", "count": 6} in result["warnings"]
    assert result["source_check"] == {"kind": "pdf", "ok": None}


def test_pdf_two_columns_are_marked_and_warned(tmp_path):
    result = X.extract(F.resume_pdf_two_columns(tmp_path / "c.pdf"))
    assert {line.get("column") for line in result["lines"]} == {1, 2}
    assert any(w["code"] == "columns" for w in result["warnings"])


def test_pdf_reading_stops_when_cancelled_or_too_long(tmp_path):
    path = F.long_pdf(tmp_path / "l.pdf", 5)
    with pytest.raises(X.ImportError) as exc:
        X.extract(path, stop=lambda: True)
    assert exc.value.code == "import_cancelled"
    with pytest.raises(X.ImportError) as exc:
        X._pdf(path.read_bytes(), seconds=0.0)
    assert exc.value.code == "import_timeout"


# ---------------------------------------------------------------------------
# Fix round 2: PDF limits inside a page; reader and cross-check agree


def test_a_page_of_too_many_text_pieces_is_refused_at_once(tmp_path):
    import time

    path = F.many_pieces_pdf(tmp_path / "h.pdf", 60000)
    start = time.monotonic()
    with pytest.raises(X.ImportError) as exc:
        X.extract(path)
    assert exc.value.code == "import_too_long"
    assert time.monotonic() - start < 2.0


def test_a_page_just_under_the_cap_is_read_quickly(tmp_path):
    import time

    path = F.many_pieces_pdf(tmp_path / "u.pdf", X.MAX_TEXT_OPS - 100)
    start = time.monotonic()
    result = X.extract(path)
    assert result["lines"]
    assert time.monotonic() - start < 4.0  # about 1.2 s on the development Mac


def test_cancel_and_the_deadline_act_inside_a_page(tmp_path):
    import time

    data = F.many_pieces_pdf(tmp_path / "u.pdf", X.MAX_TEXT_OPS - 100).read_bytes()
    start = time.monotonic()
    with pytest.raises(X.ImportError) as exc:
        X._pdf(data, stop=lambda: time.monotonic() - start > 0.2)
    assert exc.value.code == "import_cancelled"
    assert time.monotonic() - start < 1.2
    start = time.monotonic()
    with pytest.raises(X.ImportError) as exc:
        X._pdf(data, seconds=0.2)
    assert exc.value.code == "import_timeout"
    assert time.monotonic() - start < 1.2


@pytest.mark.parametrize("layout_fails", [False, True])
@pytest.mark.parametrize("cancel", [False, True])
def test_pdf_checks_stop_after_layout_before_fallback_or_empty_page(tmp_path, monkeypatch, layout_fails, cancel):
    from pypdf import PageObject

    data = F.long_pdf(tmp_path / "layout.pdf", 1).read_bytes()
    passes = []
    tick = 0.0

    def extract_text(self, *, extraction_mode="plain", visitor_text=None, **kwargs):
        nonlocal tick
        if visitor_text is not None:
            passes.append("styles")
        elif extraction_mode == "layout":
            passes.append("layout")
            tick = 2.0
            if layout_fails:
                raise ValueError("layout unavailable")
        else:
            passes.append("fallback")
        return ""

    monkeypatch.setattr(PageObject, "extract_text", extract_text)
    monkeypatch.setattr(X.time, "monotonic", lambda: tick)
    with pytest.raises(X.ImportError) as exc:
        X._pdf(data, stop=lambda: cancel and tick > 0, seconds=1.0)
    assert exc.value.code == ("import_cancelled" if cancel else "import_timeout")
    assert passes == ["styles", "layout"]


def test_styles_are_found_by_lookup_not_by_scanning():
    pieces = [["Jordan Blake", 24.0, True, False], ["Export Sales Manager", 13.0, False, False],
              ["Leeds", 10.0, False, False]]
    index = X._PieceIndex(pieces)
    assert index.style_of("Jordan Blake") == (24.0, True)
    assert index.style_of("Export Sales Manager\tLeeds") == (13.0, False)
    assert index.style_of("Nothing here") == (None, False)


def test_a_repeated_header_with_a_line_break_is_read_once_and_checks_clean(tmp_path):
    result = X.extract(F.same_header_twice_docx(tmp_path / "h.docx"))
    assert [line["text"] for line in result["lines"] if line["source"] == "header"] == ["Camille Durand Paris"]
    assert result["source_check"]["ok"] is True, result["source_check"]


def test_choice_ruby_equations_and_hidden_text(tmp_path):
    result = X.extract(F.special_content_docx(tmp_path / "s.docx"))
    assert texts(result) == ["Camille Durand", "Chosen words", "Run inside", "Tokyo", "Score x+y=2", "Visible"]
    assert {w["code"]: w["count"] for w in result["warnings"]} == {"equations": 1, "hidden": 1}
    assert result["source_check"]["ok"] is True, result["source_check"]


# ---------------------------------------------------------------------------
# Fix round 3: unpacked content and forms are bounded; hidden through styles


def test_a_page_that_unpacks_to_too_much_drawing_is_refused_at_once(tmp_path):
    import time

    path = F.drawing_bomb_pdf(tmp_path / "b.pdf", 20)
    assert path.stat().st_size < 64 * 1024  # a small file
    start = time.monotonic()
    with pytest.raises(X.ImportError) as exc:
        X._pdf(path.read_bytes(), seconds=1.0)
    assert exc.value.code == "import_too_long"
    assert time.monotonic() - start < 1.5


def _inline_image():
    size = 2048
    # Raw gray samples include bytes that resemble PDF operators, including EI and Tj.
    samples = (b" EI Tj " * (size * size // 7 + 1))[:size * size]
    return b"q\nBI /W %d /H %d /CS /G /BPC 8 ID\n" % (size, size) + samples + b"\nEI\nQ\n"


@pytest.mark.parametrize("in_form", [False, True])
def test_large_inline_image_does_not_count_as_page_drawing(tmp_path, in_form):
    image = _inline_image()
    if in_form:
        path = F.raw_page_pdf(tmp_path / "i.pdf", F._SOME_TEXT + b"/Fm1 Do\n", {"Fm1": image})
    else:
        path = F.raw_page_pdf(tmp_path / "i.pdf", image + F._SOME_TEXT)
    assert texts(X.extract(path))[0] == "Camille Durand line 0"


def test_repeated_inline_images_still_count_toward_the_overall_stream_cap(tmp_path, monkeypatch):
    image = _inline_image()
    monkeypatch.setattr(X, "MAX_PAGE_STREAM_BYTES", len(image) * 2)
    path = F.raw_page_pdf(tmp_path / "i.pdf", F._SOME_TEXT + b"/Fm1 Do\n" * 3, {"Fm1": image})
    with pytest.raises(X.ImportError, match="too much drawing") as exc:
        X.extract(path)
    assert exc.value.code == "import_too_long"


@pytest.mark.parametrize("bait", [
    b"BT (BI /X) Tj ET\n",
    b"q\nBI /W 4 /H 4 /CS /G /BPC 8 ID\n" + b"x" * 16 + b"\nEI\nQ\n",
    b"BT (\nBI /W 2000 /H 3000 /CS /G /BPC 8 ID\n",
])
def test_oversize_drawing_with_inline_image_tokens_never_reaches_pypdf(tmp_path, monkeypatch, bait):
    from pypdf.generic import ContentStream

    content = F._SOME_TEXT + bait + b"0 0 m 1 1 l S\n" * 580000
    if bait.startswith(b"BT (\n"):
        end = len(F._SOME_TEXT) + len(bait) + 6000000
        content = content[:end] + b"\nEI\n" + content[end:] + b") Tj ET\n"
    path = F.raw_page_pdf(tmp_path / "drawing.pdf", content)

    def unexpected_parse(*args, **kwargs):
        pytest.fail("oversize drawing reached pypdf's content parser")

    monkeypatch.setattr(ContentStream, "_parse_content_stream", unexpected_parse)
    with pytest.raises(X.ImportError, match="too much drawing"):
        X.extract(path, stop=lambda: False)


def test_a_large_inline_image_with_unknown_encoding_counts_as_drawing(tmp_path):
    drawing = b"0 0 m 1 1 l S\n" * 65000
    image = b"q\nBI /CS /G /BPC 8 /F /Foo ID\n" + b"x" * (7 * 1024 * 1024) + b"\nEI\nQ\n"
    path = F.raw_page_pdf(tmp_path / "image.pdf", F._SOME_TEXT + drawing + image)
    with pytest.raises(X.ImportError, match="too much drawing"):
        X.extract(path)


def test_pdf_can_cancel_before_parsing_inline_images(tmp_path, monkeypatch):
    from pypdf.generic import ContentStream

    path = F.raw_page_pdf(tmp_path / "image.pdf", F._SOME_TEXT + _inline_image())
    checks = iter([False, False, True])

    def unexpected_parse(*args, **kwargs):
        pytest.fail("cancel was checked after starting the content parser")

    monkeypatch.setattr(ContentStream, "_parse_content_stream", unexpected_parse)
    with pytest.raises(X.ImportError) as exc:
        X.extract(path, stop=lambda: next(checks, True))
    assert exc.value.code == "import_cancelled"


def test_a_page_just_under_the_content_cap_stops_about_on_time(tmp_path):
    import time

    data = F.drawing_bomb_pdf(tmp_path / "b.pdf", 0.95).read_bytes()
    start = time.monotonic()
    with pytest.raises(X.ImportError) as exc:
        X._pdf(data, seconds=0.3)
    assert exc.value.code == "import_timeout"
    assert time.monotonic() - start < 3.0  # about 1.3 s here: one pypdf pass past the deadline


def test_text_drawn_through_forms_counts_toward_the_cap(tmp_path):
    ok = X.extract(F.form_text_pdf(tmp_path / "ok.pdf", 100, 100))  # 10,000 pieces through a form
    assert ok["lines"]
    for per, draws in ((100, 200), (5000, 10)):  # 20,000 and 50,000 pieces
        with pytest.raises(X.ImportError) as exc:
            X.extract(F.form_text_pdf(tmp_path / "f.pdf", per, draws))
        assert exc.value.code == "import_too_long"


def test_text_hidden_through_a_style_is_left_out_and_checks_clean(tmp_path):
    result = X.extract(F.styled_hidden_docx(tmp_path / "h.docx"))
    assert texts(result) == ["Camille Durand", "Shown", "but this", "EXPERIENCE"]
    assert {w["code"]: w["count"] for w in result["warnings"]} == {"hidden": 3}
    assert result["source_check"]["ok"] is True, result["source_check"]


@pytest.mark.parametrize("bait", [b"()", b"BI ", b"BI " + b"/W 1 " * 800 + b"\n", b"%\n"],
                         ids=["strings", "BI", "long-headers", "comments"])
def test_oversize_inline_estimator_input_is_rejected_before_cancel_window(tmp_path, bait):
    import time

    stream = F._SOME_TEXT + b"BI " + bait * (int(7.9 * 1024 * 1024) // len(bait))
    path = F.raw_page_pdf(tmp_path / "oversize.pdf", stream)
    start = time.monotonic()
    with pytest.raises(X.ImportError) as exc:
        X.extract(path, stop=lambda: time.monotonic() - start > 0.3)
    assert exc.value.code in {"import_too_long", "import_cancelled"}
    assert time.monotonic() - start < 0.6


def test_inline_estimator_stops_when_its_drawing_budget_is_spent(tmp_path):
    import time

    stream = F._SOME_TEXT + b"BI " + b"()" * (3 * X.MAX_PAGE_CONTENT)
    path = F.raw_page_pdf(tmp_path / "too-much-drawing.pdf", stream)
    start = time.monotonic()
    with pytest.raises(X.ImportError, match="too much drawing"):
        X.extract(path)
    assert time.monotonic() - start < 0.6


@pytest.mark.parametrize("in_form", [False, True])
def test_inline_estimator_checks_for_cancel_inside_the_scan(tmp_path, in_form):
    import inspect

    stream = b"BI " + b"()" * (X.MAX_PAGE_CONTENT // 4)
    if in_form:
        path = F.raw_page_pdf(tmp_path / "cancel.pdf", F._SOME_TEXT + b"/Fm1 Do\n", {"Fm1": stream})
    else:
        path = F.raw_page_pdf(tmp_path / "cancel.pdf", F._SOME_TEXT + stream)
    checks = 0

    def cancel_during_scan():
        nonlocal checks
        if any(frame.function == "_estimated_inline_bytes" for frame in inspect.stack()):
            checks += 1
        return checks >= 2

    with pytest.raises(X.ImportError) as exc:
        X.extract(path, stop=cancel_during_scan)
    assert exc.value.code == "import_cancelled"
