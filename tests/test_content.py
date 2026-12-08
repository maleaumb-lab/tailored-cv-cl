from __future__ import annotations

import pytest

from sample_content import clone, sample
from tailored import content
from tailored.content import ContentError


def minimal():
    return content.new_resume("en", "Camille Durand")


# ---------- new_id, new_resume ----------


def test_new_id_is_short_and_unique():
    ids = {content.new_id() for _ in range(500)}
    assert len(ids) == 500
    assert all(isinstance(i, str) and len(i) == 8 for i in ids)


@pytest.mark.parametrize(
    "language,titles",
    [
        ("en", ["Summary", "Experience", "Education", "Skills"]),
        ("fr", ["Profil", "Expérience", "Formation", "Compétences"]),
    ],
)
def test_new_resume_is_valid_with_default_sections(language, titles):
    doc = content.new_resume(language, "Camille Durand")
    assert content.validate(doc) == []
    assert doc["schema"] == 1 and doc["kind"] == "resume" and doc["language"] == language
    assert doc["header"]["name"] == "Camille Durand"
    assert doc["header"]["photo"] is None and doc["header"]["contacts"] == []
    assert [s["type"] for s in doc["sections"]] == ["summary", "experience", "education", "skills"]
    assert [s["title"] for s in doc["sections"]] == titles
    assert all(s["entries"] == [] and s["visible"] is True for s in doc["sections"])


def test_new_resume_ids_differ_between_calls():
    a, b = minimal(), minimal()
    assert a["sections"][0]["id"] != b["sections"][0]["id"]


def test_new_resume_rejects_unknown_language():
    with pytest.raises(ContentError):
        content.new_resume("de")


# ---------- validate ----------


def test_sample_resume_is_valid():
    assert content.validate(sample()) == []


def test_sample_resume_is_realistic():
    doc = sample()
    assert doc["header"]["name"] == "Camille Durand"
    by_type = {s["type"]: s for s in doc["sections"]}
    assert len(by_type["experience"]["entries"]) == 3
    assert len(by_type["education"]["entries"]) == 2
    assert all(e["bullets"] for e in by_type["experience"]["entries"])
    text = repr(doc)
    assert "**" in text and "](https://example.com" in text
    assert any(e["tags"] for e in by_type["skills"]["entries"])
    assert by_type["languages"]["entries"] and by_type["interests"]["entries"]


@pytest.mark.parametrize("value", ["x", None, 3, [], [1]])
def test_validate_rejects_non_dict(value):
    errors = content.validate(value)
    assert errors and "content" in errors[0]


def test_validate_names_the_path_of_each_problem():
    doc = minimal()
    doc["sections"][1]["entries"].append(
        {
            "id": "x1", "visible": True, "title": 5, "organisation": "", "place": "",
            "start": "", "end": "", "link": "", "tags": [], "text": "", "bullets": [],
        }
    )
    errors = content.validate(doc)
    assert len(errors) == 1
    assert errors[0].startswith("sections[1].entries[0].title")


@pytest.mark.parametrize(
    "mutate,path",
    [
        (lambda d: d.update(schema=2), "schema"),
        (lambda d: d.update(schema=True), "schema"),
        (lambda d: d.update(kind="letter"), "kind"),
        (lambda d: d.update(language="de"), "language"),
        (lambda d: d.pop("header"), "header"),
        (lambda d: d.update(header=[]), "header"),
        (lambda d: d["header"].update(name=None), "header.name"),
        (lambda d: d["header"].update(name="x" * 201), "header.name"),
        (lambda d: d["header"].update(title="x" * 201), "header.title"),
        (lambda d: d["header"].update(photo=4), "header.photo"),
        (lambda d: d["header"].update(photo="../secret.png"), "header.photo"),
        (lambda d: d["header"].update(photo="a/b.png"), "header.photo"),
        (lambda d: d["header"].update(photo=""), "header.photo"),
        (lambda d: d["header"].update(contacts={}), "header.contacts"),
        (lambda d: d["header"].update(contacts=[{"id": "c%d" % i, "type": "email", "label": "a", "url": ""} for i in range(13)]), "header.contacts"),
        (lambda d: d["header"].update(contacts=[{"id": "c1", "type": "fax", "label": "a", "url": ""}]), "header.contacts[0].type"),
        (lambda d: d["header"].update(contacts=[{"id": "c1", "type": "email", "label": "a" * 201, "url": ""}]), "header.contacts[0].label"),
        (lambda d: d["header"].update(contacts=[{"id": "c1", "type": "email", "label": "a", "url": "u" * 2001}]), "header.contacts[0].url"),
        (lambda d: d["header"].update(contacts=[{"id": "c1", "type": "email", "label": "a", "url": "", "x": 1}]), "header.contacts[0]"),
        (lambda d: d.update(sections="x"), "sections"),
        (lambda d: d.update(sections=[minimal()["sections"][0]] * 1 + [{}] * 0 + [dict(minimal()["sections"][0], id="z%d" % i) for i in range(40)]), "sections"),
        (lambda d: d["sections"].append(5), "sections[4]"),
        (lambda d: d["sections"][0].update(type="banana"), "sections[0].type"),
        (lambda d: d["sections"][0].update(title="t" * 201), "sections[0].title"),
        (lambda d: d["sections"][0].update(visible="yes"), "sections[0].visible"),
        (lambda d: d["sections"][0].update(visible=1), "sections[0].visible"),
        (lambda d: d["sections"][0].update(entries=None), "sections[0].entries"),
        (lambda d: d["sections"][0].update(id=""), "sections[0].id"),
        (lambda d: d["sections"][0].update(id=7), "sections[0].id"),
        (lambda d: d["sections"][0].update(id="bad id!"), "sections[0].id"),
        (lambda d: d["sections"][0].update(extra=1), "sections[0]"),
        (lambda d: d.update(extra=1), "content"),
        (lambda d: d["sections"][1].update(id=d["sections"][0]["id"]), "sections[1].id"),
    ],
)
def test_validate_flags_each_wrong_value_with_its_path(mutate, path):
    doc = minimal()
    mutate(doc)
    errors = content.validate(doc)
    assert errors, "expected an error"
    assert any(e.startswith(path) for e in errors), (path, errors)


