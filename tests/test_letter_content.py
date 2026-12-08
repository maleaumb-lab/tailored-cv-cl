"""The cover letter content model (letter_content.py): a new letter, validate and repair."""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path

import pytest

from tailored import content, letter_content
from tailored.content import ContentError

FIXTURES = Path(__file__).resolve().parents[1] / "src" / "tailored" / "ui" / "fixtures"


def sample(language="en"):
    return json.loads((FIXTURES / ("sample_letter_%s.json" % language)).read_text(encoding="utf-8"))


def clone(value):
    return copy.deepcopy(value)


# ---------- the samples and a new letter ----------

@pytest.mark.parametrize("language", ["en", "fr"])
def test_the_sample_letters_are_valid_and_unchanged_by_repair(language):
    doc = sample(language)
    assert letter_content.validate(doc) == []
    fixed, notes = letter_content.repair(clone(doc))
    assert fixed == doc and notes == []
    assert doc["language"] == language and doc["kind"] == "letter"


def test_the_samples_hold_no_em_dash_and_only_invented_people():
    for language in ("en", "fr"):
        text = json.dumps(sample(language), ensure_ascii=False)
        assert "—" not in text
        assert "Camille Durand" in text and "example.com" in text


@pytest.mark.parametrize("language", ["en", "fr"])
def test_a_new_letter_is_valid_with_placeholder_wording(language):
    doc = letter_content.new_letter(language)
    assert letter_content.validate(doc) == []
    assert doc["language"] == language
    assert doc["sender"] == {"name": "", "title": "", "contacts": []}
    assert 1 <= len(doc["paragraphs"]) <= letter_content.MAX_PARAGRAPHS
    # placeholder wording is plainly marked: every paragraph is in [brackets]
    assert all(p["text"].startswith("[") and p["text"].endswith("]") for p in doc["paragraphs"])
    assert doc["greeting"] and doc["closing"]
    text = json.dumps(doc, ensure_ascii=False)
    assert "—" not in text
    ids = [p["id"] for p in doc["paragraphs"]] + [line["id"] for line in doc["recipient"]["lines"]]
    assert len(set(ids)) == len(ids)


def test_a_new_letter_in_french_is_in_french():
    doc = letter_content.new_letter("fr")
    assert doc["greeting"] == "Madame, Monsieur,"
    assert "salutations" in doc["closing"]


def test_a_new_letter_takes_the_header_of_a_resume():
    header = {
        "name": "Camille Durand", "title": "Sales", "photo": "x.png",
        "contacts": [{"id": "c1", "type": "email", "label": "a@example.com", "url": "mailto:a@example.com"}],
    }
    doc = letter_content.new_letter("en", header)
    assert letter_content.validate(doc) == []
    assert doc["sender"]["name"] == "Camille Durand" and doc["sender"]["title"] == "Sales"
    assert [(c["type"], c["label"], c["url"]) for c in doc["sender"]["contacts"]] == [
        ("email", "a@example.com", "mailto:a@example.com")
    ]
    assert doc["signature"]["name"] == "Camille Durand"
    assert "photo" not in doc["sender"]
    assert header["contacts"][0]["id"] == "c1", "the résumé's header is not changed"


def test_a_new_letter_refuses_an_unknown_language():
    with pytest.raises(ContentError):
        letter_content.new_letter("de")


# ---------- validate ----------

