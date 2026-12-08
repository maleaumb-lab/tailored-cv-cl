"""Applications: one row per job applied to (a résumé and a letter for one job count once).
Every person, company and job here is invented."""
from __future__ import annotations

import json
from datetime import date

import pytest

from sample_content import sample
from tailored import activity, applications, db, documents, job_ads, profiles, tailoring
from tailored.applications import ApplicationError

TODAY = date(2026, 12, 8)

AD = """Export Sales Manager, Southern Europe

Nordvik Pumps is hiring an Export Sales Manager to grow our distributor network in Spain and Italy.
You will run the weekly pipeline review, negotiate framework contracts and coach a small team.
"""


@pytest.fixture
def pid(conn):
    return profiles.create(conn, "Camille")["id"]


def _resume(conn, pid, title="CV"):
    return documents.create(conn, pid, "resume", title, "en", sample())["id"]


def _letter(conn, pid, title="Letter"):
    # a letter row, written directly: the letter editor does not exist yet
    doc_id = "letter-%s" % title.replace(" ", "-")
    now = "2026-12-01T10:00:00+00:00"
    with db.LOCK:
        conn.execute(
            "INSERT INTO documents (id, profile_id, kind, title, language, template, content_json, "
            "created_at, updated_at) VALUES (?, ?, 'letter', ?, 'en', 'classic', '{}', ?, ?)",
            (doc_id, pid, title, now, now),
        )
    return doc_id


def test_migration_007_makes_the_table(conn):
    cols = {r["name"]: r for r in conn.execute("PRAGMA table_info(applications)").fetchall()}
    assert set(cols) == {
        "id", "profile_id", "job_ad_id", "company", "role", "industry", "language",
        "resume_document_id", "letter_document_id", "status", "sent_on", "created_at", "updated_at",
    }
    indexes = {r["name"] for r in conn.execute("PRAGMA index_list(applications)").fetchall()}
    assert "applications_by_profile" in indexes
    assert conn.execute("PRAGMA user_version").fetchone()[0] >= 7


def test_create_trims_and_defaults_to_sent_today(conn, pid):
    app = applications.create(
        conn, pid, company="  Nordvik Pumps ", role="Export Sales Manager", industry=" Industrial equipment",
        language="en", today=TODAY,
    )
    assert app["company"] == "Nordvik Pumps" and app["industry"] == "Industrial equipment"
    assert app["status"] == "sent" and app["sent_on"] == "2026-12-08"
    assert app["resume"] is None and app["letter"] is None
    assert [a["id"] for a in applications.list_all(conn, pid)] == [app["id"]]


def test_create_validates_in_plain_words(conn, pid):
    bad = [
        ({}, "company"),
        ({"company": "  ", "role": ""}, "company"),
        ({"company": "x" * 121}, "company"),
        ({"role": "x" * 121}, "role"),
        ({"company": "A", "status": "lost"}, "status"),
        ({"company": "A", "language": "de"}, "language"),
        ({"company": "A", "sent_on": "08/12/2026"}, "sent_on"),
        ({"company": "A", "sent_on": "2026-02-30"}, "sent_on"),
        ({"company": "A", "sent_on": "2026-12-09"}, "sent_on"),  # in the future
        ({"company": "A", "resume_document_id": "nope"}, "resume_document_id"),
        ({"company": "A", "company_size": "big"}, None),
        ({"company": 3}, "company"),
    ]
    for fields, field in bad:
        with pytest.raises(ApplicationError) as info:
            applications.create(conn, pid, today=TODAY, **fields)
        assert info.value.code == "invalid", fields
        assert info.value.field == field, fields
        assert str(info.value) and "_" not in str(info.value).split(":")[0], str(info.value)


def test_a_draft_has_no_date_and_a_sent_one_needs_one(conn, pid):
    draft = applications.create(conn, pid, company="Brightfield", status="draft", sent_on="2026-12-01", today=TODAY)
    assert draft["status"] == "draft" and draft["sent_on"] is None
    sent = applications.set_status(conn, pid, draft["id"], "sent", today=TODAY)
    assert sent["sent_on"] == "2026-12-08"
    reply = applications.set_status(conn, pid, draft["id"], "reply", today=date(2026, 12, 20))
    assert reply["sent_on"] == "2026-12-08"  # the date it was sent stays
    back = applications.set_status(conn, pid, draft["id"], "draft", today=TODAY)
    assert back["sent_on"] is None
    with pytest.raises(ApplicationError) as info:
        applications.set_status(conn, pid, draft["id"], "won", today=TODAY)
    assert info.value.code == "invalid"


