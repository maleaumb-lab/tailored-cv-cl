from __future__ import annotations

import pytest

from sample_content import sample
from tailored import api as api_module
from tailored import content, profiles
from tailored.api import Api

NEW_CODES = ("no_profile", "invalid_content", "title_empty", "title_too_long", "invalid_meta")


@pytest.fixture
def api(conn, monkeypatch):
    monkeypatch.setattr(api_module, "system_language", lambda: "en")
    return Api(conn)


def ok(env):
    assert env["ok"] is True, env
    return env["data"]


def err(env):
    assert env["ok"] is False, env
    assert set(env["error"]) >= {"code", "message"}
    return env["error"]


def open_new(api, name="Camille"):
    profile = ok(api.profile_create(name))
    ok(api.profile_open(profile["id"]))
    return profile


def new_doc(api, title="My résumé", language="en"):
    return ok(api.document_create("resume", title, language))


def test_new_error_codes_are_registered():
    for code in NEW_CODES:
        assert code in api_module.ERROR_CODES


def test_every_method_needs_an_open_profile(api):
    calls = [
        lambda: api.documents_list("resume"),
        lambda: api.document_get("x"),
        lambda: api.document_create("resume", "T", "en"),
        lambda: api.document_save("x", content.new_resume("en"), "classic", None),
        lambda: api.document_rename("x", "T"),
        lambda: api.document_duplicate("x", "T"),
        lambda: api.document_delete("x"),
        lambda: api.document_set_meta("x", {}),
        lambda: api.document_versions("x"),
        lambda: api.document_version_get("x", "y"),
    ]
    for call in calls:
        assert err(call())["code"] == "no_profile"


def test_create_list_get(api):
    open_new(api)
    assert ok(api.documents_list("resume")) == []
    created = new_doc(api, "  Spaced  ")
    assert created["title"] == "Spaced" and created["kind"] == "resume" and "content" not in created
    listed = ok(api.documents_list("resume"))
    assert [d["id"] for d in listed] == [created["id"]]
    got = ok(api.document_get(created["id"]))
    assert got["content"]["kind"] == "resume" and got["content"]["language"] == "en"
    assert [s["type"] for s in got["content"]["sections"]] == ["summary", "experience", "education", "skills"]
    assert ok(api.document_create("resume", "Français", "fr")) and ok(api.documents_list("resume"))[0]["language"] == "fr"


def test_create_checks_its_inputs(api):
    open_new(api)
    assert err(api.document_create("resume", "", "en"))["code"] == "title_empty"
    assert err(api.document_create("resume", None, "en"))["code"] == "title_empty"
    assert err(api.document_create("resume", "x" * 121, "en"))["code"] == "title_too_long"
    assert err(api.document_create("resume", "T", "de"))["code"] == "bad_request"
    assert err(api.document_create("letter", "T", "de"))["code"] == "bad_request"
    assert err(api.document_create("poster", "T", "en"))["code"] == "bad_request"
    assert err(api.documents_list("poster"))["code"] == "bad_request"
    assert ok(api.documents_list("letter")) == []


def test_save_round_trip_and_versions(api):
    open_new(api)
    doc = new_doc(api)
    new = sample()
    saved = ok(api.document_save(doc["id"], new, "modern", "after the interview"))
    assert saved["template"] == "modern" and "content" not in saved
    got = ok(api.document_get(doc["id"]))
    assert got["content"] == sample() and got["template"] == "modern"
    versions = ok(api.document_versions(doc["id"]))
    assert len(versions) == 1 and versions[0]["note"] == "after the interview"
    old = ok(api.document_version_get(doc["id"], versions[0]["id"]))
    assert old["content"] == sample() and old["template"] == "modern"
    ok(api.document_save(doc["id"], new, "classic"))  # note is optional
    assert len(ok(api.document_versions(doc["id"]))) == 2


def test_save_refuses_invalid_content_with_the_list_of_problems(api):
    open_new(api)
    doc = new_doc(api)
    bad = content.new_resume("en")
    bad["header"]["name"] = "x" * 201
    bad["sections"][0]["type"] = "banana"
    error = err(api.document_save(doc["id"], bad, "classic", None))
    assert error["code"] == "invalid_content"
    assert "header.name" in error["message"]
    assert len(error["data"]["errors"]) == 2
    assert err(api.document_save(doc["id"], "text", "classic", None))["code"] == "invalid_content"
    assert err(api.document_save(doc["id"], None, "classic", None))["code"] == "invalid_content"
    assert err(api.document_save(doc["id"], content.new_resume("en"), 5, None))["code"] == "bad_request"
    assert ok(api.document_versions(doc["id"])) == []


