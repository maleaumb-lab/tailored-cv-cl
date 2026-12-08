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


def test_without_the_photo_and_with_a_title(api, tmp_path):
    profile = open_new(api)
    _, import_id = started(api, F.resume_en_docx(tmp_path / "cv.docx", photo=True))
    view = ok(api.import_update(import_id, {"use_photo": False, "template": "modern"}))
    assert view["content"]["header"]["photo"] is None and view["template"] == "modern"
    created = ok(api.import_confirm(import_id, "My imported CV"))
    full = documents.get(api._conn, profile["id"], created["id"])
    assert created["title"] == "My imported CV" and full["template"] == "modern"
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
