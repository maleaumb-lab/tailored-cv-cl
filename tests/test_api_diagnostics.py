from __future__ import annotations

import time
from pathlib import Path

import pytest

from cvtailor import api as api_module
from cvtailor.ai.claude_code import ClaudeError
from cvtailor.api import Api

FAKE = str(Path(__file__).parent / "ai" / "fake_claude.py")


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("CVT_CLAUDE_BIN", FAKE)

    def set_mode(mode):
        monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)

    set_mode("ok")
    return set_mode


@pytest.fixture
def api(conn, fake, monkeypatch):
    monkeypatch.setattr(api_module, "system_language", lambda: "en")
    return Api(conn)


def ok(env):
    assert env["ok"] is True, env
    return env["data"]


def err(env):
    assert env["ok"] is False, env
    assert set(env["error"]) >= {"code", "message"}
    return env["error"]


def wait_final(api, task_id, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        task = ok(api.task_get(task_id))
        if task["status"] != "running":
            return task
        time.sleep(0.05)
    raise AssertionError("task did not finish")


def failed_ai_task(api, fake, mode):
    profile = ok(api.profile_create("Anna"))
    ok(api.profile_open(profile["id"]))
    assert ok(api.ai_status(True))["mode"] == "connected"
    prep = ok(api.ai_prepare("ping", {"language": "en"}))
    fake(mode)
    task = wait_final(api, ok(api.ai_run(prep["proposal_id"]))["task_id"])
    assert task["status"] == "failed"
    return task


# ---------- task errors are codes ----------


def test_ai_task_error_is_the_code_for_bad_output(api, fake):
    assert failed_ai_task(api, fake, "garbage")["error"] == "bad_output"


def test_ai_task_error_is_the_code_for_failed(api, fake):
    assert failed_ai_task(api, fake, "error")["error"] == "failed"


def test_ai_task_error_with_message_stores_only_the_code(api, fake, monkeypatch):
    # an answer that is JSON but misses a field: service raises bad_output with the
    # schema errors as an English message
    monkeypatch.setattr(
        api_module.service.claude_code, "complete", lambda prompt: '{"ok": true}'
    )
    assert failed_ai_task(api, fake, "ok")["error"] == "bad_output"


def test_ai_task_failed_with_message_stores_only_the_code(api, fake, monkeypatch):
    def fail(prompt):
        raise ClaudeError("failed", "[Errno 7] Argument list too long")

    monkeypatch.setattr(api_module.service.claude_code, "complete", fail)
    assert failed_ai_task(api, fake, "ok")["error"] == "failed"


def test_ai_task_unexpected_error_is_internal(api, fake, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("something private went wrong")

    monkeypatch.setattr(api_module.service, "run_connected", boom)
    assert failed_ai_task(api, fake, "ok")["error"] == "internal"
