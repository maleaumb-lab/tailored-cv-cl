"""Analytics figures, computed from applications, events and notes for one profile.
Fixed `today` and fixed time zones; every company and job here is invented."""
from __future__ import annotations

import time
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from sample_content import sample
from tailored import analytics, applications, db, documents, notes, profiles

TODAY = date(2026, 12, 8)  # a Tuesday
UTC = timezone.utc


@pytest.fixture
def pid(conn):
    return profiles.create(conn, "Camille")["id"]


def event(conn, pid, kind, ref_id, when, data="{}"):
    """An event at a given time (an aware datetime, stored in UTC like activity.log)."""
    with db.LOCK:
        conn.execute(
            "INSERT INTO events (id, profile_id, kind, ref_id, data_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (uuid.uuid4().hex, pid, kind, ref_id, data, when.astimezone(UTC).isoformat(timespec="microseconds")),
        )


def at(y, m, d, hh=12, mm=0, tz=UTC):
    return datetime(y, m, d, hh, mm, tzinfo=tz)


def app(conn, pid, status="sent", sent_on=None, today=TODAY, **fields):
    fields.setdefault("company", "Nordvik")
    return applications.create(conn, pid, status=status, sent_on=sent_on, today=today, **fields)


def compute(conn, pid, today=TODAY, tz=UTC):
    return analytics.compute(conn, pid, today, tz=tz)


# ---------- 1. no data yet ----------


def test_an_empty_profile_has_no_nan_and_no_division_by_zero(conn, pid):
    out = compute(conn, pid)
    assert out["calendar"] == {
        "start": "2025-12-08", "end": "2026-12-08", "documents": {}, "applications": {},
        "max_documents": 0, "max_applications": 0,
    }
    assert out["window"] == {"size": 0}
    for key in ("top_industries", "top_roles", "top_companies"):
        assert out[key] == {"items": [], "not_set": 0}
    assert out["totals"] == {"week": 0, "month": 0, "all_time": 0, "documents": 0}
    assert out["streak"] == {"current": 0, "longest": 0}
    assert len(out["weekly"]) == 12 and all(w["count"] == 0 for w in out["weekly"])
    assert out["outcomes"] == {"reply": 0, "interview": 0, "offer": 0, "rejected": 0, "no_answer": 0, "reply_rate": None}
    assert out["reply_rate_by_industry"] == []
    assert out["languages"] == {"en": 0, "fr": 0, "other": 0}
    assert out["busiest_weekday"] is None
    assert out["notes"] == {"count": 0, "topics": 0}


# ---------- the calendar's range ----------


