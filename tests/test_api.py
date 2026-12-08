from __future__ import annotations

import time
from pathlib import Path

import pytest

import tailored
from tailored import api as api_module
from tailored import settings
from tailored.ai import claude_code, proposals, registry
from tailored.ai.claude_code import ClaudeError
from tailored.api import Api

FAKE = str(Path(__file__).parent / "ai" / "fake_claude.py")

GOOD_PASTE = (
    'Here you go:\n```json\n{"ok": true, "assistant": "Claude", "greeting": "Hello"}\n```'
)
BAD_PASTE = '```json\n{"ok": true, "assistant": "Claude"}\n```'


@pytest.fixture
def fake(monkeypatch):
    """Never reach the real `claude`: the fake starts logged out."""
    monkeypatch.setenv("TAILORED_CLAUDE_BIN", FAKE)

    def set_mode(mode):
        monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)

    set_mode("logged_out")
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


def open_new(api, name):
    profile = ok(api.profile_create(name))
    ok(api.profile_open(profile["id"]))
    return profile


# ---------- boot ----------


def test_boot_on_empty_db(api, data_dir):
    data = ok(api.boot())
    assert data["version"] == tailored.__version__
    assert data["language"] == "en"
    assert data["theme"] == "system"
    assert data["splash"] is True
    assert data["profiles"] == []
    assert data["active_profile"] is None
    assert data["ai"]["mode"] == "none"
    assert data["interrupted"] == []
    assert data["data_dir"] == str(data_dir)


def test_boot_language_follows_setting_then_system(conn, fake, monkeypatch):
    monkeypatch.setattr(api_module, "system_language", lambda: "fr")
    a = Api(conn)
    assert ok(a.boot())["language"] == "fr"
    ok(a.settings_set("language", "en"))
    assert ok(a.boot())["language"] == "en"


@pytest.mark.parametrize(
    "preferred,expected",
    [(["fr-CH", "en"], "fr"), (["de-DE", "en-GB"], "en"), (["de-DE"], "en"), ([], "en")],
)
def test_system_language_reduction(preferred, expected):
    assert api_module.reduce_language(preferred) == expected


def test_boot_active_profile_is_none_every_launch(conn, fake, monkeypatch):
    monkeypatch.setattr(api_module, "system_language", lambda: "en")
    first = Api(conn)
    open_new(first, "Anna")
    again = Api(conn)
    data = ok(again.boot())
    assert data["active_profile"] is None
    assert [p["name"] for p in data["profiles"]] == ["Anna"]


def test_boot_lists_interrupted_tasks_without_profile(conn, fake, monkeypatch):
    monkeypatch.setattr(api_module, "system_language", lambda: "en")
    conn.execute(
        "INSERT INTO tasks (id, profile_id, kind, status, created_at, updated_at) "
        "VALUES ('t1', NULL, 'ai', 'running', 'x', 'x')"
    )
    data = ok(Api(conn).boot())
    assert [t["id"] for t in data["interrupted"]] == ["t1"]
    assert data["interrupted"][0]["status"] == "interrupted"


# ---------- profiles ----------


def test_profile_create_open_rename_delete(api):
    anna = ok(api.profile_create("  Anna  "))
    assert anna["name"] == "Anna"
    ben = ok(api.profile_create("Ben"))
    assert {p["name"] for p in ok(api.profiles_list())} == {"Anna", "Ben"}

    opened = ok(api.profile_open(ben["id"]))
    assert opened["profile"]["id"] == ben["id"]
    assert opened["profile"]["last_opened_at"]
    assert opened["interrupted"] == []
    assert ok(api.profiles_list())[0]["id"] == ben["id"]

    renamed = ok(api.profile_rename(anna["id"], "Anna Summer"))
    assert renamed["name"] == "Anna Summer"

    ok(api.profile_delete(anna["id"], "Anna Summer"))
    assert [p["name"] for p in ok(api.profiles_list())] == ["Ben"]


def test_deleting_the_active_profile_clears_it(api, conn):
    ben = open_new(api, "Ben")
    ok(api.profile_delete(ben["id"], "Ben"))
    assert ok(api.profiles_list()) == []
    ok(api.ai_set_mode("copy_paste"))
    prep = ok(api.ai_prepare("ping", {"language": "en"}))
    assert proposals.get(conn, prep["proposal_id"])["profile_id"] is None


