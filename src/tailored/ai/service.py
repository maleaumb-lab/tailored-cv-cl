from __future__ import annotations

import sqlite3
from typing import Callable, Optional

from .. import db, settings
from . import claude_code, prompting, registry
from .claude_code import ClaudeError
from .copy_paste import parse_answer

MODES = ("auto", "copy_paste")
# Tasks whose answer is long (a whole résumé) get more time than claude_code's default.
TIMEOUTS = {
    "tailor_resume": 600, "tailor_letter": 600, "tailor_both": 600, "import_structure": 600, "import_layout": 600,
}
# Tasks that ask Claude Code for a given model (Import: recreating the layout asks for the most
# capable one). If that model is refused, the request runs again with the program's default.
MODELS = {"import_layout": "opus"}
MODEL_KEY = "_model"  # added to such an answer: which model answered


def timeout_for(task_name: str) -> int:
    return TIMEOUTS.get(task_name, 300)


def _safe_status() -> dict:
    try:
        return claude_code.status()
    except Exception:
        return {
            "os_supported": False,
            "installed": False,
            "logged_in": False,
            "auth_method": None,
        }


def ai_state(conn: sqlite3.Connection) -> dict:
    claude = _safe_status()  # runs `claude`: keep it outside the db lock
    with db.LOCK:
        preference = settings.get(conn, "ai_mode", "auto")
    if preference == "copy_paste":
        mode = "copy_paste"
    elif claude["logged_in"]:
        mode = "connected"
    else:
        mode = "none"
    return {"mode": mode, "claude": claude, "can_connect": claude["os_supported"]}


def set_mode(conn: sqlite3.Connection, mode: str) -> None:
    if mode not in MODES:
        raise ValueError("unknown AI mode: %r" % (mode,))
    settings.set(conn, "ai_mode", mode)


def run_connected(
    task_name: str,
    payload: dict,
    report: Callable[[str, Optional[float]], None],
) -> dict:
    task = registry.get(task_name)
    prompt = prompting.build_prompt(task, payload)
    report("ai.stage.sending", None)
    used_model = None
    if task_name in MODELS:
        try:
            text = claude_code.complete(prompt, model=MODELS[task_name], timeout=timeout_for(task_name))
            used_model = MODELS[task_name]
        except ClaudeError as exc:
            if exc.code != "failed":
                raise
            text = claude_code.complete(prompt, timeout=timeout_for(task_name))  # the default model
    elif task_name in TIMEOUTS:
        text = claude_code.complete(prompt, timeout=TIMEOUTS[task_name])
    else:
        text = claude_code.complete(prompt)
    report("ai.stage.reading_answer", None)
    value, errors = parse_answer(task, text)
    if value is None:
        raise ClaudeError("bad_output", "; ".join(errors))
    if task_name in MODELS:
        value = dict(value)
        value[MODEL_KEY] = used_model or "default"
    return value
