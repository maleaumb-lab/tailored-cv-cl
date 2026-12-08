"""Run a JS test page from tests/js in headless Chrome and return its results.

The page uses tests/js/harness.js, which writes {"done", "passed", "failed", "results"} as
JSON into document.title. A local HTTP server serves /tests/<file> from tests/js (falling back
to src/tailored/ui) and every other path from src/tailored/ui, so a test page imports the real modules (/js/doc/render.js).
Chrome is found at the usual macOS places or through TAILORED_CHROME; without it the test is
skipped. The server and the browser (its whole process group) are always stopped, and Chrome's
profile folder removed.
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import unquote, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "src" / "tailored" / "ui"
JS_TESTS = ROOT / "tests" / "js"
CHROME_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)
TIMEOUT = 60
TITLE = re.compile(r"<title>(.*?)</title>", re.S)


def find_chrome() -> Optional[str]:
    env = os.environ.get("TAILORED_CHROME")
    candidates = (env,) if env else CHROME_CANDIDATES
    for candidate in candidates:
        path = os.path.expanduser(candidate)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def _inside(base: Path, rest: str) -> Optional[Path]:
    root = base.resolve()
    target = (root / rest.lstrip("/")).resolve()
    return target if root in target.parents or target == root else None


class _Handler(SimpleHTTPRequestHandler):
    # /tests/<file> is tests/js/<file> when that exists, else src/tailored/ui/<file>, so a
    # test page's relative fetches (i18n/en.json, fixtures/...) reach the interface files.
    def translate_path(self, path: str) -> str:
        clean = unquote(urlsplit(path).path)
        if clean.startswith("/tests/"):
            rest = clean[len("/tests/"):]
            own = _inside(JS_TESTS, rest)
            if own is not None and own.exists():
                return str(own)
            clean = "/" + rest
        target = _inside(UI, clean)
        return str(target) if target is not None else str(UI / "__outside__")  # a 404

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *args: Any) -> None:  # keep the test output clean
        pass


def _kill_group(proc: "subprocess.Popen[bytes]") -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass  # the whole group has already exited


def run_js_page(page: str, budget_ms: int = 20000) -> Dict[str, Any]:
    chrome = find_chrome()
    if chrome is None:
        pytest.skip("Google Chrome is not installed (set TAILORED_CHROME to its binary to run the JS tests)")
    handler = partial(_Handler, directory=str(UI))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    profile = tempfile.mkdtemp(prefix="tailored-chrome-")
    url = "http://127.0.0.1:%d/tests/%s" % (server.server_address[1], page)
    proc = None
    try:
        proc = subprocess.Popen(
            [
                chrome, "--headless=new", "--disable-gpu", "--no-first-run",
                "--no-default-browser-check", "--disable-extensions",
                "--user-data-dir=%s" % profile, "--window-size=1200,900",
                "--virtual-time-budget=%d" % budget_ms, "--dump-dom", url,
            ],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=True,  # its own process group: its helpers are stopped with it
        )
        try:
            out, _ = proc.communicate(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            _kill_group(proc)
            proc.communicate()
            pytest.fail("Chrome did not finish %s within %d s" % (page, TIMEOUT))
    finally:
        if proc is not None:
            _kill_group(proc)  # helper processes can outlive the main one
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        server.shutdown()
        server.server_close()
        thread.join(5)
        shutil.rmtree(profile, ignore_errors=True)
    match = TITLE.search(out.decode("utf-8", "replace"))
    title = html.unescape(match.group(1)) if match else ""
    try:
        summary = json.loads(title)
    except ValueError:
        pytest.fail("%s did not finish its tests (title: %r)" % (page, title[:200]))
    if not summary.get("done"):
        pytest.fail("%s did not finish its tests" % page)
    return summary


def print_page_to_pdf(page: str, out_path: Path, budget_ms: int = 15000) -> Path:
    """Print an interface page (``page`` is its path and query from src/tailored/ui, for example
    ``print.html?kind=letter``) to a PDF with headless Chrome, as the browser mock draws it.
    No Python bridge and no data folder: the page answers from bridge.js's mock."""
    chrome = find_chrome()
    if chrome is None:
        pytest.skip("Google Chrome is not installed (set TAILORED_CHROME to its binary to run the JS tests)")
    handler = partial(_Handler, directory=str(UI))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    profile = tempfile.mkdtemp(prefix="tailored-chrome-")
    url = "http://127.0.0.1:%d/%s" % (server.server_address[1], page.lstrip("/"))
    proc = None
    try:
        proc = subprocess.Popen(
            [
                chrome, "--headless=new", "--disable-gpu", "--no-first-run",
                "--no-default-browser-check", "--disable-extensions",
                "--user-data-dir=%s" % profile, "--no-pdf-header-footer",
                "--virtual-time-budget=%d" % budget_ms, "--print-to-pdf=%s" % out_path, url,
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            proc.communicate(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            _kill_group(proc)
            proc.communicate()
            pytest.fail("Chrome did not print %s within %d s" % (page, TIMEOUT))
    finally:
        if proc is not None:
            _kill_group(proc)
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        server.shutdown()
        server.server_close()
        thread.join(5)
        shutil.rmtree(profile, ignore_errors=True)
    if not out_path.is_file():
        pytest.fail("Chrome wrote no PDF for %s" % page)
    return out_path