@pytest.mark.parametrize(
    "name,code", [("", "name_empty"), ("   ", "name_empty"), ("x" * 61, "name_too_long")]
)
def test_profile_create_validation_errors(api, name, code):
    assert err(api.profile_create(name))["code"] == code


def test_name_taken_is_an_envelope_not_an_exception(api):
    ok(api.profile_create("Anna"))
    e = err(api.profile_create("anna"))
    assert e["code"] == "name_taken"
    assert e["message"]


def test_rename_to_taken_name(api):
    ok(api.profile_create("Anna"))
    ben = ok(api.profile_create("Ben"))
    assert err(api.profile_rename(ben["id"], "ANNA"))["code"] == "name_taken"


def test_delete_requires_the_exact_name(api):
    anna = ok(api.profile_create("Anna"))
    assert err(api.profile_delete(anna["id"], "anna"))["code"] == "confirm_mismatch"
    assert err(api.profile_delete(anna["id"], ""))["code"] == "confirm_mismatch"
    ok(api.profile_delete(anna["id"], "  Anna "))


def test_unknown_profile_is_not_found(api):
    assert err(api.profile_open("nope"))["code"] == "not_found"
    assert err(api.profile_rename("nope", "X"))["code"] == "not_found"
    assert err(api.profile_delete("nope", "X"))["code"] == "not_found"


# ---------- settings ----------


@pytest.mark.parametrize(
    "key,value",
    [
        ("language", "en"),
        ("language", "fr"),
        ("theme", "light"),
        ("theme", "dark"),
        ("theme", "system"),
        ("splash", True),
        ("splash", False),
    ],
)
def test_settings_set_allowed(api, conn, key, value):
    ok(api.settings_set(key, value))
    assert settings.get(conn, key) is value if isinstance(value, bool) else settings.get(conn, key) == value


def test_boot_returns_the_splash_setting(api):
    ok(api.settings_set("splash", False))
    assert ok(api.boot())["splash"] is False
    ok(api.settings_set("splash", True))
    assert ok(api.boot())["splash"] is True


@pytest.mark.parametrize(
    "key,value",
    [
        ("x", 1),
        ("language", "de"),
        ("theme", "blue"),
        ("ai_mode", "copy_paste"),
        ("theme", None),
        ("splash", 1),
        ("splash", 0),
        ("splash", "true"),
        ("splash", None),
        ("language", True),
    ],
)
def test_settings_set_refused(api, conn, key, value):
    assert err(api.settings_set(key, value))["code"] == "bad_setting"
    assert settings.get(conn, key) is None


# ---------- open_external ----------


def test_open_external_refuses_unknown_targets(api, monkeypatch):
    opened = []
    monkeypatch.setattr(api_module.webbrowser, "open", lambda url: opened.append(url))
    assert err(api.open_external("http://evil"))["code"] == "bad_target"
    assert err(api.open_external(None))["code"] == "bad_target"
    assert opened == []


@pytest.mark.parametrize(
    "target,url",
    [
        ("claude", "https://claude.ai/new"),
        ("chatgpt", "https://chatgpt.com/"),
        ("claude_code_install", "https://code.claude.com/docs/en/setup"),
    ],
)
def test_open_external_known_targets(api, monkeypatch, target, url):
    opened = []
    monkeypatch.setattr(api_module.webbrowser, "open", lambda u: opened.append(u))
    ok(api.open_external(target))
    assert opened == [url]


# ---------- AI ----------


def test_ai_status_refresh(api, fake):
    assert ok(api.ai_status(False))["mode"] == "none"
    fake("ok")
    assert ok(api.ai_status(False))["mode"] == "none"  # cached
    assert ok(api.ai_status(True))["mode"] == "connected"


def test_ai_set_mode(api, conn):
    assert ok(api.ai_set_mode("copy_paste"))["mode"] == "copy_paste"
    assert settings.get(conn, "ai_mode") == "copy_paste"
    assert ok(api.ai_set_mode("auto"))["mode"] == "none"
    assert err(api.ai_set_mode("magic"))["code"] == "bad_mode"


def test_ai_connect_claude(api, monkeypatch):
    calls = []
    monkeypatch.setattr(claude_code, "os_supported", lambda: True)
    monkeypatch.setattr(claude_code, "login", lambda: calls.append(1))
    ok(api.ai_connect_claude())
    assert calls == [1]

    def not_installed():
        raise ClaudeError("not_installed")

    monkeypatch.setattr(claude_code, "login", not_installed)
    assert err(api.ai_connect_claude())["code"] == "not_installed"

    monkeypatch.setattr(claude_code, "os_supported", lambda: False)
    assert err(api.ai_connect_claude())["code"] == "unsupported_os"