def test_resume_and_letter_must_be_this_profiles_and_the_right_kind(conn, pid):
    resume = _resume(conn, pid)
    letter = _letter(conn, pid)
    app = applications.create(conn, pid, company="Nordvik", resume_document_id=resume, letter_document_id=letter, today=TODAY)
    assert app["resume"] == {"id": resume, "title": "CV", "removed": False}
    assert app["letter"] == {"id": letter, "title": "Letter", "removed": False}
    for fields in ({"resume_document_id": letter}, {"letter_document_id": resume}):
        with pytest.raises(ApplicationError):
            applications.create(conn, pid, company="X", today=TODAY, **fields)
    other = profiles.create(conn, "Alex")["id"]
    with pytest.raises(ApplicationError):
        applications.create(conn, other, company="X", resume_document_id=resume, today=TODAY)


def test_update_changes_only_the_fields_given(conn, pid):
    app = applications.create(conn, pid, company="Nordvik", role="Sales", industry="Pumps", today=TODAY)
    updated = applications.update(conn, pid, app["id"], role="Export sales", industry="", today=TODAY)
    assert (updated["company"], updated["role"], updated["industry"]) == ("Nordvik", "Export sales", None)
    with pytest.raises(ApplicationError):
        applications.update(conn, pid, app["id"], company="", role="", today=TODAY)


def test_profiles_never_see_each_others_applications(conn, pid):
    app = applications.create(conn, pid, company="Nordvik", today=TODAY)
    other = profiles.create(conn, "Alex")["id"]
    assert applications.list_all(conn, other) == []
    for call in (
        lambda: applications.get(conn, other, app["id"]),
        lambda: applications.update(conn, other, app["id"], company="Z", today=TODAY),
        lambda: applications.set_status(conn, other, app["id"], "reply", today=TODAY),
        lambda: applications.delete(conn, other, app["id"]),
    ):
        with pytest.raises(ApplicationError) as info:
            call()
        assert info.value.code == "not_found"
    assert applications.get(conn, pid, app["id"])["company"] == "Nordvik"


def test_delete(conn, pid):
    app = applications.create(conn, pid, company="Nordvik", today=TODAY)
    applications.delete(conn, pid, app["id"])
    assert applications.list_all(conn, pid) == []
    with pytest.raises(ApplicationError):
        applications.delete(conn, pid, app["id"])


def test_a_deleted_document_leaves_the_application_with_a_removed_link(conn, pid):
    resume = _resume(conn, pid, "Nordvik CV")
    app = applications.create(conn, pid, company="Nordvik", resume_document_id=resume, today=TODAY)
    documents.delete(conn, pid, resume)
    again = applications.get(conn, pid, app["id"])
    assert again["resume"] == {"id": resume, "title": None, "removed": True}
    assert again["status"] == "sent"
    assert applications.list_all(conn, pid)[0]["resume"]["removed"] is True


def test_each_change_logs_an_event(conn, pid):
    app = applications.create(conn, pid, company="Nordvik", role="Sales", today=TODAY)
    applications.set_status(conn, pid, app["id"], "interview", today=TODAY)
    applications.update(conn, pid, app["id"], status="offer", today=TODAY)
    applications.update(conn, pid, app["id"], role="Sales lead", today=TODAY)  # no status change: no event
    events = activity.list_events(conn, pid)
    assert [e["kind"] for e in events] == ["application_status", "application_status", "application_recorded"]
    assert events[0]["ref_id"] == app["id"]
    assert events[0]["data"] == {"company": "Nordvik", "role": "Sales", "status": "offer"}
    assert events[2]["data"] == {"company": "Nordvik", "role": "Sales", "status": "sent"}


def test_newest_first_and_limit(conn, pid):
    ids = []
    for day in (3, 1, 5):
        ids.append(applications.create(conn, pid, company="C%d" % day, sent_on="2026-12-0%d" % day, today=TODAY)["id"])
    draft = applications.create(conn, pid, company="Draft", status="draft", today=TODAY)["id"]
    listed = [a["id"] for a in applications.list_all(conn, pid)]
    assert listed == [draft, ids[2], ids[0], ids[1]]  # drafts (no date yet) first, then by date sent
    assert len(applications.list_all(conn, pid, limit=2)) == 2


