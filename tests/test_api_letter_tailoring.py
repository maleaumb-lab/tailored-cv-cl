"""Api for "Write a cover letter for a job ad": the choice, one copy and one paste for "Both",
a partial answer, the activity log, the strings. Every person, company and ad is invented."""
from __future__ import annotations

import json
import time
from pathlib import Path

from sample_content import sample
from tailored import api as api_module
from tailored import documents, letter_tailoring
from tailored.ai import proposals, service

from test_api_tailoring import AD, CONNECTED, api, err, ok, open_new  # noqa: F401 (the api fixture)
from test_letter_tailoring import GOOD_LETTER, voice_letter

I18N = Path(api_module.__file__).parent / "ui" / "i18n"


def start_both(api, base, choice="both", **more):
    ad = ok(api.job_ad_add_text(AD))
    inputs = {"emphasis": "", "angle": "", "notes": "", "topics": [], "choice": choice}
    inputs.update(more)
    record = ok(api.tailoring_start(ad["id"], base["id"], inputs))
    return ad, record, ok(api.tailoring_prepare(record["id"]))


def payload_of(api, request):
    return proposals.get(api._conn, request["proposal_id"])["request"]


def pasted(body):
    return "Here it is:\n```json\n%s\n```" % json.dumps(body, ensure_ascii=False)


def test_choices_offer_the_letters_and_a_default(api):
    profile, base = open_new(api)
    data = ok(api.tailor_choices())
    assert data["letters"] == [] and data["default_choice"] == "resume"  # no letter, nothing remembered
    letter = documents.create(api._conn, profile["id"], "letter", "Calder letter", "en", voice_letter())
    data = ok(api.tailor_choices())
    assert [d["id"] for d in data["letters"]] == [letter["id"]]
    assert data["default_choice"] == "both"  # a letter, nothing remembered


def test_both_in_copy_paste_is_one_copy_and_one_paste(api):
    profile, base = open_new(api)
    voice = documents.create(api._conn, profile["id"], "letter", "Calder letter", "en", voice_letter())
    ad, record, request = start_both(api, base, voice_ids=[voice["id"]], hook="Your pumps run on my family farm")
    assert request["task"] == "tailor_both" and request["mode"] == "copy_paste"
    labels = [i["label_key"] for i in request["sent"]]
    for key in ("ai.sent.resume", "ai.sent.job_ad", "ai.sent.hook", "ai.sent.voice_examples",
                "ai.sent.letter_language", "ai.sent.letter_length", "ai.sent.contacts_withheld",
                "ai.sent.letters_not_sent"):
        assert key in labels, key
    for value in ("camille.durand@example.com", "+33 6 00 00 00 00", "c.durand.private@example.org"):
        assert value not in request["prompt"]
    payload = payload_of(api, request)
    body = {"resume": json.loads(payload["resume"]), "letter": GOOD_LETTER, "gaps": [], "changes": []}
    ok(api.ai_submit_answer(request["proposal_id"], pasted(body)))  # the one paste
    done = ok(api.tailoring_complete(record["id"], request["proposal_id"]))
    assert done["status"] == "done" and done["result_document_id"] and done["letter_document_id"]
    assert "made" not in done
    kinds = [e["kind"] for e in ok(api.activity_list(None, 1))["events"]]
    assert "letter_tailored" in kinds and "resume_tailored" in kinds
    letter = ok(api.document_get(done["letter_document_id"]))
    assert letter["kind"] == "letter" and letter["content"]["sender"]["name"] == "Camille Durand"
    assert ok(api.tailoring_for_document(letter["id"]))["id"] == record["id"]
    items = ok(api.applications_list())["items"]
    assert len(items) == 1 and items[0]["letter"]["id"] == letter["id"]
    assert items[0]["resume"]["id"] == done["result_document_id"]
    # "Mark as sent" from either document finds the one application
    assert ok(api.application_for_document(letter["id"]))["id"] == items[0]["id"]
    assert ok(api.application_for_document(done["result_document_id"]))["id"] == items[0]["id"]