def test_ai_prepare_without_ai_gives_no_ai(api):
    open_new(api, "Anna")
    assert err(api.ai_prepare("ping", {"language": "en"}))["code"] == "no_ai"


def test_ai_prepare_refuses_unknown_task_and_bad_payload(api):
    ok(api.ai_set_mode("copy_paste"))
    assert err(api.ai_prepare("nope", {}))["code"] == "bad_task"
    assert err(api.ai_prepare("ping", "text"))["code"] == "bad_payload"


def test_ai_prepare_refuses_tasks_built_server_side(api):
    """Only ping and label_notes may come from the page: every other task has its own
    prepare endpoint that withholds contact details first."""
    open_new(api, "Alex Martin")
    ok(api.ai_set_mode("copy_paste"))
    others = sorted(set(registry.TASKS) - {"ping", "label_notes"})
    assert "tailor_resume" in others and "score_offers" in others
    for task in others:
        payload = {"job_ad": "Write to alex.martin@example.com", "resume": "{}"}
        assert err(api.ai_prepare(task, payload))["code"] == "bad_task", task
    ok(api.ai_prepare("ping", {"language": "en"}))


def test_copy_paste_round_trip(api, conn):
    anna = open_new(api, "Anna")
    ok(api.ai_set_mode("copy_paste"))
    prep = ok(api.ai_prepare("ping", {"language": "en", "note": "hello there"}))
    assert prep["mode"] == "copy_paste"
    assert "hello there" in prep["prompt"]
    assert prep["sent"] == [
        {"label_key": "ai.sent.language", "chars": 2},
        {"label_key": "ai.sent.note", "chars": 11},
    ]
    stored = proposals.get(conn, prep["proposal_id"])
    assert stored["profile_id"] == anna["id"]
    assert stored["provider"] == "copy_paste"

    data = ok(api.ai_submit_answer(prep["proposal_id"], GOOD_PASTE))
    assert data["value"] == {"ok": True, "assistant": "Claude", "greeting": "Hello"}
    stored = proposals.get(conn, prep["proposal_id"])
    assert stored["parsed"] == data["value"]
    assert stored["raw_answer"] == GOOD_PASTE


def test_bad_paste_returns_correction_and_keeps_proposal_pending(api, conn):
    open_new(api, "Anna")
    ok(api.ai_set_mode("copy_paste"))
    prep = ok(api.ai_prepare("ping", {"language": "en"}))
    e = err(api.ai_submit_answer(prep["proposal_id"], BAD_PASTE))
    assert e["code"] == "bad_answer"
    assert e["data"]["errors"]
    assert e["message"] == "\n".join(e["data"]["errors"])
    assert "previous_answer" in e["data"]["correction"]
    stored = proposals.get(conn, prep["proposal_id"])
    assert stored["status"] == "pending" and stored["parsed"] is None


def test_submit_answer_unknown_proposal(api):
    assert err(api.ai_submit_answer("nope", GOOD_PASTE))["code"] == "not_found"


def test_ai_run_connected_reaches_done(api, conn, fake):
    fake("ok")
    open_new(api, "Anna")
    assert ok(api.ai_status(True))["mode"] == "connected"
    prep = ok(api.ai_prepare("ping", {"language": "en"}))
    assert prep["mode"] == "connected"
    assert proposals.get(conn, prep["proposal_id"])["provider"] == "claude_code"
    task_id = ok(api.ai_run(prep["proposal_id"]))["task_id"]
    task = wait_final(api, task_id)
    assert task["status"] == "done" and task["state"] == "complete"
    assert task["kind"] == "ai"
    assert task["result"] == {"ok": True, "assistant": "Fake", "greeting": "hi"}
    assert task["stage"] == "ai.stage.reading_answer"
    assert proposals.get(conn, prep["proposal_id"])["parsed"] == task["result"]