def test_suggestions_group_spellings_and_include_document_fields(conn, pid):
    for company in ("Nordvik", "nordvik ", "NORDVIK", "Nordvik", "Brightfield"):
        applications.create(conn, pid, company=company, industry="Pumps", today=TODAY)
    documents.create(conn, pid, "resume", "CV", "en", sample(), company="Contoso", role="Risk analyst", industry="Banking")
    found = applications.suggestions(conn, pid)
    assert found["companies"][:2] == ["Nordvik", "Brightfield"]
    assert "Contoso" in found["companies"] and "nordvik " not in found["companies"]
    assert found["roles"] == ["Risk analyst"]
    assert found["industries"] == ["Pumps", "Banking"]
    other = profiles.create(conn, "Alex")["id"]
    assert applications.suggestions(conn, other) == {"companies": [], "roles": [], "industries": []}


def test_for_document(conn, pid):
    resume = _resume(conn, pid)
    assert applications.for_document(conn, pid, resume) is None
    app = applications.create(conn, pid, company="Nordvik", resume_document_id=resume, today=TODAY)
    assert applications.for_document(conn, pid, resume)["id"] == app["id"]
    assert applications.for_document(conn, pid, None) is None


# ---------- made by a tailoring ----------


def _tailor(conn, pid, base_id, ad):
    record = tailoring.start(conn, pid, ad["id"], base_id, {"emphasis": "", "angle": "", "notes": "", "topics": []})
    request = tailoring.prepare(conn, pid, record["id"])
    answer = {"resume": json.loads(request["payload"]["resume"]), "gaps": [], "changes": []}
    return tailoring.complete(conn, pid, record["id"], answer)


def test_a_completed_tailoring_creates_a_draft_application_for_its_job_ad(conn, pid):
    base = _resume(conn, pid, "Sample résumé")
    ad = job_ads.update_fields(conn, pid, job_ads.add(conn, pid, AD)["id"], {"industry": "Industrial equipment", "language": "en"})
    done = _tailor(conn, pid, base, ad)
    found = applications.list_all(conn, pid)
    assert len(found) == 1
    app = found[0]
    assert app["status"] == "draft" and app["sent_on"] is None
    assert app["job_ad_id"] == ad["id"]
    assert (app["company"], app["role"], app["industry"], app["language"]) == (
        ad["company"], ad["role"], "Industrial equipment", "en",
    )
    assert app["resume"]["id"] == done["result_document_id"]
    assert applications.for_document(conn, pid, done["result_document_id"])["id"] == app["id"]
    kinds = [e["kind"] for e in activity.list_events(conn, pid)]
    assert kinds.count("application_recorded") == 1


def test_a_second_tailoring_for_the_same_ad_updates_the_same_application(conn, pid):
    base = _resume(conn, pid, "Sample résumé")
    ad = job_ads.add(conn, pid, AD)
    first = _tailor(conn, pid, base, ad)
    app = applications.list_all(conn, pid)[0]
    applications.set_status(conn, pid, app["id"], "sent", today=TODAY)
    second = _tailor(conn, pid, base, ad)
    assert second["result_document_id"] != first["result_document_id"]
    found = applications.list_all(conn, pid)
    assert len(found) == 1 and found[0]["id"] == app["id"]
    assert found[0]["resume"]["id"] == second["result_document_id"]
    assert found[0]["status"] == "sent"  # what the user marked stays


