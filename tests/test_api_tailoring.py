"""Api for job ads and tailoring: envelopes, profiles, both AI modes, interruptions.
Every person, company and ad here is invented."""
from __future__ import annotations

import base64
import json

import pytest

from sample_content import sample
from tailored import activity, db, documents, notes
from tailored import api as api_module
from tailored.ai import proposals
from tailored.api import Api

NONE = {"mode": "none", "claude": {}, "can_connect": False}
COPY_PASTE = {"mode": "copy_paste", "claude": {}, "can_connect": False}
CONNECTED = {"mode": "connected", "claude": {}, "can_connect": True}
NEW_CODES = ("no_text", "unreadable")

AD = """Export Sales Manager

Nordvik Pumps is hiring an Export Sales Manager for Spain and Italy.
You will run the weekly pipeline review and coach a small team. Salesforce is required.
"""
INPUTS = {"emphasis": "distributor networks in Southern Europe", "angle": "", "notes": "Open to travel", "topics": []}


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


def open_new(api, name="Camille", with_resume=True):
    profile = ok(api.profile_create(name))
    ok(api.profile_open(profile["id"]))
    base = None
    if with_resume:
        base = documents.create(api._conn, profile["id"], "resume", "Sample résumé", "en", sample())
    return profile, base


def b64(data):
    return base64.b64encode(data).decode("ascii")


def answer_text(prompt_payload, change=None):
    resume = json.loads(prompt_payload["resume"])
    if change:
        change(resume)
    body = {"resume": resume, "gaps": ["SAP is asked for; not in the résumé."], "changes": ["Summary aimed at export."]}
    return "Here you go:\n```json\n%s\n```" % json.dumps(body, ensure_ascii=False)


def flow(api, base):
    ad = ok(api.job_ad_add_text(AD))
    record = ok(api.tailoring_start(ad["id"], base["id"], INPUTS))
    request = ok(api.tailoring_prepare(record["id"]))
    return ad, record, request


def payload_of(api, request):
    return proposals.get(api._conn, request["proposal_id"])["request"]


# ---------- basics ----------


def test_codes_are_registered():
    for code in NEW_CODES:
        assert code in api_module.ERROR_CODES


def test_the_strings_python_names_exist_in_both_languages():
    from pathlib import Path

    from tailored import tailoring

    folder = Path(api_module.__file__).parent / "ui" / "i18n"
    keys = set(tailoring.SENT_LABELS.values()) | {"ai.sent.contacts_withheld", "ai.task.tailor_resume"}
    keys |= {"error.%s" % c for c in NEW_CODES}
    for lang in ("en", "fr"):
        strings = json.loads((folder / ("%s.json" % lang)).read_text(encoding="utf-8"))
        assert sorted(k for k in keys if k not in strings) == [], lang


def test_every_method_needs_an_open_profile(api):
    calls = [
        lambda: api.job_ad_add_text(AD),
        lambda: api.job_ad_choose_file(),
        lambda: api.job_ad_add_dropped("ad.txt", b64(b"x")),
        lambda: api.job_ad_update("x", {}),
        lambda: api.job_ads_list(),
        lambda: api.tailoring_start("x", "y", {}),
        lambda: api.tailoring_prepare("x"),
        lambda: api.tailoring_complete("x", "y"),
        lambda: api.tailoring_get("x"),
        lambda: api.tailoring_for_document("x"),
        lambda: api.tailoring_discard("x"),
        lambda: api.tailor_choices(),
    ]
    for call in calls:
        assert err(call())["code"] == "no_profile"


def test_add_text_guesses_and_logs(api):
    profile, _ = open_new(api)
    ad = ok(api.job_ad_add_text(AD))
    assert ad["company"] == "Nordvik Pumps" and ad["role"] == "Export Sales Manager" and ad["language"] == "en"
    assert [a["id"] for a in ok(api.job_ads_list())] == [ad["id"]]
    events = activity.list_events(api._conn, profile["id"], "job_ad_added")
    assert events[0]["ref_id"] == ad["id"] and events[0]["data"]["company"] == "Nordvik Pumps"


def test_add_text_refuses_empty_and_non_text(api):
    open_new(api)
    assert err(api.job_ad_add_text("  "))["code"] == "empty_text"
    assert err(api.job_ad_add_text(None))["code"] == "empty_text"


