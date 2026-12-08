"""Import endpoints: envelopes, the task, the review, the AI step, confirm and profile isolation."""
from __future__ import annotations

import base64
import json
import time

import pytest

import import_fixtures as F
from tailored import activity, api as api_module, documents, import_ai, paths
from tailored.ai import claude_code, proposals, service
from tailored.api import Api
from tailored.doc_templates import TEMPLATES

COPY_PASTE = {"mode": "copy_paste", "claude": {}, "can_connect": False}
CONNECTED = {"mode": "connected", "claude": {}, "can_connect": True}
NONE = {"mode": "none", "claude": {}, "can_connect": False}
CODES = ("import_no_text", "import_unreadable", "import_macros", "import_too_long", "import_encrypted",
         "import_pages_export", "import_too_long_letter", "import_too_long_resume")


@pytest.fixture
def api(conn, monkeypatch):
    monkeypatch.setattr(api_module, "system_language", lambda: "en")
    monkeypatch.setenv("TAILORED_NO_REVEAL", "1")
    instance = Api(conn)
    instance._ai_cache = dict(COPY_PASTE)
    return instance


def ok(env):
    assert env["ok"] is True, env
    return env["data"]


def err(env):
    assert env["ok"] is False, env
    return env["error"]


def open_new(api, name="Camille"):
    profile = ok(api.profile_create(name))
    ok(api.profile_open(profile["id"]))
    return profile


def add_file(api, path, kind="resume", name=None):
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return ok(api.source_add_dropped(kind, name or path.name, data))


def wait(api, task_id):
    for _ in range(200):
        view = ok(api.task_get(task_id))
        if view["status"] != "running":
            return view
        time.sleep(0.02)
    raise AssertionError("task still running")


def started(api, path, kind="resume", name=None):
    row = add_file(api, path, kind, name)
    begun = ok(api.import_start(row["id"]))
    view = wait(api, begun["task_id"])
    assert view["status"] == "done", view
    return row, begun["import_id"]


def test_codes_are_registered():
    for code in CODES:
        assert code in api_module.ERROR_CODES


def test_every_endpoint_needs_a_profile(api):
    for call in (lambda: api.import_start("x"), lambda: api.import_get("x"), lambda: api.import_update("x", {}),
                 lambda: api.import_ai_prepare("x"), lambda: api.import_ai_apply("x", "y"),
                 lambda: api.import_ai_undo("x"), lambda: api.import_confirm("x"), lambda: api.import_discard("x"),
                 lambda: api.imports_open()):
        assert err(call())["code"] == "no_profile"


def test_word_resume_review_then_confirm(api, tmp_path):
    profile = open_new(api)
    row, import_id = started(api, F.resume_en_docx(tmp_path / "Jordan CV 2026.docx", photo=True))
    view = ok(api.import_get(import_id))
    assert view["ready"] and view["kind"] == "resume" and view["language"] == "en"
    assert view["file_type"] == "docx" and view["layout_warning"] is False
    assert view["title"] == "Jordan CV 2026"
    assert view["to_sort"] == 0 and view["check"]["ok"]
    assert all(line["paths"] or line["to_sort"] for line in view["lines"])
    assert view["photo_url"].startswith("data:image/png;base64,")
    assert view["content"]["header"]["photo"] == "imported-photo.png"
    assert [i["id"] for i in ok(api.imports_open())] == [import_id]
    assert documents.list_all(api._conn, profile["id"], "resume") == []  # nothing saved before confirm

    created = ok(api.import_confirm(import_id, "  "))
    assert created["title"] == "Jordan CV 2026" and created["kind"] == "resume"
    full = documents.get(api._conn, profile["id"], created["id"])
    photo = full["content"]["header"]["photo"]
    assert photo and (paths.profile_photos_dir(profile["id"]) / photo).is_file()
    events = activity.list_events(api._conn, profile["id"], "document_created")
    assert events[0]["ref_id"] == created["id"]
    assert events[0]["data"]["imported_from"] == row["id"] and events[0]["data"]["file"] == "Jordan CV 2026.docx"
    assert err(api.import_get(import_id))["code"] == "not_found"  # gone once saved
    assert ok(api.imports_open()) == []