@pytest.mark.parametrize(
    "mutate,path",
    [
        (lambda d: d.update(schema=2), "schema"),
        (lambda d: d.update(schema=True), "schema"),
        (lambda d: d.update(kind="resume"), "kind"),
        (lambda d: d.update(language="de"), "language"),
        (lambda d: d.update(extra=1), "content"),
        (lambda d: d.pop("sender"), "sender"),
        (lambda d: d.update(sender=[]), "sender"),
        (lambda d: d["sender"].update(name=None), "sender.name"),
        (lambda d: d["sender"].update(name="x" * 201), "sender.name"),
        (lambda d: d["sender"].update(photo="a.png"), "sender"),
        (lambda d: d["sender"].update(contacts=[{"id": "c%d" % i, "type": "email", "label": "a", "url": ""} for i in range(13)]), "sender.contacts"),
        (lambda d: d["sender"]["contacts"][0].update(type="fax"), "sender.contacts[0].type"),
        (lambda d: d["sender"]["contacts"][0].update(url="u" * 2001), "sender.contacts[0].url"),
        (lambda d: d.pop("recipient"), "recipient"),
        (lambda d: d["recipient"].update(lines="x"), "recipient.lines"),
        (lambda d: d["recipient"].update(lines=[{"id": "l%d" % i, "text": "x"} for i in range(9)]), "recipient.lines"),
        (lambda d: d["recipient"]["lines"][0].update(text=4), "recipient.lines[0].text"),
        (lambda d: d["recipient"]["lines"][0].update(id="bad id"), "recipient.lines[0].id"),
        (lambda d: d.update(place_date=None), "place_date"),
        (lambda d: d.update(subject="s" * 201), "subject"),
        (lambda d: d.pop("greeting"), "greeting"),
        (lambda d: d.update(closing=["Yours"]), "closing"),
        (lambda d: d.update(paragraphs=[]), "paragraphs"),
        (lambda d: d.update(paragraphs={}), "paragraphs"),
        (lambda d: d.update(paragraphs=[{"id": "p%d" % i, "text": "", "hidden": False} for i in range(13)]), "paragraphs"),
        (lambda d: d["paragraphs"][0].update(text="t" * 2001), "paragraphs[0].text"),
        (lambda d: d["paragraphs"][0].update(hidden="no"), "paragraphs[0].hidden"),
        (lambda d: d["paragraphs"][0].pop("hidden"), "paragraphs[0].hidden"),
        (lambda d: d["paragraphs"][0].update(extra=1), "paragraphs[0]"),
        (lambda d: d["paragraphs"][1].update(id=d["paragraphs"][0]["id"]), "paragraphs[1].id"),
        (lambda d: d["paragraphs"][0].update(id=d["sender"]["contacts"][0]["id"]), "paragraphs[0].id"),
        (lambda d: d.update(signature="Camille"), "signature"),
        (lambda d: d["signature"].update(name=1), "signature.name"),
        (lambda d: d.update(hidden_blocks="subject"), "hidden_blocks"),
        (lambda d: d.update(hidden_blocks=["paragraphs"]), "hidden_blocks[0]"),
        (lambda d: d.update(hidden_blocks=["subject", "subject"]), "hidden_blocks"),
        (lambda d: d.update(style={"fonts": {"headline": {"size": 10}}}), "style.fonts.headline"),
        (lambda d: d.update(style={"fonts": {"body": {"size": 8}}}), "style.fonts.body.size"),
        (lambda d: d.update(style={"fonts": {"body": {"family": "comic"}}}), "style.fonts.body.family"),
    ],
)
def test_validate_flags_each_wrong_value_with_its_path(mutate, path):
    doc = sample()
    mutate(doc)
    errors = letter_content.validate(doc)
    assert any(e.startswith(path) for e in errors), (path, errors)


def test_validate_takes_a_valid_style_and_hidden_blocks():
    doc = sample()
    doc["hidden_blocks"] = ["recipient", "subject"]
    doc["style"] = {"fonts": {"body": {"family": "georgia", "size": 10.5, "weight": 400}, "signature": {"size": 18}}}
    assert letter_content.validate(doc) == []


def test_validate_never_raises_on_hostile_values():
    for value in (None, 1, "x", [], {"kind": "letter"}, {"paragraphs": "x"}, {"paragraphs": [None, 4]},
                  {"sender": {"contacts": [None]}, "recipient": {"lines": [5]}, "signature": None}):
        assert letter_content.validate(value), value


def test_inline_markers_are_plain_text_kept_as_they_are():
    doc = sample()
    doc["paragraphs"][0]["text"] = "A **bold** and *italic* word, [a link](https://example.com) and [bad](javascript:alert(1))."
    assert letter_content.validate(doc) == []
    fixed, notes = letter_content.repair(clone(doc))
    assert fixed["paragraphs"][0]["text"] == doc["paragraphs"][0]["text"] and notes == []


# ---------- repair ----------