def entry(**over):
    base = {
        "id": "e%s" % over.pop("n", 1), "visible": True, "title": "t", "organisation": "",
        "place": "", "start": "", "end": "", "link": "", "tags": [], "text": "", "bullets": [],
    }
    base.update(over)
    return base


@pytest.mark.parametrize(
    "over,path",
    [
        ({"title": "x" * 201}, "title"),
        ({"organisation": "x" * 201}, "organisation"),
        ({"place": "x" * 201}, "place"),
        ({"start": "x" * 201}, "start"),
        ({"end": "x" * 201}, "end"),
        ({"link": "x" * 2001}, "link"),
        ({"text": "x" * 2001}, "text"),
        ({"text": 5}, "text"),
        ({"visible": None}, "visible"),
        ({"tags": "a"}, "tags"),
        ({"tags": ["x"] * 21}, "tags"),
        ({"tags": [3]}, "tags[0]"),
        ({"tags": ["x" * 201]}, "tags[0]"),
        ({"bullets": [{"id": "b%d" % i, "text": "x"} for i in range(31)]}, "bullets"),
        ({"bullets": [{"id": "b1", "text": "x" * 2001}]}, "bullets[0].text"),
        ({"bullets": [{"id": "b1", "text": 1}]}, "bullets[0].text"),
        ({"bullets": ["x"]}, "bullets[0]"),
        ({"bullets": [{"id": "b1", "text": "x", "y": 1}]}, "bullets[0]"),
        ({"bullets": [{"id": "b1"}]}, "bullets[0].text"),
        ({"surprise": 1}, "sections[1].entries[0]"),
    ],
)
def test_validate_entry_fields(over, path):
    doc = minimal()
    doc["sections"][1]["entries"].append(entry(**over))
    errors = content.validate(doc)
    full = path if path.startswith("sections") else "sections[1].entries[0]." + path
    assert any(e.startswith(full) for e in errors), (full, errors)


def test_validate_accepts_limits_exactly():
    doc = minimal()
    doc["header"]["name"] = "n" * 200
    doc["header"]["contacts"] = [
        {"id": "c%d" % i, "type": "other", "label": "l", "url": ""} for i in range(12)
    ]
    entries = [
        entry(n=i, text="x" * 2000, title="t" * 200, tags=["a"] * 20,
              bullets=[{"id": "b%d_%d" % (i, j), "text": "y" * 2000} for j in range(30)])
        for i in range(60)
    ]
    doc["sections"][1]["entries"] = entries
    for i in range(36):
        doc["sections"].append(
            {"id": "x%d" % i, "type": "custom", "title": "", "visible": True, "entries": []}
        )
    assert len(doc["sections"]) == 40
    assert content.validate(doc) == []


def test_validate_counts_characters_not_bytes():
    doc = minimal()
    doc["header"]["name"] = "é" * 200
    assert content.validate(doc) == []
    doc["header"]["name"] = "😀" * 201
    assert content.validate(doc)


