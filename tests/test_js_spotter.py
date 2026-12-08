"""The Job Spotter view's JS tests (tests/js/spotter_tests.html), run in headless Chrome."""
from __future__ import annotations

from js_runner import run_js_page


def test_spotter_js_tests_pass():
    summary = run_js_page("spotter_tests.html", budget_ms=60000)
    failures = ["%s: %s" % (r["name"], r.get("error", "")) for r in summary["results"] if not r["ok"]]
    assert failures == []
    assert summary["passed"] >= 25
