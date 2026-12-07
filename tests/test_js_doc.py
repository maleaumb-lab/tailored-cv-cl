"""The renderer's JS tests (tests/js/doc_tests.html), run in headless Chrome."""
from __future__ import annotations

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


def test_runner_serves_only_the_two_folders():
    handler = js_runner._Handler.__new__(js_runner._Handler)
    assert handler.translate_path("/js/doc/render.js") == str(js_runner.UI / "js" / "doc" / "render.js")
    assert handler.translate_path("/tests/harness.js?x=1") == str(js_runner.JS_TESTS / "harness.js")
    assert handler.translate_path("/tests/i18n/en.json") == str(js_runner.UI / "i18n" / "en.json")
    for outside in ("/../../pyproject.toml", "/tests/../../README.md", "/%2e%2e/%2e%2e/README.md"):
        assert "__outside__" in handler.translate_path(outside), outside
