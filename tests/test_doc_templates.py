"""Built-in choices across the renderer, stored documents, archives and printed résumés."""
from __future__ import annotations

import json
import re

import pytest
from pypdf import PdfReader

from js_runner import UI, print_page_to_pdf
from sample_content import sample
from tailored import data_archive, documents, letter_content, profiles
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
