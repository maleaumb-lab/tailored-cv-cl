"""The Analytics view's JS tests (tests/js/analytics_tests.html), run in headless Chrome."""
from __future__ import annotations

from js_runner import run_js_page


def test_analytics_js_tests_pass():
    summary = run_js_page("analytics_tests.html")
    failures = ["%s: %s" % (r["name"], r.get("error", "")) for r in summary["results"] if not r["ok"]]
    assert failures == []
    assert summary["passed"] >= 12
