from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tailored import api

UI = Path(__file__).resolve().parents[1] / "src" / "tailored" / "ui"

# Keys produced by Python code (registry labels and task stages).
PYTHON_KEYS = (
    "ai.sent.language",
    "ai.sent.note",
    "ai.sent.notes_text",
    "ai.stage.sending",
    "ai.stage.reading_answer",
    "startup.crash_dialog",
    "import.untitled",
)


def load(lang):
    return json.loads((UI / "i18n" / ("%s.json" % lang)).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def en():
    return load("en")


@pytest.fixture(scope="module")
def fr():
    return load("fr")


def test_same_keys(en, fr):
    assert set(en) == set(fr), sorted(set(en) ^ set(fr))


@pytest.mark.parametrize("lang", ["en", "fr"])
def test_values_are_non_empty_strings(lang):
    for key, value in load(lang).items():
        assert isinstance(value, str) and value.strip(), key


def test_french_has_no_em_dash(fr):
    bad = [k for k, v in fr.items() if "—" in v]
    assert bad == []


def test_python_keys_present(en):
    for key in PYTHON_KEYS:
        assert key in en, key


def test_every_api_error_code_has_a_message(en):
    missing = [c for c in api.ERROR_CODES if "error." + c not in en]
    assert missing == []


def test_html_keys_exist(en):
    html = (UI / "index.html").read_text(encoding="utf-8")
    keys = re.findall(r'data-i18n(?:-[a-z-]+)?="([^"]+)"', html)
    assert keys
    assert [k for k in keys if k not in en] == []
