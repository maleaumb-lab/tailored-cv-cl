"""Typography: the optional ``style`` of a résumé (a font, size and weight per part).

Checked here: the content model accepts it, repairs a damaged one with a note and never
blocks opening; documents keep it through saves and versions; the tailoring engine carries it
to the tailored copy untouched and never sends it to the AI; the interface's list of fonts and
parts (js/doc/typography.js) is the same as content.py's."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from sample_content import clone, sample
from tailored import content, documents, job_ads, profiles, tailoring

TYPOGRAPHY_JS = Path(__file__).resolve().parents[1] / "src" / "tailored" / "ui" / "js" / "doc" / "typography.js"

STYLE = {
    "fonts": {
        "name": {"family": "baskerville", "size": 30, "weight": 700},
        "headline": {"size": 12.5},
        "body": {"family": "helvetica_neue", "size": 10},
        "section_title": {"weight": 500},
    }
}


_DEFAULT = object()


def styled(style=_DEFAULT):
    doc = sample()
    doc["style"] = copy.deepcopy(STYLE if style is _DEFAULT else style)
    return doc


# ---------- the content model ----------


def test_the_sample_has_no_style_and_the_schema_is_still_1():
    assert "style" not in sample()
    assert content.SCHEMA == 1
    assert content.validate(sample()) == []
    fixed, notes = content.repair(sample())
    assert fixed == sample() and notes == []
    assert "style" not in fixed


def test_a_valid_style_validates_and_repair_keeps_it_as_it_is():
    doc = styled()
    assert content.validate(doc) == []
    fixed, notes = content.repair(clone(doc))
    assert notes == []
    assert fixed == doc


@pytest.mark.parametrize("style", [{}, {"fonts": {}}, {"fonts": {"meta": {}}}])
def test_an_empty_style_is_valid(style):
    doc = styled(style)
    assert content.validate(doc) == []
    # an empty part is dropped by repair (fix pass A5), with no note: nothing was damaged
    assert content.repair(clone(doc)) == (styled({"fonts": {}} if "fonts" in style else {}), [])


def test_an_empty_part_is_dropped_by_repair_and_on_save(conn, pid):
    # Changed on purpose in the fix pass (A5): STYLE used to hold "tags": {}, kept as it was;
    # an empty part is no setting, so repair (and a save) drops it, as the editor does.
    with_empty = styled(dict(STYLE, fonts=dict(STYLE["fonts"], tags={})))
    fixed, notes = content.repair(clone(with_empty))
    assert fixed == styled() and notes == []
    doc = documents.create(conn, pid, "resume", "Styled", "en", sample())
    documents.save(conn, pid, doc["id"], with_empty, "modern")
    assert documents.get(conn, pid, doc["id"])["content"] == styled()


def test_repair_drops_a_part_left_empty_by_its_bad_fields():
    doc = styled({"fonts": {"meta": {"size": 99}, "body": {"size": 10}}})
    fixed, notes = content.repair(doc)
    assert fixed["style"] == {"fonts": {"body": {"size": 10}}}
    assert notes == ["Dropped 1 font setting(s) that could not be used"]


def test_the_parts_families_weights_and_ranges():
    assert list(content.FONT_PARTS) == [
        "name", "headline", "contacts", "section_title", "entry_title", "organisation", "meta", "body", "tags",
    ]
    assert content.FONT_PARTS["name"] == (16, 36)
    assert content.FONT_PARTS["body"] == (8, 12)
    assert content.FONT_WEIGHTS == (400, 500, 700)
    assert "iowan_old_style" not in content.FONT_FAMILIES  # document support only on macOS 11
    assert len(content.FONT_FAMILIES) == len(set(content.FONT_FAMILIES)) == 20


@pytest.mark.parametrize(
    "fonts, path",
    [
        ({"footer": {"size": 10}}, "style.fonts.footer"),
        ({"name": "big"}, "style.fonts.name"),
        ({"name": {"family": "comic_sans"}}, "style.fonts.name.family"),
        ({"name": {"family": 3}}, "style.fonts.name.family"),
        ({"name": {"size": 40}}, "style.fonts.name.size"),
        ({"name": {"size": 15.5}}, "style.fonts.name.size"),
        ({"body": {"size": 10.25}}, "style.fonts.body.size"),
        ({"body": {"size": "10"}}, "style.fonts.body.size"),
        ({"body": {"size": True}}, "style.fonts.body.size"),
        ({"body": {"size": float("nan")}}, "style.fonts.body.size"),
        ({"body": {"weight": 600}}, "style.fonts.body.weight"),
        ({"body": {"weight": "700"}}, "style.fonts.body.weight"),
        ({"body": {"weight": 700.0}}, "style.fonts.body.weight"),
        ({"body": {"colour": "red"}}, "style.fonts.body"),
    ],
)
def test_a_bad_font_setting_is_named_by_validate_and_dropped_by_repair(fonts, path):
    good = {"family": "georgia", "size": 10}
    doc = styled({"fonts": dict(fonts, tags=good)})
    errors = content.validate(doc)
    assert len(errors) == 1 and errors[0].startswith(path + ":"), errors
    fixed, notes = content.repair(clone(doc))
    assert content.validate(fixed) == []
    assert fixed["style"]["fonts"]["tags"] == good  # the good setting stays
    assert notes == ["Dropped 1 font setting(s) that could not be used"]
    assert fixed["sections"] == doc["sections"] and fixed["header"] == doc["header"]


def test_a_bad_field_drops_only_that_field():
    doc = styled({"fonts": {"name": {"family": "georgia", "size": 99, "weight": 700}}})
    fixed, notes = content.repair(doc)
    assert fixed["style"] == {"fonts": {"name": {"family": "georgia", "weight": 700}}}
    assert notes == ["Dropped 1 font setting(s) that could not be used"]


@pytest.mark.parametrize("style", ["serif", [], None, 3])
def test_a_style_that_is_not_an_object_is_dropped(style):
    doc = styled(style)
    assert content.validate(doc) == ["style: must be an object"]
    fixed, notes = content.repair(doc)
    assert "style" not in fixed and fixed == sample()
    assert notes == ["Dropped 1 font setting(s) that could not be used"]


def test_unknown_keys_in_style_and_a_fonts_that_is_not_an_object():
    doc = styled({"fonts": [], "colours": {}})
    assert sorted(content.validate(doc)) == ["style.fonts: must be an object", "style: unknown key 'colours'"]
    fixed, notes = content.repair(doc)
    assert fixed["style"] == {}
    assert notes == ["Dropped 2 font setting(s) that could not be used"]


def test_sizes_at_the_ends_of_each_range_are_valid():
    for part, (low, high) in content.FONT_PARTS.items():
        for size in (low, high, low + 0.5):
            assert content.validate(styled({"fonts": {part: {"size": size}}})) == [], (part, size)
        for size in (low - 0.5, high + 0.5):
            assert content.validate(styled({"fonts": {part: {"size": size}}})) != [], (part, size)


# ---------- documents keep it ----------


@pytest.fixture
def pid(conn):
    return profiles.create(conn, "Camille")["id"]


def test_a_document_keeps_its_style_through_save_get_and_versions(conn, pid):
    doc = documents.create(conn, pid, "resume", "Styled", "en", sample())
    assert "style" not in documents.get(conn, pid, doc["id"])["content"]
    documents.save(conn, pid, doc["id"], styled(), "modern")
    got = documents.get(conn, pid, doc["id"])
    assert got["content"] == styled() and "repair_notes" not in got
    versions = documents.versions(conn, pid, doc["id"])
    assert documents.version_get(conn, pid, doc["id"], versions[0]["id"])["content"]["style"] == STYLE


def test_saving_a_bad_style_is_refused_but_a_stored_one_opens_repaired(conn, pid):
    doc = documents.create(conn, pid, "resume", "Styled", "en", sample())
    with pytest.raises(documents.DocumentError) as info:
        documents.save(conn, pid, doc["id"], styled({"fonts": {"name": {"size": 99}}}), "classic")
    assert info.value.code == "invalid_content"
    # Stored by an older or newer app: it opens, repaired, with a note.
    bad = styled({"fonts": {"name": {"size": 99, "family": "georgia"}}})
    conn.execute("UPDATE documents SET content_json = ? WHERE id = ?", (json.dumps(bad), doc["id"]))
    got = documents.get(conn, pid, doc["id"])
    assert got["content"]["style"] == {"fonts": {"name": {"family": "georgia"}}}
    assert got["repair_notes"] == ["Dropped 1 font setting(s) that could not be used"]


# ---------- tailoring carries it, never sends it ----------

AD = "Export Sales Manager\n\nNordvik Pumps is hiring an Export Sales Manager for Spain and Italy.\n"


def test_the_request_never_holds_the_style():
    payload, _ = tailoring.build_request(styled(), AD, {}, [])
    flat = json.dumps(payload, ensure_ascii=False)
    for word in ("style", "fonts", "baskerville", "helvetica_neue", "12.5"):
        assert word not in flat, word
    assert payload == tailoring.build_request(sample(), AD, {}, [])[0]


def test_apply_answer_carries_the_style_untouched():
    base = styled()
    payload, mapping = tailoring.build_request(base, AD, {}, [])
    answer = {"resume": json.loads(payload["resume"]), "gaps": [], "changes": []}
    answer["resume"]["style"] = {"fonts": {"name": {"family": "courier_new"}}}  # ignored
    result = tailoring.apply_answer(base, answer, mapping)
    assert result["content"]["style"] == STYLE
    assert result["content"]["style"] is not base["style"]
    assert result["notes"] == []
    assert base == styled()  # the base is not changed


def test_apply_answer_without_a_style_adds_none():
    base = sample()
    payload, mapping = tailoring.build_request(base, AD, {}, [])
    answer = {"resume": json.loads(payload["resume"]), "gaps": [], "changes": []}
    assert "style" not in tailoring.apply_answer(base, answer, mapping)["content"]


def test_a_completed_tailoring_makes_a_document_with_the_base_style(conn, pid):
    base = documents.create(conn, pid, "resume", "Styled", "en", styled(), template="modern")
    ad = job_ads.add(conn, pid, AD)
    record = tailoring.start(conn, pid, ad["id"], base["id"], {"topics": []})
    request = tailoring.prepare(conn, pid, record["id"])
    assert "fonts" not in json.dumps(request["payload"])
    answer = {"resume": json.loads(request["payload"]["resume"]), "gaps": [], "changes": []}
    done = tailoring.complete(conn, pid, record["id"], answer)
    made = documents.get(conn, pid, done["result_document_id"])
    assert made["content"]["style"] == STYLE
    assert made["template"] == "modern"


# ---------- the interface has the same lists ----------


def _js():
    return TYPOGRAPHY_JS.read_text(encoding="utf-8")


def test_the_interface_lists_the_same_families_parts_and_weights():
    source = _js()
    fonts = re.findall(r"\{ key: '(\w+)', name: '[^']+', stack: ", source)
    assert tuple(fonts) == content.FONT_FAMILIES
    parts = re.findall(r"\{ key: '(\w+)', min: ([\d.]+), max: ([\d.]+),", source)
    # the résumé's parts, then the cover letter's (letter_content.FONT_PARTS)
    from tailored import letter_content
    assert [(k, float(lo), float(hi)) for k, lo, hi in parts] == [
        (k, float(lo), float(hi)) for k, (lo, hi) in content.FONT_PARTS.items()
    ] + [
        (k, float(lo), float(hi)) for k, (lo, hi) in letter_content.FONT_PARTS.items()
    ]
    weights = re.search(r"export const WEIGHTS = \[([^\]]*)\];", source).group(1)
    assert tuple(int(w) for w in re.findall(r"\d+", weights)) == content.FONT_WEIGHTS


def test_every_font_stack_ends_in_a_generic_family_and_offers_known_weights():
    source = _js()
    entries = re.findall(r"stack: '([^']+)', category: '(\w+)', weights: \[([^\]]*)\]", source)
    assert len(entries) == len(content.FONT_FAMILIES)
    generic = {"sans": "sans-serif", "serif": "serif", "mono": "monospace"}
    for stack, category, weights in entries:
        assert stack.rsplit(",", 1)[-1].strip() == generic[category], stack
        assert set(int(w) for w in re.findall(r"\d+", weights)) <= set(content.FONT_WEIGHTS)
