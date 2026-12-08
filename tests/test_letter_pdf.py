"""The demo cover letter printed as the PDF export prints it (print.html, the same page and CSS
the app's hidden export window loads) fits on one page, in every template and both languages.

Printed by headless Chrome against bridge.js's mock (no data folder is touched); the app itself
prints with WebKit, so this checks the layout, not WebKit's own PDF writer."""
from __future__ import annotations

import pytest
from pypdf import PdfReader

from js_runner import print_page_to_pdf
from tailored.doc_templates import TEMPLATES

PAPERS = {"A4": (595.28, 841.89), "Letter": (612, 792)}  # points


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("lang,paper", [("en", "A4"), ("fr", "Letter")])
def test_the_demo_letter_prints_on_one_page(tmp_path, template, lang, paper):
    out = print_page_to_pdf(
        "print.html?kind=letter&template=%s&lang=%s&paper=%s&splash=0" % (template, lang, paper), tmp_path / "letter.pdf"
    )
    reader = PdfReader(str(out))
    assert len(reader.pages) == 1
    box = reader.pages[0].mediabox
    width, height = PAPERS[paper]
    assert float(box.width) == pytest.approx(width, abs=1)
    assert float(box.height) == pytest.approx(height, abs=1)
    text = reader.pages[0].extract_text()
    assert "Durand" in text
    greeting = "Madame" if lang == "fr" else "Dear Ms Example"
    assert greeting in text
    assert ("Nordvik" in text) and ("Camille" in text)
