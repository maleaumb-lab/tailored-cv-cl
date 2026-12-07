from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from . import db

_COLUMNS = "id, kind, profile_id, status, stage, progress, input_json, error"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def display_fill(p: float) -> float:
    """Map real progress (0..1) to the bar fill: fast start, slow finish."""
    p = min(1.0, max(0.0, float(p)))
    if p <= 0.5:
        return p * 1.6
    if p < 0.8:
        return 0.8 + (p - 0.5) * (0.2 / 0.3)
    return 1.0


def display_state(p: Optional[float], status: str) -> str:
    if status == "done":
        return "complete"
    if status in ("failed", "interrupted"):
        return status
    if p is None:
        return "indeterminate"
    if p >= 0.8:
        return "finishing"
    return "running"


def _view(row: sqlite3.Row, result: Any = None) -> Dict[str, Any]:
    progress = row["progress"]
    raw_input = row["input_json"]
    return {
        "id": row["id"],
        "kind": row["kind"],
        "profile_id": row["profile_id"],
        "status": row["status"],
        "stage": row["stage"],
        "progress": progress,
        "fill": display_fill(progress) if progress is not None else 0.0,
        "state": display_state(progress, row["status"]),
        "result": result,
        "error": row["error"],
        "input": json.loads(raw_input) if raw_input else None,
    }


class TaskRunner:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._results: Dict[str, Any] = {}
        self._done: Dict[str, threading.Event] = {}
        self._state_lock = threading.Lock()

    def start(
        self,
        kind: str,
        fn: Callable[[Callable[[str, Optional[float]], None]], Any],
        profile_id: Optional[str] = None,
        input: Optional[dict] = None,
    ) -> str:
        task_id = str(uuid.uuid4())
        now = _now()
        with db.LOCK:
            self._conn.execute(
                "INSERT INTO tasks (id, profile_id, kind, status, input_json, "
                "created_at, updated_at) VALUES (?, ?, ?, 'running', ?, ?, ?)",
                (
                    task_id,
                    profile_id,
                    kind,
                    json.dumps(input) if input is not None else None,
                    now,
                    now,
                ),
            )
        with self._state_lock:
            self._done[task_id] = threading.Event()
        thread = threading.Thread(
            target=self._run, args=(task_id, fn), name="task-" + kind, daemon=True
        )
        thread.start()
        return task_id

    def _update(self, task_id: str, **fields: Any) -> None:
        names = list(fields) + ["updated_at"]
        values = list(fields.values()) + [_now(), task_id]
        sql = "UPDATE tasks SET %s WHERE id = ?" % ", ".join(n + " = ?" for n in names)
        with db.LOCK:
            self._conn.execute(sql, values)

    def _run(self, task_id: str, fn: Callable[..., Any]) -> None:
        def report(stage: str, progress: Optional[float] = None) -> None:
            if progress is not None:
                progress = min(1.0, max(0.0, float(progress)))
            try:
                self._update(task_id, stage=stage, progress=progress)
            except Exception:
                pass  # a progress update must never break the task

        try:
            result = fn(report)
            with self._state_lock:
                self._results[task_id] = result
            self._update(task_id, status="done", progress=1.0)
        except BaseException as exc:  # never let an error escape the thread
            try:
                self._update(
                    task_id, status="failed", error=str(exc) or exc.__class__.__name__
                )
            except Exception:
                pass
        finally:
            with self._state_lock:
                event = self._done.get(task_id)
            if event is not None:
                event.set()

    def wait(self, task_id: str, timeout: Optional[float] = None) -> bool:
        with self._state_lock:
            event = self._done.get(task_id)
        return True if event is None else event.wait(timeout)

    def _row(self, task_id: str) -> sqlite3.Row:
        with db.LOCK:
            row = self._conn.execute(
                "SELECT %s FROM tasks WHERE id = ?" % _COLUMNS, (task_id,)
            ).fetchone()
        if row is None:
            raise KeyError(task_id)
        return row

    def get(self, task_id: str) -> Dict[str, Any]:
        row = self._row(task_id)
        with self._state_lock:
            result = self._results.get(task_id)
        return _view(row, result)

    def retry(self, task_id: str, fn: Callable[..., Any]) -> str:
        row = self._row(task_id)
        raw_input = row["input_json"]
        return self.start(
            row["kind"],
            fn,
            profile_id=row["profile_id"],
            input=json.loads(raw_input) if raw_input else None,
        )

    def discard(self, task_id: str) -> None:
        with db.LOCK:
            self._conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        with self._state_lock:
            self._results.pop(task_id, None)
            self._done.pop(task_id, None)


def mark_interrupted(conn: sqlite3.Connection) -> int:
    with db.LOCK:
        cur = conn.execute(
            "UPDATE tasks SET status = 'interrupted', updated_at = ? "
            "WHERE status = 'running'",
            (_now(),),
        )
        return cur.rowcount


def list_interrupted(
    conn: sqlite3.Connection, profile_id: Optional[str]
) -> List[Dict[str, Any]]:
    with db.LOCK:
        rows = conn.execute(
            "SELECT %s FROM tasks WHERE status = 'interrupted' AND profile_id IS ? "
            "ORDER BY created_at, rowid" % _COLUMNS,
            (profile_id,),
        ).fetchall()
    return [_view(r) for r in rows]