def test_rename_duplicate_delete(api):
    open_new(api)
    doc = new_doc(api, "Original")
    assert ok(api.document_rename(doc["id"], "Renamed"))["title"] == "Renamed"
    assert err(api.document_rename(doc["id"], " "))["code"] == "title_empty"
    copy = ok(api.document_duplicate(doc["id"], "Copy"))
    assert copy["id"] != doc["id"] and copy["title"] == "Copy"
    assert len(ok(api.documents_list("resume"))) == 2
    assert ok(api.document_delete(doc["id"])) is None
    assert [d["id"] for d in ok(api.documents_list("resume"))] == [copy["id"]]
    assert err(api.document_get(doc["id"]))["code"] == "not_found"
    assert err(api.document_delete(doc["id"]))["code"] == "not_found"


def test_set_meta(api):
    open_new(api)
    doc = new_doc(api)
    out = ok(api.document_set_meta(doc["id"], {"category": "specific", "company": " Acme ", "role": "Rep"}))
    assert (out["category"], out["company"], out["role"], out["industry"]) == ("specific", "Acme", "Rep", None)
    assert ok(api.documents_list("resume"))[0]["company"] == "Acme"
    out = ok(api.document_set_meta(doc["id"], {"company": "", "industry": "Logistics"}))
    assert out["company"] is None and out["industry"] == "Logistics" and out["role"] == "Rep"
    assert ok(api.document_set_meta(doc["id"], {}))["role"] == "Rep"


@pytest.mark.parametrize(
    "meta",
    [{"category": "weird"}, {"company": "x" * 121}, {"role": 5}, {"colour": "red"}, "text", None, ["a"]],
)
def test_set_meta_refuses_bad_input(api, meta):
    open_new(api)
    doc = new_doc(api)
    assert err(api.document_set_meta(doc["id"], meta))["code"] == "invalid_meta"
    assert ok(api.documents_list("resume"))[0]["category"] is None


@pytest.mark.parametrize("bad", [None, 5, {}, [], True])
def test_non_string_ids_are_not_found_never_a_crash(api, bad):
    open_new(api)
    for call in (
        lambda: api.document_get(bad),
        lambda: api.document_rename(bad, "T"),
        lambda: api.document_duplicate(bad, "T"),
        lambda: api.document_delete(bad),
        lambda: api.document_versions(bad),
        lambda: api.document_version_get(bad, bad),
        lambda: api.document_set_meta(bad, {}),
        lambda: api.document_save(bad, content.new_resume("en"), "classic", None),
    ):
        assert err(call())["code"] == "not_found"


def test_documents_never_cross_profiles(api):
    first = open_new(api, "First")
    mine = new_doc(api, "Same title")
    ok(api.document_save(mine["id"], sample(), "classic", "v1"))
    version_id = ok(api.document_versions(mine["id"]))[0]["id"]
    second = open_new(api, "Second")
    theirs = new_doc(api, "Same title")
    assert [d["id"] for d in ok(api.documents_list("resume"))] == [theirs["id"]]
    for call in (
        lambda: api.document_get(mine["id"]),
        lambda: api.document_save(mine["id"], content.new_resume("en"), "classic", None),
        lambda: api.document_rename(mine["id"], "Hijack"),
        lambda: api.document_duplicate(mine["id"], "Copy"),
        lambda: api.document_delete(mine["id"]),
        lambda: api.document_set_meta(mine["id"], {"company": "x"}),
        lambda: api.document_versions(mine["id"]),
        lambda: api.document_version_get(mine["id"], version_id),
    ):
        assert err(call())["code"] == "not_found"
    ok(api.profile_open(first["id"]))
    got = ok(api.document_get(mine["id"]))
    assert got["title"] == "Same title" and got["content"] == sample()
    assert second["id"] != first["id"]


def test_deleting_the_open_profile_closes_documents(api):
    profile = open_new(api)
    new_doc(api)
    ok(api.profile_delete(profile["id"], profile["name"]))
    assert err(api.documents_list("resume"))["code"] == "no_profile"


