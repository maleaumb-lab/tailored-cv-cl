"""The renderer's JS tests (tests/js/doc_tests.html), run in headless Chrome."""
from __future__ import annotations

import signal
import subprocess

import pytest

import js_runner
from js_runner import run_js_page


def test_doc_js_tests_pass():
    summary = run_js_page("doc_tests.html")
    failures = ["%s: %s" % (r["name"], r.get("error", "")) for r in summary["results"] if not r["ok"]]
    assert failures == []
    assert summary["passed"] > 0


def test_runner_skips_with_a_reason_without_chrome(monkeypatch):
    monkeypatch.setenv("TAILORED_CHROME", "/nonexistent/Google Chrome")
    with pytest.raises(pytest.skip.Exception, match="Chrome is not installed"):
        run_js_page("doc_tests.html")


class FakeChrome:
    """Stands in for subprocess.Popen: records how Chrome was started."""

    started = []
    timeout_first = False
    DOM = b'<title>{&quot;done&quot;: true, &quot;passed&quot;: 1, &quot;failed&quot;: 0, &quot;results&quot;: []}</title>'

    def __init__(self, argv, **kw):
        self.pid = 4242
        self.calls = 0
        FakeChrome.started.append(kw)

    def communicate(self, timeout=None):
        self.calls += 1
        if FakeChrome.timeout_first and self.calls == 1:
            raise subprocess.TimeoutExpired("chrome", timeout)
        return self.DOM, b""

    def poll(self):
        return 0

    def kill(self):
        pass

    def wait(self, timeout=None):
        return 0


@pytest.mark.parametrize("timeout_first", [False, True])
def test_runner_starts_chrome_in_its_own_group_and_kills_the_group(monkeypatch, timeout_first):
    FakeChrome.started = []
    FakeChrome.timeout_first = timeout_first
    killed = []
    monkeypatch.setattr(js_runner, "find_chrome", lambda: "/usr/bin/true")
    monkeypatch.setattr(js_runner.subprocess, "Popen", FakeChrome)
    monkeypatch.setattr(js_runner.os, "killpg", lambda pid, sig: killed.append((pid, sig)))
    if timeout_first:
        with pytest.raises(pytest.fail.Exception, match="did not finish"):
            run_js_page("doc_tests.html")
    else:
        assert run_js_page("doc_tests.html")["passed"] == 1
    assert FakeChrome.started[0].get("start_new_session") is True
    assert (4242, signal.SIGKILL) in killed, "Chrome's helper processes are killed with it"


def test_runner_serves_only_the_two_folders():
    handler = js_runner._Handler.__new__(js_runner._Handler)
    assert handler.translate_path("/js/doc/render.js") == str(js_runner.UI / "js" / "doc" / "render.js")
    assert handler.translate_path("/tests/harness.js?x=1") == str(js_runner.JS_TESTS / "harness.js")
    assert handler.translate_path("/tests/i18n/en.json") == str(js_runner.UI / "i18n" / "en.json")
    for outside in ("/../../pyproject.toml", "/tests/../../README.md", "/%2e%2e/%2e%2e/README.md"):
        assert "__outside__" in handler.translate_path(outside), outside
