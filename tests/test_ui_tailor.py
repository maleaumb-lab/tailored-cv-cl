"""Static checks for "Tailor a résumé to a job ad": the modules are in place and wired, the
styles are linked, the keys built at run time exist in both languages."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "src" / "tailored" / "ui"
TAILOR = UI / "js" / "tailor"


def load(lang):
    return json.loads((UI / "i18n" / ("%s.json" % lang)).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def strings():
    return load("en"), load("fr")


def read(path):
    return path.read_text(encoding="utf-8")


def test_the_tailor_modules_and_styles_exist():
    for name in ("tailor.js", "tailor_logic.js", "job_ad_card.js", "facts_notice.js", "mock_tailor.js"):
        assert (TAILOR / name).is_file(), name
    assert (UI / "css" / "tailor.css").is_file()
    assert 'href="css/tailor.css"' in read(UI / "index.html")


def test_the_view_is_routed_and_reachable():
    assert "'tailor'" in read(UI / "js" / "router.js")
    main = read(UI / "js" / "main.js")
    assert "renderTailor" in main and "view === 'tailor'" in main
    home = read(UI / "js" / "home.js")
    assert "jobAdCard" in home
    editor = read(UI / "js" / "editor" / "resume_editor.js")
    assert "addTailoringNotice" in editor and "'tailor'" in editor
    assert "installTailorMock" in read(UI / "js" / "bridge.js")


def test_the_ai_panel_knows_the_task_and_takes_a_prepared_request():
    panel = read(UI / "js" / "ai_panel.js")
    assert "tailor_resume" in panel
    assert "prepare" in panel and "ai.paste.size" in panel


def test_keys_built_at_run_time_exist(strings):
    en, fr = strings
    families = {
        "tailor.result.%s_one": ("rewritten", "reordered", "removed", "hidden", "shown", "tags"),
        "tailor.result.%s_many": ("rewritten", "reordered", "removed", "hidden", "shown", "tags"),
        "tailor.lang.%s": ("en", "fr"),
        "tailor.step.%s": ("1", "2", "3"),
        "tailor.topic.%s": (
            "experience", "education", "skills", "projects", "achievements", "languages", "interests", "other",
        ),
        "tailor.field.%s": ("company", "role", "industry", "language", "text"),
        "tailor.input.%s": ("emphasis", "angle", "notes"),
        "tailor.input.%s_hint": ("emphasis", "angle", "notes"),
        "tailor.status.%s": ("draft", "waiting", "failed"),
        # Write a cover letter for a job ad
        "tailor.choice.%s": ("resume", "letter", "both"),
        "tailor.letter.length_%s": ("short", "standard", "long"),
        "tailor.result.retry_%s": ("resume", "letter"),
        "tailor.result.partial_%s": ("resume", "letter"),
        "tailor.result.%s_for": ("saved", "saved_both", "saved_letter"),
        "tailor.where.%s": ("paragraph", "subject", "greeting", "closing", "recipient"),
        "tailor.check.kind.%s": (
            "number", "year", "name", "fact", "language", "placeholder", "moved_placeholder",
            "from_ad", "other_letter", "copied", "recipient", "recipient_contact",
        ),
        "ai.task.%s": ("tailor_resume", "tailor_letter", "tailor_both"),
        "data.%s.letter_tailored": ("log", "kind_filter"),
    }
    missing = [
        pattern % value
        for pattern, values in families.items()
        for value in values
        if pattern % value not in en or pattern % value not in fr
    ]
    assert missing == []


def test_the_topics_offered_are_pythons(strings):
    from tailored import tailoring

    view = read(TAILOR / "tailor.js")
    assert "topics" in view
    en, _ = strings
    assert all("tailor.topic.%s" % key in en for key in tailoring.TAILOR_TOPICS)


def test_ai_text_is_only_ever_text():
    for path in TAILOR.glob("*.js"):
        text = read(path)
        assert not re.search(r"\binnerHTML\b|\binsertAdjacentHTML\b|\bouterHTML\b", text), path.name


def test_french_tailor_strings_have_no_em_dash(strings):
    _, fr = strings
    assert [k for k, v in fr.items() if k.startswith("tailor.") and "—" in v] == []
