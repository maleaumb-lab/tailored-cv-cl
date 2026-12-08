"""The welcome tour's flag: due once per app version, for the whole app (temp data dir)."""
from __future__ import annotations

import pytest

from tailored import api as api_module
from tailored import db, settings, tour
from tailored.api import Api


@pytest.fixture
def api(conn, monkeypatch):
    monkeypatch.setattr(api_module, "system_language", lambda: "en")
    monkeypatch.setattr(Api, "_refresh_ai", lambda self: {"mode": "none", "claude": {}, "can_connect": False})
    return Api(conn)


def ok(env):
    assert env["ok"] is True, env
    return env["data"]


def test_a_first_install_is_due(api):
    assert ok(api.boot())["tour_due"] is True


def test_the_same_version_is_not_due_after_skip_or_finish(api, data_dir):
    ok(api.boot())
    assert ok(api.tour_mark_seen()) == {"tour_due": False}
    assert ok(api.tour_mark_seen()) == {"tour_due": False}  # twice is fine
    again = db.open_db()  # a new launch on the same data folder
    try:
        assert ok(Api(again).boot())["tour_due"] is False
    finally:
        again.close()


def test_a_new_version_is_due_once(conn):
    settings.set(conn, tour.KEY, "0.0.9")  # the tour was seen in an older release
    assert tour.is_due(conn, "0.2.0") is True
    tour.mark_seen(conn, "0.2.0")
    assert tour.is_due(conn, "0.2.0") is False
    assert tour.is_due(conn, "0.3.0") is True


def test_the_flag_is_for_the_whole_app_not_a_profile(api):
    camille = ok(api.profile_create("Camille Durand"))
    hugo = ok(api.profile_create("Hugo Martin"))
    ok(api.profile_open(camille["id"]))
    ok(api.tour_mark_seen())
    ok(api.profile_open(hugo["id"]))
    assert ok(api.boot())["tour_due"] is False


def test_marking_needs_no_profile(api):
    ok(api.boot())
    assert ok(api.tour_mark_seen()) == {"tour_due": False}