def test_repair_refuses_what_is_not_a_letter_at_all():
    for value in (None, [], "x", {"sections": []}, {"paragraphs": "x"}):
        with pytest.raises(ContentError):
            letter_content.repair(value)


def test_repair_builds_a_valid_letter_from_bare_paragraphs():
    fixed, notes = letter_content.repair({"paragraphs": ["Hello", {"text": "World"}]})
    assert letter_content.validate(fixed) == []
    assert [p["text"] for p in fixed["paragraphs"]] == ["Hello", "World"]
    assert all(p["hidden"] is False and p["id"] for p in fixed["paragraphs"])
    assert fixed["kind"] == "letter" and fixed["language"] == "en"
    assert fixed["sender"] == {"name": "", "title": "", "contacts": []}
    assert fixed["recipient"] == {"lines": []} and fixed["signature"] == {"name": ""}
    assert notes


def test_repair_keeps_at_least_one_paragraph():
    fixed, notes = letter_content.repair({"paragraphs": []})
    assert len(fixed["paragraphs"]) == 1 and fixed["paragraphs"][0]["text"] == ""
    assert letter_content.validate(fixed) == [] and notes


def test_repair_caps_lists_and_texts():
    doc = sample()
    doc["paragraphs"] = [{"id": "p%d" % i, "text": "x" * 2500, "hidden": False} for i in range(20)]
    doc["recipient"]["lines"] = ["line %d" % i for i in range(20)]
    doc["subject"] = "s" * 500
    doc["sender"]["contacts"] = [{"id": "c%d" % i, "type": "fax", "label": "a", "url": ""} for i in range(20)]
    fixed, notes = letter_content.repair(doc)
    assert letter_content.validate(fixed) == []
    assert len(fixed["paragraphs"]) == letter_content.MAX_PARAGRAPHS
    assert all(len(p["text"]) == letter_content.MAX_TEXT for p in fixed["paragraphs"])
    assert len(fixed["recipient"]["lines"]) == letter_content.MAX_RECIPIENT_LINES
    assert len(fixed["subject"]) == letter_content.MAX_TITLE
    assert len(fixed["sender"]["contacts"]) == content.MAX_CONTACTS
    assert {c["type"] for c in fixed["sender"]["contacts"]} == {"other"}
    joined = " ".join(notes)
    assert "Truncated" in joined and "over the list limit" in joined


def test_repair_drops_unknown_keys_and_fixes_bad_values():
    doc = sample()
    doc["extra"] = 1
    doc["sender"]["photo"] = "a.png"
    doc["paragraphs"][0]["hidden"] = "yes"
    doc["paragraphs"][1]["id"] = doc["paragraphs"][0]["id"]
    doc["paragraphs"].append(42)
    doc["kind"] = "resume"
    doc["schema"] = 7
    doc["language"] = "de"
    doc["hidden_blocks"] = ["subject", "subject", "nope", 3]
    doc["style"] = {"fonts": {"body": {"size": 99, "family": "georgia"}, "headline": {"size": 10}}, "colour": 1}
    doc["greeting"] = None
    doc["place_date"] = 2026
    fixed, notes = letter_content.repair(doc)
    assert letter_content.validate(fixed) == []
    assert "extra" not in fixed and "photo" not in fixed["sender"]
    assert fixed["paragraphs"][0]["hidden"] is False
    assert fixed["paragraphs"][0]["id"] != fixed["paragraphs"][1]["id"]
    assert len(fixed["paragraphs"]) == 4
    assert fixed["kind"] == "letter" and fixed["schema"] == 1 and fixed["language"] == "en"
    assert fixed["hidden_blocks"] == ["subject"]
    assert fixed["style"] == {"fonts": {"body": {"family": "georgia"}}}
    assert fixed["greeting"] == "" and fixed["place_date"] == "2026"
    assert notes


@pytest.mark.parametrize("bad", [None, True, "x", [], {"text": 1, "hidden": None, "id": 7}, math.nan])
def test_repair_never_raises_on_a_hostile_paragraph(bad):
    fixed, _ = letter_content.repair({"paragraphs": [bad, "ok"], "signature": bad, "sender": bad, "recipient": bad})
    assert letter_content.validate(fixed) == []