def test_a_partial_both_keeps_the_resume_and_corrects_only_the_letter(api):
    _, base = open_new(api)
    ad, record, request = start_both(api, base)
    payload = payload_of(api, request)
    body = {"resume": json.loads(payload["resume"]), "letter": dict(GOOD_LETTER, paragraphs=["One <b>only</b>."])}
    ok(api.ai_submit_answer(request["proposal_id"], pasted(body)))
    partial = ok(api.tailoring_complete(record["id"], request["proposal_id"]))
    assert partial["status"] == "failed" and partial["parts"] == {"resume": "done", "letter": "pending"}
    assert proposals.get(api._conn, request["proposal_id"])["status"] == "accepted"
    again = ok(api.tailoring_prepare(record["id"]))
    assert again["task"] == "tailor_letter"
    # copy-paste: the correction for the same chat echoes only the letter part
    assert "One <b>only</b>." in again["prompt"] and '"sections"' not in again["prompt"]
    ok(api.ai_submit_answer(again["proposal_id"], pasted({"letter": GOOD_LETTER})))
    done = ok(api.tailoring_complete(record["id"], again["proposal_id"]))
    assert done["status"] == "done" and done["result_document_id"] == partial["result_document_id"]
    assert len(ok(api.documents_list("resume"))) == 2


def test_a_refused_letter_offers_a_correction(api):
    _, base = open_new(api)
    ad, record, request = start_both(api, base, choice="letter")
    ok(api.ai_submit_answer(request["proposal_id"], pasted({"letter": {"greeting": "Hi"}})))
    error = err(api.tailoring_complete(record["id"], request["proposal_id"]))
    assert error["code"] == "bad_answer"
    assert any(e.startswith("letter.") for e in error["data"]["errors"])
    assert "letter.closing" in error["data"]["correction"]


def test_connected_letter_run(api, monkeypatch):
    _, base = open_new(api)
    api._ai_cache = dict(CONNECTED)
    ad, record, request = start_both(api, base, choice="letter")
    seen = {}

    def fake_complete(prompt, model=None, timeout=300):
        seen["prompt"], seen["timeout"] = prompt, timeout
        return pasted({"letter": GOOD_LETTER, "gaps": [], "changes": []})

    from tailored.ai import claude_code

    monkeypatch.setattr(claude_code, "complete", fake_complete)
    task = ok(api.ai_run(request["proposal_id"]))
    for _ in range(100):
        view = ok(api.task_get(task["task_id"]))
        if view["status"] != "running":
            break
        time.sleep(0.05)
    assert view["status"] == "done"
    assert "camille.durand@example.com" not in seen["prompt"]
    done = ok(api.tailoring_complete(record["id"], request["proposal_id"]))
    assert done["letter_document_id"] and done["result_document_id"] is None


def test_letter_timeouts():
    assert service.timeout_for("tailor_letter") >= 300 and service.timeout_for("tailor_both") >= 300


def test_the_removal_question_counts_letters(api):
    _, base = open_new(api)
    ad, record, request = start_both(api, base, choice="letter")
    ok(api.ai_submit_answer(request["proposal_id"], pasted({"letter": GOOD_LETTER})))
    ok(api.tailoring_complete(record["id"], request["proposal_id"]))
    assert ok(api.job_ad_removal(ad["id"]))["letters"] == 1
    ok(api.job_ad_delete(ad["id"]))
    assert len(ok(api.documents_list("letter"))) == 1  # the letter stays


def test_the_strings_python_names_exist_in_both_languages():
    from tailored.ai import registry

    keys = set()
    for task in ("tailor_letter", "tailor_both"):
        keys |= set(registry.get(task).sent_labels.values())
        keys.add("ai.task.%s" % task)
    keys |= {"ai.sent.letters_not_sent", "data.log.letter_tailored"}
    for lang in ("en", "fr"):
        strings = json.loads((I18N / ("%s.json" % lang)).read_text(encoding="utf-8"))
        assert sorted(k for k in keys if k not in strings) == [], lang


def test_resume_choice_is_unchanged_through_the_api(api):
    _, base = open_new(api)
    ad, record, request = start_both(api, base, choice="resume")
    assert request["task"] == "tailor_resume" and request["prompt"].startswith("You tailor")
    assert "ai.sent.letters_not_sent" not in [i["label_key"] for i in request["sent"]]
    assert letter_tailoring.LETTER_PART not in request["prompt"]


