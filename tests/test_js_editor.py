"""The Résumé Editor's JS tests (tests/js/editor_tests.html), run in headless Chrome."""
from __future__ import annotations

from js_runner import run_js_page


def test_editor_js_tests_pass():
    summary = run_js_page("editor_tests.html")
    failures = ["%s: %s" % (r["name"], r.get("error", "")) for r in summary["results"] if not r["ok"]]
    assert failures == []
    assert summary["passed"] > 0