def test_repair_is_stable():
    once, _ = letter_content.repair({"paragraphs": ["a"], "recipient": {"lines": ["x"]}})
    twice, notes = letter_content.repair(clone(once))
    assert twice == once and notes == []


# ---------- the two models side by side ----------

def test_validate_kind_and_repair_kind_choose_the_model():
    letter = sample()
    assert content.validate_kind(letter, "letter") == []
    assert content.validate_kind(letter, "resume"), "a letter is not a résumé"
    with pytest.raises(ContentError):
        content.repair_kind(letter, "resume")  # no list of sections
    from sample_content import sample as resume_sample

    resume = resume_sample()
    assert content.validate_kind(resume, "resume") == []
    assert content.validate_kind(resume, "letter")
    with pytest.raises(ContentError):
        content.repair_kind(resume, "letter")  # no list of paragraphs
    assert content.repair_kind(clone(letter), "letter")[0] == letter


def test_the_editor_uses_the_same_letter_limits_as_the_model():
    import re

    source = (Path(__file__).resolve().parents[1] / "src" / "tailored" / "ui" / "js" / "editor" / "letter_ops.js").read_text("utf-8")
    block = re.search(r"export const LETTER_LIMITS = \{([^}]*)\}", source).group(1)
    limits = {k: int(v) for k, v in re.findall(r"(\w+): (\d+)", block)}
    assert limits == {
        "paragraphs": letter_content.MAX_PARAGRAPHS,
        "lines": letter_content.MAX_RECIPIENT_LINES,
        "contacts": content.MAX_CONTACTS,
        "text": letter_content.MAX_TEXT,
        "title": letter_content.MAX_TITLE,
    }
    hideable = re.search(r"export const HIDEABLE = \[([^\]]*)\]", source).group(1)
    assert tuple(re.findall(r"'(\w+)'", hideable)) == letter_content.HIDEABLE


def test_a_letter_saved_with_the_old_single_sender_part_opens_with_it_split():
    letter = sample()
    letter["style"] = {"fonts": {"sender": {"family": "georgia", "size": 12, "weight": 700}, "body": {"size": 11}}}
    assert any(e.startswith("style.fonts.sender") for e in letter_content.validate(letter)), "the old part is no longer valid"
    fixed, notes = letter_content.repair(clone(letter))
    assert letter_content.validate(fixed) == []
    fonts = fixed["style"]["fonts"]
    assert fonts["sender_title"] == {"family": "georgia", "size": 12, "weight": 700}
    assert fonts["sender_contacts"] == {"family": "georgia", "weight": 700}, "12 pt is over the contacts' range: dropped"
    assert fonts["body"] == {"size": 11}
    assert "sender" not in fonts
    # a new part already set wins over the old one
    letter["style"]["fonts"]["sender_title"] = {"size": 9}
    fixed, _ = letter_content.repair(clone(letter))
    assert fixed["style"]["fonts"]["sender_title"] == {"size": 9}
    # a new part that holds nothing usable does not hide the old setting
    for unusable in ({"size": 99}, {}, "nonsense", {"weight": 123, "family": "nope"}):
        letter["style"]["fonts"]["sender_title"] = unusable
        fixed, _ = letter_content.repair(clone(letter))
        assert fixed["style"]["fonts"]["sender_title"] == {"family": "georgia", "size": 12, "weight": 700}, unusable
    # and the stored document opens (repaired) through documents.get
    letter["style"] = {"fonts": {"sender": "nonsense"}}
    fixed, _ = letter_content.repair(clone(letter))
    assert fixed["style"]["fonts"] == {}


def test_the_resume_model_still_refuses_a_letter_kind_and_a_letter_style_part():
    from sample_content import sample as resume_sample

    resume = resume_sample()
    resume["style"] = {"fonts": {"signature": {"size": 10}}}
    assert any(e.startswith("style.fonts.signature") for e in content.validate(resume))
    letter = sample()
    letter["style"] = {"fonts": {"tags": {"size": 9}}}
    assert any(e.startswith("style.fonts.tags") for e in letter_content.validate(letter))
