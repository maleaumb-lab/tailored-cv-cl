"""Job Spotter storage: migration 009, offers in and out, stages, preferences, targets, links to
job ads and applications, AI scores, the archive. Every offer, person and company is invented."""
from __future__ import annotations

import json
import shutil
import sqlite3
import time
from datetime import date, datetime

import pytest

from sample_content import sample
from tailored import applications, db, documents, job_ads, job_spotter, label_groups, profiles
from tailored import spotter_score
from tailored.job_spotter import SpotterError
from test_spotter_text import ALERT, EN_FREE, EN_OFFER, FR_OFFER

def _columns(conn, table):
    return [r["name"] for r in conn.execute("PRAGMA table_info(%s)" % table)]


@pytest.fixture
def pid(conn):
    return profiles.create(conn, "Camille")["id"]


def _resume(conn, pid):
    return documents.create(conn, pid, "resume", "Sales résumé", "en", sample())["id"]


# ---------- migration 009 ----------


def test_tables_and_indexes(conn):
    assert _columns(conn, "job_offers") == [
        "id", "profile_id", "title", "company", "city", "country", "contract", "start_date", "link", "language",
        "description", "source", "source_name", "source_key", "stage", "stage_dates", "quick_score",
        "quick_reasons", "ai_score", "ai_reasons", "preference", "note", "job_ad_id", "application_id",
        "created_at", "updated_at",
    ]
    assert _columns(conn, "job_spotter_settings") == ["profile_id", "targets_json", "resume_id", "view", "updated_at"]
    indexes = {r["name"] for r in conn.execute("PRAGMA index_list(job_offers)")}
    assert {"job_offers_by_key", "job_offers_by_profile"} <= indexes