def test_a_long_ad_is_cut_and_says_so(api):
    open_new(api)
    ad = ok(api.job_ad_add_text(("A paragraph about the job. " * 30 + "\n\n") * 100))
    assert ad["cut"] is True and len(ad["text"]) <= 20000


def test_update_fields(api):
    open_new(api)
    ad = ok(api.job_ad_add_text(AD))
    changed = ok(api.job_ad_update(ad["id"], {"company": "Nordvik", "language": "fr"}))
    assert changed["company"] == "Nordvik" and changed["language"] == "fr"
    assert err(api.job_ad_update(ad["id"], {"language": "de"}))["code"] == "bad_request"
    assert err(api.job_ad_update(ad["id"], "x"))["code"] == "bad_request"


def test_dropped_files(api):
    open_new(api)
    ad = ok(api.job_ad_add_dropped("folder/ad.txt", b64(AD.encode("utf-8"))))
    assert ad["source_name"] == "ad.txt" and ad["company"] == "Nordvik Pumps"
    assert err(api.job_ad_add_dropped("ad.rtf", b64(b"x")))["code"] == "bad_type"
    assert err(api.job_ad_add_dropped("ad.txt", "%%%"))["code"] == "bad_payload"
    assert err(api.job_ad_add_dropped("ad.txt", ""))["code"] == "no_text"
    assert err(api.job_ad_add_dropped(None, b64(b"x")))["code"] == "bad_request"
    too_big = "A" * ((10 * 1024 * 1024) // 3 * 4 + 400)
    assert err(api.job_ad_add_dropped("ad.txt", too_big))["code"] == "too_big"


def test_choose_a_file(api, tmp_path):
    open_new(api)
    picked = tmp_path / "Nordvik ad.txt"
    picked.write_text(AD, encoding="utf-8")
    window = FakeWindow((str(picked),))
    api.attach_window(window)
    ad = ok(api.job_ad_choose_file())
    assert ad["source_name"] == "Nordvik ad.txt"
    assert window.lock_held == [False]
    flat = repr(window.calls[0])
    for ext in ("pdf", "docx", "txt", "md"):
        assert "*.%s" % ext in flat
    api.attach_window(FakeWindow(None))
    assert err(api.job_ad_choose_file())["code"] == "cancelled"


def test_tailor_choices_lists_resumes_topics_and_open_tailorings(api):
    profile, base = open_new(api)
    notes.append(profile["id"], "skills", "Salesforce admin certificate.", "add_info")
    data = ok(api.tailor_choices())
    assert [d["id"] for d in data["documents"]] == [base["id"]]
    topics = {t["key"]: t["blocks"] for t in data["topics"]}
    assert topics["skills"] == 1 and "identity" not in topics and "preferences" not in topics
    assert data["open"] == []


def test_tailor_choices_letters_carry_their_folder_fields(api):
    # The Tailor screen files the letters by industry and shows "Company — Role".
    open_new(api)
    letter = ok(api.document_create("letter", "Letter for Nordvik", "en"))
    ok(api.document_set_meta(letter["id"], {"company": "Nordvik Pumps", "role": "Export Sales Manager", "industry": "Industrial Equipment"}))
    plain = ok(api.document_create("letter", "Open letter", "fr"))
    listed = {d["id"]: d for d in ok(api.tailor_choices())["letters"]}
    one = listed[letter["id"]]
    assert (one["company"], one["role"], one["industry"], one["language"]) == ("Nordvik Pumps", "Export Sales Manager", "Industrial Equipment", "en")
    for key in ("company", "role", "industry"):
        assert key in listed[plain["id"]] and not listed[plain["id"]][key]


# ---------- the flow, copy-paste mode ----------


def test_copy_paste_flow_end_to_end(api):
    profile, base = open_new(api)
    ad, record, request = flow(api, base)
    assert request["mode"] == "copy_paste" and request["task"] == "tailor_resume"
    assert request["prompt"].startswith("You tailor")
    assert "camille.durand@example.com" not in request["prompt"]
    labels = [item["label_key"] for item in request["sent"]]
    assert "ai.sent.contacts_withheld" in labels and "ai.sent.job_ad" in labels and "ai.sent.resume" in labels
    assert ok(api.tailoring_get(record["id"]))["status"] == "waiting"

    def change(resume):
        resume["sections"][0]["entries"][0]["text"] = "Export sales manager with nine years in distributor networks."
        resume["sections"][1]["entries"][0]["bullets"][1]["text"] = "Led a team of five account managers; used SAP daily."
    ok(api.ai_submit_answer(request["proposal_id"], answer_text(payload_of(api, request), change)))
    done = ok(api.tailoring_complete(record["id"], request["proposal_id"]))
    assert done["status"] == "done"
    doc = ok(api.document_get(done["result_document_id"]))
    assert doc["category"] == "specific" and doc["company"] == "Nordvik Pumps"
    assert doc["content"]["header"]["contacts"] == sample()["header"]["contacts"]
    assert any(c["text"] == "SAP" for c in done["checks"])
    assert done["gaps"] == ["SAP is asked for; not in the résumé."]
    assert done["summary"]["stats"]["bullets_rewritten"] == 1
    assert ok(api.document_get(base["id"]))["content"] == sample()
    assert proposals.get(api._conn, request["proposal_id"])["status"] == "accepted"
    kinds = [e["kind"] for e in ok(api.activity_list(None, 1))["events"]]
    assert "resume_tailored" in kinds and "job_ad_added" in kinds and "ai_request" in kinds
    inbox = [b["text"] for b in notes.read_topic(profile["id"], notes.INBOX)["blocks"]]
    assert "distributor networks in Southern Europe" in inbox and "Open to travel" in inbox
    assert ok(api.tailoring_for_document(doc["id"]))["id"] == record["id"]
    assert ok(api.tailoring_for_document(base["id"])) is None


def test_the_same_answer_pasted_twice_makes_one_document(api):
    _, base = open_new(api)
    ad, record, request = flow(api, base)
    text = answer_text(payload_of(api, request))
    ok(api.ai_submit_answer(request["proposal_id"], text))
    first = ok(api.tailoring_complete(record["id"], request["proposal_id"]))
    assert err(api.ai_submit_answer(request["proposal_id"], text))["code"] == "not_pending"
    again = ok(api.tailoring_complete(record["id"], request["proposal_id"]))
    assert again["result_document_id"] == first["result_document_id"]
    # a fresh request for a done tailoring changes nothing either
    assert err(api.tailoring_prepare(record["id"]))["code"] == "not_pending"
    assert len(ok(api.documents_list("resume"))) == 2


def test_complete_before_an_answer_or_with_a_wrong_proposal(api):
    _, base = open_new(api)
    ad, record, request = flow(api, base)
    assert err(api.tailoring_complete(record["id"], request["proposal_id"]))["code"] == "not_pending"
    ping = ok(api.ai_prepare("ping", {"language": "en"}))
    assert err(api.tailoring_complete(record["id"], ping["proposal_id"]))["code"] == "not_found"
    assert err(api.tailoring_complete(record["id"], "nope"))["code"] == "not_found"


def test_a_refused_answer_offers_a_correction_and_keeps_everything(api):
    _, base = open_new(api)
    ad, record, request = flow(api, base)
    bad = "```json\n{\"resume\": {\"sections\": []}, \"gaps\": [], \"changes\": []}\n```"
    ok(api.ai_submit_answer(request["proposal_id"], bad))
    error = err(api.tailoring_complete(record["id"], request["proposal_id"]))
    assert error["code"] == "bad_answer"
    assert error["data"]["correction"].startswith("Your previous answer could not be used")
    assert ok(api.tailoring_get(record["id"]))["status"] == "failed"
    assert len(ok(api.documents_list("resume"))) == 1
    # Trying again in copy-paste mode: the request to copy is the correction for the same chat.
    retry = ok(api.tailoring_prepare(record["id"]))
    assert retry["prompt"].startswith("Your previous answer could not be used")
    ok(api.ai_submit_answer(retry["proposal_id"], answer_text(payload_of(api, retry))))
    assert ok(api.tailoring_complete(record["id"], retry["proposal_id"]))["status"] == "done"


def test_no_ai_means_no_request_but_the_ad_and_draft_are_kept(api):
    _, base = open_new(api)
    api._ai_cache = dict(NONE)
    ad = ok(api.job_ad_add_text(AD))
    record = ok(api.tailoring_start(ad["id"], base["id"], INPUTS))
    assert err(api.tailoring_prepare(record["id"]))["code"] == "no_ai"
    assert [r["id"] for r in ok(api.tailor_choices())["open"]] == [record["id"]]


def test_interrupted_while_waiting_then_continued(api, conn):
    _, base = open_new(api)
    ad, record, request = flow(api, base)
    # the app quits: a new Api on the same database
    again = Api(conn)
    again._ai_cache = dict(COPY_PASTE)
    ok(again.profile_open(record["profile_id"] if "profile_id" in record else api._active_id))
    open_list = ok(again.tailor_choices())["open"]
    assert [r["id"] for r in open_list] == [record["id"]]
    assert open_list[0]["answer_ready"] is False
    retry = ok(again.tailoring_prepare(record["id"]))
    assert retry["prompt"].startswith("You tailor")  # nothing was pasted: the full request again
    ok(again.ai_submit_answer(retry["proposal_id"], answer_text(payload_of(again, retry))))
    assert ok(again.tailoring_get(record["id"]))["answer_ready"] is True
    assert ok(again.tailoring_complete(record["id"], retry["proposal_id"]))["status"] == "done"


# ---------- connected mode ----------


def test_connected_flow_runs_the_task_and_completes(api, monkeypatch):
    _, base = open_new(api)
    api._ai_cache = dict(CONNECTED)
    ad, record, request = flow(api, base)
    assert request["mode"] == "connected"
    seen = {}

    def fake_complete(prompt, model=None, timeout=300):
        seen["prompt"] = prompt
        return answer_text(payload_of(api, request))

    from tailored.ai import claude_code

    monkeypatch.setattr(claude_code, "complete", fake_complete)
    task = ok(api.ai_run(request["proposal_id"]))
    api._runner.wait(task["task_id"], 10) if hasattr(api._runner, "wait") else None
    import time

    for _ in range(100):
        view = ok(api.task_get(task["task_id"]))
        if view["status"] != "running":
            break
        time.sleep(0.05)
    assert view["status"] == "done"
    assert "camille.durand@example.com" not in seen["prompt"]
    assert ok(api.tailoring_get(record["id"]))["answer_ready"] is True
    done = ok(api.tailoring_complete(record["id"], request["proposal_id"]))
    assert done["status"] == "done"


def test_the_connected_timeout_is_long_enough_for_a_resume(api):
    from tailored.ai import service

    assert service.timeout_for("tailor_resume") >= 300


# ---------- profiles ----------


def test_profiles_never_see_each_other(api):
    first, base = open_new(api)
    ad, record, request = flow(api, base)
    open_new(api, "Dominique", with_resume=False)
    assert ok(api.job_ads_list()) == []
    assert ok(api.tailor_choices())["open"] == []
    assert err(api.tailoring_get(record["id"]))["code"] == "not_found"
    assert err(api.tailoring_prepare(record["id"]))["code"] == "not_found"
    assert err(api.tailoring_complete(record["id"], request["proposal_id"]))["code"] == "not_found"
    assert err(api.job_ad_update(ad["id"], {"company": "X"}))["code"] == "not_found"
    assert err(api.tailoring_start(ad["id"], base["id"], INPUTS))["code"] == "not_found"
    assert ok(api.tailor_choices())["documents"] == []


# ---------- fix round 1 ----------


def test_a_proposal_of_another_tailoring_or_profile_is_refused(api):
    _, base = open_new(api)
    ad, record, request = flow(api, base)
    other_ad = ok(api.job_ad_add_text(AD + "\nA second ad."))
    other = ok(api.tailoring_start(other_ad["id"], base["id"], INPUTS))
    other_request = ok(api.tailoring_prepare(other["id"]))
    ok(api.ai_submit_answer(other_request["proposal_id"], answer_text(payload_of(api, other_request))))
    assert err(api.tailoring_complete(record["id"], other_request["proposal_id"]))["code"] == "not_found"
    # another profile's request, with the very same content
    mine = api._active_id
    open_new(api, "Dominique")
    theirs = documents.list_all(api._conn, api._active_id, "resume")[0]
    _, _, their_request = flow(api, theirs)
    ok(api.ai_submit_answer(their_request["proposal_id"], answer_text(payload_of(api, their_request))))
    ok(api.profile_open(mine))
    assert err(api.tailoring_complete(record["id"], their_request["proposal_id"]))["code"] == "not_found"
    assert len(ok(api.documents_list("resume"))) == 1


def test_preparing_again_rejects_the_older_pending_request(api):
    _, base = open_new(api)
    ad, record, first = flow(api, base)
    second = ok(api.tailoring_prepare(record["id"]))
    assert proposals.get(api._conn, first["proposal_id"])["status"] == "rejected"
    assert proposals.get(api._conn, second["proposal_id"])["status"] == "pending"
    # the rejected request is not kept (fix pass B3): the same payload was sent again
    assert payload_of(api, first) == {}
    assert err(api.ai_submit_answer(first["proposal_id"], answer_text(payload_of(api, second))))["code"] == "not_pending"
    ok(api.ai_submit_answer(second["proposal_id"], answer_text(payload_of(api, second))))
    assert ok(api.tailoring_complete(record["id"], second["proposal_id"]))["status"] == "done"


def test_job_ad_delete(api):
    profile, base = open_new(api)
    ad, record, request = flow(api, base)
    ok(api.ai_submit_answer(request["proposal_id"], answer_text(payload_of(api, request))))
    done = ok(api.tailoring_complete(record["id"], request["proposal_id"]))
    assert [a["id"] for a in ok(api.tailor_choices())["job_ads"]] == [ad["id"]]
    ok(api.job_ad_delete(ad["id"]))
    assert ok(api.job_ads_list()) == []
    assert err(api.tailoring_get(record["id"]))["code"] == "not_found"
    assert ok(api.document_get(done["result_document_id"]))["category"] == "specific"
    assert err(api.job_ad_delete(ad["id"]))["code"] == "not_found"
    open_new(api, "Dominique", with_resume=False)
    other = ok(api.job_ad_add_text(AD))
    ok(api.profile_open(profile["id"]))
    assert err(api.job_ad_delete(other["id"]))["code"] == "not_found"


def test_job_ad_removal_counts_what_goes_and_delete_forgets_the_requests(api):
    profile, base = open_new(api)
    ad, record, request = flow(api, base)
    assert ok(api.job_ad_removal(ad["id"])) == {"finished": 0, "checks": 0, "unfinished": 1}
    ok(api.ai_submit_answer(request["proposal_id"], answer_text(payload_of(api, request))))
    done = ok(api.tailoring_complete(record["id"], request["proposal_id"]))
    counts = ok(api.job_ad_removal(ad["id"]))
    assert counts == {"finished": 1, "checks": len(done["checks"]), "unfinished": 0}
    ok(api.job_ad_delete(ad["id"]))
    row = api._conn.execute("SELECT request_json, raw_answer FROM proposals WHERE id = ?",
                            (request["proposal_id"],)).fetchone()
    assert (row["request_json"], row["raw_answer"]) == ("{}", None)
    assert ok(api.document_get(done["result_document_id"]))["category"] == "specific"  # the résumé stays
    assert err(api.job_ad_removal(ad["id"]))["code"] == "not_found"
    open_new(api, "Dominique", with_resume=False)
    other = ok(api.job_ad_add_text(AD))
    ok(api.profile_open(profile["id"]))
    assert err(api.job_ad_removal(other["id"]))["code"] == "not_found"


def test_the_api_clears_stale_requests_at_start(api, conn):
    _, base = open_new(api)
    ad, record, request = flow(api, base)
    old = "2026-01-01T00:00:00.000000+00:00"
    conn.execute("UPDATE tailorings SET updated_at = ? WHERE id = ?", (old, record["id"]))
    Api(conn)
    row = conn.execute("SELECT status, request_json FROM tailorings WHERE id = ?", (record["id"],)).fetchone()
    assert (row["status"], row["request_json"]) == ("draft", None)
    assert proposals.get(conn, request["proposal_id"])["status"] == "rejected"


def test_deleting_a_document_through_the_api_removes_its_tailorings(api):
    _, base = open_new(api)
    flow(api, base)
    ok(api.document_delete(base["id"]))
    assert ok(api.tailor_choices())["open"] == []


def test_the_api_trims_finished_requests_at_start(api, conn):
    _, base = open_new(api)
    ad, record, request = flow(api, base)
    full = conn.execute("SELECT request_json FROM tailorings WHERE id = ?", (record["id"],)).fetchone()[0]
    ok(api.ai_submit_answer(request["proposal_id"], answer_text(payload_of(api, request))))
    ok(api.tailoring_complete(record["id"], request["proposal_id"]))
    conn.execute("UPDATE tailorings SET request_json = ? WHERE id = ?", (full, record["id"]))
    Api(conn)
    kept = json.loads(conn.execute("SELECT request_json FROM tailorings WHERE id = ?", (record["id"],)).fetchone()[0])
    assert set(kept) == {"prompt_version", "payload_sha256"}
