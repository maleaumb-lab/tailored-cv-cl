from __future__ import annotations

import pytest

from tailored import profiles
from tailored.ai import proposals


def test_round_trip(conn):
    p = profiles.create(conn, "One")["id"]
    pid = proposals.create(conn, p, "ping", "copy_paste", {"language": "en"})
    got = proposals.get(conn, pid)
    assert got["request"] == {"language": "en"}
    assert got["status"] == "pending" and got["parsed"] is None and got["decided_at"] is None
    proposals.record_answer(conn, pid, "raw text", {"ok": True})
    got = proposals.get(conn, pid)
    assert got["raw_answer"] == "raw text" and got["parsed"] == {"ok": True}


def test_list_pending_filters(conn):
    a = profiles.create(conn, "A")["id"]
    b = profiles.create(conn, "B")["id"]
    p1 = proposals.create(conn, a, "ping", "x", {})
    p2 = proposals.create(conn, a, "ping", "x", {})
    proposals.create(conn, b, "ping", "x", {})
    proposals.decide(conn, p2, "rejected")
    assert [r["id"] for r in proposals.list_pending(conn, a)] == [p1]
    assert len(proposals.list_pending(conn, b)) == 1


def test_decide_once(conn):
    pid = proposals.create(conn, None, "ping", "x", {})
    proposals.decide(conn, pid, "accepted")
    got = proposals.get(conn, pid)
    assert got["status"] == "accepted" and got["decided_at"]
    with pytest.raises(ValueError):
        proposals.decide(conn, pid, "rejected")
    with pytest.raises(ValueError):
        proposals.decide(conn, proposals.create(conn, None, "ping", "x", {}), "pending")


def test_missing(conn):
    with pytest.raises(KeyError):
        proposals.get(conn, "nope")
    with pytest.raises(KeyError):
        proposals.decide(conn, "nope", "accepted")