# ---------- two calls at once (the whole completion holds db.LOCK) ----------


def _slow_check(monkeypatch, seconds=0.3):
    real = letter_tailoring.letter_checks

    def slow(*args, **kwargs):
        time.sleep(seconds)
        return real(*args, **kwargs)

    monkeypatch.setattr(letter_tailoring, "letter_checks", slow)


def _at_once(*calls, gap=0.05):
    import threading

    results = [None] * len(calls)

    def run(i, fn):
        results[i] = fn()

    threads = []
    for i, fn in enumerate(calls):
        thread = threading.Thread(target=run, args=(i, fn))
        thread.start()
        threads.append(thread)
        time.sleep(gap)
    for thread in threads:
        thread.join(30)
    return results


def _activity(api, kind):
    return [e for e in ok(api.activity_list(None, 1))["events"] if e["kind"] == kind]


def test_two_completions_of_a_partial_both_make_one_resume(api, monkeypatch):
    _, base = open_new(api)
    ad, record, request = start_both(api, base)
    body = {"resume": json.loads(payload_of(api, request)["resume"]), "letter": dict(GOOD_LETTER, paragraphs=["One."])}
    ok(api.ai_submit_answer(request["proposal_id"], pasted(body)))
    _slow_check(monkeypatch)
    first, second = _at_once(
        lambda: api.tailoring_complete(record["id"], request["proposal_id"]),
        lambda: api.tailoring_complete(record["id"], request["proposal_id"]),
    )
    assert ok(first)["parts"] == {"resume": "done", "letter": "pending"}
    assert err(second)["code"] == "not_pending"  # the answer was used: never "internal"
    assert len(ok(api.documents_list("resume"))) == 2  # the base and one tailored résumé
    assert len(_activity(api, "resume_tailored")) == 1


def test_ask_again_during_a_completion_waits_for_it(api, monkeypatch):
    _, base = open_new(api)
    ad, record, request = start_both(api, base)
    body = {"resume": json.loads(payload_of(api, request)["resume"]), "letter": GOOD_LETTER}
    ok(api.ai_submit_answer(request["proposal_id"], pasted(body)))
    _slow_check(monkeypatch)
    done, again = _at_once(
        lambda: api.tailoring_complete(record["id"], request["proposal_id"]),
        lambda: api.tailoring_prepare(record["id"]),
    )
    assert ok(done)["status"] == "done"
    assert err(again)["code"] == "not_pending"  # nothing left to ask for
    assert len(_activity(api, "resume_tailored")) == 1 and len(_activity(api, "letter_tailored")) == 1
    assert api._conn.execute("SELECT COUNT(*) FROM proposals WHERE status = 'pending'").fetchone()[0] == 0


def test_two_completions_of_a_valid_both_make_one_of_each(api, monkeypatch):
    _, base = open_new(api)
    ad, record, request = start_both(api, base)
    body = {"resume": json.loads(payload_of(api, request)["resume"]), "letter": GOOD_LETTER}
    ok(api.ai_submit_answer(request["proposal_id"], pasted(body)))
    _slow_check(monkeypatch)
    first, second = _at_once(
        lambda: api.tailoring_complete(record["id"], request["proposal_id"]),
        lambda: api.tailoring_complete(record["id"], request["proposal_id"]),
    )
    one, two = ok(first), ok(second)  # the second returns the finished record, as a résumé always did
    assert (one["result_document_id"], one["letter_document_id"]) == (two["result_document_id"], two["letter_document_id"])
    assert len(ok(api.documents_list("resume"))) == 2 and len(ok(api.documents_list("letter"))) == 1
    assert len(_activity(api, "resume_tailored")) == 1 and len(_activity(api, "letter_tailored")) == 1
    assert api._conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0] == 1


def test_letter_request_withholds_job_ad_contacts(api):
    _, base = open_new(api)
    contact = "alex.martin@example.com"
    ad = ok(api.job_ad_add_text(AD + "\nContact " + contact))
    record = ok(api.tailoring_start(ad["id"], base["id"], {"choice": "letter"}))
    prepared = ok(api.tailoring_prepare(record["id"]))
    assert contact not in prepared["prompt"]
    assert "[EMAIL" in payload_of(api, prepared)["job_ad"]
