from __future__ import annotations

from cvtailor import settings


def test_default_when_missing(conn):
    assert settings.get(conn, "nope") is None
    assert settings.get(conn, "nope", 5) == 5


def test_round_trip(conn):
    settings.set(conn, "d", {"a": [1, 2]})
    settings.set(conn, "s", "hello")
    settings.set(conn, "f", False)
    assert settings.get(conn, "d") == {"a": [1, 2]}
    assert settings.get(conn, "s") == "hello"
    assert settings.get(conn, "f", True) is False


def test_overwrite(conn):
    settings.set(conn, "k", 1)
    settings.set(conn, "k", 2)
    assert settings.get(conn, "k") == 2
