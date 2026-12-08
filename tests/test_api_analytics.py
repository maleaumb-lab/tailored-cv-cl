"""Api for applications and analytics: envelopes, the active profile, ownership.
Every person and company here is invented."""
from __future__ import annotations

from datetime import date

import pytest

from sample_content import sample
from tailored import activity, api as api_module, documents
from tailored.api import ERROR_CODES, Api


@pytest.fixture
def api(conn, monkeypatch):
    monkeypatch.setattr(api_module, "system_language", lambda: "en")
    return Api(conn)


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


def test_every_method_needs_an_open_profile(api):
    calls = (
        lambda: api.analytics(),
        lambda: api.analytics_day("2026-12-08", "documents"),
        lambda: api.application_create({"company": "Nordvik"}),
        lambda: api.application_update("x", {"company": "Nordvik"}),
        lambda: api.application_set_status("x", "sent"),
        lambda: api.applications_list(),
        lambda: api.application_delete("x"),
        lambda: api.application_suggestions(),
        lambda: api.application_for_document("x"),
    )
    for call in calls:
        assert err(call())["code"] == "no_profile"


def test_record_list_update_and_delete(api):
    open_new(api)
    today = date.today().isoformat()
    created = ok(api.application_create({"company": " Nordvik ", "role": "Export Sales", "industry": "Pumps", "language": "en"}))
    assert created["company"] == "Nordvik" and created["status"] == "sent" and created["sent_on"] == today
    assert [a["id"] for a in ok(api.applications_list())] == [created["id"]]
    updated = ok(api.application_update(created["id"], {"role": "Export Sales Manager"}))
    assert updated["role"] == "Export Sales Manager"
    replied = ok(api.application_set_status(created["id"], "reply"))
    assert replied["status"] == "reply"
    figures = ok(api.analytics())
    assert figures["totals"]["all_time"] == 1 and figures["calendar"]["end"] == today
    day = ok(api.analytics_day(today, "applications"))
    assert [d["id"] for d in day] == [created["id"]]
    ok(api.application_delete(created["id"]))
    assert ok(api.applications_list()) == []


def test_bad_input_gives_plain_errors_with_the_field(api):
    open_new(api)
    problem = err(api.application_create({"company": ""}))
    assert problem["code"] == "invalid" and problem["data"] == {"field": "company"}
    assert err(api.application_create("Nordvik"))["code"] == "bad_request"
    assert err(api.application_create({"company": "A", "salary": "1"}))["code"] == "invalid"
    assert err(api.application_create({"company": "A", "job_ad_id": "x"}))["code"] == "invalid"
    assert err(api.application_set_status("nope", "sent"))["code"] == "not_found"
    assert err(api.analytics_day("08/12/2026", "documents"))["code"] == "bad_request"
    assert err(api.analytics_day("2026-12-08", "visits"))["code"] == "bad_request"
    assert err(api.analytics_day(20261208, "documents"))["code"] == "bad_request"
    assert "invalid" in ERROR_CODES


def test_another_profiles_application_is_not_found(api):
    open_new(api, "Camille")
    mine = ok(api.application_create({"company": "Nordvik"}))
    open_new(api, "Alex")
    assert ok(api.applications_list()) == []
    assert err(api.application_update(mine["id"], {"role": "x"}))["code"] == "not_found"
    assert err(api.application_set_status(mine["id"], "reply"))["code"] == "not_found"
    assert err(api.application_delete(mine["id"]))["code"] == "not_found"
    assert ok(api.analytics())["totals"]["all_time"] == 0


def test_suggestions_and_the_application_of_a_document(api):
    profile = open_new(api)
    resume = documents.create(api._conn, profile["id"], "resume", "CV", "en", sample(), industry="Banking")
    assert ok(api.application_for_document(resume["id"])) is None
    made = ok(api.application_create({"company": "Contoso", "resume_document_id": resume["id"]}))
    assert ok(api.application_for_document(resume["id"]))["id"] == made["id"]
    found = ok(api.application_suggestions())
    assert found["companies"] == ["Contoso"] and found["industries"] == ["Banking"]


def test_recording_logs_events_for_your_data(api):
    profile = open_new(api)
    made = ok(api.application_create({"company": "Nordvik"}))
    ok(api.application_set_status(made["id"], "interview"))
    kinds = [e["kind"] for e in activity.list_events(api._conn, profile["id"])]
    assert kinds[:2] == ["application_status", "application_recorded"]
