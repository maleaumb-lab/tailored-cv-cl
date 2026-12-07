from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone

import pytest

from cvtailor import db, profiles, tasks

WAIT = 10


def _wait(runner, task_id):
    assert runner.wait(task_id, WAIT), "task did not finish"


@pytest.mark.parametrize(
    "p,expected",
    [(0, 0), (0.25, 0.4), (0.5, 0.8), (0.65, 0.9), (0.8, 1.0), (1.0, 1.0), (-1, 0), (2, 1.0)],
)
def test_display_fill(p, expected):
    assert tasks.display_fill(p) == pytest.approx(expected)


def test_display_state_table():
    assert tasks.display_state(1.0, "done") == "complete"
    assert tasks.display_state(None, "done") == "complete"
    assert tasks.display_state(0.3, "failed") == "failed"
    assert tasks.display_state(0.3, "interrupted") == "interrupted"
    assert tasks.display_state(None, "running") == "indeterminate"
    assert tasks.display_state(0.8, "running") == "finishing"
    assert tasks.display_state(1.0, "running") == "finishing"
    assert tasks.display_state(0.2, "running") == "running"
    assert tasks.display_state(0.79, "running") == "running"


def test_task_success(conn):
    runner = tasks.TaskRunner(conn)

    def fn(report):
        report("reading", 0.2)
        report("thinking", 0.6)
        return {"x": 1}

    tid = runner.start("import", fn, input={"a": 1})
    _wait(runner, tid)
    t = runner.get(tid)
    assert t["status"] == "done"
    assert t["result"] == {"x": 1}
    assert t["state"] == "complete"
    assert t["input"] == {"a": 1}
    assert t["stage"] == "thinking"
    assert t["progress"] == pytest.approx(1.0)
    row = conn.execute("SELECT status, stage FROM tasks WHERE id = ?", (tid,)).fetchone()
    assert (row["status"], row["stage"]) == ("done", "thinking")


def test_task_failure_keeps_input(conn):
    runner = tasks.TaskRunner(conn)

    def fn(report):
        raise ValueError("boom")

    tid = runner.start("import", fn, input={"file": "cv.pdf"})
    _wait(runner, tid)
    t = runner.get(tid)
    assert t["status"] == "failed"
    assert t["state"] == "failed"
    assert "boom" in t["error"]
    assert t["input"] == {"file": "cv.pdf"}
    assert t["result"] is None


def test_running_state_while_blocked(conn):
    runner = tasks.TaskRunner(conn)
    reported = threading.Event()
    release = threading.Event()

    def fn(report):
        report("step", 0.5)
        reported.set()
        release.wait(WAIT)

    tid = runner.start("k", fn)
    assert reported.wait(WAIT)
    t = runner.get(tid)
    assert t["status"] == "running"
    assert t["state"] == "running"
    assert t["fill"] == pytest.approx(0.8)
    release.set()
    _wait(runner, tid)


def test_retry_keeps_kind_profile_input(conn):
    pid = profiles.create(conn, "Main")["id"]
    runner = tasks.TaskRunner(conn)

    def bad(report):
        raise RuntimeError("no")

    first = runner.start("ai", bad, profile_id=pid, input={"q": "z"})
    _wait(runner, first)
    second = runner.retry(first, lambda report: "ok")
    assert second != first
    _wait(runner, second)
    t = runner.get(second)
    assert (t["kind"], t["profile_id"], t["input"]) == ("ai", pid, {"q": "z"})
    assert t["status"] == "done"
    assert t["result"] == "ok"


def _insert_running(conn, profile_id):
    tid = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO tasks (id, profile_id, kind, status, created_at, updated_at) "
        "VALUES (?, ?, 'x', 'running', ?, ?)",
        (tid, profile_id, now, now),
    )
    return tid


def test_mark_and_list_interrupted(conn):
    a = profiles.create(conn, "A")["id"]
    b = profiles.create(conn, "B")["id"]
    ta = _insert_running(conn, a)
    _insert_running(conn, b)
    assert tasks.mark_interrupted(conn) == 2
    listed = tasks.list_interrupted(conn, a)
    assert [t["id"] for t in listed] == [ta]
    assert listed[0]["state"] == "interrupted"
    assert tasks.mark_interrupted(conn) == 0


def test_discard(conn):
    runner = tasks.TaskRunner(conn)
    tid = runner.start("k", lambda report: 1)
    _wait(runner, tid)
    runner.discard(tid)
    assert conn.execute("SELECT COUNT(*) FROM tasks WHERE id = ?", (tid,)).fetchone()[0] == 0
    with pytest.raises(KeyError):
        runner.get(tid)
