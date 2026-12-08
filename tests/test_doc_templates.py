"""Built-in choices across the renderer, stored documents, archives and printed résumés."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

import pytest
from pypdf import PdfReader

from js_runner import UI, print_page_to_pdf
from sample_content import sample
from tailored import data_archive, documents, letter_content, pdf_export, profiles
from tailored.doc_templates import TEMPLATES


def test_the_renderer_and_both_languages_list_the_same_built_in_templates():
    source = (UI / "js/doc/templates.js").read_text(encoding="utf-8")
    keys = re.findall(r"^    key: '(\w+)',$", source, re.M)
    assert tuple(keys) == TEMPLATES
    expected = {"doc.template." + key for key in TEMPLATES}
    for lang in ("en", "fr"):
        strings = json.loads((UI / ("i18n/%s.json" % lang)).read_text(encoding="utf-8"))
        assert {key for key in strings if key.startswith("doc.template.")} == expected
        assert all(strings[key] and "—" not in strings[key] for key in expected)


def test_every_template_survives_saves_versions_and_a_profile_archive(conn, tmp_path):
    source = profiles.create(conn, "Source")["id"]
    target = profiles.create(conn, "Target")["id"]
    for kind, content in (("resume", sample()), ("letter", letter_content.new_letter("en"))):
        for template in TEMPLATES:
            doc = documents.create(conn, source, kind, template, "en", content, template=template)
            documents.save(conn, source, doc["id"], content, "modern")
            documents.save(conn, source, doc["id"], content, template)
            saved = documents.get(conn, source, doc["id"])
            assert saved["content"] == content and saved["template"] == template
            [latest, *_] = documents.versions(conn, source, doc["id"])
            assert documents.version_get(conn, source, doc["id"], latest["id"])["template"] == template

    path = tmp_path / "profile.zip"
    data_archive.export_zip(conn, source, path)
    data_archive.import_zip(conn, target, path)
    for kind in ("resume", "letter"):
        assert {doc["template"] for doc in documents.list_all(conn, target, kind)} == set(TEMPLATES)


@pytest.mark.parametrize("template", TEMPLATES)
def test_the_demo_resume_prints_as_searchable_text(tmp_path, template):
    out = print_page_to_pdf(
        "print.html?template=%s&paper=Letter&lang=en&photo=1&splash=0" % template, tmp_path / "resume.pdf"
    )
    reader = PdfReader(str(out))
    assert 1 <= len(reader.pages) <= 2
    for page in reader.pages:
        assert float(page.mediabox.width) == pytest.approx(612, abs=1)
        assert float(page.mediabox.height) == pytest.approx(792, abs=1)
        assert page.extract_text().strip()
    assert reader.pages[0].images
    text = " ".join(page.extract_text() for page in reader.pages)
    text = text.casefold()
    assert "camille durand" in text
    assert text.index("key account manager") < text.index("master in international business")


@pytest.mark.parametrize("template", TEMPLATES)
def test_resume_pdf_keeps_section_headings_with_their_first_entry(tmp_path, template):
    out = tmp_path / "reading-order.pdf"
    query = "?template=%s&lang=en&splash=0" % template
    if pdf_export.gui_session_available():
        # A fresh process owns the native WebKit event loop. The demo needs no data folder.
        subprocess.run(
            [
                sys.executable, "-c",
                "import sys; from pathlib import Path; from tailored.pdf_export import export_page; "
                "export_page(Path(sys.argv[1]), Path(sys.argv[2]), query=sys.argv[3], wait_ready=True)",
                str(UI / "print.html"), str(out), query,
            ],
            env={**os.environ, "PYTHONPATH": str(UI.parents[1])},
            check=True, timeout=60,
        )
    else:
        print_page_to_pdf("print.html" + query, out)

    text = "\n".join(page.extract_text() for page in PdfReader(out).pages).casefold()
    sections = {
        "profile": "sales manager with nine years",
        "experience": "international sales manager",
        "education": "master in international business",
        "skills": "sales",
        "languages": "french",
        "interests": "trail running",
    }
    # Chrome sometimes extracts Classic's small-cap headings as "E XPERIENCE".
    headings = [title[0] + r"[ \t]*" + title[1:] for title in sections]
    parts = re.split(r"^(" + "|".join(headings) + r")\b[ \t]*", text, flags=re.M)
    extracted = {"".join(heading.split()): body for heading, body in zip(parts[1::2], parts[2::2])}
    assert extracted.keys() == sections.keys()
    for heading, first_entry in sections.items():
        assert " ".join(extracted[heading].split()).startswith(first_entry)
    experience = extracted["experience"]
    assert experience.index("international sales manager") < experience.index("grew export revenue")
    assert experience.index("grew export revenue") < experience.index("key account manager")


def test_entry_text_is_not_positioned_out_of_webkit_paint_order():
    css = (UI / "css/doc.css").read_text(encoding="utf-8")
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    entry_text = r"\.doc-(?:entry(?:-[\w-]+)?|bullet)\b"
    for selector, declarations in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if re.search(entry_text, selector):
            assert not re.search(r"\bposition:\s*(?:relative|absolute)\b", declarations), selector.strip()


def test_print_preview_defaults_to_a4(tmp_path):
    out = print_page_to_pdf("print.html?template=classic&splash=0", tmp_path / "default.pdf")
    reader = PdfReader(out)
    for page in reader.pages:
        assert float(page.mediabox.width) == pytest.approx(595.28, abs=1)
        assert float(page.mediabox.height) == pytest.approx(841.89, abs=1)
        assert page.extract_text().strip()