@pytest.mark.parametrize("template", TEMPLATES)
def test_without_the_photo_and_with_a_title(api, tmp_path, template):
    profile = open_new(api)
    _, import_id = started(api, F.resume_en_docx(tmp_path / "cv.docx", photo=True))
    view = ok(api.import_update(import_id, {"use_photo": False, "template": template}))
    assert view["content"]["header"]["photo"] is None and view["template"] == template
    created = ok(api.import_confirm(import_id, "My imported CV"))
    full = documents.get(api._conn, profile["id"], created["id"])
    assert created["title"] == "My imported CV" and full["template"] == template
    assert full["content"]["header"]["photo"] is None
    assert list(paths.profile_photos_dir(profile["id"]).iterdir()) == []


def test_change_kind_and_language_parses_again(api, tmp_path):
    open_new(api)
    _, import_id = started(api, F.letter_fr_docx(tmp_path / "lettre.docx"), kind="letter")
    view = ok(api.import_get(import_id))
    assert view["kind"] == "letter" and view["language"] == "fr" and view["guessed_kind"] == "letter"
    view = ok(api.import_update(import_id, {"kind": "resume"}))
    assert view["kind"] == "resume" and view["check"]["ok"]
    assert err(api.import_update(import_id, {"kind": "poem"}))["code"] == "bad_request"
    assert err(api.import_update(import_id, {"template": "fancy"}))["code"] == "bad_request"
    view = ok(api.import_update(import_id, {"kind": "letter", "language": "en"}))
    assert view["language"] == "en"


def test_discard_saves_nothing(api, tmp_path, conn):
    profile = open_new(api)
    _, import_id = started(api, F.resume_pdf(tmp_path / "cv.pdf"))
    view = ok(api.import_get(import_id))
    assert view["layout_warning"] is True and view["file_type"] == "pdf"
    before = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    ok(api.import_discard(import_id))
    assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == before == 0
    assert err(api.import_get(import_id))["code"] == "not_found"
    assert profile


def test_a_failed_read_gives_the_code_on_the_task(api, tmp_path):
    open_new(api)
    for builder, code in ((lambda p: F.blank_pdf(p), "import_no_text"),
                          (lambda p: F.pages_file(p), "import_pages_export")):
        name = "scan.pdf" if code == "import_no_text" else "cv.pages"
        row = add_file(api, builder(tmp_path / name))
        begun = ok(api.import_start(row["id"]))
        view = wait(api, begun["task_id"])
        assert view["status"] == "failed" and view["error"] == code, view
        assert ok(api.import_get(begun["import_id"]))["ready"] is False


def test_unknown_file_and_kind(api):
    open_new(api)
    assert err(api.import_start("nope"))["code"] == "not_found"


def test_profiles_never_see_each_other(api, tmp_path):
    open_new(api, "Camille")
    row, import_id = started(api, F.resume_en_docx(tmp_path / "cv.docx"))
    open_new(api, "Jordan")
    assert err(api.import_get(import_id))["code"] == "not_found"
    assert err(api.import_confirm(import_id))["code"] == "not_found"
    assert err(api.import_start(row["id"]))["code"] == "not_found"
    assert ok(api.imports_open()) == []


# ---------- the AI step ----------


def answer_for(view):
    lines = view["lines"]
    return {"kind": "resume", "language": "en", "resume": {
        "name": lines[0]["n"],
        "sections": [{"type": "custom", "entries": [{"text": [line["n"] for line in lines[1:4]]}]}]}}