def test_a_profile_deleted_elsewhere_gives_not_found_not_a_crash(api, conn):
    profile = open_new(api)
    profiles.delete(conn, profile["id"], profile["name"])  # the open id is now stale
    assert err(api.document_create("resume", "T", "en"))["code"] == "not_found"
    assert ok(api.documents_list("resume")) == []


def test_the_browser_mock_answers_every_document_method():
    import re
    from pathlib import Path

    bridge = (
        Path(__file__).resolve().parents[1] / "src" / "tailored" / "ui" / "js" / "bridge.js"
    ).read_text(encoding="utf-8")
    methods = [
        n for n in dir(Api) if (n.startswith("document_") or n == "documents_list")
    ]
    # + document_photo, document_export_pdf, document_reveal_export, document_photo_choose,
    # document_photo_add_dropped
    assert len(methods) == 15
    for name in methods:
        assert re.search(r"^\s+(async )?%s\(" % name, bridge, re.MULTILINE), name


# ---------------------------------------------------------------------------
# A lone half of a surrogate pair, or a broken label, never makes a save fail

B1 = "sections.s2.entries.e2.bullets.b1.text"


def b1(doc):
    section = next(s for s in doc["sections"] if s["id"] == "s2")
    entry = next(e for e in section["entries"] if e["id"] == "e2")
    return next(b for b in entry["bullets"] if b["id"] == "b1")


def test_save_drops_lone_surrogates_from_the_text_and_succeeds(api):
    open_new(api)
    doc = new_doc(api)
    new = sample()
    b1(new)["text"] = "Team spirit \ud83d yes \U0001F642"
    saved = ok(api.document_save(doc["id"], new, "classic", None))
    assert "labels_changed" not in saved
    got = ok(api.document_get(doc["id"]))
    assert b1(got["content"])["text"] == "Team spirit  yes \U0001F642"
    assert "repair_notes" not in got
    assert b1(new)["text"] == "Team spirit \ud83d yes \U0001F642", "the given content is not changed in place"


def test_save_with_broken_labels_keeps_the_text_and_says_so(api):
    open_new(api)
    doc = new_doc(api)
    new = sample()
    b1(new)["text"] = "Team spirit \U0001F642es"
    new["labels"] = [
        {"id": "l1", "group_id": "g", "path": B1, "start": 5, "end": 13, "text": "spirit \ud83d"},
        {"id": "l2", "group_id": "g", "path": B1, "start": 0, "end": 4, "text": "Team"},
        {"id": "l3", "group_id": "g", "path": B1, "start": 0, "end": 2, "text": "nope"},
    ]
    saved = ok(api.document_save(doc["id"], new, "classic", None))
    assert saved["labels_changed"] == 2
    got = ok(api.document_get(doc["id"]))
    assert b1(got["content"])["text"] == "Team spirit \U0001F642es"
    # the lone half leaves the label text first: the label keeps "spirit ", where it now is
    assert [(x["id"], x["text"]) for x in got["content"]["labels"]] == [("l1", "spirit "), ("l2", "Team")]
    assert saved["labels"] == got["content"]["labels"]
    assert "repair_notes" not in got


def test_save_with_a_lone_surrogate_in_a_label_and_its_bullet(api):
    open_new(api)
    doc = new_doc(api)
    new = sample()
    b1(new)["text"] = "Lead \ud83d now"
    new["labels"] = [{"id": "l1", "group_id": "g", "path": B1, "start": 0, "end": 6, "text": "Lead \ud83d"}]
    saved = ok(api.document_save(doc["id"], new, "classic", None))
    got = ok(api.document_get(doc["id"]))["content"]
    assert b1(got)["text"] == "Lead  now"
    assert saved["labels_changed"] == 1 and got["labels"] == saved["labels"]
    assert all("\ud800" > c or c > "\udfff" for x in got["labels"] for c in x["text"])


def test_a_letter_with_a_lone_surrogate_saves_too(api):
    open_new(api)
    doc = ok(api.document_create("letter", "My letter", "en"))
    letter = ok(api.document_get(doc["id"]))["content"]
    letter["paragraphs"][0]["text"] = "Dear \udc00team"
    ok(api.document_save(doc["id"], letter, "classic", None))
    got = ok(api.document_get(doc["id"]))["content"]
    assert got["paragraphs"][0]["text"] == "Dear team"
