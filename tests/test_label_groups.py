"""Keyword label groups: migration 008, the groups per profile, the view switches, the Api."""
from __future__ import annotations

import shutil
import sqlite3

import pytest

from tailored import api as api_module
from tailored import db, label_groups, profiles, settings
from tailored.api import Api
from tailored.label_groups import LabelGroupError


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


# ---------------------------------------------------------------------------
# Migration 008


def test_migration_008_on_a_database_at_version_7(data_dir, tmp_path_factory):
    old = tmp_path_factory.mktemp("old")
    for f in db.MIGRATIONS_DIR.glob("00[1-7]_*.sql"):
        shutil.copyfile(str(f), str(old / f.name))
    conn = db.connect()
    assert db.migrate(conn, migrations_dir=old) == 7
    pid = profiles.create(conn, "Camille")["id"]
    latest = max(int(f.name[:3]) for f in db.MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql"))
    assert db.migrate(conn) == latest  # 008 and every later migration on disk (009, 011...)
    assert (data_dir / "app.db.bak-7").exists()
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(label_groups)")]
    assert cols == ["id", "profile_id", "name", "name_key", "color", "position", "created_at"]
    assert profiles.get(conn, pid)["name"] == "Camille"
    assert label_groups.list_groups(conn, pid) == []
    conn.close()


def test_names_are_unique_per_profile_in_the_table(conn):
    pid = profiles.create(conn, "Camille")["id"]
    conn.execute("INSERT INTO label_groups VALUES ('a', ?, 'Data', 'data', 'blue', 0, 't')", (pid,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO label_groups VALUES ('b', ?, 'DATA', 'data', 'teal', 1, 't')", (pid,))


# ---------------------------------------------------------------------------
# The groups


def test_create_rename_recolour_reorder_delete(conn):
    pid = profiles.create(conn, "Camille")["id"]
    lead = label_groups.create(conn, pid, "  Leadership ")
    data = label_groups.create(conn, pid, "Data", "purple")
    assert lead["name"] == "Leadership" and lead["color"] == "blue"  # the first colour not used
    assert data["color"] == "purple"
    assert label_groups.create(conn, pid, "Tools")["color"] == "teal"
    with pytest.raises(LabelGroupError) as exc:
        label_groups.create(conn, pid, "leadership")
    assert exc.value.code == "name_taken"
    renamed = label_groups.update(conn, pid, data["id"], {"name": "Data science", "color": "green"})
    assert renamed["name"] == "Data science" and renamed["color"] == "green"
    ids = [g["id"] for g in label_groups.list_groups(conn, pid)]
    after = label_groups.reorder(conn, pid, list(reversed(ids)))
    assert [g["id"] for g in after] == list(reversed(ids))
    label_groups.delete(conn, pid, lead["id"])
    assert [g["name"] for g in label_groups.list_groups(conn, pid)] == ["Tools", "Data science"]


@pytest.mark.parametrize(
    "name, color, code",
    [("", None, "name_empty"), ("   ", None, "name_empty"), ("x" * 41, None, "name_too_long"),
     (None, None, "name_empty"), ("Gold", "gold", "bad_color"), ("Copper", "copper", "bad_color"),
     ("Ok", "#ff0000", "bad_color")],
)
def test_bad_names_and_colours_are_refused(conn, name, color, code):
    pid = profiles.create(conn, "Camille")["id"]
    with pytest.raises(LabelGroupError) as exc:
        label_groups.create(conn, pid, name, color)
    assert exc.value.code == code


def test_forty_characters_is_the_limit(conn):
    pid = profiles.create(conn, "Camille")["id"]
    assert label_groups.create(conn, pid, "x" * 40)["name"] == "x" * 40


def test_bad_updates_and_reorders(conn):
    pid = profiles.create(conn, "Camille")["id"]
    a = label_groups.create(conn, pid, "A")
    b = label_groups.create(conn, pid, "B")
    for fields in ({}, {"position": 3}, "name", {"name": "B"}):
        with pytest.raises(LabelGroupError):
            label_groups.update(conn, pid, a["id"], fields)
    for ids in ([a["id"]], [a["id"], a["id"]], [a["id"], b["id"], "x"], "ab"):
        with pytest.raises(LabelGroupError):
            label_groups.reorder(conn, pid, ids)


def test_groups_of_one_profile_are_not_found_through_another(conn):
    one = profiles.create(conn, "One")["id"]
    two = profiles.create(conn, "Two")["id"]
    group = label_groups.create(conn, one, "Data")
    assert label_groups.list_groups(conn, two) == []
    for call in (
        lambda: label_groups.get(conn, two, group["id"]),
        lambda: label_groups.update(conn, two, group["id"], {"name": "Mine"}),
        lambda: label_groups.delete(conn, two, group["id"]),
    ):
        with pytest.raises(LabelGroupError) as exc:
            call()
        assert exc.value.code == "not_found"
    label_groups.create(conn, two, "Data")  # the same name in another profile is fine
    assert label_groups.get(conn, one, group["id"])["name"] == "Data"


def test_a_profile_has_at_most_forty_groups(conn):
    pid = profiles.create(conn, "Camille")["id"]
    for i in range(label_groups.MAX_GROUPS):
        label_groups.create(conn, pid, "G%d" % i)
    with pytest.raises(LabelGroupError) as exc:
        label_groups.create(conn, pid, "One more")
    assert exc.value.code == "too_many_groups"


def test_starter_groups_in_each_language(conn):
    pid = profiles.create(conn, "Camille")["id"]
    made = label_groups.add_starters(conn, pid, "fr")
    assert [g["name"] for g in made] == ["Compétences", "Résultats", "Leadership", "Outils", "Langues"]
    assert len({g["color"] for g in made}) == 5
    assert label_groups.add_starters(conn, pid, "fr") == []  # never twice
    other = profiles.create(conn, "Other")["id"]
    assert [g["name"] for g in label_groups.add_starters(conn, other, "en")] == list(label_groups.STARTERS["en"])


def test_the_colours_leave_out_gold_and_copper():
    assert len(label_groups.COLORS) == 8
    assert "gold" not in label_groups.COLORS and "copper" not in label_groups.COLORS


def test_the_view_is_remembered_per_profile(conn):
    one = profiles.create(conn, "One")["id"]
    two = profiles.create(conn, "Two")["id"]
    assert label_groups.get_view(conn, one) == {"shown": False, "bands": False}
    label_groups.set_view(conn, one, {"shown": True})
    assert label_groups.get_view(conn, one) == {"shown": True, "bands": False}
    assert label_groups.get_view(conn, two) == {"shown": False, "bands": False}
    for bad in ({"shown": 1}, {"other": True}, {}, None):
        with pytest.raises(LabelGroupError):
            label_groups.set_view(conn, one, bad)


# ---------------------------------------------------------------------------
# The Api


def test_new_error_codes_are_registered():
    for code in ("bad_color", "too_many_groups"):
        assert code in api_module.ERROR_CODES


def test_api_groups_round_trip(api):
    assert err(api.label_groups_list())["code"] == "no_profile"
    open_new(api)
    listed = ok(api.label_groups_list())
    assert listed == {"groups": [], "view": {"shown": False, "bands": False}, "colors": list(label_groups.COLORS)}
    made = ok(api.label_groups_add_starters())
    assert [g["name"] for g in made][:2] == ["Skills", "Results"]
    data = ok(api.label_group_create("Data", "pink"))
    assert err(api.label_group_create("data"))["code"] == "name_taken"
    assert err(api.label_group_create("x", "gold"))["code"] == "bad_color"
    assert ok(api.label_group_update(data["id"], {"name": "Data work"}))["name"] == "Data work"
    ids = [g["id"] for g in ok(api.label_groups_list())["groups"]]
    assert [g["id"] for g in ok(api.label_groups_reorder(ids[::-1]))] == ids[::-1]
    ok(api.label_group_delete(data["id"]))
    assert err(api.label_group_delete(data["id"]))["code"] == "not_found"
    assert ok(api.labels_set_view({"shown": True, "bands": True})) == {"shown": True, "bands": True}
    assert ok(api.label_groups_list())["view"] == {"shown": True, "bands": True}
    assert err(api.labels_set_view({"shown": "yes"}))["code"] == "bad_request"


def test_deleting_a_profile_deletes_its_groups_and_view(api, conn):
    profile = open_new(api)
    ok(api.label_group_create("Data"))
    ok(api.labels_set_view({"shown": True}))
    ok(api.profile_delete(profile["id"], "Camille"))
    assert conn.execute("SELECT COUNT(*) FROM label_groups").fetchone()[0] == 0
    assert settings.get(conn, "labels_view:%s" % profile["id"]) is None


def test_starters_follow_the_interface_language(api):
    open_new(api)
    ok(api.settings_set("language", "fr"))
    assert [g["name"] for g in ok(api.label_groups_add_starters())][0] == "Compétences"


def test_names_are_compared_after_unicode_normalisation(conn):
    pid = profiles.create(conn, "A")["id"]
    label_groups.create(conn, pid, "Résultats")  # é as one character
    with pytest.raises(LabelGroupError) as info:
        label_groups.create(conn, pid, "résultats")  # e and a combining accent
    assert info.value.code == "name_taken"