def test_copy_paste_ai_flow_and_undo(api, tmp_path):
    open_new(api)
    _, import_id = started(api, F.resume_en_docx(tmp_path / "cv.docx"))
    view = ok(api.import_get(import_id))
    request = ok(api.import_ai_prepare(import_id))
    assert request["task"] == import_ai.TASK and request["mode"] == "copy_paste"
    assert "jordan.blake@example.com" not in request["prompt"]
    assert any(s["label_key"] == "import.sent.contacts_withheld" for s in request["sent"])
    assert err(api.import_ai_apply(import_id, request["proposal_id"]))["code"] == "not_pending"
    ok(api.ai_submit_answer(request["proposal_id"], json.dumps(answer_for(view))))
    after = ok(api.import_ai_apply(import_id, request["proposal_id"]))
    assert after["ai"]["left_out"] and after["to_sort"] == len(after["ai"]["left_out"])
    assert after["check"]["ok"]
    assert after["ai"]["changes"]["to_sort"] == [0, after["to_sort"]]
    back = ok(api.import_ai_undo(import_id))
    assert back["ai"] is None and back["to_sort"] == 0


def test_a_second_request_replaces_the_first_and_other_proposals_are_refused(api, tmp_path):
    open_new(api)
    _, import_id = started(api, F.resume_en_docx(tmp_path / "cv.docx"))
    first = ok(api.import_ai_prepare(import_id))
    second = ok(api.import_ai_prepare(import_id, True))
    assert second["task"] == import_ai.LAYOUT_TASK and second["model"] == "opus"
    assert proposals.get(api._conn, first["proposal_id"])["status"] == "rejected"
    other = ok(api.ai_prepare("ping", {}))
    assert err(api.import_ai_apply(import_id, other["proposal_id"]))["code"] == "not_found"


def test_an_unusable_answer_offers_a_correction(api, tmp_path):
    open_new(api)
    _, import_id = started(api, F.resume_en_docx(tmp_path / "cv.docx"))
    request = ok(api.import_ai_prepare(import_id))
    ok(api.ai_submit_answer(request["proposal_id"], json.dumps({"kind": "resume", "language": "en", "resume": {
        "name": 9999}})))
    problem = err(api.import_ai_apply(import_id, request["proposal_id"]))
    assert problem["code"] == "bad_answer" and "correction" in problem["data"]
    assert ok(api.import_get(import_id))["ai"] is None


def test_no_ai_means_no_request(api, tmp_path):
    open_new(api)
    _, import_id = started(api, F.resume_en_docx(tmp_path / "cv.docx"))
    api._ai_cache = dict(NONE)
    assert err(api.import_ai_prepare(import_id))["code"] == "no_ai"


def test_connected_layout_asks_for_the_strongest_model_and_falls_back(api, tmp_path, monkeypatch):
    open_new(api)
    _, import_id = started(api, F.resume_en_docx(tmp_path / "cv.docx"))
    view = ok(api.import_get(import_id))
    api._ai_cache = dict(CONNECTED)
    asked = []

    def fake(prompt, model=None, timeout=300):
        asked.append(model)
        if model == "opus":
            raise claude_code.ClaudeError("failed", "unknown model")
        answer = answer_for(view)
        answer["layout"] = {"template": "modern"}
        return json.dumps(answer)

    monkeypatch.setattr(claude_code, "complete", fake)
    request = ok(api.import_ai_prepare(import_id, True))
    task = ok(api.ai_run(request["proposal_id"]))
    assert wait(api, task["task_id"])["status"] == "done"
    assert asked == ["opus", None]
    after = ok(api.import_ai_apply(import_id, request["proposal_id"]))
    assert after["ai"]["model"] == "default" and after["template"] == "modern"
    assert service.MODELS["import_layout"] == "opus"


# ---------- Fix round 1 ----------


def test_new_codes_are_registered():
    for code in ("import_cancelled", "import_timeout", "check_failed"):
        assert code in api_module.ERROR_CODES


def test_confirm_refuses_while_the_words_differ_unless_saved_anyway(api, tmp_path):
    open_new(api)
    _, import_id = started(api, F.resume_en_docx(tmp_path / "cv.docx"))
    item = api._imports.get(api._profile_id(), import_id)
    item.result = dict(item.result, check={"ok": False, "missing": ["Harbourline"], "extra": []})
    error = err(api.import_confirm(import_id, "CV"))
    assert error["code"] == "check_failed"
    assert error["data"] == {"document": {"missing": ["Harbourline"], "extra": []}}
    assert err(api.import_confirm(import_id, "CV", "yes"))["code"] == "check_failed"  # only True counts
    created = ok(api.import_confirm(import_id, "CV", True))
    assert created["title"] == "CV"


