"""Api for Job Spotter: envelopes, profiles, paste and files, stages, targets, links to job ads
and applications, the AI score in copy-paste mode, events. Invented data only."""
from __future__ import annotations

import base64
import json

import pytest

from sample_content import sample
from tailored import activity, db, documents, job_spotter
from tailored import api as api_module
from tailored.ai import proposals
from tailored.api import Api
from test_spotter_text import ALERT, EN_OFFER, _email

COPY_PASTE = {"mode": "copy_paste", "claude": {}, "can_connect": False}
NONE = {"mode": "none", "claude": {}, "can_connect": False}


class FakeWindow:
    def __init__(self, answer=None):
        self.answer = answer
        self.calls = []
        self.lock_held = []

    def create_file_dialog(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        self.lock_held.append(db.LOCK._is_owned())
        return self.answer


@pytest.fixture
def api(conn, monkeypatch):
    monkeypatch.setattr(api_module, "system_language", lambda: "en")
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
    resume = documents.create(api._conn, profile["id"], "resume", "Sample résumé", "en", sample())
    return profile, resume


def b64(data):
    return base64.b64encode(data).decode("ascii")


def events(api, pid, kind):
    return activity.list_events(api._conn, pid, kind)


SPOTTER_METHODS = (
    ("spotter_overview", ()), ("spotter_list", ()), ("spotter_get", ("x",)),
    ("spotter_add_text", (EN_OFFER,)), ("spotter_add_dropped", ("a.txt", b64(b"x"))), ("spotter_choose_files", ()),
    ("spotter_update", ("x", {})), ("spotter_set_stage", ("x", "new")), ("spotter_set_preference", ("x", "none")),
    ("spotter_archive", (["x"],)), ("spotter_delete", (["x"],)), ("spotter_set_targets", ({},)),
    ("spotter_suggest_targets", ("x",)), ("spotter_set_view", ("table",)), ("spotter_tailor", ("x",)),
    ("spotter_mark_applied", ("x",)), ("spotter_link_application", ("x", "y")),
    ("spotter_open_link", ("x",)), ("spotter_ai_prepare", (["x"],)), ("spotter_ai_apply", ("x",)),
)


@pytest.mark.parametrize("name, args", SPOTTER_METHODS)
def test_every_method_needs_a_profile(api, name, args):
    assert err(getattr(api, name)(*args))["code"] == "no_profile"


def test_spotter_does_not_expose_the_blank_letter_endpoint(api):
    assert not hasattr(api, "spotter_letter")


def test_new_error_codes_have_messages():
    for code in ("bad_link", "too_many", "no_targets"):
        assert code in api_module.ERROR_CODES


def test_paste_list_get_and_events(api):
    profile, _ = open_new(api)
    added = ok(api.spotter_add_text(ALERT))
    assert added["found"] == 3 and len(added["added"]) == 3
    overview = ok(api.spotter_overview())
    assert len(overview["page"]["offers"]) == 3 and overview["page"]["total"] == 3
    assert overview["settings"]["view"] == "table"
    assert [d["title"] for d in overview["resumes"]] == ["Sample résumé"]
    offer = ok(api.spotter_get(overview["page"]["offers"][0]["id"]))
    assert offer["description"]
    again = ok(api.spotter_add_text(ALERT))
    assert again["duplicates"] == 3
    logged = events(api, profile["id"], "offers_added")
    assert [e["data"]["count"] for e in logged] == [0, 3]
    assert err(api.spotter_add_text(EN_OFFER, "javascript:alert(1)"))["code"] == "bad_link"
    assert err(api.spotter_get("nope"))["code"] == "not_found"


def test_dropped_files(api):
    open_new(api)
    eml = _email([("plain", ALERT)])
    result = ok(api.spotter_add_dropped("folder/alert.eml", b64(eml)))
    assert result["found"] == 3 and result["added"][0]["source"] == "file"
    assert result["added"][0]["source_name"] == "alert.eml"
    assert ok(api.spotter_add_dropped("offer.txt", b64(EN_OFFER.encode("utf-8"))))["found"] == 1
    assert err(api.spotter_add_dropped("offer.exe", b64(b"MZ")))["code"] == "bad_type"
    assert err(api.spotter_add_dropped("offer.txt", "%%%"))["code"] == "bad_payload"
    assert err(api.spotter_add_dropped("offer.txt", ""))["code"] == "no_text"
    assert err(api.spotter_add_dropped("offer.pdf", b64(b"%PDF-1.4 broken")))["code"] == "unreadable"
    assert err(api.spotter_add_dropped(None, b64(b"x")))["code"] == "bad_request"
    too_big = "A" * ((10 * 1024 * 1024 + 2) // 3 * 4 + 8)
    assert err(api.spotter_add_dropped("offer.txt", too_big))["code"] == "too_big"


def test_choose_several_files_outside_the_lock(api, tmp_path):
    open_new(api)
    good = tmp_path / "offer.txt"
    good.write_text(EN_OFFER, encoding="utf-8")
    bad = tmp_path / "broken.docx"
    bad.write_bytes(b"not a docx")
    window = FakeWindow([str(good), str(bad)])
    api.attach_window(window)
    files = ok(api.spotter_choose_files())["files"]
    assert window.lock_held == [False]
    assert window.calls[0][1]["allow_multiple"] is True
    assert files[0]["ok"] is True and len(files[0]["added"]) == 1
    assert files[1] == {"name": "broken.docx", "ok": False, "error": {"code": "unreadable", "message": "The Word file could not be read"}}
    api.attach_window(FakeWindow(None))
    assert err(api.spotter_choose_files())["code"] == "cancelled"


def test_stage_preference_archive_delete(api):
    profile, _ = open_new(api)
    ids = [o["id"] for o in ok(api.spotter_add_text(ALERT))["added"]]
    assert ok(api.spotter_set_stage(ids[0], "shortlisted"))["stage"] == "shortlisted"
    ok(api.spotter_set_stage(ids[0], "shortlisted"))  # the same stage again: no second event
    assert [e["data"]["stage"] for e in events(api, profile["id"], "offer_stage")] == ["shortlisted"]
    assert err(api.spotter_set_stage(ids[0], "hired"))["code"] == "bad_request"
    assert ok(api.spotter_set_preference(ids[1], "liked"))["preference"] == "liked"
    assert ok(api.spotter_archive([ids[2]])) == {"archived": 1}
    assert job_spotter.counts_by_stage(api._conn, profile["id"])["archived"] == 1
    assert ok(api.spotter_delete(ids)) == {"deleted": 3}
    assert err(api.spotter_delete("x"))["code"] == "bad_request"


def test_update_targets_suggest_and_view(api):
    _, resume = open_new(api)
    offer = ok(api.spotter_add_text(EN_OFFER))["added"][0]
    assert ok(api.spotter_update(offer["id"], {"city": "Delft"}))["city"] == "Delft"
    assert err(api.spotter_update(offer["id"], {"title": "x" * 200}))["code"] == "too_long"
    proposed = ok(api.spotter_suggest_targets(resume["id"]))
    assert proposed["titles"] == ["International Sales Manager"]
    saved = ok(api.spotter_set_targets({"titles": ["service engineer"]}, resume["id"]))
    assert saved["settings"]["resume_id"] == resume["id"]
    assert api._runner.wait(saved["task_id"], 10)
    assert ok(api.task_get(saved["task_id"]))["status"] == "done"
    assert ok(api.spotter_list())["offers"][0]["quick_score"] > 0
    assert err(api.spotter_set_targets({"titles": 3}))["code"] == "bad_request"
    assert err(api.spotter_suggest_targets("nope"))["code"] == "not_found"
    assert ok(api.spotter_set_view("cards")) == "cards"
    assert ok(api.spotter_overview())["settings"]["view"] == "cards"


def test_tailor_and_applied(api):
    profile, _ = open_new(api)
    offer = ok(api.spotter_add_text(EN_OFFER))["added"][0]
    first = ok(api.spotter_tailor(offer["id"]))["job_ad_id"]
    assert ok(api.spotter_tailor(offer["id"]))["job_ad_id"] == first
    assert ok(api.job_ad_get(first))["company"] == "Nordvik Pumps"
    assert len(events(api, profile["id"], "job_ad_added")) == 1

    result = ok(api.spotter_mark_applied(offer["id"]))
    assert result["needs_form"] is True and result["offer"]["stage"] == "applied"
    app = ok(api.application_create({"company": "Nordvik Pumps", "role": "Field Service Engineer"}))
    assert ok(api.spotter_link_application(offer["id"], app["id"]))["application_id"] == app["id"]
    assert err(api.spotter_link_application(offer["id"], "nope"))["code"] == "not_found"


def test_open_link_only_opens_the_offers_own_web_link(api, monkeypatch):
    opened = []
    monkeypatch.setattr(api_module.webbrowser, "open", lambda url: opened.append(url))
    open_new(api)
    with_link = ok(api.spotter_add_text(EN_OFFER, "https://jobs.example.com/view/9"))["added"][0]
    without = ok(api.spotter_add_text(ALERT.replace("https://jobs.example.com/view/", "ref ")))["added"][0]
    ok(api.spotter_open_link(with_link["id"]))
    assert opened == ["https://jobs.example.com/view/9"]
    assert err(api.spotter_open_link(without["id"]))["code"] == "bad_link"
    # a link stored by hand in the database in another scheme is still never opened
    api._conn.execute("UPDATE job_offers SET link = 'file:///etc/passwd' WHERE id = ?", (with_link["id"],))
    assert err(api.spotter_open_link(with_link["id"]))["code"] == "bad_link"
    assert opened == ["https://jobs.example.com/view/9"]


def test_ai_score_in_copy_paste_mode(api):
    profile, resume = open_new(api)
    ids = [o["id"] for o in ok(api.spotter_add_text(ALERT))["added"]]
    assert err(api.spotter_ai_prepare(ids))["code"] == "no_targets"
    api._runner.wait(ok(api.spotter_set_targets({"titles": ["analyst"]}, resume["id"]))["task_id"], 10)
    prepared = ok(api.spotter_ai_prepare(ids))
    assert prepared["task"] == "score_offers" and prepared["mode"] == "copy_paste" and prepared["count"] == 3
    assert "camille.durand@example.com" not in prepared["prompt"]
    assert {"label_key": "ai.sent.contacts_withheld", "chars": None} in prepared["sent"]
    labels = {s["label_key"] for s in prepared["sent"]}
    assert {"spotter.ai.sent_resume", "spotter.ai.sent_targets", "spotter.ai.sent_offers"} <= labels

    answer = {"scores": [{"id": ids[0], "score": 88, "strengths": ["SQL"], "gaps": [], "advice": "Apply."},
                         {"id": "not-sent", "score": 10, "strengths": [], "gaps": [], "advice": ""}]}
    ok(api.ai_submit_answer(prepared["proposal_id"], "```json\n%s\n```" % json.dumps(answer)))
    applied = ok(api.spotter_ai_apply(prepared["proposal_id"]))
    assert applied["rated"] == [ids[0]] and len(applied["problems"]) == 1
    assert applied["offers"][0]["id"] == ids[0] and applied["offers"][0]["ai_score"] == 88
    assert proposals.get(api._conn, prepared["proposal_id"])["status"] == "accepted"
    assert err(api.spotter_ai_apply(prepared["proposal_id"]))["code"] == "not_pending"

    second = ok(api.spotter_ai_prepare(ids[:1]))
    bad = {"scores": [{"id": "not-sent", "score": 10, "strengths": [], "gaps": [], "advice": ""}]}
    ok(api.ai_submit_answer(second["proposal_id"], json.dumps(bad)))
    assert err(api.spotter_ai_apply(second["proposal_id"]))["code"] == "bad_answer"
    assert proposals.get(api._conn, second["proposal_id"])["status"] == "rejected"
    assert err(api.spotter_ai_prepare(["x%d" % i for i in range(11)]))["code"] == "too_many"

    api._ai_cache = dict(NONE)
    assert err(api.spotter_ai_prepare(ids))["code"] == "no_ai"


def test_ai_request_without_a_resume_says_what_is_withheld_from_targets(api):
    open_new(api)
    ids = [o["id"] for o in ok(api.spotter_add_text(ALERT))["added"]]
    targets = {"titles": ["analyst"], "wanted": ["ask lea.morel@example.org", "+33 6 11 22 33 44"]}
    api._runner.wait(ok(api.spotter_set_targets(targets, None))["task_id"], 10)
    prepared = ok(api.spotter_ai_prepare(ids))
    assert "lea.morel@example.org" not in prepared["prompt"] and "11 22 33 44" not in prepared["prompt"]
    labels = [s["label_key"] for s in prepared["sent"]]
    assert "spotter.ai.sent_targets_withheld" in labels and "ai.sent.contacts_withheld" not in labels
    assert "spotter.ai.sent_resume" not in labels


def test_ai_apply_refuses_another_task_or_profile(api):
    open_new(api)
    other = ok(api.ai_prepare("ping", {"language": "en"}))
    assert err(api.spotter_ai_apply(other["proposal_id"]))["code"] == "not_found"


def test_the_other_profile_cannot_reach_offers(api):
    open_new(api, "Camille")
    offer = ok(api.spotter_add_text(EN_OFFER))["added"][0]
    open_new(api, "Alex")
    assert ok(api.spotter_list())["offers"] == []
    for name, args in (("spotter_get", (offer["id"],)), ("spotter_tailor", (offer["id"],)),
                       ("spotter_mark_applied", (offer["id"],))):
        assert err(getattr(api, name)(*args))["code"] == "not_found", name


def test_ai_offer_footer_is_withheld_and_answer_is_restored(api):
    open_new(api)
    email, phone = "alex.martin@example.com", "+33 6 11 22 33 44"
    description = EN_OFFER + "\nSent to " + email + "; call " + phone + "."
    ident = ok(api.spotter_add_text(description))["added"][0]["id"]
    task = ok(api.spotter_set_targets({"titles": ["analyst"]}, None))
    api._runner.wait(task["task_id"], 10)
    prepared = ok(api.spotter_ai_prepare([ident]))
    assert email not in prepared["prompt"] and phone not in prepared["prompt"]
    answer = {"scores": [{"id": ident, "score": 88, "strengths": [], "gaps": [],
                          "advice": "Contact [EMAIL] or [PHONE]."}]}
    ok(api.ai_submit_answer(prepared["proposal_id"], json.dumps(answer)))
    ok(api.spotter_ai_apply(prepared["proposal_id"]))
    assert ok(api.spotter_get(ident))["ai_reasons"]["advice"] == f"Contact {email} or {phone}."