def test_the_calendar_runs_from_a_monday_to_today_in_53_weeks(conn, pid):
    for today in (TODAY, date(2028, 3, 1), date(2027, 1, 3), date(2026, 1, 1), date(2029, 12, 31)):
        cal = compute(conn, pid, today=today)["calendar"]
        start = date.fromisoformat(cal["start"])
        assert start.weekday() == 0 and cal["end"] == today.isoformat()
        assert start <= today - timedelta(days=364)
        assert ((today - start).days // 7) + 1 == 53, today


# ---------- the scenario every figure is checked against ----------


@pytest.fixture
def scenario(conn, pid):
    app(conn, pid, "sent", "2026-12-08", company="Nordvik", role="Export Sales", industry="Industrial", language="en")
    app(conn, pid, "reply", "2026-12-07", company="Brightfield", role="Sales", industry="Industrial", language="fr")
    app(conn, pid, "interview", "2026-12-02", company="Contoso", role="Analyst", industry="Banking", language="en")
    app(conn, pid, "rejected", "2026-11-30", company="Northwind", role="Analyst", industry="Retail", language="en")
    app(conn, pid, "offer", "2026-11-15", company="Nordvik", role="Export Sales", industry="Industrial", language="en")
    app(conn, pid, "draft", None, company="Fabrikam", role="Buyer", industry="Retail", language="en")
    event(conn, pid, "document_created", "d1", at(2026, 12, 6, 9))
    event(conn, pid, "document_exported", "d1", at(2026, 12, 7, 9))
    event(conn, pid, "document_created", "d2", at(2026, 12, 7, 15))
    event(conn, pid, "resume_tailored", "d3", at(2026, 10, 1, 15))
    event(conn, pid, "document_saved", "d1", at(2026, 12, 3, 9))  # a save is not a document produced
    event(conn, pid, "profile_opened", None, at(2026, 12, 4, 9))
    return pid


def test_calendar_counts(conn, scenario):
    cal = compute(conn, scenario)["calendar"]
    assert cal["documents"] == {"2026-10-01": 1, "2026-12-06": 1, "2026-12-07": 2}
    assert cal["applications"] == {
        "2026-11-15": 1, "2026-11-30": 1, "2026-12-02": 1, "2026-12-07": 1, "2026-12-08": 1,
    }
    assert (cal["max_documents"], cal["max_applications"]) == (2, 1)


def test_totals_streak_and_weeks(conn, scenario):
    out = compute(conn, scenario)
    assert out["totals"] == {"week": 2, "month": 3, "all_time": 5, "documents": 3}
    assert out["streak"] == {"current": 3, "longest": 3}
    weekly = out["weekly"]
    assert weekly[0]["week_start"] == "2026-09-21" and weekly[-1]["week_start"] == "2026-12-07"
    assert [w["count"] for w in weekly][-5:] == [1, 0, 0, 2, 2]
    assert sum(w["count"] for w in weekly) == 5


def test_rankings_outcomes_languages_and_weekday(conn, scenario):
    out = compute(conn, scenario)
    assert out["window"] == {"size": 5}
    assert out["top_industries"] == {
        "items": [
            {"label": "Industrial", "count": 3, "share": 0.6},
            {"label": "Banking", "count": 1, "share": 0.2},
            {"label": "Retail", "count": 1, "share": 0.2},
        ],
        "not_set": 0,
    }
    assert [(r["label"], r["count"]) for r in out["top_roles"]["items"]] == [
        ("Analyst", 2), ("Export Sales", 2), ("Sales", 1),
    ]
    assert [(r["label"], r["count"]) for r in out["top_companies"]["items"]] == [
        ("Nordvik", 2), ("Brightfield", 1), ("Contoso", 1), ("Northwind", 1),
    ]
    assert out["outcomes"] == {"reply": 1, "interview": 1, "offer": 1, "rejected": 1, "no_answer": 1, "reply_rate": 0.8}
    assert out["languages"] == {"en": 4, "fr": 1, "other": 0}
    assert out["busiest_weekday"] == 0  # Monday: 2 documents and 2 applications


def test_the_current_streak_still_counts_when_today_is_not_over(conn, pid):
    for day in (5, 6, 7):
        event(conn, pid, "document_created", "d%d" % day, at(2026, 12, day))
    assert compute(conn, pid)["streak"] == {"current": 3, "longest": 3}
    assert compute(conn, pid, today=date(2026, 12, 9))["streak"] == {"current": 0, "longest": 3}
    event(conn, pid, "document_created", "old1", at(2025, 1, 1))  # long ago, before the calendar
    event(conn, pid, "document_created", "old2", at(2025, 1, 2))
    event(conn, pid, "document_created", "old3", at(2025, 1, 3))
    event(conn, pid, "document_created", "old4", at(2025, 1, 4))
    assert compute(conn, pid)["streak"] == {"current": 3, "longest": 4}


def test_reply_rate_by_industry_needs_five_applications(conn, pid):
    for i, status in enumerate(("reply", "rejected", "sent", "sent", "sent")):
        app(conn, pid, status, "2026-11-%02d" % (i + 1), industry="industrial ")
    for i, status in enumerate(("reply", "reply", "reply", "reply")):
        app(conn, pid, status, "2026-10-%02d" % (i + 1), industry="Banking")
    rows = compute(conn, pid)["reply_rate_by_industry"]
    assert rows == [{"label": "industrial", "count": 5, "replied": 2, "rate": 0.4}]


# ---------- 2. ties and messy labels ----------


def test_labels_are_grouped_trimmed_and_shown_in_their_most_frequent_spelling(conn, pid):
    labels = ["Software", "software ", "SOFTWARE", "Software", "Banking", " banking", "", None]
    for i, label in enumerate(labels):
        app(conn, pid, "sent", "2026-12-%02d" % (i + 1), industry=label)
    ranking = compute(conn, pid)["top_industries"]
    assert ranking == {
        "items": [
            {"label": "Software", "count": 4, "share": 0.5},
            {"label": "Banking", "count": 2, "share": 0.25},
        ],
        "not_set": 2,
    }


def test_ties_are_in_a_stable_order_and_only_five_are_kept(conn, pid):
    for i, role in enumerate(["Gamma", "alpha", "Beta", "Delta", "Epsilon", "Zeta", "Eta"]):
        app(conn, pid, "sent", "2026-12-%02d" % (i + 1), role=role)
    items = compute(conn, pid)["top_roles"]["items"]
    assert [r["label"] for r in items] == ["alpha", "Beta", "Delta", "Epsilon", "Eta"]
    assert all(r["count"] == 1 for r in items)


# ---------- the last 100 ----------


def test_only_the_last_100_sent_count_in_the_rankings(conn, pid):
    start = date(2026, 3, 1)
    for i in range(130):
        sent_on = (start + timedelta(days=i)).isoformat()
        industry = "Old industry" if i < 30 else ("Retail" if i % 2 else "Banking")
        app(conn, pid, "reply" if i < 30 else "sent", sent_on, industry=industry, role="Analyst")
    for _ in range(3):
        app(conn, pid, "draft", None, industry="Draft industry")
    out = compute(conn, pid)
    assert out["window"] == {"size": 100}
    labels = [r["label"] for r in out["top_industries"]["items"]]
    assert labels == ["Banking", "Retail"]
    assert out["top_roles"]["items"] == [{"label": "Analyst", "count": 100, "share": 1.0}]
    assert out["outcomes"]["no_answer"] == 100 and out["outcomes"]["reply_rate"] == 0.0
    assert out["totals"]["all_time"] == 130


def test_a_resume_and_a_letter_for_one_job_count_once(conn, pid):
    resume = documents.create(conn, pid, "resume", "CV", "en", sample())["id"]
    with db.LOCK:
        conn.execute(
            "INSERT INTO documents (id, profile_id, kind, title, language, template, content_json, created_at, updated_at) "
            "VALUES ('l1', ?, 'letter', 'Letter', 'en', 'classic', '{}', '2026-12-01', '2026-12-01')",
            (pid,),
        )
    app(conn, pid, "sent", "2026-12-08", industry="Pumps", resume_document_id=resume, letter_document_id="l1")
    out = compute(conn, pid)
    assert out["totals"]["all_time"] == 1 and out["window"]["size"] == 1
    assert out["calendar"]["applications"] == {"2026-12-08": 1}
    assert out["top_industries"]["items"][0]["count"] == 1


# ---------- 3. year ends, leap day, daylight saving ----------


def test_a_year_end_and_29_february_each_get_their_own_day(conn, pid):
    for i, when in enumerate((at(2027, 12, 31, 23, 59), at(2028, 1, 1, 0, 1), at(2028, 2, 29), at(2028, 3, 1, 8))):
        event(conn, pid, "document_created", "d%d" % i, when)
    app(conn, pid, "sent", "2028-02-29", today=date(2028, 3, 1))
    cal = compute(conn, pid, today=date(2028, 3, 1))["calendar"]
    assert cal["documents"] == {"2027-12-31": 1, "2028-01-01": 1, "2028-02-29": 1, "2028-03-01": 1}
    assert cal["applications"] == {"2028-02-29": 1}


def test_local_days_follow_the_macs_time_zone(conn, pid):
    plus_one = timezone(timedelta(hours=1))
    event(conn, pid, "document_created", "late", at(2026, 12, 7, 23, 30))  # UTC: 00:30 on the 8th in Paris
    assert compute(conn, pid, tz=UTC)["calendar"]["documents"] == {"2026-12-07": 1}
    assert compute(conn, pid, tz=plus_one)["calendar"]["documents"] == {"2026-12-08": 1}


@pytest.fixture
def paris(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("no tzset on this system")
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_daylight_saving_changes_never_double_or_skip_a_day(conn, pid, paris):
    # Four documents a day, at local 00:30, 06:00, 12:00 and 23:30, around both changes of 2026.
    days = [date(2026, 3, d) for d in range(27, 32)] + [date(2026, 10, d) for d in range(23, 28)]
    n = 0
    for day in days:
        for hh, mm in ((0, 30), (6, 0), (12, 0), (23, 30)):
            local = datetime(day.year, day.month, day.day, hh, mm).astimezone()  # the system zone: Paris
            event(conn, pid, "document_created", "doc%d" % n, local)
            n += 1
    cal = analytics.compute(conn, pid, TODAY)["calendar"]  # tz=None: the Mac's own zone
    assert cal["documents"] == {day.isoformat(): 4 for day in days}
    listed = analytics.day(conn, pid, date(2026, 3, 29), "documents")
    assert len(listed) == 4


# ---------- 4. large history ----------


def test_a_large_history_is_computed_well_under_a_second(conn, pid):
    start = datetime(2025, 12, 1, tzinfo=UTC)
    rows = []
    for i in range(5000):
        when = (start + timedelta(minutes=101 * i)).isoformat(timespec="microseconds")
        rows.append((uuid.uuid4().hex, pid, ("document_created", "document_exported", "document_saved")[i % 3], "d%d" % (i // 4), "{}", when))
    apps = []
    for i in range(1000):
        sent_on = (date(2026, 12, 8) - timedelta(days=i % 365)).isoformat()
        apps.append((uuid.uuid4().hex, pid, "Company %d" % (i % 70), "Role %d" % (i % 20), "Industry %d" % (i % 9), "en",
                     ("sent", "reply", "interview", "rejected")[i % 4], sent_on, "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"))
    with db.LOCK:
        conn.execute("BEGIN")
        conn.executemany("INSERT INTO events (id, profile_id, kind, ref_id, data_json, created_at) VALUES (?, ?, ?, ?, ?, ?)", rows)
        conn.executemany(
            "INSERT INTO applications (id, profile_id, company, role, industry, language, status, sent_on, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", apps)
        conn.execute("COMMIT")
    began = time.perf_counter()
    out = compute(conn, pid)
    elapsed = time.perf_counter() - began
    assert elapsed < 0.5, elapsed
    assert out["window"]["size"] == 100 and out["totals"]["all_time"] == 1000
    assert len(out["top_industries"]["items"]) == 5


# ---------- 5. a deleted document ----------


def test_an_application_whose_document_was_deleted_still_counts(conn, pid):
    resume = documents.create(conn, pid, "resume", "Nordvik CV", "en", sample())["id"]
    app(conn, pid, "reply", "2026-12-08", industry="Pumps", resume_document_id=resume)
    documents.delete(conn, pid, resume)
    out = compute(conn, pid)
    assert out["totals"]["all_time"] == 1
    assert out["top_industries"]["items"][0]["label"] == "Pumps"
    assert out["outcomes"]["reply_rate"] == 1.0
    listed = analytics.day(conn, pid, TODAY, "applications")
    assert listed[0]["resume"] == {"id": resume, "title": None, "removed": True}


# ---------- profiles stay apart ----------


def test_another_profiles_data_never_counts(conn, scenario):
    other = profiles.create(conn, "Alex")["id"]
    app(conn, other, "sent", "2026-12-08", industry="Elsewhere")
    event(conn, other, "document_created", "x", at(2026, 12, 8))
    notes.append(other, "skills", "Python every day.", "add_info")
    out = compute(conn, scenario)
    assert out["totals"]["all_time"] == 5 and out["totals"]["documents"] == 3
    assert "Elsewhere" not in [r["label"] for r in out["top_industries"]["items"]]
    assert out["notes"] == {"count": 0, "topics": 0}
    mine = compute(conn, other)
    assert mine["totals"] == {"week": 1, "month": 1, "all_time": 1, "documents": 1}
    assert mine["notes"] == {"count": 1, "topics": 1}


# ---------- the list behind one day ----------


def test_the_records_behind_a_documents_day(conn, pid):
    resume = documents.create(conn, pid, "resume", "Nordvik CV", "en", sample())["id"]
    event(conn, pid, "document_created", resume, at(2026, 12, 7, 9), '{"title": "Old title"}')
    event(conn, pid, "document_exported", resume, at(2026, 12, 7, 10), '{"file": "Nordvik CV.pdf"}')
    event(conn, pid, "resume_tailored", "gone", at(2026, 12, 7, 11), '{"title": "Deleted tailored CV"}')
    event(conn, pid, "document_created", "other-day", at(2026, 12, 8, 11))
    rows = analytics.day(conn, pid, date(2026, 12, 7), "documents", tz=UTC)
    assert rows == [
        {"document_id": resume, "title": "Nordvik CV", "kind": "resume", "removed": False,
         "actions": ["created", "exported"], "at": rows[0]["at"]},
        {"document_id": "gone", "title": "Deleted tailored CV", "kind": None, "removed": True,
         "actions": ["tailored"], "at": rows[1]["at"]},
    ]


def test_the_records_behind_an_applications_day(conn, pid):
    first = app(conn, pid, "sent", "2026-12-07", company="Nordvik", role="Sales")
    app(conn, pid, "draft", None, company="Draft Co")
    app(conn, pid, "sent", "2026-12-06", company="Other day")
    rows = analytics.day(conn, pid, date(2026, 12, 7), "applications")
    assert [(r["id"], r["company"], r["role"], r["status"]) for r in rows] == [(first["id"], "Nordvik", "Sales", "sent")]
    with pytest.raises(ValueError):
        analytics.day(conn, pid, TODAY, "visits")


def test_notes_kept_in_your_data(conn, pid):
    notes.append(pid, "skills", "Python every day.", "add_info")
    notes.append(pid, "skills", "SQL for the monthly reports.", "add_info")
    notes.append(pid, "languages", "French, English.", "add_info")
    notes.capture(pid, "Something to sort later.", "notes")  # the inbox is not a topic
    assert compute(conn, pid)["notes"] == {"count": 3, "topics": 2}
