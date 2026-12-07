"""Api.copy_text: the system clipboard through AppKit, else pbcopy; never raises."""
from __future__ import annotations

import subprocess
import sys
import threading

import pytest

from cvtailor import api as api_module
from cvtailor import clipboard
from cvtailor.api import Api

STRING_TYPE = "public.utf8-plain-text"


def ok(env):
    assert env["ok"] is True, env
    return env["data"]


def err(env):
    assert env["ok"] is False, env
    assert set(env["error"]) >= {"code", "message"}
    return env["error"]


@pytest.fixture
def api(conn):
    return Api(conn)


@pytest.fixture
def pasteboard(monkeypatch):
    """A fake AppKit whose general pasteboard records what it is asked to do."""
    state = {"calls": [], "accept": True, "threads": []}

    class Board:
        def clearContents(self):
            state["calls"].append(("clear",))
            return 1

        def setString_forType_(self, text, kind):
            state["calls"].append(("set", text, kind))
            state["threads"].append(threading.current_thread())
            return state["accept"]

    board = Board()

    class NSPasteboard:
        @staticmethod
        def generalPasteboard():
            return board

    fake = type(sys)("AppKit")
    fake.NSPasteboard = NSPasteboard
    fake.NSPasteboardTypeString = STRING_TYPE
    monkeypatch.setitem(sys.modules, "AppKit", fake)
    return state


@pytest.fixture
def pbcopy(monkeypatch):
    """Records subprocess.run calls; ``returncode`` or ``error`` decide the outcome."""
    state = {"calls": [], "returncode": 0, "error": None}

    def fake_run(argv, *args, **kwargs):
        state["calls"].append({"argv": list(argv), **kwargs})
        if state["error"] is not None:
            raise state["error"]
        return subprocess.CompletedProcess(argv, state["returncode"])

    monkeypatch.setattr(subprocess, "run", fake_run)
    return state


@pytest.fixture
def no_appkit(monkeypatch):
    monkeypatch.setitem(sys.modules, "AppKit", None)  # import AppKit now fails


# ---------- what the bridge accepts ----------


@pytest.mark.parametrize("value", [None, 5, ["a"], {"text": "a"}, b"bytes"])
def test_copy_text_needs_a_string(api, pasteboard, pbcopy, value):
    assert err(api.copy_text(value))["code"] == "bad_request"
    assert pasteboard["calls"] == [] and pbcopy["calls"] == []


def test_copy_text_refuses_more_than_two_million_characters(api, pasteboard, pbcopy):
    assert err(api.copy_text("x" * 2000001))["code"] == "too_long"
    assert pasteboard["calls"] == [] and pbcopy["calls"] == []


def test_copy_text_accepts_exactly_two_million_characters(api, pasteboard, pbcopy):
    ok(api.copy_text("x" * 2000000))
    assert pasteboard["calls"][-1][0] == "set"


def test_new_codes_are_declared():
    for code in ("bad_request", "too_long", "copy_failed"):
        assert code in api_module.ERROR_CODES


# ---------- AppKit ----------


def test_copy_text_clears_then_sets_the_string(api, pasteboard, pbcopy):
    ok(api.copy_text("Hello, Zoë"))
    assert pasteboard["calls"] == [("clear",), ("set", "Hello, Zoë", STRING_TYPE)]
    assert pbcopy["calls"] == []


def test_worker_thread_goes_through_the_main_thread_dispatch(api, pasteboard, pbcopy, monkeypatch):
    dispatched = []
    main_runner = []

    def call_after(fn):  # stands in for AppHelper.callAfter: run it on "the main thread"
        dispatched.append(fn)
        runner = threading.Thread(target=fn, name="fake-main")
        main_runner.append(runner)
        runner.start()

    monkeypatch.setattr(clipboard, "_call_after", call_after)
    result = {}
    worker = threading.Thread(target=lambda: result.update(env=api.copy_text("from a worker")))
    worker.start()
    worker.join(5)
    assert ok(result["env"]) is None
    assert len(dispatched) == 1
    assert pasteboard["threads"] == main_runner
    assert pbcopy["calls"] == []


def test_main_thread_that_never_answers_falls_back_to_pbcopy(api, pasteboard, pbcopy, monkeypatch):
    monkeypatch.setattr(clipboard, "_call_after", lambda fn: None)
    monkeypatch.setattr(clipboard, "MAIN_THREAD_TIMEOUT", 0.05)
    result = {}
    worker = threading.Thread(target=lambda: result.update(env=api.copy_text("late")))
    worker.start()
    worker.join(5)
    ok(result["env"])
    assert [c["argv"] for c in pbcopy["calls"]] == [["/usr/bin/pbcopy"]]


# ---------- pbcopy ----------


def test_without_appkit_pbcopy_gets_utf8(api, no_appkit, pbcopy):
    ok(api.copy_text("Résumé, Zoë"))
    (call,) = pbcopy["calls"]
    assert call["argv"] == ["/usr/bin/pbcopy"]
    assert call["input"] == "Résumé, Zoë".encode("utf-8")
    assert "UTF-8" in call["env"]["LC_ALL"]
    assert call["timeout"] > 0


def test_pasteboard_refusal_falls_back_to_pbcopy(api, pasteboard, pbcopy):
    pasteboard["accept"] = False
    ok(api.copy_text("text"))
    assert len(pbcopy["calls"]) == 1


def test_both_ways_failing_is_copy_failed(api, no_appkit, pbcopy):
    pbcopy["returncode"] = 1
    assert err(api.copy_text("text"))["code"] == "copy_failed"


def test_pbcopy_that_cannot_run_is_copy_failed(api, no_appkit, pbcopy):
    pbcopy["error"] = OSError("no pbcopy")
    assert err(api.copy_text("text"))["code"] == "copy_failed"


def test_pbcopy_timeout_is_copy_failed(api, no_appkit, pbcopy):
    pbcopy["error"] = subprocess.TimeoutExpired(["/usr/bin/pbcopy"], 10)
    assert err(api.copy_text("text"))["code"] == "copy_failed"
