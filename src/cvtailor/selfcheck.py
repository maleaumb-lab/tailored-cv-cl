"""Self-check: what this Mac runs and whether the app's parts work.

``python -m cvtailor.selfcheck`` prints the report as JSON and saves it as
``selfcheck.json`` in the data folder, for the user to send back. ``run()``
never raises: a probe that fails becomes a value in the report.
"""
from __future__ import annotations

import json
import platform
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from . import db, paths, pdf_export
from .ai import claude_code

REPORT_NAME = "selfcheck.json"


def _describe(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    text = str(exc)
    if code and text and text != code:
        return "%s: %s" % (code, text)
    return code or "%s: %s" % (exc.__class__.__name__, text)


def _safe(probe: Callable[[], Any], fallback: Any) -> Any:
    try:
        return probe()
    except Exception:
        return fallback


def _pywebview_version() -> str:
    try:
        from importlib.metadata import version
    except ImportError:  # pragma: no cover (Python 3.9 has it)
        return ""
    return version("pywebview")


def _db_ok() -> bool:
    conn = db.open_db()
    try:
        return conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    finally:
        conn.close()


def _claude() -> Dict[str, Any]:
    try:
        return claude_code.status()
    except Exception as exc:
        return {
            "os_supported": False,
            "installed": False,
            "logged_in": False,
            "auth_method": None,
            "error": _describe(exc),
        }


def check_pdf_export(out_path: Optional[Path] = None) -> Dict[str, Any]:
    """Export the three-page fixture and say whether it came out as 3 A4 pages."""
    try:
        measured = pdf_export.run_proof(out_path)
    except Exception as exc:
        return {"ok": False, "pages": 0, "page_size": None, "error": _describe(exc)}
    passed = pdf_export.matches_proof(measured)
    error = None
    if not passed:
        error = "Expected 3 pages of 595 x 842 pt, got %d: %s" % (
            measured["pages"],
            measured["sizes"],
        )
    return {
        "ok": passed,
        "pages": measured["pages"],
        "page_size": measured["page_size"],
        "error": error,
    }


def run() -> Dict[str, Any]:
    return {
        "macos": _safe(lambda: platform.mac_ver()[0], ""),
        "arch": _safe(platform.machine, ""),
        "python": _safe(platform.python_version, ""),
        "pywebview": _safe(_pywebview_version, ""),
        "data_dir": _safe(lambda: str(paths.data_dir()), ""),
        "db_ok": _safe(_db_ok, False),
        "claude": _claude(),
        "pdf_export": check_pdf_export(),
    }


def write(report: Dict[str, Any]) -> Path:
    target = paths.data_dir() / REPORT_NAME
    target.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target


def main() -> None:
    report = run()
    try:
        write(report)
    except OSError as exc:
        print("Could not save %s: %s" % (REPORT_NAME, exc), file=sys.stderr)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
