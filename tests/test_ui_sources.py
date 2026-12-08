"""The Home drop zones: exact labels, wiring, and what the file chooser asks pywebview for."""
from __future__ import annotations

import json
import re
from pathlib import Path

from tailored import source_files

UI = Path(__file__).resolve().parents[1] / "src" / "tailored" / "ui"


def load(lang):
    return json.loads((UI / "i18n" / ("%s.json" % lang)).read_text(encoding="utf-8"))


def test_the_button_labels_are_exact():
    assert load("en")["home.choose_file"] == "Choose a file"
    assert load("fr")["home.choose_file"] == "Choisir un fichier"
    assert load("en")["home.or_drop"] == "or drop it here"
    assert load("en")["home.zone_formats"] == "Word, PDF or Pages"
    assert load("en")["source.duplicate"] == "This file is already here."
    assert load("en")["source.reading"] == "Reading document"
    assert load("en")["source.show_in_finder"] == "Show in Finder"
    assert load("en")["source.next_version"] == (
        "Turning this file into an editable document arrives in the next version."
    )


def test_every_source_string_exists_in_both_languages_and_french_has_no_em_dash():
    en, fr = load("en"), load("fr")
    keys = [k for k in en if k.startswith("source.") or k in ("home.choose_file", "home.or_drop")]
    assert len(keys) >= 12
    assert [k for k in keys if k not in fr] == []
    assert [k for k in keys if "—" in fr[k]] == []


def test_the_progress_stage_is_a_translated_key():
    script = (UI / "js" / "home_sources.js").read_text(encoding="utf-8")
    stage = re.search(r"stage: '([a-z_.]+)'", script).group(1)
    assert stage in load("en") and stage in load("fr")


def test_home_uses_the_source_zones():
    home = (UI / "js" / "home.js").read_text(encoding="utf-8")
    assert "from './home_sources.js'" in home and "sourceZones(" in home  # Import: sourceZones({ go })
    assert "coming" not in home.lower()


def test_the_page_limit_matches_python():
    script = (UI / "js" / "home_sources.js").read_text(encoding="utf-8")
    assert "25 * 1024 * 1024" in script and source_files.MAX_BYTES == 25 * 1024 * 1024
    for ext in source_files.ALLOWED:
        assert "'%s'" % ext in script


def test_the_dialog_filter_is_one_pywebview_accepts():
    from webview.util import parse_file_type

    from tailored import api as api_module

    seen = {}

    class Window:
        def create_file_dialog(self, *args, **kwargs):
            seen["types"] = kwargs["file_types"]
            return None

    shell = api_module.Api.__new__(api_module.Api)
    shell._window = Window()
    try:
        shell._ask_for_source_file()
    except api_module.ApiError as exc:
        assert exc.code == "cancelled"
    (spec,) = seen["types"]
    description, extensions = parse_file_type(spec)
    assert description
    assert sorted(extensions.replace("*", "").split(";")) == sorted(source_files.ALLOWED)