def test_validate_requires_ids_unique_across_the_document():
    doc = minimal()
    doc["sections"][1]["entries"].append(
        entry(id=doc["sections"][0]["id"], bullets=[{"id": "b1", "text": "x"}])
    )
    assert any("duplicate" in e for e in content.validate(doc))


# ---------- repair ----------


@pytest.mark.parametrize("value", ["x", None, 3, [], [{"sections": []}]])
def test_repair_rejects_non_dict(value):
    with pytest.raises(ContentError):
        content.repair(value)


@pytest.mark.parametrize("value", [{}, {"sections": None}, {"sections": "x"}, {"sections": {}}])
def test_repair_rejects_missing_sections_list(value):
    with pytest.raises(ContentError):
        content.repair(value)


def test_repair_of_valid_content_is_identity_without_notes():
    doc = sample()
    fixed, notes = content.repair(clone(doc))
    assert fixed == doc
    assert notes == []


def test_repair_is_idempotent():
    bad = {"sections": [{"type": "nonsense", "entries": [{"title": 4, "bullets": ["a", {"text": "b"}]}]}]}
    once, _ = content.repair(bad)
    twice, notes = content.repair(clone(once))
    assert once == twice and notes == []


def test_repair_fills_ids_and_defaults():
    broken = {
        "sections": [
            {"title": "Work", "type": "experience",
             "entries": [{"title": "Sales", "bullets": [{"text": "Did things"}]}]},
        ]
    }
    fixed, notes = content.repair(broken)
    assert content.validate(fixed) == []
    section = fixed["sections"][0]
    entry_ = section["entries"][0]
    assert section["id"] and entry_["id"] and entry_["bullets"][0]["id"]
    assert section["visible"] is True and entry_["visible"] is True
    assert entry_["organisation"] == "" and entry_["tags"] == []
    assert fixed["schema"] == 1 and fixed["kind"] == "resume" and fixed["language"] == "en"
    assert fixed["header"]["name"] == "" and fixed["header"]["contacts"] == []
    assert fixed["header"]["photo"] is None
    assert notes and all(isinstance(n, str) and n for n in notes)


def test_repair_maps_unknown_section_type_to_custom():
    fixed, notes = content.repair({"sections": [{"id": "s1", "type": "hobbies", "title": "Fun", "entries": []}]})
    assert fixed["sections"][0]["type"] == "custom"
    assert fixed["sections"][0]["title"] == "Fun"
    assert any("custom" in n for n in notes)


def test_repair_drops_unknown_keys_and_says_so():
    doc = sample()
    doc["surprise"] = 1
    doc["header"]["x"] = 2
    doc["sections"][0]["entries"][0]["y"] = 3
    fixed, notes = content.repair(doc)
    assert content.validate(fixed) == []
    assert "surprise" not in fixed and "x" not in fixed["header"]
    assert "y" not in fixed["sections"][0]["entries"][0]
    assert any("unknown" in n for n in notes)


def test_repair_deduplicates_ids_keeping_the_first():
    doc = minimal()
    first = doc["sections"][0]["id"]
    doc["sections"][1]["id"] = first
    doc["sections"][2]["entries"].append(entry(id=first, n=9))
    fixed, notes = content.repair(doc)
    assert content.validate(fixed) == []
    assert fixed["sections"][0]["id"] == first
    assert fixed["sections"][1]["id"] != first
    assert fixed["sections"][2]["entries"][0]["id"] != first
    assert any("duplicate" in n for n in notes)


def test_repair_replaces_invalid_ids():
    doc = minimal()
    doc["sections"][0]["id"] = "bad id!"
    doc["sections"][1]["id"] = 12
    fixed, _ = content.repair(doc)
    assert content.validate(fixed) == []


def test_repair_truncates_strings_and_lists():
    doc = minimal()
    doc["header"]["name"] = "n" * 500
    doc["sections"][1]["entries"] = [
        entry(n=i, text="x" * 3000, tags=["t"] * 30,
              bullets=[{"id": "b%d_%d" % (i, j), "text": "y"} for j in range(40)])
        for i in range(70)
    ]
    fixed, notes = content.repair(doc)
    assert content.validate(fixed) == []
    assert len(fixed["header"]["name"]) == 200
    assert len(fixed["sections"][1]["entries"]) == 60
    e0 = fixed["sections"][1]["entries"][0]
    assert len(e0["text"]) == 2000 and len(e0["tags"]) == 20 and len(e0["bullets"]) == 30
    assert any("truncated" in n.lower() for n in notes)


