"""The demo cover letter printed as the PDF export prints it (print.html, the same page and CSS
the app's hidden export window loads) fits on one A4 page, in both templates and languages.

Printed by headless Chrome against bridge.js's mock (no data folder is touched); the app itself
prints with WebKit, so this checks the layout, not WebKit's own PDF writer."""
from __future__ import annotations

import pytest
from pypdf import PdfReader

from js_runner import print_page_to_pdf

A4 = (595.28, 841.89)  # points


@pytest.mark.parametrize("template", ["classic", "modern"])
@pytest.mark.parametrize("lang", ["en", "fr"])
def test_the_demo_letter_prints_on_one_a4_page(tmp_path, template, lang):
    out = print_page_to_pdf(
        "print.html?kind=letter&template=%s&lang=%s&splash=0" % (template, lang), tmp_path / "letter.pdf"
    )
    reader = PdfReader(str(out))
    assert len(reader.pages) == 1
    box = reader.pages[0].mediabox
    assert abs(float(box.width) - A4[0]) < 1 and abs(float(box.height) - A4[1]) < 1
    text = reader.pages[0].extract_text()
    assert "Durand" in text
    greeting = "Madame" if lang == "fr" else "Dear Ms Example"
    assert greeting in text
    assert ("Nordvik" in text) and ("Camille" in text)
