"""The Import screen's JS tests (tests/js/import_tests.html), run in headless Chrome."""
from __future__ import annotations

from js_runner import run_js_page


def test_import_js_tests_pass():
    summary = run_js_page("import_tests.html", budget_ms=60000)
    failures = ["%s: %s" % (r["name"], r.get("error", "")) for r in summary["results"] if not r["ok"]]
    assert failures == []
    assert summary["passed"] >= 23