def test_repair_truncates_sections_and_contacts():
    doc = minimal()
    doc["sections"] = [
        {"id": "s%d" % i, "type": "custom", "title": "", "visible": True, "entries": []}
        for i in range(45)
    ]
    doc["header"]["contacts"] = [
        {"id": "c%d" % i, "type": "email", "label": "a", "url": ""} for i in range(15)
    ]
    fixed, _ = content.repair(doc)
    assert len(fixed["sections"]) == 40 and len(fixed["header"]["contacts"]) == 12
    assert content.validate(fixed) == []


def test_repair_fixes_wrong_types():
    broken = {
        "language": "klingon",
        "header": "oops",
        "sections": [
            "not a dict",
            {"id": "s1", "type": "skills", "title": 5, "visible": "yes",
             "entries": [
                 {"id": "e1", "tags": "a, b", "bullets": "x", "text": None, "title": 12},
                 "junk",
                 {"id": "e2", "tags": ["ok", 3, None], "bullets": ["plain bullet"]},
             ]},
        ],
    }
    fixed, notes = content.repair(broken)
    assert content.validate(fixed) == []
    assert fixed["language"] == "en" and fixed["header"]["name"] == ""
    assert len(fixed["sections"]) == 1
    entries = fixed["sections"][0]["entries"]
    assert len(entries) == 2
    assert entries[1]["tags"] == ["ok"]
    assert entries[1]["bullets"][0]["text"] == "plain bullet"
    assert notes


def test_repair_keeps_valid_photo_and_blanks_unsafe_one():
    doc = minimal()
    doc["header"]["photo"] = "photo-1.png"
    assert content.repair(clone(doc))[0]["header"]["photo"] == "photo-1.png"
    doc["header"]["photo"] = "../../etc/passwd"
    assert content.repair(clone(doc))[0]["header"]["photo"] is None


def test_photo_visible_is_optional_and_a_yes_or_no():
    doc = sample()
    doc["header"]["photo"] = "photo-1.png"
    assert "photo_visible" not in doc["header"]  # an older document: valid, photo shown
    assert content.validate(doc) == []
    for value in (True, False):
        doc["header"]["photo_visible"] = value
        assert content.validate(doc) == []
        fixed, notes = content.repair(clone(doc))
        assert fixed["header"]["photo_visible"] is value and notes == []
    for bad in (0, 1, "false", None, []):
        doc["header"]["photo_visible"] = bad
        assert any(e.startswith("header.photo_visible:") for e in content.validate(doc)), bad
        fixed, notes = content.repair(clone(doc))
        assert "photo_visible" not in fixed["header"] and notes  # dropped: shown, as without it
        assert content.validate(fixed) == []


def test_repair_drops_photo_visible_without_a_photo():
    # (A photo dropped on import, data_archive: the empty slot must show in the editor.)
    doc = sample()
    doc["header"]["photo"] = None
    doc["header"]["photo_visible"] = False
    assert content.validate(doc) == []
    fixed, notes = content.repair(clone(doc))
    assert "photo_visible" not in fixed["header"] and notes == []  # nothing to tell: nothing lost


def test_repair_leaves_an_older_header_without_photo_visible():
    doc = sample()
    doc["header"]["photo"] = "photo-1.png"
    fixed, notes = content.repair(clone(doc))
    assert "photo_visible" not in fixed["header"] and notes == []
    assert fixed == doc


def test_validate_rejects_id_and_photo_with_a_trailing_newline():
    doc = minimal()
    doc["sections"][0]["id"] = "abc\n"
    doc["header"]["photo"] = "x.png\n"
    errors = content.validate(doc)
    assert any(e.startswith("sections[0].id:") for e in errors), errors
    assert any(e.startswith("header.photo:") for e in errors), errors


def test_repair_replaces_id_and_drops_photo_with_a_trailing_newline():
    doc = minimal()
    doc["sections"][0]["id"] = "abc\n"
    doc["header"]["photo"] = "x.png\n"
    fixed, notes = content.repair(doc)
    assert content.validate(fixed) == []
    assert fixed["sections"][0]["id"] != "abc\n" and "\n" not in fixed["sections"][0]["id"]
    assert fixed["header"]["photo"] is None
    assert notes


def test_repair_contact_unknown_type_becomes_other():
    doc = minimal()
    doc["header"]["contacts"] = [{"id": "c1", "type": "fax", "label": "x"}]
    fixed, _ = content.repair(doc)
    assert fixed["header"]["contacts"][0]["type"] == "other"
    assert fixed["header"]["contacts"][0]["url"] == ""


def test_repair_does_not_mutate_its_input():
    doc = {"sections": [{"type": "nonsense", "entries": [{"title": "x"}]}]}
    before = clone(doc)
    content.repair(doc)
    assert doc == before
