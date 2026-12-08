"""Cover letters through the app's plumbing: storage, the Api, doc_io, the PDF export hand-off,
the activity log, Your Data's production history, Analytics and the tailoring refusal."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from sample_content import sample as resume_sample
from tailored import activity, api as api_module, doc_io, documents, job_ads, letter_content, pdf_export, profiles, tailoring
from tailored.api import Api
from tailored.documents import DocumentError
from tailored.tailoring import TailoringError

FIXTURES = Path(__file__).resolve().parents[1] / "src" / "tailored" / "ui" / "fixtures"


def letter(language="en"):
    return json.loads((FIXTURES / ("sample_letter_%s.json" % language)).read_text(encoding="utf-8"))


@pytest.fixture
def api(conn, monkeypatch):
    monkeypatch.setattr(api_module, "system_language", lambda: "en")
    monkeypatch.setenv("TAILORED_NO_REVEAL", "1")
    return Api(conn)


def ok(env):
    assert env["ok"] is True, env
    return env["data"]


def err(env):
    assert env["ok"] is False, env
    return env["error"]


def open_profile(api, name="Camille"):
    profile = ok(api.profile_create(name))
    ok(api.profile_open(profile["id"]))
    return profile["id"]


# ---------- documents.py ----------


@pytest.mark.parametrize("language", ["en", "fr"])
def test_a_letter_round_trips_through_storage_with_versions(conn, language):
    pid = profiles.create(conn, "Camille")["id"]
    doc = documents.create(conn, pid, "letter", "Letter", language, letter(language), template="modern")
    assert doc["kind"] == "letter" and doc["language"] == language
    got = documents.get(conn, pid, doc["id"])
    assert got["content"] == letter(language) and "repair_notes" not in got
    changed = letter(language)
    changed["paragraphs"].append({"id": "p9", "text": "One more.", "hidden": True})
    changed["hidden_blocks"] = ["subject"]
    changed["style"] = {"fonts": {"body": {"family": "georgia", "size": 11}}}
    documents.save(conn, pid, doc["id"], changed, "classic", "after the call")
    assert documents.get(conn, pid, doc["id"])["content"] == changed
    versions = documents.versions(conn, pid, doc["id"])
    assert [v["note"] for v in versions] == ["after the call"]
    old = documents.version_get(conn, pid, doc["id"], versions[0]["id"])
    assert old["content"] == changed and old["template"] == "classic" and "kind" not in old
    assert [d["id"] for d in documents.list_all(conn, pid, "letter")] == [doc["id"]]
    assert documents.list_all(conn, pid, "resume") == []
    copy_ = documents.duplicate(conn, pid, doc["id"], "Copy")
    assert copy_["kind"] == "letter" and documents.get(conn, pid, copy_["id"])["content"] == changed


def test_a_document_never_takes_the_other_kind_of_content(conn):
    pid = profiles.create(conn, "Camille")["id"]
    with pytest.raises(DocumentError) as exc:
        documents.create(conn, pid, "letter", "L", "en", resume_sample())
    assert exc.value.code == "invalid_content"
    with pytest.raises(DocumentError) as exc:
        documents.create(conn, pid, "resume", "R", "en", letter())
    assert exc.value.code == "invalid_content"
    resume = documents.create(conn, pid, "resume", "R", "en", resume_sample())
    mine = documents.create(conn, pid, "letter", "L", "en", letter())
    with pytest.raises(DocumentError) as exc:
        documents.save(conn, pid, resume["id"], letter(), "classic")
    assert exc.value.code == "invalid_content"
    with pytest.raises(DocumentError) as exc:
        documents.save(conn, pid, mine["id"], resume_sample(), "classic")
    assert exc.value.code == "invalid_content"
    bad = letter()
    bad["paragraphs"] = []
    with pytest.raises(DocumentError) as exc:
        documents.save(conn, pid, mine["id"], bad, "classic")
    assert exc.value.code == "invalid_content" and "paragraphs" in str(exc.value)
    assert documents.get(conn, pid, mine["id"])["content"] == letter()


def test_a_damaged_stored_letter_opens_repaired(conn):
    pid = profiles.create(conn, "Camille")["id"]
    doc = documents.create(conn, pid, "letter", "L", "en", letter())
    stored = letter()
    stored["paragraphs"][0]["hidden"] = "maybe"
    stored["extra"] = True
    with conn:
        conn.execute("UPDATE documents SET content_json = ? WHERE id = ?", (json.dumps(stored), doc["id"]))
    got = documents.get(conn, pid, doc["id"])
    assert letter_content.validate(got["content"]) == [] and got["repair_notes"]
    assert got["content"]["paragraphs"][0]["hidden"] is False


def test_a_stored_letter_with_the_old_sender_font_part_still_opens(conn):
    pid = profiles.create(conn, "Camille")["id"]
    doc = documents.create(conn, pid, "letter", "L", "en", letter())
    stored = letter()
    stored["style"] = {"fonts": {"sender": {"size": 10}}}
    with conn:
        conn.execute("UPDATE documents SET content_json = ? WHERE id = ?", (json.dumps(stored), doc["id"]))
    got = documents.get(conn, pid, doc["id"])
    assert letter_content.validate(got["content"]) == []
    assert got["content"]["style"]["fonts"] == {"sender_title": {"size": 10}, "sender_contacts": {"size": 10}}


def test_a_letter_of_one_profile_is_not_found_through_another(conn):
    a = profiles.create(conn, "A")["id"]
    b = profiles.create(conn, "B")["id"]
    doc = documents.create(conn, a, "letter", "L", "en", letter())
    for call in (
        lambda: documents.get(conn, b, doc["id"]),
        lambda: documents.save(conn, b, doc["id"], letter(), "classic"),
        lambda: documents.rename(conn, b, doc["id"], "x"),
        lambda: documents.delete(conn, b, doc["id"]),
        lambda: documents.versions(conn, b, doc["id"]),
    ):
        with pytest.raises(DocumentError) as exc:
            call()
        assert exc.value.code == "not_found"
    assert documents.list_all(conn, b, "letter") == []


# ---------- the Api ----------


@pytest.mark.parametrize("language", ["en", "fr"])
def test_api_creates_a_blank_letter_with_placeholder_wording(api, language):
    open_profile(api)
    created = ok(api.document_create("letter", "My letter", language))
    assert created["kind"] == "letter" and created["language"] == language and "content" not in created
    got = ok(api.document_get(created["id"]))
    assert got["content"] == {**got["content"], "kind": "letter", "language": language}
    assert got["content"]["sender"]["name"] == "" and got["content"]["paragraphs"]
    assert [d["id"] for d in ok(api.documents_list("letter"))] == [created["id"]]
    assert ok(api.documents_list("resume")) == []


def test_api_creates_a_letter_with_the_header_of_a_resume(api, conn):
    pid = open_profile(api)
    resume = documents.create(conn, pid, "resume", "R", "en", resume_sample())
    before = documents.get(conn, pid, resume["id"])
    created = ok(api.document_create("letter", "L", "fr", resume["id"]))
    sender = ok(api.document_get(created["id"]))["content"]["sender"]
    header = resume_sample()["header"]
    assert sender["name"] == header["name"] and sender["title"] == header["title"]
    assert [(c["type"], c["label"], c["url"]) for c in sender["contacts"]] == [
        (c["type"], c["label"], c["url"]) for c in header["contacts"]
    ]
    after = documents.get(conn, pid, resume["id"])
    assert after["content"] == before["content"] and after["updated_at"] == before["updated_at"]


def test_api_create_checks_the_resume_it_copies_from(api, conn):
    pid = open_profile(api)
    other = profiles.create(conn, "Other")["id"]
    theirs = documents.create(conn, other, "resume", "Theirs", "en", resume_sample())
    assert err(api.document_create("letter", "L", "en", theirs["id"]))["code"] == "not_found"
    mine = documents.create(conn, pid, "letter", "Mine", "en", letter())
    assert err(api.document_create("letter", "L", "en", mine["id"]))["code"] == "bad_request"
    assert err(api.document_create("letter", "L", "en", 42))["code"] == "not_found"
    assert err(api.document_create("resume", "R", "en", mine["id"]))["code"] == "bad_request"
    assert err(api.document_create("letter", "", "en"))["code"] == "title_empty"
    assert err(api.document_create("letter", "L", "de"))["code"] == "bad_request"
    assert ok(api.documents_list("letter"))[0]["id"] == mine["id"]


def test_api_saves_a_letter_and_logs_it(api, conn):
    pid = open_profile(api)
    created = ok(api.document_create("letter", "L", "en"))
    saved = ok(api.document_save(created["id"], letter(), "modern", None))
    assert saved["template"] == "modern"
    assert ok(api.document_get(created["id"]))["content"] == letter()
    bad = letter()
    bad["subject"] = 5
    failure = err(api.document_save(created["id"], bad, "modern", None))
    assert failure["code"] == "invalid_content" and "subject" in failure["message"]
    kinds = [e["kind"] for e in activity.list_events(conn, pid, None, 50, 0)]
    assert kinds.count("document_created") == 1 and kinds.count("document_saved") == 1
    production = activity.production(conn, pid)
    assert [(p["title"], p["kind"]) for p in production] == [("L", "letter")]


def test_api_letter_has_no_photo_and_its_pdf_export_prints_it(api, conn, monkeypatch):
    open_profile(api)
    created = ok(api.document_create("letter", "Cover letter Nordvik", "en"))
    assert err(api.document_photo(created["id"]))["code"] == "not_found"
    seen = []

    def export_page(html_path, out_path, query="", **kw):
        seen.append(query)
        from test_doc_export import write_pdf

        write_pdf(out_path, pages=1)
        return Path(out_path)

    monkeypatch.setattr(pdf_export, "export_page", export_page)
    result = ok(api.document_export_pdf(created["id"]))
    assert result["pages"] == 1 and Path(result["path"]).name.startswith("Cover letter Nordvik")
    assert seen and "doc=%s" % created["id"] in seen[0]


def test_a_letter_titled_without_usable_characters_exports_as_letter_and_a_resume_as_resume(api, conn, monkeypatch):
    open_profile(api)

    def export_page(html_path, out_path, query="", **kw):
        from test_doc_export import write_pdf

        write_pdf(out_path, pages=1)
        return Path(out_path)

    monkeypatch.setattr(pdf_export, "export_page", export_page)
    a_letter = ok(api.document_create("letter", "!!!", "en"))
    a_resume = ok(api.document_create("resume", "???", "en"))
    assert Path(ok(api.document_export_pdf(a_letter["id"]))["path"]).name.startswith("letter-")
    assert Path(ok(api.document_export_pdf(a_resume["id"]))["path"]).name.startswith("resume-")


def test_api_applications_take_a_letter_as_the_letter(api, conn):
    pid = open_profile(api)
    resume = documents.create(conn, pid, "resume", "R", "en", resume_sample())
    mine = ok(api.document_create("letter", "L", "en"))
    app = ok(api.application_create({"company": "Nordvik", "resume_document_id": resume["id"], "letter_document_id": mine["id"]}))
    assert app["letter"]["id"] == mine["id"] and app["resume"]["id"] == resume["id"]
    assert ok(api.application_for_document(mine["id"]))["id"] == app["id"]
    wrong = err(api.application_create({"company": "Nordvik", "resume_document_id": mine["id"]}))
    assert wrong["code"] == "invalid"


# ---------- doc_io ----------


def run(argv, capsys):
    code = doc_io.main(argv)
    out = capsys.readouterr()
    return code, out.out, out.err


@pytest.mark.parametrize("language", ["en", "fr"])
def test_doc_io_imports_and_exports_a_letter(conn, tmp_path, capsys, language):
    pid = profiles.create(conn, "Camille")["id"]
    source = tmp_path / "letter.json"
    source.write_text(json.dumps(letter(language), ensure_ascii=False), encoding="utf-8")
    code, out, err_ = run(["import", "--profile", pid, "--title", "Imported letter", "--template", "modern", str(source)], capsys)
    assert (code, err_) == (0, "")
    rows = documents.list_all(conn, pid, "letter")
    assert len(rows) == 1 and rows[0]["template"] == "modern" and rows[0]["id"] in out
    assert documents.list_all(conn, pid, "resume") == []
    target = tmp_path / "out.json"
    code, _, err_ = run(["export", "--profile", pid, "--document", rows[0]["id"], str(target)], capsys)
    assert (code, err_) == (0, "")
    assert json.loads(target.read_text(encoding="utf-8")) == letter(language)
    events = activity.list_events(conn, pid, "document_created", 10, 0)
    assert [e["ref_id"] for e in events] == [rows[0]["id"]]


def test_doc_io_repairs_a_letter_and_refuses_a_photo_for_it(conn, tmp_path, capsys):
    pid = profiles.create(conn, "Camille")["id"]
    damaged = letter()
    damaged["paragraphs"][0]["hidden"] = "x"
    source = tmp_path / "letter.json"
    source.write_text(json.dumps(damaged), encoding="utf-8")
    photo = tmp_path / "me.png"
    photo.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    code, _, err_ = run(["import", "--profile", pid, "--title", "L", "--photo", str(photo), str(source)], capsys)
    assert code == 1 and "photo" in err_
    assert documents.list_all(conn, pid, "letter") == []
    code, out, err_ = run(["import", "--profile", pid, "--title", "L", str(source)], capsys)
    assert (code, err_) == (0, "") and "Repaired" in out
    assert len(documents.list_all(conn, pid, "letter")) == 1


# ---------- tailoring ----------


def test_tailoring_refuses_a_letter_as_its_base_resume(api, conn):
    pid = open_profile(api)
    mine = documents.create(conn, pid, "letter", "L", "en", letter())
    ad = job_ads.add(conn, pid, "Export Sales Manager, Nordics. Nordvik Pumps is hiring a sales lead for the Nordic markets.")
    with pytest.raises(TailoringError) as exc:
        tailoring.start(conn, pid, ad["id"], mine["id"], {"emphasis": "", "angle": "", "notes": "", "topics": []})
    assert exc.value.code == "not_a_resume" and "letter" in str(exc.value)
    failure = err(api.tailoring_start(ad["id"], mine["id"], {"emphasis": "", "angle": "", "notes": "", "topics": []}))
    assert failure["code"] == "not_a_resume"
    assert all(d["kind"] == "resume" for d in ok(api.tailor_choices())["documents"])
