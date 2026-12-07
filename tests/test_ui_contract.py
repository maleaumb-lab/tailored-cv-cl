"""Static checks on the interface files: strings, banned DOM APIs, fixed labels."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "src" / "tailored" / "ui"
JS_FILES = sorted((UI / "js").rglob("*.js"))  # js/doc/, js/editor/ included
PAGES = [UI / "index.html", UI / "print.html"]

# Translation calls: t('key') / t("key"). The word boundary keeps params.get('x') out.
T_CALL = re.compile(r"""\bt\(\s*['"]([^'"]+)['"]""")

# Ways to turn text into markup or code. Interface text goes in through textContent only.
BANNED = {
    "innerHTML": re.compile(r"\binnerHTML\b"),
    "outerHTML": re.compile(r"\bouterHTML\b"),
    "insertAdjacentHTML": re.compile(r"\binsertAdjacentHTML\b"),
    "eval(": re.compile(r"\beval\s*\("),
    "new Function": re.compile(r"\bnew\s+Function\b"),
    "setAttribute('on…')": re.compile(r"""setAttribute\(\s*['"]on""", re.IGNORECASE),
    "inline handler": re.compile(r"""\son[a-z]+\s*=\s*["']""", re.IGNORECASE),
}

# Button labels the README names, in English and in French.
README_LABELS_EN = (
    "Copy request",
    "Open Claude",
    "Open ChatGPT",
    "Check answer",
    "Copy correction request",
    "Use copy-paste mode",
    "Connect your Claude",
    "Test the AI connection",
)
README_LABELS_FR = (
    "Copier la demande",
    "Ouvrir Claude",
    "Ouvrir ChatGPT",
    "Copier la demande de correction",
)

BANNER_EN = "Connect Claude or ChatGPT to start tailoring résumés and cover letters."


def load(lang):
    return json.loads((UI / "i18n" / ("%s.json" % lang)).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def en():
    return load("en")


@pytest.fixture(scope="module")
def fr():
    return load("fr")


def used_keys():
    keys = {}
    for path in JS_FILES:
        for key in T_CALL.findall(path.read_text(encoding="utf-8")):
            keys.setdefault(key, path.name)
    return keys


def test_task7_modules_exist():
    names = {p.name for p in JS_FILES}
    for name in ("home.js", "ai_panel.js", "progress.js"):
        assert name in names, name


def test_key_regex_ignores_other_calls():
    sample = "params.get('claude'); t('home.title'); t( \"ai.x\", {a: 1}); format('y')"
    assert T_CALL.findall(sample) == ["home.title", "ai.x"]


def test_every_used_key_exists_in_both_languages(en, fr):
    keys = used_keys()
    assert keys, "no t('…') call found"
    missing_en = sorted("%s (%s)" % (k, f) for k, f in keys.items() if k not in en)
    missing_fr = sorted("%s (%s)" % (k, f) for k, f in keys.items() if k not in fr)
    assert missing_en == []
    assert missing_fr == []


@pytest.mark.parametrize("path", JS_FILES + PAGES, ids=lambda p: p.name)
def test_no_markup_or_code_injection(path):
    text = path.read_text(encoding="utf-8")
    found = [name for name, pattern in BANNED.items() if pattern.search(text)]
    assert found == []


def test_banned_patterns_catch_what_they_should():
    assert BANNED["inline handler"].search('<button onclick="x()">')
    assert not BANNED["inline handler"].search('content="default-src"')
    assert BANNED["setAttribute('on…')"].search("el.setAttribute('onload', f)")
    assert BANNED["eval("].search("eval (x)")


def test_banner_text_is_exact(en, fr):
    assert en["home.banner"] == BANNER_EN
    assert fr["home.banner"].strip() and "—" not in fr["home.banner"]


def test_readme_labels_are_the_interface_labels(en, fr):
    en_values = set(en.values())
    fr_values = set(fr.values())
    assert [label for label in README_LABELS_EN if label not in en_values] == []
    assert [label for label in README_LABELS_FR if label not in fr_values] == []
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    in_readme_en = ("Copy request", "Open Claude", "Open ChatGPT", "Copy correction request")
    assert [label for label in in_readme_en if label not in readme] == []
    assert [label for label in README_LABELS_FR if label not in readme] == []


def csp_of(text):
    match = re.search(r'http-equiv="Content-Security-Policy"\s+content="([^"]+)"', text)
    assert match, "no CSP meta"
    return dict((part.split(None, 1) + [""])[:2] for part in (p.strip() for p in match.group(1).split(";")) if part)


@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.name)
def test_pages_link_the_document_styles_under_a_local_csp(path):
    text = path.read_text(encoding="utf-8")
    assert '<link rel="stylesheet" href="css/doc.css">' in text
    csp = csp_of(text)
    assert csp["default-src"] == "'self'"
    assert csp["img-src"] == "'self' data:"  # the résumé photo arrives as a data: URL
    assert csp["script-src"] == "'self' 'unsafe-eval'"
    assert csp["object-src"] == "'none'"


def test_js_files_include_the_document_modules():
    names = {p.relative_to(UI / "js").as_posix() for p in JS_FILES}
    assert {"doc/render.js", "doc/inline.js", "doc/templates.js", "print.js"} <= names


def test_the_editor_modules_and_styles_are_in_place():
    names = {p.relative_to(UI / "js").as_posix() for p in JS_FILES}
    editor = {"state.js", "page.js", "page_edit.js", "page_controls.js", "rich_text.js",
              "sections_panel.js", "dialogs.js", "history_view.js", "resume_editor.js"}
    assert {"editor/" + n for n in editor} <= names
    index = (UI / "index.html").read_text(encoding="utf-8")
    assert '<link rel="stylesheet" href="css/editor.css">' in index
    # one editing mode: no mode switch survives anywhere in the interface
    en = load("en")
    assert not [k for k in en if k.startswith("editor.mode")]