def test_confirm_refuses_while_words_of_the_file_were_not_read(api, tmp_path):
    open_new(api)
    _, import_id = started(api, F.resume_en_docx(tmp_path / "cv.docx"))
    item = api._imports.get(api._profile_id(), import_id)
    item.extracted = dict(item.extracted, source_check={"kind": "docx", "ok": False, "missing": ["Footnote"], "extra": []})
    error = err(api.import_confirm(import_id))
    assert error["code"] == "check_failed" and error["data"] == {"file": {"missing": ["Footnote"], "extra": []}}
    assert ok(api.import_confirm(import_id, None, True))["kind"] == "resume"


def test_review_shows_the_reading_and_the_cross_check(api, tmp_path):
    open_new(api)
    _, import_id = started(api, F.notes_docx(tmp_path / "n.docx"))
    view = ok(api.import_get(import_id))
    assert view["source_check"]["ok"] is True
    assert {w["code"] for w in view["warnings"]} == {"alt_chunk", "embedded_object", "notes"}
    notes = [line for line in view["lines"] if line["source"] in ("footnote", "endnote")]
    assert len(notes) == 2 and all(line["to_sort"] for line in notes)
    assert view["outline"]["kind"] == "resume" and view["can_undo_move"] is False


def test_move_a_line_then_undo(api, tmp_path):
    open_new(api)
    _, import_id = started(api, F.resume_en_docx(tmp_path / "cv.docx"))
    view = ok(api.import_get(import_id))
    name_line = next(line for line in view["lines"] if line["paths"] == ["header.name"])
    moved = ok(api.import_move(import_id, name_line["n"], {"to": "to_sort"}))
    assert moved["content"]["header"]["name"] == ""
    assert name_line["n"] in moved["to_sort_lines"] and moved["check"]["ok"] and moved["can_undo_move"]
    back = ok(api.import_move(import_id, name_line["n"], {"to": "name"}))
    assert back["content"]["header"]["name"] == name_line["text"] and back["check"]["ok"]
    # into an entry of the first section, as a bullet
    line = moved["lines"][1]
    into = ok(api.import_move(import_id, line["n"], {"to": "bullet", "section": 0, "entry": 0}))
    assert into["check"]["ok"]
    assert any(p.endswith(".text") and ".bullets." in p for p in next(l for l in into["lines"] if l["n"] == line["n"])["paths"])
    ok(api.import_move_undo(import_id))
    ok(api.import_move_undo(import_id))
    first = ok(api.import_move_undo(import_id))
    assert first["content"]["header"]["name"] == name_line["text"] and not first["can_undo_move"]
    assert err(api.import_move_undo(import_id))["code"] == "not_pending"
    assert err(api.import_move(import_id, 9999, {"to": "name"}))["code"] == "bad_request"
    assert err(api.import_move(import_id, 1, {"to": "nowhere"}))["code"] == "bad_request"
    assert err(api.import_move(import_id, 1, {"to": "bullet", "section": 99, "entry": 0}))["code"] == "bad_request"
    # a boolean is no index (True is not 1)
    for target in ({"to": "bullet", "section": True, "entry": 0}, {"to": "bullet", "section": 0, "entry": True},
                   {"to": "section_title", "section": True}, {"to": "new_entry", "section": True}):
        assert err(api.import_move(import_id, 1, target))["code"] == "bad_request", target


def test_move_in_a_letter(api, tmp_path):
    open_new(api)
    _, import_id = started(api, F.letter_en_docx(tmp_path / "l.docx"), kind="letter")
    view = ok(api.import_get(import_id))
    assert view["kind"] == "letter" and view["outline"]["paragraphs"]
    greeting = next(line for line in view["lines"] if line["paths"] == ["greeting"])
    moved = ok(api.import_move(import_id, greeting["n"], {"to": "new_paragraph"}))
    assert moved["content"]["greeting"] == "" and moved["check"]["ok"]
    assert any(p["text"] == greeting["text"] for p in moved["content"]["paragraphs"])
    assert err(api.import_move(import_id, greeting["n"], {"to": "paragraph", "paragraph": True}))["code"] == "bad_request"


