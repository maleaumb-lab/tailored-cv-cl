"""Keyword labels' JS tests (tests/js/labels_tests.html), run in headless Chrome."""
from __future__ import annotations

from js_runner import run_js_page


def test_labels_js_tests_pass():
    summary = run_js_page("labels_tests.html", budget_ms=40000)
    failures = ["%s: %s" % (r["name"], r.get("error", "")) for r in summary["results"] if not r["ok"]]
    assert failures == []
    assert summary["passed"] > 0
