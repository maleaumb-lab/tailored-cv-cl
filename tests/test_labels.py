"""Keyword labels in a document: validate and repair for both kinds (labels.py)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from sample_content import clone, sample
from tailored import content, labels, letter_content

LETTER_PATH = Path(__file__).resolve().parents[1] / "src" / "tailored" / "ui" / "fixtures" / "sample_letter_en.json"
B1 = "sections.s2.entries.e2.bullets.b1.text"


def letter():
    return json.loads(LETTER_PATH.read_text(encoding="utf-8"))


def label(path, text, field_text, group="g1", lid="l1", start=None):
    at = field_text.index(text) if start is None else start
    return {"id": lid, "group_id": group, "path": path, "start": at, "end": at + len(text), "text": text}


def resume_with(*items):
    doc = sample()
    doc["labels"] = list(items)
    return doc


def bullet(doc, bid="b1"):
    for s in doc["sections"]:
        for e in s["entries"]:
            for b in e["bullets"]:
                if b["id"] == bid:
                    return b
    raise KeyError(bid)


# ---------------------------------------------------------------------------
# A document without labels is exactly as before


def test_without_labels_nothing_changes():
    doc = sample()
    assert content.validate(doc) == []
    fixed, notes = content.repair(doc)
    assert fixed == doc and notes == []
    assert "labels" not in fixed


def test_an_empty_list_is_valid_and_kept():
    doc = resume_with()
    assert content.validate(doc) == []
    assert content.repair(doc) == (doc, [])


def test_valid_labels_are_kept_exactly():
    doc = sample()
    text = bullet(doc)["text"]
    doc["labels"] = [
        label(B1, "export revenue", text),
        label("header.title", "Sales Manager", doc["header"]["title"], lid="l2", group="g2"),
        label("sections.s4.entries.e8.tags.0", "Salesforce", "Salesforce", lid="l3"),
    ]
    assert content.validate(doc) == []
    assert content.repair(doc) == (doc, [])


# ---------------------------------------------------------------------------
# validate: hostile values


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda l: l.update(extra=1), "unknown key"),
        (lambda l: l.pop("text"), "missing"),
        (lambda l: l.update(id="bad id!"), "letters, digits"),
        (lambda l: l.update(group_id=7), "letters, digits"),
        (lambda l: l.update(path="header.name"), "cannot carry labels"),
        (lambda l: l.update(path="header.contacts.c1.label"), "cannot carry labels"),
        (lambda l: l.update(path="sections.s9.title"), "names no field"),
        (lambda l: l.update(start=True), "whole numbers"),
        (lambda l: l.update(start=1.0), "whole numbers"),
        (lambda l: l.update(end=10 ** 6), "whole numbers"),
        (lambda l: l.update(start=5, end=5), "whole numbers"),
        (lambda l: l.update(text="nope"), "not the text"),
        (lambda l: l.update(text=""), "1 to 200"),
        (lambda l: l.update(text="x" * 201), "1 to 200"),
    ],
)
def test_validate_names_each_problem(change, message):
    doc = sample()
    item = label(B1, "export revenue", bullet(doc)["text"])
    change(item)
    doc["labels"] = [item]
    errors = content.validate(doc)
    assert any(message in e for e in errors), errors
    assert all(e.startswith("labels") for e in errors)


def test_validate_refuses_a_list_that_is_not_one_or_too_long():
    doc = resume_with()
    doc["labels"] = {"a": 1}
    assert content.validate(doc) == ["labels: must be a list"]
    doc = sample()
    text = bullet(doc)["text"]
    doc["labels"] = [label(B1, "export", text, lid="l%d" % i) for i in range(301)]
    assert any("at most 300" in e for e in content.validate(doc))


def test_validate_refuses_duplicate_ids_and_overlaps():
    doc = sample()
    text = bullet(doc)["text"]
    doc["labels"] = [label(B1, "export revenue", text), label(B1, "revenue from", text, lid="l1")]
    errors = content.validate(doc)
    assert any("duplicate label id" in e for e in errors)
    assert any("overlaps" in e for e in errors)


def test_a_label_may_not_end_inside_a_marker():
    doc = sample()
    b = bullet(doc)
    b["text"] = "Grew sales by **30 %** in a year"
    at = b["text"].index("**30")
    doc["labels"] = [{"id": "l1", "group_id": "g", "path": B1, "start": at + 1, "end": at + 6, "text": b["text"][at + 1:at + 6]}]
    assert any("inside a formatting marker" in e for e in content.validate(doc))
    # the whole bold, markers included, and the text inside the markers are both fine
    for start, end in ((at, at + 8), (at + 2, at + 6)):
        doc["labels"] = [{"id": "l1", "group_id": "g", "path": B1, "start": start, "end": end, "text": b["text"][start:end]}]
        assert content.validate(doc) == [], (start, end)


def test_a_label_on_markers_only_is_refused():
    doc = sample()
    b = bullet(doc)
    b["text"] = "a **b** c"
    doc["labels"] = [{"id": "l1", "group_id": "g", "path": B1, "start": 2, "end": 4, "text": "**"}]
    assert content.validate(doc) != []
    fixed, notes = content.repair(doc)
    assert fixed["labels"] == []  # it shows nothing: it goes


# ---------------------------------------------------------------------------
# repair


def test_repair_drops_what_cannot_be_used_and_says_so():
    doc = sample()
    text = bullet(doc)["text"]
    good = label(B1, "export revenue", text)
    doc["labels"] = [
        "not an object",
        dict(good, id="l2", path="header.name"),
        dict(good, id="l3", group_id=""),
        dict(good, id="l4", text="this text is nowhere"),
        dict(good, id="l5", text=""),
        good,
    ]
    fixed, notes = content.repair(doc)
    assert fixed["labels"] == [good]
    assert content.validate(fixed) == []
    assert any("Dropped 5 label(s)" in n for n in notes), notes


def test_repair_drops_unknown_keys_and_renews_bad_or_duplicate_ids():
    doc = sample()
    text = bullet(doc)["text"]
    doc["labels"] = [dict(label(B1, "export", text), extra=True), dict(label(B1, "revenue", text), id="l1"), dict(label(B1, "euros", text), id="no good")]
    fixed, notes = content.repair(doc)
    ids = [l["id"] for l in fixed["labels"]]
    assert ids[0] == "l1" and len(set(ids)) == 3
    assert content.validate(fixed) == []
    assert any("unknown key" in n for n in notes)


def test_repair_re_anchors_to_the_nearest_occurrence():
    doc = sample()
    b = bullet(doc)
    b["text"] = "Data here, more words, and Data there"
    first, second = b["text"].index("Data"), b["text"].rindex("Data")
    doc["labels"] = [{"id": "l1", "group_id": "g", "path": B1, "start": second + 3, "end": second + 7, "text": "Data"}]
    fixed, notes = content.repair(doc)
    assert fixed["labels"][0]["start"] == second
    assert any("Moved 1 label(s)" in n for n in notes)
    doc["labels"][0].update(start=first + 1, end=first + 5)
    assert content.repair(doc)[0]["labels"][0]["start"] == first


def test_repair_keeps_the_earlier_of_overlapping_labels():
    doc = sample()
    text = bullet(doc)["text"]
    late = label(B1, "revenue from", text, lid="late")
    early = label(B1, "export revenue", text, lid="early")
    doc["labels"] = [late, early]
    fixed, notes = content.repair(doc)
    assert [l["id"] for l in fixed["labels"]] == ["early"]


def test_repair_caps_the_list_and_a_bad_list_goes():
    doc = sample()
    text = bullet(doc)["text"]
    doc["labels"] = [label(B1, "export", text, lid="l%d" % i) for i in range(305)]
    fixed, _ = content.repair(doc)
    assert len(fixed["labels"]) == 1  # 300 kept by the cap, then the overlaps go
    doc["labels"] = "junk"
    fixed, notes = content.repair(doc)
    assert "labels" not in fixed and notes


def test_repair_never_changes_the_text_of_a_field():
    doc = sample()
    before = clone(doc)
    doc["labels"] = [{"id": "l1", "group_id": "g", "path": B1, "start": 0, "end": 9999, "text": "zzz"}]
    fixed, _ = content.repair(doc)
    fixed.pop("labels")
    assert fixed == before


def test_offsets_count_utf16_units_as_the_editor_does():
    doc = sample()
    b = bullet(doc)
    b["text"] = "Rocket \U0001F680 launch plan"
    at = len("Rocket ") + 2  # the rocket counts two
    doc["labels"] = [{"id": "l1", "group_id": "g", "path": B1, "start": at + 1, "end": at + 7, "text": "launch"}]
    assert content.validate(doc) == []
    doc["labels"][0].update(start=at, end=at + 6)  # code points: one too early
    fixed, _ = content.repair(doc)
    assert fixed["labels"][0]["start"] == at + 1


def test_labels_follow_the_repaired_ids():
    doc = sample()
    text = bullet(doc)["text"]
    doc["labels"] = [label(B1, "export", text)]
    doc["sections"][1]["id"] = "bad id!"  # repair gives the section a new id: the path is gone
    fixed, _ = content.repair(doc)
    assert fixed["labels"] == []


# ---------------------------------------------------------------------------
# A cover letter


def test_letter_labels_validate_and_repair():
    doc = letter()
    p2 = doc["paragraphs"][1]
    doc["labels"] = [
        label("paragraphs.%s.text" % p2["id"], "distributor networks", p2["text"]),
        label("subject", "Export Sales Manager", doc["subject"], lid="l2"),
    ]
    assert letter_content.validate(doc) == []
    assert letter_content.repair(doc) == (doc, [])
    doc["labels"].append(label("sender.name", "x", "x", lid="l3", start=0))
    assert any("cannot carry labels" in e for e in letter_content.validate(doc))
    fixed, notes = letter_content.repair(doc)
    assert [l["id"] for l in fixed["labels"]] == ["l1", "l2"]


def test_bold_and_links_count_as_markers():
    text = "See **bold** and [our site](https://example.com) and *it*"
    assert labels.visible_text(text) == "See bold and our site and it"
    t16 = labels.u16(text)
    at = text.index("[our")
    # starting on "[" is an edge (before the link); ending inside "](https..." widens to ")"
    assert labels.snap(t16, at, at + 6) == (at, at + 6)
    end_inside = text.index("](") + 2
    assert labels.snap(t16, at + 1, end_inside) == (at + 1, text.index(")") + 1)


@pytest.mark.parametrize(
    "text, shown",
    [
        ("5 * 3 = 15", "5 * 3 = 15"),
        ("a ** b", "a ** b"),
        ("***x***", "x"),
        ("**unclosed", "**unclosed"),
        ("[label](javascript:alert(1))", "[label](javascript:alert(1))"),
        ("[a](https://x.y) [b](mailto:a@b.c)", "a b"),
        ("*a **b** c*", "a b c"),
        ("x**y**z", "xyz"),
    ],
)
def test_the_visible_text_follows_the_renderer(text, shown):
    # the same texts and results are in tests/js/labels_tests.js (inline.js)
    assert labels.visible_text(text) == shown


@pytest.mark.parametrize("space", ["\x1c", "\x1d", "\x1e", "\x1f", "\x85"])
def test_a_link_url_with_a_character_js_does_not_call_a_space(space):
    # JavaScript's \s has none of these (Python's has them): inline.js draws the link, so do we
    # (the same texts are in tests/js/labels_tests.js)
    assert labels.visible_text("[a](https://x.y/%sz)" % space) == "a"


def test_labelled_texts_are_what_the_page_shows():
    doc = sample()
    b = bullet(doc)
    b["text"] = "Grew sales by **30 %** in a year"
    doc["labels"] = [{"id": "l1", "group_id": "g", "path": B1, "start": 5, "end": 22, "text": b["text"][5:22]}]
    assert content.validate(doc) == []
    assert labels.labelled_texts(doc) == [("g", "sales by 30 %")]


def test_only_rich_fields_treat_markers_as_formatting():
    assert labels.is_rich("sections.s2.entries.e2.bullets.b1.text")
    assert labels.is_rich("sections.s1.entries.e1.text")
    assert labels.is_rich("paragraphs.p1.text")
    assert not labels.is_rich("sections.s4.entries.e8.tags.0")
    assert not labels.is_rich("sections.s2.entries.e2.title")
    # a plain field shows its stars, so a label may start on one
    assert labels.shown_positions("sections.s4.entries.e8.tags.0", "**C**") == [0, 1, 2, 3, 4]
    assert labels.shown_positions("paragraphs.p1.text", "**C**") == [2]


DEMO_PATH = Path(__file__).resolve().parents[1] / "src" / "tailored" / "ui" / "fixtures" / "sample_labels.json"


def demo_labelled(value, items):
    """The sample with the demo labels of fixtures/sample_labels.json (as the mock seeds it)."""
    out = clone(value)
    out["labels"] = []
    for i, item in enumerate(items):
        text = labels.field_texts(out, out["kind"])[item["path"]]
        start = len(labels.u16(text[: text.index(item["text"])]))
        out["labels"].append({"id": "d%d" % i, "group_id": item["group"], "path": item["path"],
                              "start": start, "end": start + len(labels.u16(item["text"])), "text": item["text"]})
    return out


def test_the_demo_labels_of_the_samples_are_valid():
    demo = json.loads(DEMO_PATH.read_text(encoding="utf-8"))
    assert len(demo["groups"]) == 3
    resume = demo_labelled(sample(), demo["resume"])
    assert content.validate(resume) == [] and len(resume["labels"]) == 5
    for lang in ("en", "fr"):
        letter = json.loads((LETTER_PATH.parent / ("sample_letter_%s.json" % lang)).read_text(encoding="utf-8"))
        labelled = demo_labelled(letter, demo["letter_%s" % lang])
        assert letter_content.validate(labelled) == [] and len(labelled["labels"]) == 2


# ---------------------------------------------------------------------------
# A label edge never cuts a character (fix round 2). The same cases are in
# tests/js/labels_tests.js: offset p of each text falls inside a character exactly at these.

CHARACTER_CASES = [
    ("a\U0001F600b", [2]),  # a surrogate pair
    ("éx", [1]),  # a combining accent
    ("\U0001F469‍\U0001F4BB", [1, 2, 3, 4]),  # emoji joined by U+200D
    ("\U0001F1EB\U0001F1F7\U0001F1EB\U0001F1F7", [1, 2, 3, 5, 6, 7]),  # two flags
    ("x‍y", [1, 2]),
    ("\U0001F44D\U0001F3FD", [1, 2, 3]),  # a skin tone
    ("a\ud83d b", []),  # a lone half: no character to keep whole
    ("1️⃣", [1, 2]),  # a keycap
]


@pytest.mark.parametrize("text, inside", CHARACTER_CASES)
def test_an_offset_inside_a_character_is_found_as_in_labels_js(text, inside):
    t16 = labels.u16(text)
    assert [p for p in range(len(t16) + 1) if labels.splits(t16, p)] == inside


def test_snap_moves_an_edge_inside_a_character_outward():
    t16 = labels.u16("Dev \U0001F469‍\U0001F4BB lead")
    assert labels.snap(t16, 5, 7, list(range(len(t16)))) == (4, 9)
    t16 = labels.u16("café bar")
    assert labels.snap(t16, 0, 4, list(range(len(t16)))) == (0, 5)
    t16 = labels.u16("Made in \U0001F1EB\U0001F1F7\U0001F1EB\U0001F1F7")
    assert labels.snap(t16, 10, 14, list(range(len(t16)))) == (8, 16)


def test_a_label_cutting_a_surrogate_pair_is_invalid_then_repaired():
    # the reproduced case: "😀 y" replaced by "🙂" left a label "spirit \ud83d"
    doc = sample()
    bullet(doc)["text"] = "Team spirit \U0001F642es"
    doc["labels"] = [{"id": "l1", "group_id": "g", "path": B1, "start": 5, "end": 13, "text": "spirit \ud83d"}]
    errors = content.validate(doc)
    assert any("half of a character" in e for e in errors), errors
    fixed, _ = content.repair(doc)
    assert content.validate(fixed) == []
    assert fixed["labels"][0]["text"] == "spirit \U0001F642"
    assert [fixed["labels"][0]["start"], fixed["labels"][0]["end"]] == [5, 14]


def test_offsets_that_split_a_pair_are_invalid_even_with_matching_text():
    doc = sample()
    bullet(doc)["text"] = "Go \U0001F680 now"
    doc["labels"] = [{"id": "l1", "group_id": "g", "path": B1, "start": 3, "end": 5, "text": "\U0001F680"}]
    assert content.validate(doc) == []
    doc["labels"] = [{"id": "l1", "group_id": "g", "path": B1, "start": 0, "end": 4, "text": "Go \ud83d"}]
    assert content.validate(doc)
    fixed, _ = content.repair(doc)
    assert fixed["labels"][0]["text"] == "Go \U0001F680" and content.validate(fixed) == []
    # an edge inside the pair with a well-formed text is refused too (snap moves it outward)
    bullet(doc)["text"] = "Go \U0001F680\U0001F680 now"
    doc["labels"] = [{"id": "l1", "group_id": "g", "path": B1, "start": 4, "end": 6, "text": "\ude80\ud83d"}]
    assert content.validate(doc)


def test_a_combining_accent_stays_with_its_letter():
    doc = sample()
    bullet(doc)["text"] = "café bar"
    doc["labels"] = [{"id": "l1", "group_id": "g", "path": B1, "start": 0, "end": 4, "text": "cafe"}]
    assert content.validate(doc)
    fixed, _ = content.repair(doc)
    assert fixed["labels"][0]["text"] == "café"