def test_the_import_shown_is_never_dropped_and_a_dropped_one_is_told(api, tmp_path):
    open_new(api)
    _, shown = started(api, F.resume_en_docx(tmp_path / "cv.docx"))
    ok(api.import_get(shown))  # on the review screen
    others = [started(api, F.resume_en_docx(tmp_path / ("cv%d.docx" % i)))[1] for i in range(6)]
    assert ok(api.import_get(shown))["ready"]
    views = [api.import_get(i) for i in others]  # each read once: the notice is given once
    assert any(not v["ok"] for v in views), "an older import made room"
    told = [v["data"]["dropped_imports"] for v in views if v["ok"]]
    assert any(told)


def test_the_untitled_fallback_is_in_the_documents_language():
    from tailored import imports

    assert imports.title_from_name("", "fr") == "Document importé"
    assert imports.title_from_name("___.docx", "en") == "Imported document"


def test_prepare_lists_what_is_withheld_and_the_exact_lines(api, tmp_path):
    open_new(api)
    _, import_id = started(api, F.contacts_docx(tmp_path / "c.docx"))
    request = ok(api.import_ai_prepare(import_id))
    assert "camille.durand@example.com" not in request["prompt"] and "75011" not in request["prompt"]
    exact = next(s for s in request["sent"] if s.get("text"))
    assert exact["text"] in request["prompt"]
    listed = next(s for s in request["sent"] if s["label_key"] == "import.sent.withheld_list")
    assert "[EMAIL] camille.durand@example.com" in listed["vars"]["list"]
    assert {w["placeholder"] for w in request["withheld"]} >= {"[EMAIL]", "[PHONE]"}


def test_discarding_while_reading_cancels_the_task(api, tmp_path, monkeypatch):
    from tailored import import_extract

    open_new(api)
    row = add_file(api, F.long_pdf(tmp_path / "l.pdf", 5))
    real = import_extract._Clock.check

    def slow(self):
        time.sleep(0.05)
        real(self)

    monkeypatch.setattr(import_extract._Clock, "check", slow)
    begun = ok(api.import_start(row["id"]))
    ok(api.import_discard(begun["import_id"]))
    view = wait(api, begun["task_id"])
    assert view["status"] == "failed" and view["error"] == "import_cancelled"


# ---------------------------------------------------------------------------
# Next to "Write a cover letter for a job ad": an imported letter is a letter like any other


def test_an_imported_letter_can_be_the_layout_or_a_tone_example(api, tmp_path):
    from sample_content import sample
    from tailored import job_ads, tailoring

    profile = open_new(api)
    _, first = started(api, F.letter_en_docx(tmp_path / "a.docx"), kind="letter")
    base = ok(api.import_confirm(first, "Imported letter"))
    _, second = started(api, F.letter_en_docx(tmp_path / "b.docx"), kind="letter")
    voice = ok(api.import_confirm(second, "Imported letter 2"))
    letters = {d["id"] for d in ok(api.tailor_choices())["letters"]}
    assert {base["id"], voice["id"]} <= letters
    resume = documents.create(api._conn, profile["id"], "resume", "CV", "en", sample())
    ad = job_ads.add(api._conn, profile["id"], "Export Sales Manager\nNordvik Pumps is hiring an Export Sales Manager.")
    inputs = {"emphasis": "", "angle": "", "notes": "", "topics": [], "choice": "letter",
              "base_letter_id": base["id"], "voice_ids": [voice["id"]]}
    record = tailoring.start(api._conn, profile["id"], ad["id"], resume["id"], inputs)
    request = tailoring.prepare(api._conn, profile["id"], record["id"])
    assert request["payload"].get("voice_examples")  # the imported letter's paragraphs, as the example
