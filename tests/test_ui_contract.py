"""Static checks on the interface files: strings, banned DOM APIs, fixed labels."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "src" / "tailored" / "ui"
JS_FILES = sorted((UI / "js").rglob("*.js"))  # js/ and its folders: doc/, editor/, data/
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


# ---------- Your Data ----------

DATA_JS = UI / "js" / "data"


def test_your_data_modules_exist_and_are_checked():
    for name in ("your_data.js", "notes_review.js", "md_view.js", "mock_your_data.js"):
        assert (DATA_JS / name).is_file(), name
        assert DATA_JS / name in JS_FILES, name
    html = (UI / "index.html").read_text(encoding="utf-8")
    assert '<link rel="stylesheet" href="css/data.css">' in html
    assert (UI / "css" / "data.css").is_file()


def test_your_data_names(en, fr):
    assert en["nav.history"] == "Your Data" and fr["nav.history"] == "Vos données"
    tabs = ("industry", "production", "log", "notes")
    assert [en["data.tab.%s" % k] for k in tabs] == [
        "Résumés by industry", "Production history", "App log", "Your data",
    ]
    assert [fr["data.tab.%s" % k] for k in tabs] == [
        "CV par secteur", "Historique des documents", "Journal de l'app", "Vos données",
    ]
    for key in ("data.notes.add", "data.notes.download", "data.notes.import", "data.inbox.sort"):
        assert key in en and key in fr


def test_your_data_keys_built_at_run_time_exist(en, fr):
    """Keys the view builds from a value (t(`data.topic.${key}`) ...), which the scan above misses."""
    from tailored import activity, notes

    families = {
        "data.tab.%s": ("industry", "production", "log", "notes"),
        "data.topic.%s": [k for k, _ in notes.TOPICS],
        "data.source.%s": notes.SOURCES,
        "data.log.%s": activity.KINDS,
        "data.kind_filter.%s": activity.KINDS,
        "data.category.%s": ("generic", "specific", "industry"),
        "data.meta.%s": ("category", "company", "role", "industry"),
        "data.language.%s": ("en", "fr"),
        "data.kind.%s": ("resume", "letter"),
        "data.production.%s": ("document", "created", "saves", "exports"),
        "data.import.warning.%s": (
            "unsafe_name", "unknown_file", "symlink", "too_big", "unreadable", "not_text",
            "bad_document", "photo_dropped", "note_too_long", "topic_full",
        ),
        "data.count.%s": ("note_one", "note_many", "resume_one", "resume_many", "event_one", "event_many"),
        "data.inbox.%s": ("waiting_one", "waiting_many"),
        "data.sort.%s": ("more_one", "more_many"),
        "ai.task.%s": ("ping", "label_notes"),
    }
    missing = [
        pattern % value
        for pattern, values in families.items()
        for value in values
        if pattern % value not in en or pattern % value not in fr
    ]
    assert missing == []
    # the interface lists the same topics and event kinds as Python
    review = (DATA_JS / "notes_review.js").read_text(encoding="utf-8")
    view = (DATA_JS / "your_data.js").read_text(encoding="utf-8")
    assert [k for k, _ in notes.TOPICS if "'%s'" % k not in review] == []
    assert [k for k in activity.KINDS if "'%s'" % k not in view] == []


def test_your_data_fix_round_strings(en, fr):
    for lang in (en, fr):
        # counts arrive already worded ("1 note", "3 notes"), never "{notes} notes"
        for key in ("data.log.data_exported", "data.log.data_imported"):
            assert "{notes}" in lang[key] and "{documents}" in lang[key]
            assert "{notes} notes" not in lang[key] and "{documents} résumés" not in lang[key]
            assert "{documents} CV" not in lang[key]
        for key in ("data.review.too_many", "data.review.removed_inbox", "data.review.removed_add"):
            assert key in lang
    view = (DATA_JS / "your_data.js").read_text(encoding="utf-8")
    assert "count(Number(d.notes) || 0, 'data.count.note')" in view
    assert "count(Number(d.notes_added) || 0, 'data.count.note')" in view
    # Escape never closes the dialog while the review list is shown
    assert "stage !== 'review'" in view


def test_inbox_sort_carries_origins_not_text(en, fr):
    assert en["data.review.removed_inbox"] == (
        "A note stays in the waiting list only if you remove all of its pieces."
    )
    assert fr["data.review.removed_inbox"] == (
        "Une note ne reste dans la liste d'attente que si vous retirez tous ses morceaux."
    )
    view = (DATA_JS / "your_data.js").read_text(encoding="utf-8")
    # the inbox ids go to the server when pieces are made, never when they are confirmed
    assert "call('notes_prepare', inbox ? null : text, useAi, inbox ? inbox.ids : null)" in view
    assert "call('notes_from_answer', proposalId, inbox ? inbox.ids : null)" in view
    assert "call('notes_confirm', payload, inbox ? 'notes' : 'add_info')" in view


def test_notes_are_shown_as_text_only():
    md_view = (DATA_JS / "md_view.js").read_text(encoding="utf-8")
    assert "text: part" in md_view
    for name in ("innerHTML", "DOMParser", "createContextualFragment", "srcdoc", "marked"):
        assert name not in md_view


def test_the_old_home_placeholder_strings_and_styles_are_gone(en, fr):
    old_keys = ("home.zone_hint", "home.import_resume", "home.import_letter", "home.import_later", "home.back")
    assert [k for k in old_keys if k in en or k in fr] == []
    css = (UI / "css" / "app.css").read_text(encoding="utf-8")
    for selector in (".import-panel", ".import-main", ".import-title", ".import-text", ".zones.is-focused"):
        assert selector not in css, selector
    # .back-btn stays: Your Data's topic view uses it
    assert ".back-btn" in css
    assert "back-btn" in (UI / "js" / "data" / "your_data.js").read_text(encoding="utf-8")


def test_your_data_styles_never_reach_the_resume_page():
    """index.html loads doc.css (the résumé page) and data.css together: a data.css rule may
    name a class the résumé also uses only below one of its own containers."""
    doc_classes = set(re.findall(r"\.([A-Za-z][\w-]*)", (UI / "css" / "doc.css").read_text(encoding="utf-8")))
    css = re.sub(r"/\*.*?\*/", "", (UI / "css" / "data.css").read_text(encoding="utf-8"), flags=re.S)
    leaks = []
    for block in re.findall(r"([^{}]+)\{", css):
        for selector in block.split(","):
            parts = selector.split()
            if not parts or parts[0].startswith("@"):
                continue
            last = parts[-1]
            if len(parts) == 1 and set(re.findall(r"\.([A-Za-z][\w-]*)", last)) & doc_classes:
                leaks.append(selector.strip())
    assert leaks == []


# ---------- Analytics ----------

ANALYTICS_JS = UI / "js" / "analytics"


def test_the_analytics_modules_and_styles_are_in_place():
    for name in ("analytics.js", "calendar.js", "application_form.js", "mark_sent.js", "mock_analytics.js"):
        assert (ANALYTICS_JS / name).is_file(), name
        assert ANALYTICS_JS / name in JS_FILES, name
    index = (UI / "index.html").read_text(encoding="utf-8")
    assert '<link rel="stylesheet" href="css/analytics.css">' in index
    main = (UI / "js" / "main.js").read_text(encoding="utf-8")
    assert "renderAnalytics" in main and "view === 'analytics'" in main


def test_analytics_keys_built_at_run_time_exist(en, fr):
    from tailored import applications

    families = {
        "analytics.status.%s": applications.STATUSES,
        "analytics.measure.%s": ("documents", "applications"),
        "analytics.cell.%s": ("documents_zero", "documents_one", "documents_many",
                              "applications_zero", "applications_one", "applications_many"),
        "analytics.calendar.%s": ("empty_documents", "empty_applications", "total_documents_one",
                                  "total_documents_many", "total_applications_one", "total_applications_many"),
        "analytics.day.%s": ("none_documents", "none_applications", "action.created", "action.tailored",
                             "action.exported"),
        "analytics.outcomes.%s": ("reply", "interview", "offer", "rejected", "no_answer"),
        "analytics.languages.%s": ("en", "fr", "other"),
        "analytics.form.%s": ("company", "role", "industry", "language", "resume", "letter", "status", "sent_on"),
        "analytics.totals.%s": ("week", "month", "all_time", "documents"),
    }
    missing = [
        pattern % value
        for pattern, values in families.items()
        for value in values
        if pattern % value not in en or pattern % value not in fr
    ]
    assert missing == []


def test_analytics_french_labels(fr):
    assert fr["analytics.totals.all_time"] == "Candidatures envoyées"
    assert fr["analytics.top_industries"] == "Secteurs" and fr["analytics.top_roles"] == "Postes"
    assert fr["analytics.outcomes.reply_rate"] == "Taux de réponse"


def test_the_calendar_ramp_is_one_green_ramp_of_five_steps_in_both_themes():
    css = (UI / "css" / "analytics.css").read_text(encoding="utf-8")
    light = re.search(r":root\s*\{([^}]*)\}", css).group(1)
    dark = re.search(r":root\[data-theme=\"dark\"\]\s*\{([^}]*)\}", css).group(1)
    for block in (light, dark):
        steps = re.findall(r"--cal-(\d):\s*(#[0-9A-Fa-f]{6})", block)
        assert [s for s, _ in steps] == ["0", "1", "2", "3", "4"]
    # charts are drawn through DOM APIs only
    for path in ANALYTICS_JS.glob("*.js"):
        assert "innerHTML" not in path.read_text(encoding="utf-8"), path.name


def test_readme_states_the_download_and_what_is_sent_accurately():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for stale in ("download all your data", "télécharger toutes vos données", "Still to come", "À venir",
                  "the job ad as you pasted it", "l'annonce telle que vous l'avez collée"):
        assert stale not in readme, stale
    assert "### What is sent to the AI" in readme and "### Ce qui est envoyé à l'IA" in readme
    assert "Not in the download: photos" in readme and "Absents du téléchargement : les photos" in readme


def test_withheld_notice_wording_and_french_apostrophes(en, fr):
    assert "are put back in the result" in en["ai.sent.contacts_withheld"]
    assert "sont remises dans le résultat" in fr["ai.sent.contacts_withheld"]
    assert [key for key, value in fr.items() if "’" in value] == []
