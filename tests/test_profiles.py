from __future__ import annotations

import pytest

from tailored import paths, profiles


def _code(exc_info):
    return exc_info.value.code


def test_create_trims_and_returns_dict(conn, data_dir):
    p = profiles.create(conn, "  Summer Jobs  ")
    assert p["name"] == "Summer Jobs"
    assert set(p) == {"id", "name", "created_at", "last_opened_at"}
    assert len(p["id"]) == 32
    assert p["last_opened_at"] is None
    assert profiles.get(conn, p["id"]) == p


@pytest.mark.parametrize("name", ["", "   "])
def test_empty_name(conn, name):
    with pytest.raises(profiles.ProfileError) as e:
        profiles.create(conn, name)
    assert _code(e) == "name_empty"


def test_name_length_limit(conn):
    assert profiles.create(conn, "a" * 60)["name"] == "a" * 60
    with pytest.raises(profiles.ProfileError) as e:
        profiles.create(conn, "b" * 61)
    assert _code(e) == "name_too_long"


def test_name_taken_ignores_case_and_spacing(conn):
    profiles.create(conn, "Summer Jobs")
    with pytest.raises(profiles.ProfileError) as e:
        profiles.create(conn, "summer jobs ")
    assert _code(e) == "name_taken"
    with pytest.raises(profiles.ProfileError) as e:
        profiles.create(conn, "SUMMER   JOBS")
    assert _code(e) == "name_taken"


def test_emoji_name(conn):
    assert profiles.create(conn, "Stage \U0001F680")["name"] == "Stage \U0001F680"


def test_rename(conn):
    a = profiles.create(conn, "Alpha")
    profiles.create(conn, "Beta")
    with pytest.raises(profiles.ProfileError) as e:
        profiles.rename(conn, a["id"], "beta")
    assert _code(e) == "name_taken"
    assert profiles.rename(conn, a["id"], "ALPHA")["name"] == "ALPHA"
    assert profiles.get(conn, a["id"])["name"] == "ALPHA"
    with pytest.raises(profiles.ProfileError) as e:
        profiles.rename(conn, "nope", "X")
    assert _code(e) == "not_found"
    with pytest.raises(profiles.ProfileError) as e:
        profiles.rename(conn, a["id"], " ")
    assert _code(e) == "name_empty"


def test_get_unknown(conn):
    with pytest.raises(profiles.ProfileError) as e:
        profiles.get(conn, "missing")
    assert _code(e) == "not_found"


def test_list_order(conn):
    a = profiles.create(conn, "A")
    b = profiles.create(conn, "B")
    c = profiles.create(conn, "C")
    assert [p["name"] for p in profiles.list_all(conn)] == ["C", "B", "A"]
    profiles.mark_opened(conn, a["id"])
    assert [p["name"] for p in profiles.list_all(conn)] == ["A", "C", "B"]
    opened = profiles.mark_opened(conn, b["id"])
    assert opened["last_opened_at"] is not None
    assert [p["name"] for p in profiles.list_all(conn)] == ["B", "A", "C"]
    with pytest.raises(profiles.ProfileError) as e:
        profiles.mark_opened(conn, "missing")
    assert _code(e) == "not_found"
    assert c["name"] == "C"


def _seed(conn, pid, tag):
    conn.execute(
        "INSERT INTO tasks (id, profile_id, kind, status, created_at, updated_at)"
        " VALUES (?, ?, 'k', 'done', 't', 't')",
        ("task-" + tag, pid),
    )
    conn.execute(
        "INSERT INTO proposals (id, profile_id, task, provider, request_json, created_at)"
        " VALUES (?, ?, 't', 'p', '{}', 't')",
        ("prop-" + tag, pid),
    )


def test_delete_wrong_confirmation_deletes_nothing(conn, data_dir):
    p = profiles.create(conn, "Keep Me")
    _seed(conn, p["id"], "a")
    with pytest.raises(profiles.ProfileError) as e:
        profiles.delete(conn, p["id"], "keep")
    assert _code(e) == "confirm_mismatch"
    assert profiles.get(conn, p["id"])["name"] == "Keep Me"
    assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 1
    assert paths.profile_files_dir(p["id"]).exists()


def test_delete_removes_everything_for_that_profile_only(conn, data_dir):
    a = profiles.create(conn, "Alpha")
    b = profiles.create(conn, "Beta")
    _seed(conn, a["id"], "a")
    _seed(conn, b["id"], "b")
    a_dir = paths.profile_files_dir(a["id"])
    b_dir = paths.profile_files_dir(b["id"])
    (a_dir / "originals" / "cv.txt").write_text("x")
    assert profiles.delete(conn, a["id"], "Alpha") is None
    with pytest.raises(profiles.ProfileError):
        profiles.get(conn, a["id"])
    assert not a_dir.exists()
    assert b_dir.exists()
    assert [r[0] for r in conn.execute("SELECT id FROM tasks")] == ["task-b"]
    assert [r[0] for r in conn.execute("SELECT id FROM proposals")] == ["prop-b"]
    assert profiles.get(conn, b["id"])["name"] == "Beta"


def test_delete_unknown(conn):
    with pytest.raises(profiles.ProfileError) as e:
        profiles.delete(conn, "missing", "x")
    assert _code(e) == "not_found"
