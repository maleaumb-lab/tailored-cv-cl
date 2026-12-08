"""What the Résumé Editor needs from Python: showing an export in Finder, the unsaved-changes
flag that guards quitting, and the facts the editor's JS repeats from content.py."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tailored import api as api_module
from tailored import app, content, doc_export, paths
from tailored.api import Api

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "src" / "tailored" / "ui"


@pytest.fixture
def api(conn, monkeypatch):
    monkeypatch.setattr(api_module, "system_language", lambda: "en")
    monkeypatch.delenv("TAILORED_NO_REVEAL", raising=False)
    return Api(conn)


def ok(env):
    assert env["ok"] is True, env
    return env["data"]


def err(env):
    assert env["ok"] is False, env
    return env["error"]


def open_profile(api, name="Camille"):
    profile = ok(api.profile_create(name))
    ok(api.profile_open(profile["id"]))
    return profile["id"]


def an_export(pid, name="Resume-20261208-1030.pdf"):
    path = paths.profile_files_dir(pid) / "exports" / name
    path.write_bytes(b"%PDF-1.4\n")
    return path


# ---------- Show in Finder ----------

def test_reveal_export_shows_a_file_of_the_exports_folder(api, monkeypatch):
    seen = []
    monkeypatch.setattr(doc_export, "_run_reveal", lambda argv: seen.append(argv))
    pid = open_profile(api)
    path = an_export(pid)
    assert ok(api.document_reveal_export(str(path))) is None
    assert seen == [["open", "-R", str(path.resolve())]]


def test_reveal_export_refuses_anything_outside_the_profiles_exports(api, monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(doc_export, "_run_reveal", lambda argv: seen.append(argv))
    pid = open_profile(api)
    exports = paths.profile_files_dir(pid) / "exports"
    outside = tmp_path / "elsewhere.pdf"
    outside.write_bytes(b"%PDF")
    not_pdf = exports / "notes.txt"
    not_pdf.write_text("x")
    other = open_profile(api, "Other")
    theirs = an_export(other)
    open_profile(api, "Third")
    for bad in (str(outside), str(not_pdf), str(exports / ".." / "originals"), str(exports),
                str(theirs), "", None, 42, ["x"]):
        assert err(api.document_reveal_export(bad))["code"] == "bad_request", bad
    assert seen == []


def test_reveal_export_of_a_removed_file_is_not_found(api, monkeypatch):
    monkeypatch.setattr(doc_export, "_run_reveal", lambda argv: None)
    pid = open_profile(api)
    path = an_export(pid)
    path.unlink()
    assert err(api.document_reveal_export(str(path)))["code"] == "not_found"


def test_reveal_export_needs_a_profile(api):
    assert err(api.document_reveal_export("/x.pdf"))["code"] == "no_profile"


def test_reveal_export_follows_no_reveal(api, monkeypatch):
    seen = []
    monkeypatch.setattr(doc_export, "_run_reveal", lambda argv: seen.append(argv))
    monkeypatch.setenv("TAILORED_NO_REVEAL", "1")
    pid = open_profile(api)
    assert ok(api.document_reveal_export(str(an_export(pid)))) is None
    assert seen == []


# ---------- quitting with unsaved changes ----------

class FakeEvent:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, fn):
        self.handlers.append(fn)
        return self

    def set(self):
        # pywebview's Event.set: True ("cancel") when a handler returned False
        return any(fn() is False for fn in self.handlers)


class FakeWindow:
    """answer: what the page's evaluate_js gives (True: it shows its question), or an
    exception to raise (the page is broken)."""

    def __init__(self, answer=True):
        self.events = type("Events", (), {})()
        self.events.closing = FakeEvent()
        self.scripts = []
        self.destroyed = 0
        self.answer = answer

    def evaluate_js(self, script):
        self.scripts.append(script)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def destroy(self):
        self.destroyed += 1


def test_unsaved_flag_starts_clear_and_follows_the_page(api):
    assert api._close_allowed() is True
    assert ok(api.editor_set_unsaved(True)) is None
    assert api._close_allowed() is False
    ok(api.editor_set_unsaved(False))
    assert api._close_allowed() is True
    ok(api.editor_set_unsaved("yes"))  # only a real true counts
    assert api._close_allowed() is True


def test_closing_with_unsaved_changes_asks_the_page_first(api):
    window = FakeWindow()
    api.attach_window(window)
    app.guard_closing(window, api, run=lambda fn: fn())
    assert window.events.closing.set() is False  # nothing unsaved: the window closes
    ok(api.editor_set_unsaved(True))
    assert window.events.closing.set() is True  # cancelled
    assert window.scripts == [app.CONFIRM_QUIT_SCRIPT]
    assert "__tailoredConfirmQuit" in app.CONFIRM_QUIT_SCRIPT
    # The page chose Save or Discard: it asks to quit, and this time the window closes.
    assert ok(api.app_quit()) is None
    assert window.destroyed == 1
    assert window.events.closing.set() is False


def test_app_quit_without_a_window_is_harmless(api):
    assert ok(api.app_quit()) is None
    assert api._close_allowed() is True


def test_the_page_is_asked_off_the_main_thread_by_default(api, monkeypatch):
    started = []

    class FakeThread:
        def __init__(self, target, daemon):
            started.append((target, daemon))

        def start(self):
            pass

    monkeypatch.setattr(app.threading, "Thread", FakeThread)
    window = FakeWindow()
    app.guard_closing(window, api, start_timer=lambda seconds, fn: None)
    ok(api.editor_set_unsaved(True))
    assert window.events.closing.set() is True
    assert len(started) == 1 and started[0][1] is True
    assert window.scripts == []  # not called from inside the closing handler


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def guarded(api, window, clock, run=lambda fn: fn()):
    timers = []
    guard = app.guard_closing(window, api, run=run, clock=clock,
                              start_timer=lambda seconds, fn: timers.append((seconds, fn)))
    ok(api.editor_set_unsaved(True))
    return guard, timers


def test_a_page_that_takes_the_question_is_asked_again_at_the_next_close(api):
    clock = Clock()
    window = FakeWindow(answer=True)
    guard, timers = guarded(api, window, clock)
    assert window.events.closing.set() is True  # cancelled: the page asks
    assert [seconds for seconds, _ in timers] == [app.ASK_TIMEOUT] and app.ASK_TIMEOUT == 5.0
    clock.now += 30  # the user thinks it over, then Cancel; much later, another close
    timers[0][1]()  # the old timer finds the question answered: nothing happens
    assert window.destroyed == 0
    assert window.events.closing.set() is True
    assert len(window.scripts) == 2  # asked again (the page ignores a question already shown)


def test_a_hung_page_lets_the_close_through_after_5_seconds(api):
    clock = Clock()
    window = FakeWindow()
    guard, timers = guarded(api, window, clock, run=lambda fn: None)  # never answers
    assert window.events.closing.set() is True
    clock.now += 3
    assert window.events.closing.set() is True  # still waiting; not asked twice
    clock.now += 2.5
    assert window.events.closing.set() is False  # a second close after 5 s goes through
    assert window.destroyed == 0


def test_the_timer_closes_a_window_whose_page_never_answered(api):
    clock = Clock()
    window = FakeWindow()
    guard, timers = guarded(api, window, clock, run=lambda fn: None)
    assert window.events.closing.set() is True
    clock.now += 4.9
    timers[0][1]()
    assert window.destroyed == 0  # too early
    clock.now += 0.2
    timers[0][1]()
    assert window.destroyed == 1
    assert window.events.closing.set() is False  # and any later close goes through


@pytest.mark.parametrize("answer", [RuntimeError("page gone"), None, False])
def test_a_page_that_cannot_ask_lets_the_window_close(api, answer):
    clock = Clock()
    window = FakeWindow(answer=answer)
    guard, timers = guarded(api, window, clock)
    window.events.closing.set()
    assert window.destroyed == 1  # an error or no question in the page: close
    assert window.events.closing.set() is False


# ---------- the browser mock and the JS copies of content.py ----------

def bridge_text():
    return (UI / "js" / "bridge.js").read_text(encoding="utf-8")


def test_the_mock_answers_the_editor_methods():
    for name in ("document_reveal_export", "editor_set_unsaved", "app_quit"):
        assert hasattr(Api, name), name
        assert re.search(r"^\s+(async )?%s\(" % name, bridge_text(), re.MULTILINE), name


def js_object(source, name):
    match = re.search(r"const %s = (\{.*?\n\});" % name, source, re.S)
    assert match, name
    # written with double-quoted strings and bare keys, so it reads as JSON once keys are quoted
    text = re.sub(r"^(\s*)(\w+):", r'\1"\2":', match.group(1), flags=re.M)
    text = re.sub(r"([{,]\s*)(\w+):", r'\1"\2":', text)
    text = re.sub(r",(\s*[}\]])", r"\1", text)
    return json.loads(text)


def test_default_section_titles_match_content_py():
    source = (UI / "js" / "doc" / "templates.js").read_text(encoding="utf-8")
    assert js_object(source, "DEFAULT_TITLES") == content.DEFAULT_TITLES


def test_section_and_contact_types_match_content_py():
    source = (UI / "js" / "doc" / "templates.js").read_text(encoding="utf-8")
    sections = re.search(r"export const SECTION_TYPES = \[(.*?)\];", source, re.S).group(1)
    contacts = re.search(r"export const CONTACT_TYPES = \[(.*?)\];", source, re.S).group(1)
    assert tuple(re.findall(r"'(\w+)'", sections)) == content.SECTION_TYPES
    assert tuple(re.findall(r"'(\w+)'", contacts)) == content.CONTACT_TYPES


def test_editor_limits_match_content_py():
    source = (UI / "js" / "editor" / "state.js").read_text(encoding="utf-8")
    limits = js_object(source, "LIMITS")
    assert limits == {
        "sections": content.MAX_SECTIONS, "entries": content.MAX_ENTRIES,
        "bullets": content.MAX_BULLETS, "tags": content.MAX_TAGS,
        "contacts": content.MAX_CONTACTS, "text": content.MAX_TEXT, "title": content.MAX_TITLE,
    }
