"""The events table: what the app did, per profile."""
from __future__ import annotations

import sqlite3

import pytest

from sample_content import sample
from tailored import activity, db, documents, paths, profiles


def _profile(conn, name="Camille"):
    return profiles.create(conn, name)["id"]


def _doc(conn, pid, title="CV"):
    return documents.create(conn, pid, "resume", title, "en", sample())["id"]


def test_kinds():
    assert activity.KINDS == (
        "profile_opened", "document_created", "document_saved", "document_exported",
        "document_deleted", "ai_request", "notes_added", "notes_captured",
        "data_exported", "data_imported", "source_added", "source_deleted",
        "job_ad_added", "resume_tailored",
        "application_recorded", "application_status",  # Analytics
        "letter_tailored",  # Write a cover letter for a job ad
        "offers_added", "offer_stage",  # Job Spotter
    )


def test_log_and_list_newest_first(conn):
    pid = _profile(conn)
    activity.log(conn, pid, "profile_opened")
    activity.log(conn, pid, "document_created", "d1", {"title": "CV"})
    activity.log(conn, pid, "notes_added", data={"added": 3})
    events = activity.list_events(conn, pid)
    assert [e["kind"] for e in events] == ["notes_added", "document_created", "profile_opened"]
    assert events[1]["ref_id"] == "d1" and events[1]["data"] == {"title": "CV"}
    assert events[2]["data"] == {} and events[2]["created_at"]
    assert set(events[0]) == {"id", "kind", "ref_id", "data", "created_at"}


def test_list_filters_and_pages(conn):
    pid = _profile(conn)
    for n in range(150):
        activity.log(conn, pid, "document_saved", "d", {"n": n})
    activity.log(conn, pid, "profile_opened")
    assert len(activity.list_events(conn, pid)) == 100
    second = activity.list_events(conn, pid, offset=100)
    assert len(second) == 51
    saved = activity.list_events(conn, pid, kind="document_saved", limit=10)
    assert [e["data"]["n"] for e in saved] == list(range(149, 139, -1))
    assert activity.count_events(conn, pid) == 151
    assert activity.count_events(conn, pid, kind="profile_opened") == 1


def test_unknown_kind_is_a_programming_error(conn):
    pid = _profile(conn)
    with pytest.raises(ValueError):
        activity.log(conn, pid, "made_up")
    with pytest.raises(ValueError):
        activity.list_events(conn, pid, kind="made_up")


def test_log_never_raises_on_a_database_problem(conn):
    activity.log(conn, "no-such-profile", "profile_opened")  # foreign key fails: swallowed
    closed = db.connect(paths.db_path())
    closed.close()
    activity.log(closed, "x", "profile_opened")


def test_profiles_never_mix(conn):
    a, b = _profile(conn, "A"), _profile(conn, "B")
    activity.log(conn, a, "profile_opened")
    assert activity.list_events(conn, b) == []
    assert activity.count_events(conn, b) == 0


def test_events_go_with_their_profile(conn):
    pid = _profile(conn)
    activity.log(conn, pid, "profile_opened")
    profiles.delete(conn, pid, "Camille")
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0


def test_production(conn, tmp_path):
    pid = _profile(conn)
    other = _profile(conn, "Other")
    d1 = _doc(conn, pid, "First")
    d2 = _doc(conn, pid, "Second")
    _doc(conn, other, "Not mine")
    documents.save(conn, pid, d1, sample(), "classic")
    for _ in range(2):
        activity.log(conn, pid, "document_saved", d1, {"title": "First"})
    kept = tmp_path / "First.pdf"
    kept.write_bytes(b"%PDF")
    activity.log_export(conn, pid, d1, kept)
    activity.log_export(conn, pid, d1, tmp_path / "gone.pdf")
    activity.log_export(conn, other, d1, tmp_path / "theirs.pdf")
    rows = activity.production(conn, pid)
    assert [r["title"] for r in rows] == ["Second", "First"]
    first = rows[1]
    assert first["id"] == d1 and first["kind"] == "resume" and first["language"] == "en"
    assert first["created_at"] and first["saves"] == 2
    assert [(e["file"], e["exists"]) for e in first["exports"]] == [("gone.pdf", False), ("First.pdf", True)]
    assert first["exports"][1]["path"] == str(kept)
    assert all(e["id"] and e["date"] for e in first["exports"])
    assert rows[0]["id"] == d2 and rows[0]["saves"] == 0 and rows[0]["exports"] == []


def test_log_export_records_the_file(conn, tmp_path):
    pid = _profile(conn)
    d1 = _doc(conn, pid)
    activity.log_export(conn, pid, d1, tmp_path / "x" / "Camille CV.pdf")
    event = activity.list_events(conn, pid)[0]
    assert event["kind"] == "document_exported" and event["ref_id"] == d1
    assert event["data"] == {"path": str(tmp_path / "x" / "Camille CV.pdf"), "file": "Camille CV.pdf"}


def test_export_event_lookup(conn, tmp_path):
    pid = _profile(conn)
    other = _profile(conn, "Other")
    d1 = _doc(conn, pid)
    activity.log_export(conn, pid, d1, tmp_path / "a.pdf")
    event_id = activity.list_events(conn, pid)[0]["id"]
    assert activity.export_path(conn, pid, event_id) == str(tmp_path / "a.pdf")
    assert activity.export_path(conn, other, event_id) is None
    activity.log(conn, pid, "profile_opened")
    assert activity.export_path(conn, pid, activity.list_events(conn, pid)[0]["id"]) is None
    assert activity.export_path(conn, pid, 12) is None


def test_migration_2_to_3_keeps_data_and_backs_up(data_dir, tmp_path_factory):
    old = tmp_path_factory.mktemp("old")
    for f in db.MIGRATIONS_DIR.glob("00[12]_*.sql"):
        (old / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
    conn = db.connect()
    assert db.migrate(conn, migrations_dir=old) == 2
    pid = _profile(conn)
    did = _doc(conn, pid, "Kept")
    latest = max(int(f.name[:3]) for f in db.MIGRATIONS_DIR.glob("*.sql"))
    assert latest >= 5
    assert db.migrate(conn) == latest  # 003 (events) and 005 (source files) both apply
    assert (paths.data_dir() / "app.db.bak-2").exists()
    assert documents.get(conn, pid, did)["title"] == "Kept"
    activity.log(conn, pid, "profile_opened")
    assert activity.count_events(conn, pid) == 1
    columns = [r["name"] for r in conn.execute("PRAGMA table_info(events)")]
    assert columns == ["id", "profile_id", "kind", "ref_id", "data_json", "created_at"]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO events (id, profile_id, kind, created_at) VALUES ('e', 'nobody', 'x', 'now')"
        )
    conn.close()