LATEST = max(int(f.name[:3]) for f in db.MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql"))


def _old_folder(tmp_path_factory, upto):
    old = tmp_path_factory.mktemp("old")
    for f in sorted(db.MIGRATIONS_DIR.glob("*.sql")):
        if int(f.name[:3]) <= upto:
            shutil.copyfile(str(f), str(old / f.name))
    return old


def test_a_version_7_database_upgrades_to_9(data_dir, tmp_path_factory):
    conn = db.connect()
    assert db.migrate(conn, migrations_dir=_old_folder(tmp_path_factory, 7)) == 7
    pid = profiles.create(conn, "Camille")["id"]
    applications.create(conn, pid, company="Nordvik Pumps", role="Buyer")
    assert db.migrate(conn) == LATEST  # 009, then any later migration on disk (011)
    assert profiles.get(conn, pid)["name"] == "Camille"
    assert applications.count(conn, pid) == 1
    assert job_spotter.list_offers(conn, pid) == []
    assert (data_dir / "app.db.bak-7").exists()
    conn.close()


def test_a_version_7_database_takes_008_then_009(data_dir, tmp_path_factory):
    conn = db.connect()
    assert db.migrate(conn, migrations_dir=_old_folder(tmp_path_factory, 7)) == 7
    pid = profiles.create(conn, "Camille")["id"]
    assert db.migrate(conn, migrations_dir=_old_folder(tmp_path_factory, 8)) == 8  # the real 008
    label_groups.create(conn, pid, "Leadership")
    assert db.migrate(conn) == LATEST  # 009, then any later migration on disk (011)
    assert job_spotter.label_group_names(conn, pid) == ["Leadership"]
    resume_id = _resume(conn, pid)
    assert "Leadership" in job_spotter.suggest_targets(conn, pid, resume_id)["wanted"]
    conn.close()


def test_no_groups_no_group_names(conn, pid):
    assert job_spotter.label_group_names(conn, pid) == []


def test_contact_details_in_group_names_never_become_targets_nor_reach_the_ai(conn, pid):
    resume_id = _resume(conn, pid)
    label_groups.create(conn, pid, "Tools")
    label_groups.create(conn, pid, "Ask camille.durand@example.com")
    label_groups.create(conn, pid, "Call +33 6 00 00 00 00")
    label_groups.create(conn, pid, "Write to other.person@example.org")
    wanted = job_spotter.suggest_targets(conn, pid, resume_id)["wanted"]
    assert "Tools" in wanted
    assert not [w for w in wanted if "@" in w or "00 00" in w]
    # targets typed by hand with a contact detail: withheld in the AI request like the résumé
    content = documents.get(conn, pid, resume_id)["content"]
    targets = dict(spotter_score.empty_targets(), wanted=["Tools", "camille.durand@example.com", "+33 6 00 00 00 00"])
    payload = spotter_score.build_ai_payload(content, targets, [{"id": "o1", "title": "Buyer", "description": "Text"}])
    sent = json.dumps(payload, ensure_ascii=False)
    assert "camille.durand@example.com" not in sent and "00 00 00 00" not in sent
    assert "[EMAIL]" in payload["targets"] and "[PHONE]" in payload["targets"] and "Tools" in payload["targets"]


def test_checks_on_stage_source_and_preference(conn, pid):
    row = "INSERT INTO job_offers (id, profile_id, description, source, source_key, stage, preference, created_at, updated_at) VALUES (?, ?, 'x', ?, ?, ?, ?, 't', 't')"
    for values in (("paste", "k1", "lost", "none"), ("radio", "k2", "new", "none"), ("paste", "k3", "new", "love")):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(row, ("id-" + values[1], pid) + values)


# ---------- offers in ----------


def test_paste_one_offer(conn, pid):
    result = job_spotter.add_text(conn, pid, EN_OFFER, "https://jobs.example.com/view/42")
    assert result["found"] == 1 and result["duplicates"] == 0
    offer = result["added"][0]
    assert offer["title"] == "Field Service Engineer"
    assert offer["company"] == "Nordvik Pumps"
    assert offer["link"] == "https://jobs.example.com/view/42"
    assert offer["source"] == "paste" and offer["stage"] == "new"
    assert offer["quick_score"] is None and offer["quick_reasons"] == [{"key": "no_targets", "points": 0}]
    assert "description" not in offer and offer["excerpt"].startswith("Job title:")
    full = job_spotter.get(conn, pid, offer["id"])
    assert full["description"] == EN_OFFER.strip()


def test_paste_several_offers_each_keeps_its_own_link(conn, pid):
    result = job_spotter.add_text(conn, pid, ALERT, "https://ignored.example.com")
    assert result["found"] == 3 and len(result["added"]) == 3
    links = sorted(o["link"] for o in result["added"])
    assert links == ["https://jobs.example.com/view/1001", "https://jobs.example.com/view/1002", "https://jobs.example.com/view/1003"]


def test_the_same_offer_is_not_added_twice(conn, pid):
    job_spotter.add_text(conn, pid, ALERT)
    again = job_spotter.add_text(conn, pid, ALERT.replace("Data Analyst\n", "data analyst \n", 1))
    assert again["added"] == [] and again["duplicates"] == 3
    within = job_spotter.add_text(conn, pid, EN_FREE + "\n-----\n" + EN_FREE)
    assert len(within["added"]) == 1 and within["duplicates"] == 1


def test_profiles_are_kept_apart(conn, pid):
    other = profiles.create(conn, "Alex")["id"]
    mine = job_spotter.add_text(conn, pid, EN_OFFER)["added"][0]
    assert job_spotter.add_text(conn, other, EN_OFFER)["added"]  # not a duplicate in another profile
    assert len(job_spotter.list_offers(conn, other)) == 1
    for call in (
        lambda: job_spotter.get(conn, other, mine["id"]),
        lambda: job_spotter.update(conn, other, mine["id"], {"title": "x"}),
        lambda: job_spotter.set_stage(conn, other, mine["id"], "shortlisted"),
        lambda: job_spotter.job_ad_for(conn, other, mine["id"]),
    ):
        with pytest.raises(SpotterError) as info:
            call()
        assert info.value.code == "not_found"
    assert job_spotter.delete(conn, other, [mine["id"]]) == 0
    assert job_spotter.archive(conn, other, [mine["id"]]) == 0
    assert job_spotter.get(conn, pid, mine["id"])["stage"] == "new"


def test_deleting_a_profile_deletes_its_offers_and_settings(conn, pid):
    job_spotter.add_text(conn, pid, EN_OFFER)
    job_spotter.set_view(conn, pid, "cards")
    conn.execute("DELETE FROM profiles WHERE id = ?", (pid,))
    assert conn.execute("SELECT COUNT(*) FROM job_offers").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM job_spotter_settings").fetchone()[0] == 0


@pytest.mark.parametrize("text, link, code", [
    ("", None, "empty_text"), ("   ", None, "empty_text"), (None, None, "empty_text"),
    (EN_OFFER, "javascript:alert(1)", "bad_link"), ("x" * 400001, None, "too_long"),
])
def test_paste_refusals(conn, pid, text, link, code):
    with pytest.raises(SpotterError) as info:
        job_spotter.add_text(conn, pid, text, link)
    assert info.value.code == code


def test_a_long_offer_is_capped_and_control_characters_go(conn, pid):
    text = "Job title: Buyer\x07\n\n" + "word " * 6000
    offer = job_spotter.add_text(conn, pid, text)["added"][0]
    full = job_spotter.get(conn, pid, offer["id"])
    assert len(full["description"]) <= job_ads.MAX_TEXT
    assert "\x07" not in full["description"]


def test_add_offers_is_the_seam_for_other_sources(conn, pid):
    result = job_spotter.add_offers(conn, pid, [{"text": EN_FREE, "title": "Given title"}], "mailbox", "alerts")
    offer = result["added"][0]
    assert offer["source"] == "mailbox" and offer["source_name"] == "alerts"
    assert offer["title"] == "Given title"  # a field given is kept, the others are guessed
    assert offer["company"] == "Calvane Freight"
    with pytest.raises(SpotterError):
        job_spotter.add_offers(conn, pid, [{"text": "x"}], "scraper")
    with pytest.raises(SpotterError) as info:
        job_spotter.add_offers(conn, pid, [{"text": "x %d" % i} for i in range(job_spotter.MAX_BATCH + 1)], "paste")
    assert info.value.code == "too_many"


# ---------- changes ----------


def test_update_fields_and_score_follows(conn, pid):
    job_spotter.set_targets(conn, pid, {"titles": ["product owner"]})
    offer = job_spotter.add_text(conn, pid, EN_OFFER)["added"][0]
    assert offer["quick_score"] == 0
    changed = job_spotter.update(conn, pid, offer["id"], {"title": "Product Owner", "note": "Ask about travel.\nTwice.", "city": ""})
    assert changed["title"] == "Product Owner" and changed["city"] is None
    assert changed["note"] == "Ask about travel.\nTwice."
    assert changed["quick_score"] == 100
    with pytest.raises(SpotterError):
        job_spotter.update(conn, pid, offer["id"], {"description": "x"})
    with pytest.raises(SpotterError) as info:
        job_spotter.update(conn, pid, offer["id"], {"link": "file:///etc/passwd"})
    assert info.value.code == "bad_link"
    with pytest.raises(SpotterError) as info:
        job_spotter.update(conn, pid, offer["id"], {"title": "x" * 121})
    assert info.value.code == "too_long"
    with pytest.raises(SpotterError):
        job_spotter.update(conn, pid, offer["id"], {"language": "de"})


def test_stages_and_their_dates(conn, pid):
    offer = job_spotter.add_text(conn, pid, EN_OFFER)["added"][0]
    assert list(offer["stage_dates"]) == ["new"]
    for stage in ("shortlisted", "interview", "rejected"):
        offer = job_spotter.set_stage(conn, pid, offer["id"], stage)
    assert offer["stage"] == "rejected"
    assert set(offer["stage_dates"]) == {"new", "shortlisted", "interview", "rejected"}
    with pytest.raises(SpotterError):
        job_spotter.set_stage(conn, pid, offer["id"], "hired")


def test_preferences_rank_similar_offers_and_undo(conn, pid):
    job_spotter.set_targets(conn, pid, {"wanted": ["analyst"]})
    added = job_spotter.add_text(conn, pid, ALERT)["added"]
    first = next(o for o in added if o["title"] == "Data Analyst")
    job_spotter.set_preference(conn, pid, first["id"], "liked")
    ranked = job_spotter.list_offers(conn, pid)
    junior = next(o for o in ranked if o["title"] == "Junior Data Analyst")
    assert junior["adjustment"] > 0 and junior["adjust_reasons"][0]["key"] == "like_similar"
    job_spotter.set_preference(conn, pid, first["id"], "none")
    assert all(o["adjustment"] == 0 for o in job_spotter.list_offers(conn, pid))
    with pytest.raises(SpotterError):
        job_spotter.set_preference(conn, pid, first["id"], "love")


def test_archive_and_delete_in_bulk(conn, pid):
    ids = [o["id"] for o in job_spotter.add_text(conn, pid, ALERT)["added"]]
    assert job_spotter.archive(conn, pid, ids[:2] + ["unknown"]) == 2
    stages = {o["id"]: o["stage"] for o in job_spotter.list_offers(conn, pid)}
    assert [stages[i] for i in ids] == ["archived", "archived", "new"]
    assert job_spotter.counts_by_stage(conn, pid)["archived"] == 2
    assert job_spotter.delete(conn, pid, ids) == 3
    assert job_spotter.list_offers(conn, pid) == []
    for bad in ([], "x", [1], ["x"] * (job_spotter.MAX_IDS + 1)):
        with pytest.raises(SpotterError):
            job_spotter.delete(conn, pid, bad)


# ---------- targets ----------


def test_targets_are_saved_per_profile_and_score_every_offer(conn, pid):
    resume_id = _resume(conn, pid)
    job_spotter.add_text(conn, pid, EN_OFFER)
    saved = job_spotter.set_targets(conn, pid, {"titles": ["service engineer"], "places_wanted": ["Rotterdam"]}, resume_id)
    assert saved["targets"]["titles"] == ["service engineer"] and saved["resume_id"] == resume_id
    offer = job_spotter.list_offers(conn, pid)[0]
    assert offer["quick_score"] > 50
    assert [r["key"] for r in offer["quick_reasons"]][:1] == ["target_title"]
    other = profiles.create(conn, "Alex")["id"]
    assert job_spotter.settings(conn, other)["targets"]["titles"] == []
    with pytest.raises(SpotterError):
        job_spotter.set_targets(conn, other, {}, resume_id)  # another profile's résumé
    with pytest.raises(SpotterError):
        job_spotter.set_targets(conn, pid, {"titles": "x"})


def test_a_deleted_resume_is_no_longer_compared(conn, pid):
    resume_id = _resume(conn, pid)
    job_spotter.set_targets(conn, pid, {}, resume_id)
    job_spotter.add_text(conn, pid, EN_OFFER)
    documents.delete(conn, pid, resume_id)
    job_spotter.rescore_all(conn, pid)
    assert job_spotter.list_offers(conn, pid)[0]["quick_score"] is None


def test_view_is_remembered(conn, pid):
    assert job_spotter.settings(conn, pid)["view"] == "table"
    job_spotter.set_view(conn, pid, "cards")
    assert job_spotter.settings(conn, pid)["view"] == "cards"
    with pytest.raises(SpotterError):
        job_spotter.set_view(conn, pid, "grid")


# ---------- job ads and applications ----------


def test_tailor_makes_one_job_ad_and_reuses_it(conn, pid):
    offer = job_spotter.add_text(conn, pid, EN_OFFER)["added"][0]
    ad = job_spotter.job_ad_for(conn, pid, offer["id"])
    assert ad["company"] == "Nordvik Pumps" and ad["role"] == "Field Service Engineer"
    assert ad["text"] == EN_OFFER.strip()
    assert job_spotter.job_ad_for(conn, pid, offer["id"])["id"] == ad["id"]
    job_ads.delete(conn, pid, ad["id"])
    assert job_spotter.get(conn, pid, offer["id"])["job_ad_id"] is None  # ON DELETE SET NULL
    assert job_spotter.job_ad_for(conn, pid, offer["id"])["id"] != ad["id"]


def test_mark_applied_without_an_application_asks_for_the_form(conn, pid):
    offer = job_spotter.add_text(conn, pid, EN_OFFER)["added"][0]
    result = job_spotter.mark_applied(conn, pid, offer["id"])
    assert result["needs_form"] is True and result["application"] is None
    assert result["offer"]["stage"] == "applied"
    app = applications.create(conn, pid, company="Nordvik Pumps", role="Field Service Engineer")
    linked = job_spotter.link_application(conn, pid, offer["id"], app["id"])
    assert linked["application_id"] == app["id"]
    with pytest.raises(SpotterError):
        job_spotter.link_application(conn, pid, offer["id"], "unknown")


def test_mark_applied_sends_the_draft_of_a_tailoring(conn, pid):
    offer = job_spotter.add_text(conn, pid, EN_OFFER)["added"][0]
    ad = job_spotter.job_ad_for(conn, pid, offer["id"])
    resume_id = _resume(conn, pid)
    draft = applications.record_tailoring(conn, pid, ad, resume_id)
    assert draft["status"] == "draft"
    result = job_spotter.mark_applied(conn, pid, offer["id"])
    assert result["needs_form"] is False
    assert result["application"]["id"] == draft["id"] and result["application"]["status"] == "sent"
    assert result["offer"]["application_id"] == draft["id"]


def test_an_application_sent_in_analytics_moves_the_offer_to_applied(conn, pid):
    offer = job_spotter.add_text(conn, pid, EN_OFFER)["added"][0]
    ad = job_spotter.job_ad_for(conn, pid, offer["id"])
    draft = applications.record_tailoring(conn, pid, ad, _resume(conn, pid))
    assert job_spotter.list_offers(conn, pid)[0]["stage"] == "new"  # a draft is not sent yet
    applications.set_status(conn, pid, draft["id"], "sent")
    listed = job_spotter.list_offers(conn, pid)[0]
    assert listed["stage"] == "applied" and listed["application_id"] == draft["id"]
    # an offer already further along is left where it is
    job_spotter.set_stage(conn, pid, offer["id"], "interview")
    assert job_spotter.list_offers(conn, pid)[0]["stage"] == "interview"


def test_a_stage_set_by_hand_after_the_sync_stays(conn, pid):
    offer = job_spotter.add_text(conn, pid, EN_OFFER)["added"][0]
    ad = job_spotter.job_ad_for(conn, pid, offer["id"])
    draft = applications.record_tailoring(conn, pid, ad, _resume(conn, pid))
    applications.set_status(conn, pid, draft["id"], "sent")
    assert job_spotter.list_offers(conn, pid)[0]["stage"] == "applied"
    job_spotter.set_stage(conn, pid, offer["id"], "shortlisted")  # the user moves it back
    for _ in range(3):
        assert job_spotter.list_offers(conn, pid)[0]["stage"] == "shortlisted"
    # a later stage is never pulled back to Applied either
    for stage in ("interview", "offer", "rejected"):
        job_spotter.set_stage(conn, pid, offer["id"], stage)
        assert job_spotter.list_offers(conn, pid)[0]["stage"] == stage


def test_a_shortlisted_offer_still_moves_when_its_application_is_sent_later(conn, pid):
    offer = job_spotter.add_text(conn, pid, EN_OFFER)["added"][0]
    job_spotter.set_stage(conn, pid, offer["id"], "shortlisted")  # by hand, before any application
    ad = job_spotter.job_ad_for(conn, pid, offer["id"])
    draft = applications.record_tailoring(conn, pid, ad, _resume(conn, pid))
    applications.set_status(conn, pid, draft["id"], "sent")
    assert job_spotter.list_offers(conn, pid)[0]["stage"] == "applied"


def test_a_hand_move_while_the_application_is_a_draft_keeps_the_automatic_applied(conn, pid):
    offer = job_spotter.add_text(conn, pid, EN_OFFER)["added"][0]
    ad = job_spotter.job_ad_for(conn, pid, offer["id"])  # Tailor from the offer
    draft = applications.record_tailoring(conn, pid, ad, _resume(conn, pid))
    assert draft["status"] == "draft"
    job_spotter.set_stage(conn, pid, offer["id"], "shortlisted")  # by hand, application still a draft
    assert job_spotter.list_offers(conn, pid)[0]["stage"] == "shortlisted"
    applications.set_status(conn, pid, draft["id"], "sent")  # marked sent in Analytics
    assert job_spotter.list_offers(conn, pid)[0]["stage"] == "applied"
    # a hand move made after it was sent is never overridden
    job_spotter.set_stage(conn, pid, offer["id"], "new")
    assert job_spotter.list_offers(conn, pid)[0]["stage"] == "new"


# ---------- the same offer twice ----------

_INTRO = ("Nordvik Pumps is a family-owned maker of industrial pumps founded in 1962. " * 9)[:600]


def test_the_same_offer_with_other_spacing_is_one_offer_and_is_named(conn, pid):
    first = job_spotter.add_text(conn, pid, EN_OFFER)
    again = job_spotter.add_text(conn, pid, EN_OFFER.replace("family-owned maker", "family-owned  maker").replace("\n\n", "\n\n\n"))
    assert len(first["added"]) == 1 and again["added"] == [] and again["duplicates"] == 1
    assert again["duplicate_titles"] == ["Field Service Engineer · Nordvik Pumps"]


def test_the_same_title_and_company_in_another_city_is_another_offer(conn, pid):
    lyon = "Job title: Sales Manager\nCompany: Nordvik Pumps\nLocation: Lyon, France\n\n%s\nBased in our Lyon office." % _INTRO
    oslo = "Job title: Sales Manager\nCompany: Nordvik Pumps\nLocation: Oslo, Norway\n\n%s\nBased in our Oslo office." % _INTRO
    assert len(job_spotter.add_text(conn, pid, lyon)["added"]) == 1
    second = job_spotter.add_text(conn, pid, oslo)
    assert len(second["added"]) == 1 and second["duplicates"] == 0
    # a difference after the first 500 characters is enough
    late = lyon.replace("Based in our Lyon office.", "Based in our Lyon office, two days at home.")
    assert len(job_spotter.add_text(conn, pid, late)["added"]) == 1


def test_the_same_offer_pasted_again_with_its_link_filled_is_one_offer(conn, pid):
    assert len(job_spotter.add_text(conn, pid, EN_OFFER)["added"]) == 1
    again = job_spotter.add_text(conn, pid, EN_OFFER, "https://jobs.example.com/offers/4471")
    assert again["added"] == [] and again["duplicates"] == 1


def test_two_alert_emails_differing_by_a_tracking_parameter_give_one_offer(conn, pid):
    base = "Job title: Sales Manager\nCompany: Nordvik Pumps\nLocation: Lyon, France\n\n%s\nApply: %s\n"
    first = base % (_INTRO, "https://jobs.example.com/offers/4471?utm_source=alert&utm_campaign=monday")
    second = base % (_INTRO, "https://jobs.example.com/offers/4471?utm_source=alert&utm_campaign=tuesday")
    assert len(job_spotter.add_text(conn, pid, first)["added"]) == 1
    again = job_spotter.add_text(conn, pid, second)
    assert again["added"] == [] and again["duplicates"] == 1
    # the round-1 guarantee holds: same title and company in another city is another offer
    oslo = first.replace("Lyon, France", "Oslo, Norway")
    assert len(job_spotter.add_text(conn, pid, oslo)["added"]) == 1


def test_import_is_capped_with_one_warning(conn, pid, monkeypatch):
    monkeypatch.setattr(job_spotter, "MAX_IMPORT_OFFERS", 30)
    items = [{"description": "Job title: Clerk %d\nCompany: Firm\n\nA plain offer text number %d." % (i, i)} for i in range(45)]
    members = [("spotter/offers-001.json", json.dumps({"offers": items[:25]}).encode()),
               ("spotter/offers-002.json", json.dumps({"offers": items[25:]}).encode())]
    result, warnings = job_spotter.import_members(conn, pid, members)
    assert result["offers_added"] == 30 and result["offers_over_cap"] == 15 and result["offers_skipped"] == 15
    assert warnings == [{"code": "too_many_offers", "name": "spotter"}]


def test_deleting_an_application_unlinks_the_offer(conn, pid):
    offer = job_spotter.add_text(conn, pid, EN_OFFER)["added"][0]
    app = applications.create(conn, pid, company="Nordvik Pumps")
    job_spotter.link_application(conn, pid, offer["id"], app["id"])
    applications.delete(conn, pid, app["id"])
    assert job_spotter.get(conn, pid, offer["id"])["application_id"] is None


# ---------- the AI score ----------


def test_ai_payload_needs_a_resume_or_targets(conn, pid):
    offer = job_spotter.add_text(conn, pid, EN_OFFER)["added"][0]
    with pytest.raises(SpotterError) as info:
        job_spotter.ai_payload(conn, pid, [offer["id"]], "en")
    assert info.value.code == "no_targets"
    job_spotter.set_targets(conn, pid, {"titles": ["engineer"]})
    payload = job_spotter.ai_payload(conn, pid, [offer["id"]], "en")
    assert json.loads(payload["offers"])[0]["id"] == offer["id"]
    with pytest.raises(SpotterError) as info:
        job_spotter.ai_payload(conn, pid, ["a%d" % i for i in range(11)], "en")
    assert info.value.code == "too_many"


def test_store_ai_keeps_scores_beside_and_never_touches_user_fields(conn, pid):
    offer = job_spotter.add_text(conn, pid, EN_OFFER)["added"][0]
    job_spotter.update(conn, pid, offer["id"], {"title": "My own title"})
    answer = {"scores": [{"id": offer["id"], "score": 77, "strengths": ["Pumps"], "gaps": ["Dutch"], "advice": "Mention it.",
                          "title": "AI title"}]}
    result = job_spotter.store_ai(conn, pid, answer, [offer["id"]])
    assert result["rated"] == [offer["id"]]
    stored = job_spotter.get(conn, pid, offer["id"])
    assert stored["ai_score"] == 77 and stored["ai_reasons"]["gaps"] == ["Dutch"]
    assert stored["title"] == "My own title"
    with pytest.raises(SpotterError) as info:
        job_spotter.store_ai(conn, pid, {"scores": [{"id": "other", "score": 5}]}, [offer["id"]])
    assert info.value.code == "bad_answer"


# ---------- the archive ----------


def test_export_and_import_round_trip(conn, pid):
    job_spotter.set_targets(conn, pid, {"titles": ["analyst"], "languages": ["en"]})
    added = job_spotter.add_text(conn, pid, ALERT)["added"]
    job_spotter.update(conn, pid, added[0]["id"], {"note": "Call on Monday."})
    job_spotter.set_stage(conn, pid, added[0]["id"], "shortlisted")
    job_spotter.set_preference(conn, pid, added[1]["id"], "liked")
    job_spotter.store_ai(conn, pid, {"scores": [{"id": added[2]["id"], "score": 64, "strengths": [], "gaps": [], "advice": "Go."}]},
                         [added[2]["id"]])
    data = json.loads(json.dumps(job_spotter.export_data(conn, pid)))
    assert len(data["offers"]) == 3 and data["targets"]["titles"] == ["analyst"]
    assert all("job_ad_id" not in o and "id" not in o for o in data["offers"])

    other = profiles.create(conn, "Alex")["id"]
    result = job_spotter.import_data(conn, other, data)
    assert result == {"offers_added": 3, "offers_skipped": 0, "targets_taken": 1}
    theirs = {o["title"]: o for o in job_spotter.list_offers(conn, other)}
    mine = {o["title"]: o for o in job_spotter.list_offers(conn, pid)}
    assert set(theirs) == set(mine)
    for title, offer in mine.items():
        for key in ("company", "city", "country", "link", "stage", "preference", "note", "ai_score", "quick_score"):
            assert theirs[title][key] == offer[key], (title, key)
    again = job_spotter.import_data(conn, other, data)
    assert again["offers_added"] == 0 and again["offers_skipped"] == 3 and again["targets_taken"] == 0


def test_import_skips_bad_offers(conn, pid):
    result = job_spotter.import_data(conn, pid, {"offers": [
        {"description": EN_OFFER, "title": "x" * 500}, {"title": "no text"}, "nope", {"description": "   "},
        {"description": FR_OFFER, "stage": "hired", "ai_score": 900, "ai_reasons": {"advice": "x"}},
    ], "targets": {"titles": [1]}})
    assert result == {"offers_added": 1, "offers_skipped": 4, "targets_taken": 0}
    offer = job_spotter.list_offers(conn, pid)[0]
    assert offer["stage"] == "new" and offer["ai_score"] is None
    assert job_spotter.import_data(conn, pid, "nope") == {"offers_added": 0, "offers_skipped": 0, "targets_taken": 0}


def test_import_keeps_valid_stage_dates_and_created_at(conn, pid):
    result = job_spotter.import_data(conn, pid, {"offers": [
        {"description": EN_OFFER, "stage": "interview", "created_at": "2026-03-02T09:00:00.000000+00:00",
         "stage_dates": {"new": "2026-03-02", "shortlisted": "2026-03-05", "interview": "2026-03-20",
                         "applied": "not a date", "hired": "2026-03-21", "_synced_application": "abc"}},
        {"description": FR_OFFER, "stage": "shortlisted", "created_at": "zzz", "stage_dates": ["nope"]},
    ]})
    assert result["offers_added"] == 2
    offers = {o["stage"]: job_spotter.get(conn, pid, o["id"]) for o in job_spotter.list_offers(conn, pid)}
    kept = offers["interview"]
    assert kept["created_at"] == "2026-03-02T09:00:00.000000+00:00"
    assert kept["stage_dates"] == {"new": "2026-03-02", "shortlisted": "2026-03-05", "interview": "2026-03-20"}
    fixed = offers["shortlisted"]
    assert datetime.fromisoformat(fixed["created_at"]).tzinfo is not None
    assert fixed["stage_dates"] == {"shortlisted": date.today().isoformat()}


def test_download_my_data_carries_offers_and_targets(conn, pid, tmp_path):
    import zipfile

    from tailored import data_archive

    job_spotter.set_targets(conn, pid, {"titles": ["analyst"]})
    offers = [{"text": "Job title: Analyst %d\nCompany: Firm %d\n\n%s" % (i, i, EN_FREE)} for i in range(150)]
    job_spotter.add_offers(conn, pid, offers, "paste")
    out = data_archive.export_zip(conn, pid, tmp_path / "a.zip")
    assert out["offers"] == 150
    with zipfile.ZipFile(out["path"]) as zf:
        names = sorted(n for n in zf.namelist() if n.startswith("spotter/"))
        manifest = json.loads(zf.read("manifest.json"))
    assert names == ["spotter/offers-001.json", "spotter/offers-002.json", "spotter/targets.json"]
    assert manifest["spotter"] == ["spotter/targets.json", "spotter/offers-001.json", "spotter/offers-002.json"]

    other = profiles.create(conn, "Alex")["id"]
    result = data_archive.import_zip(conn, other, tmp_path / "a.zip")
    assert (result["offers_added"], result["offers_skipped"], result["targets_taken"]) == (150, 0, 1)
    assert result["warnings"] == []
    assert len(job_spotter.list_offers(conn, other)) == 150
    assert job_spotter.settings(conn, other)["targets"]["titles"] == ["analyst"]
    again = data_archive.import_zip(conn, other, tmp_path / "a.zip")
    assert (again["offers_added"], again["offers_skipped"]) == (0, 150)


def test_an_archive_without_offers_has_no_spotter_files_and_a_bad_one_is_said(conn, pid, tmp_path):
    import zipfile

    from tailored import data_archive

    out = data_archive.export_zip(conn, pid, tmp_path / "a.zip")
    assert "offers" not in out
    with zipfile.ZipFile(out["path"]) as zf:
        assert not [n for n in zf.namelist() if n.startswith("spotter/")]
        manifest = zf.read("manifest.json")
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(str(bad), "w") as zf:
        zf.writestr("manifest.json", manifest)
        zf.writestr("spotter/offers-001.json", b"{not json")
        zf.writestr("spotter/other.json", b"{}")
    result = data_archive.import_zip(conn, pid, bad)
    assert {"code": "bad_offers", "name": "spotter/offers-001.json"} in result["warnings"]
    assert {"code": "unknown_file", "name": "spotter/other.json"} in result["warnings"]
    assert result["offers_added"] == 0


# ---------- speed ----------


_WORDS = (
    "pumps distributors negotiation forecasting salesforce dashboards logistics warehouse customers "
    "accounts export europe training reporting budget suppliers contracts quality engineering service "
    "transport planning retail promotions analytics marketing finance procurement onboarding growth"
).split()
_TITLES = ["Export Sales Manager", "Key Account Manager", "Data Analyst", "Business Developer", "Buyer",
           "Area Sales Manager", "Customer Success Manager", "Logistics Planner", "Controller", "Field Engineer"]
_PLACES = [("Lyon", "France"), ("Oslo", "Norway"), ("Geneva", "Switzerland"), ("Madrid", "Spain"), ("Austin", "US")]


def _realistic(i):
    import random

    rng = random.Random(i)
    title = "%s %d" % (_TITLES[i % len(_TITLES)], i)
    city, country = _PLACES[i % len(_PLACES)]
    body = " ".join(rng.choice(_WORDS) for _ in range(450))  # about 3,500 characters
    return {"text": "Job title: %s\nCompany: Firm %d\nLocation: %s, %s\n\n%s" % (title, i % 80, city, country, body)}


def _fill(conn, pid, n=2000):
    offers = [_realistic(i) for i in range(n)]
    for start in range(0, n, job_spotter.MAX_BATCH):
        job_spotter.add_offers(conn, pid, offers[start:start + job_spotter.MAX_BATCH], "paste")


class _HoldTimer:
    """Stands in for db.LOCK and records how long each outermost hold lasted."""

    def __init__(self, lock):
        self.lock = lock
        self.depth = 0
        self.started = 0.0
        self.holds = []

    def __enter__(self):
        self.lock.acquire()
        self.depth += 1
        if self.depth == 1:
            self.started = time.perf_counter()
        return self

    def __exit__(self, *exc):
        self.depth -= 1
        if self.depth == 0:
            self.holds.append(time.perf_counter() - self.started)
        self.lock.release()
        return False

    def acquire(self, *args, **kwargs):
        return self.__enter__()

    def release(self):
        self.__exit__()


def test_two_thousand_realistic_offers_with_sixty_preferences_list_quickly(conn, pid):
    _fill(conn, pid)
    job_spotter.set_targets(conn, pid, {"titles": ["sales manager"], "wanted": ["negotiation", "Salesforce"],
                                        "places_unwanted": ["US"]}, _resume(conn, pid))
    ids = [o["id"] for o in job_spotter.list_offers(conn, pid)]
    for n, offer_id in enumerate(ids[:60]):
        job_spotter.set_preference(conn, pid, offer_id, "liked" if n % 3 else "disliked")
    job_spotter.list_offers(conn, pid)  # warm
    times = []
    for _ in range(3):
        started = time.perf_counter()
        listed = job_spotter.list_offers(conn, pid)
        times.append(time.perf_counter() - started)
    assert len(listed) == 2000
    assert any(o["adjustment"] for o in listed)
    print("list of 2,000 with 60 preferences: %.0f ms" % (min(times) * 1000))
    assert min(times) < 0.6, times  # 150 ms targeted on the owner's Mac; generous here


def test_rescore_of_two_thousand_never_holds_the_lock_long(conn, pid, monkeypatch):
    _fill(conn, pid)
    resume_id = _resume(conn, pid)
    job_spotter.set_targets(conn, pid, {"titles": ["analyst"]}, resume_id, rescore=False)
    timer = _HoldTimer(db.LOCK)
    monkeypatch.setattr(db, "LOCK", timer)
    started = time.perf_counter()
    done = job_spotter.rescore_all(conn, pid, generation=job_spotter.current_rescore(pid))
    total = time.perf_counter() - started
    monkeypatch.undo()
    assert done == 2000
    print("rescore of 2,000: %.2f s in all, longest lock hold %.0f ms" % (total, max(timer.holds) * 1000))
    assert max(timer.holds) < 0.1, max(timer.holds)
    assert total < 8.0, total
    listed = job_spotter.list_offers(conn, pid)
    assert all(o["quick_score"] is not None for o in listed)


def test_a_rescore_stops_when_targets_are_saved_again(conn, pid):
    _fill(conn, pid, 300)
    generation = job_spotter.new_rescore(pid)
    seen = []

    def report(stage, progress):
        seen.append(progress)
        if len(seen) == 1:
            job_spotter.new_rescore(pid)  # the user saved other targets meanwhile

    done = job_spotter.rescore_all(conn, pid, report=report, generation=generation)
    assert done == job_spotter.RESCORE_CHUNK


def test_list_comes_in_pages_that_fit_together(conn, pid):
    _fill(conn, pid, job_spotter.PAGE_SIZE + 20)
    first = job_spotter.list_page(conn, pid, 0)
    second = job_spotter.list_page(conn, pid, 1)
    assert first["total"] == job_spotter.PAGE_SIZE + 20 and first["pages"] == 2
    assert len(first["offers"]) == job_spotter.PAGE_SIZE and len(second["offers"]) == 20
    whole = job_spotter.list_offers(conn, pid)
    paged = first["offers"] + second["offers"]
    assert sorted(o["id"] for o in paged) == sorted(o["id"] for o in whole)
    # ranked on all offers: the page carries the same rank scores as the whole list
    ranks = {o["id"]: o["rank_score"] for o in whole}
    assert all(o["rank_score"] == ranks[o["id"]] for o in paged)


def test_pages_read_while_scores_change_still_hold_every_offer_once(conn, pid):
    _fill(conn, pid, 700)
    resume_id = _resume(conn, pid)
    job_spotter.set_targets(conn, pid, {"titles": ["analyst"]}, resume_id, rescore=False)
    job_spotter.rescore_all(conn, pid)
    first = job_spotter.list_page(conn, pid, 0)
    # scores change between the two pages (a rescore under way)
    job_spotter.set_targets(conn, pid, {"titles": ["sales manager"], "wanted": ["negotiation"]}, resume_id, rescore=False)
    job_spotter.rescore_all(conn, pid)
    second = job_spotter.list_page(conn, pid, 1)
    ids = [o["id"] for o in first["offers"] + second["offers"]]
    assert len(ids) == 700 and len(set(ids)) == 700


def test_an_edit_saved_while_its_chunk_is_scored_keeps_its_true_score(conn, pid, monkeypatch):
    _fill(conn, pid, 10)
    resume_id = _resume(conn, pid)
    job_spotter.set_targets(conn, pid, {"titles": ["field service engineer"]}, resume_id, rescore=False)
    job_spotter.rescore_all(conn, pid)
    ids = [o["id"] for o in job_spotter.list_offers(conn, pid)]
    edited = ids[-1]
    real = job_spotter.scoring.quick_score
    state = {"edited": False}

    def scoring_with_an_edit(*args, **kwargs):
        if not state["edited"]:
            state["edited"] = True  # the user saves a new title while the chunk is scored
            job_spotter.update(conn, pid, edited, {"title": "Field Service Engineer"})
        return real(*args, **kwargs)

    before = job_spotter.get(conn, pid, edited)["title"]
    assert before != "Field Service Engineer"
    monkeypatch.setattr(job_spotter.scoring, "quick_score", scoring_with_an_edit)
    job_spotter.rescore_all(conn, pid)
    monkeypatch.undo()
    offer = job_spotter.get(conn, pid, edited)
    targets, profile = job_spotter._scoring_context(conn, pid)
    true_score = real(offer, offer["description"], targets, profile)[0]
    assert offer["title"] == "Field Service Engineer"
    assert offer["quick_score"] == true_score
    with pytest.raises(SpotterError):
        job_spotter.list_page(conn, pid, -1)


def test_two_thousand_offers_list_and_rescore_quickly(conn, pid):
    offers = [{"text": "Job title: Analyst %d\nCompany: Firm %d\nLocation: Lyon, France\n\n%s" % (i, i % 50, EN_FREE)}
              for i in range(2000)]
    for start in range(0, 2000, job_spotter.MAX_BATCH):
        job_spotter.add_offers(conn, pid, offers[start:start + job_spotter.MAX_BATCH], "paste")
    resume_id = _resume(conn, pid)
    started = time.perf_counter()
    job_spotter.set_targets(conn, pid, {"titles": ["analyst"], "wanted": ["transport"]}, resume_id)
    rescored = time.perf_counter() - started
    started = time.perf_counter()
    listed = job_spotter.list_offers(conn, pid)
    listing = time.perf_counter() - started
    assert len(listed) == 2000
    assert rescored < 4.0 and listing < 1.5, (rescored, listing)