def test_a_failing_application_never_fails_the_tailoring(conn, pid, monkeypatch):
    base = _resume(conn, pid, "Sample résumé")
    ad = job_ads.add(conn, pid, AD)

    def broken(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(applications, "_upsert_for_job_ad", broken)
    done = _tailor(conn, pid, base, ad)
    assert done["status"] == "done"
    assert applications.list_all(conn, pid) == []


# ---------- fix round 1 ----------


def test_an_unnamed_tailoring_draft_can_be_marked_sent(conn, pid):
    base = _resume(conn, pid, "Sample résumé")
    ad = job_ads.add(conn, pid, "Looking for someone who likes spreadsheets and calm people.")
    assert not ad["company"] and not ad["role"]
    _tailor(conn, pid, base, ad)
    draft = applications.list_all(conn, pid)[0]
    assert draft["status"] == "draft" and not draft["company"] and not draft["role"]
    sent = applications.set_status(conn, pid, draft["id"], "sent", today=TODAY)
    assert sent["status"] == "sent" and sent["sent_on"] == "2026-12-08"
    replied = applications.set_status(conn, pid, draft["id"], "reply", today=TODAY)
    assert replied["status"] == "reply"


def test_a_job_ad_can_be_saved_with_neither_company_nor_role(conn, pid):
    """The job-ad screens do not ask for either field, so a draft can come from an unnamed ad."""
    ad = job_ads.add(conn, pid, AD)
    assert ad["company"] and ad["role"]
    cleared = job_ads.update_fields(conn, pid, ad["id"], {"company": "", "role": ""})
    assert cleared["company"] is None and cleared["role"] is None
    base = _resume(conn, pid)
    _tailor(conn, pid, base, cleared)
    draft = applications.list_all(conn, pid)[0]
    assert (draft["company"], draft["role"]) == (None, None)
    assert applications.set_status(conn, pid, draft["id"], "sent", today=TODAY)["status"] == "sent"


def test_the_company_or_role_rule_stays_where_the_user_types_them(conn, pid):
    with pytest.raises(ApplicationError) as info:
        applications.create(conn, pid, industry="Banking", status="draft", today=TODAY)
    assert (info.value.code, info.value.field) == ("invalid", "company")
    named = applications.create(conn, pid, company="Nordvik", today=TODAY)
    for fields in ({"company": ""}, {"company": "", "role": " "}):
        with pytest.raises(ApplicationError) as info:
            applications.update(conn, pid, named["id"], today=TODAY, **fields)
        assert info.value.field == "company"
    assert applications.get(conn, pid, named["id"])["company"] == "Nordvik"
    # other fields of an unnamed application can change without naming it
    base = _resume(conn, pid)
    ad = job_ads.add(conn, pid, "Looking for someone who likes spreadsheets.")
    _tailor(conn, pid, base, ad)
    draft = [a for a in applications.list_all(conn, pid) if a["job_ad_id"]][0]
    assert applications.update(conn, pid, draft["id"], today=TODAY, industry="Banking")["industry"] == "Banking"


def test_editing_an_application_whose_document_was_deleted_keeps_the_removed_link(conn, pid):
    resume = _resume(conn, pid, "Nordvik CV")
    letter = _letter(conn, pid)
    app = applications.create(conn, pid, company="Nordvik", resume_document_id=resume, letter_document_id=letter, today=TODAY)
    documents.delete(conn, pid, resume)
    saved = applications.update(
        conn, pid, app["id"], today=TODAY, company="Nordvik Pumps", resume_document_id=resume, letter_document_id=letter,
    )
    assert saved["company"] == "Nordvik Pumps"
    assert saved["resume"] == {"id": resume, "title": None, "removed": True}
    assert saved["letter"]["removed"] is False
    # a different unknown id is still refused, and so is a document of another profile
    with pytest.raises(ApplicationError) as info:
        applications.update(conn, pid, app["id"], today=TODAY, resume_document_id="gone-too")
    assert info.value.field == "resume_document_id"
    other = profiles.create(conn, "Alex")["id"]
    foreign = _resume(conn, other, "Alex CV")
    with pytest.raises(ApplicationError) as info:
        applications.update(conn, pid, app["id"], today=TODAY, resume_document_id=foreign)
    assert info.value.field == "resume_document_id"
    # a removed link can still be cleared
    cleared = applications.update(conn, pid, app["id"], today=TODAY, resume_document_id="")
    assert cleared["resume"] is None


def test_a_new_application_cannot_use_an_unknown_document_even_with_the_same_id(conn, pid):
    with pytest.raises(ApplicationError):
        applications.create(conn, pid, company="X", resume_document_id="never-existed", today=TODAY)


def test_list_pages_and_counts(conn, pid):
    for n in range(230):
        applications.create(conn, pid, company="C%03d" % n, sent_on="2026-%02d-%02d" % (1 + n // 28 % 11, 1 + n % 28), today=TODAY)
    assert applications.count(conn, pid) == 230
    everything = [a["id"] for a in applications.list_all(conn, pid, limit=1000)]
    assert len(set(everything)) == 230
    pages = []
    for offset in range(0, 230, 100):
        pages += [a["id"] for a in applications.list_all(conn, pid, limit=100, offset=offset)]
    assert pages == everything
    assert applications.list_all(conn, pid, limit=100, offset=300) == []
    other = profiles.create(conn, "Alex")["id"]
    assert applications.count(conn, other) == 0
