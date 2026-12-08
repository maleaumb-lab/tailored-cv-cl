"""The welcome tour's JS tests (tests/js/tour_tests.html), run in headless Chrome."""
from __future__ import annotations

from js_runner import run_js_page


def test_tour_js_tests_pass():
    summary = run_js_page("tour_tests.html", budget_ms=30000)
    failures = ["%s: %s" % (r["name"], r.get("error", "")) for r in summary["results"] if not r["ok"]]
    assert failures == []
    assert summary["passed"] >= 14