def test_ai_run_failure_then_retry_and_discard(api, fake):
    fake("ok")
    open_new(api, "Anna")
    ok(api.ai_status(True))
    prep = ok(api.ai_prepare("ping", {"language": "en"}))
    fake("logged_out")
    failed = wait_final(api, ok(api.ai_run(prep["proposal_id"]))["task_id"])
    assert failed["status"] == "failed"

    fake("ok")
    new_id = ok(api.task_retry(failed["id"]))["task_id"]
    assert new_id != failed["id"]
    assert wait_final(api, new_id)["status"] == "done"
    # the retried task is replaced by the new one
    assert err(api.task_get(failed["id"]))["code"] == "not_found"

    ok(api.task_discard(new_id))
    assert err(api.task_get(new_id))["code"] == "not_found"


def test_tasks_of_another_profile_are_refused(api, fake):
    fake("ok")
    open_new(api, "Anna")
    ok(api.ai_status(True))
    prep = ok(api.ai_prepare("ping", {"language": "en"}))
    task_id = ok(api.ai_run(prep["proposal_id"]))["task_id"]
    wait_final(api, task_id)

    open_new(api, "Ben")
    assert err(api.task_get(task_id))["code"] == "not_found"
    assert err(api.task_retry(task_id))["code"] == "not_found"
    assert err(api.task_discard(task_id))["code"] == "not_found"
    assert err(api.ai_submit_answer(prep["proposal_id"], GOOD_PASTE))["code"] == "not_found"
    assert err(api.ai_run(prep["proposal_id"]))["code"] == "not_found"


def test_tasks_without_profile_are_allowed(conn, fake, monkeypatch):
    monkeypatch.setattr(api_module, "system_language", lambda: "en")
    conn.execute(
        "INSERT INTO tasks (id, profile_id, kind, status, created_at, updated_at) "
        "VALUES ('t1', NULL, 'ai', 'running', 'x', 'x')"
    )
    a = Api(conn)
    open_new(a, "Anna")
    assert ok(a.task_get("t1"))["status"] == "interrupted"
    ok(a.task_discard("t1"))
    assert err(a.task_get("t1"))["code"] == "not_found"


def test_profile_open_lists_its_interrupted_tasks(conn, fake, monkeypatch):
    monkeypatch.setattr(api_module, "system_language", lambda: "en")
    a = Api(conn)
    anna = ok(a.profile_create("Anna"))
    conn.execute(
        "INSERT INTO tasks (id, profile_id, kind, status, created_at, updated_at) "
        "VALUES ('t1', ?, 'ai', 'running', 'x', 'x')",
        (anna["id"],),
    )
    b = Api(conn)  # a new launch marks it interrupted
    opened = ok(b.profile_open(anna["id"]))
    assert [t["id"] for t in opened["interrupted"]] == ["t1"]


def test_retry_of_unknown_kind_is_refused(api, conn):
    open_new(api, "Anna")
    conn.execute(
        "INSERT INTO tasks (id, profile_id, kind, status, created_at, updated_at) "
        "VALUES ('t1', NULL, 'mystery', 'failed', 'x', 'x')"
    )
    assert err(api.task_retry("t1"))["code"] == "not_retryable"


def test_unknown_task_is_not_found(api):
    assert err(api.task_get("nope"))["code"] == "not_found"
    assert err(api.task_retry("nope"))["code"] == "not_found"
    assert err(api.task_discard("nope"))["code"] == "not_found"


# ---------- envelope and bridge surface ----------


def test_unexpected_errors_become_internal(api, monkeypatch):
    def boom(conn):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(api_module.profiles, "list_all", boom)
    e = err(api.profiles_list())
    assert e["code"] == "internal"


def test_wrong_argument_types_never_raise(api):
    assert err(api.profile_create(None))["code"] == "name_empty"
    assert err(api.task_get(None))["code"] == "not_found"
    assert err(api.ai_submit_answer(None, None))["code"] == "not_found"


def test_attach_window_is_hidden_from_js(api):
    window = object()
    api.attach_window(window)
    assert getattr(api.attach_window, "_serializable", True) is False
    # pywebview walks every public attribute: only methods may be public
    public = [n for n in dir(api) if not n.startswith("_")]
    assert all(callable(getattr(api, n)) for n in public)


def test_every_error_code_is_declared(api):
    for code in ("name_taken", "bad_setting", "bad_target", "no_ai", "bad_answer",
                 "not_found", "internal", "not_retryable", "unsupported_os"):
        assert code in api_module.ERROR_CODES


@pytest.mark.parametrize("name", ["notes_capture", "tailorings_open", "imports_open", "spotter_counts"])
def test_endpoints_the_interface_never_calls_are_gone(name):
    assert not hasattr(Api, name)
