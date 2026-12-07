from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from tailored import api as api_module
from tailored import pdf_export
from tailored.ai.claude_code import ClaudeError
from tailored.api import Api
from tailored.pdf_export import ExportError

FAKE = str(Path(__file__).parent / "ai" / "fake_claude.py")


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("TAILORED_CLAUDE_BIN", FAKE)

    def set_mode(mode):
        monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)

    set_mode("ok")
    return set_mode


@pytest.fixture
def api(conn, fake, monkeypatch):
    monkeypatch.setattr(api_module, "system_language", lambda: "en")
    return Api(conn)


def ok(env):
    assert env["ok"] is True, env
    return env["data"]


def err(env):
    assert env["ok"] is False, env
    assert set(env["error"]) >= {"code", "message"}
    return env["error"]


def wait_final(api, task_id, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        task = ok(api.task_get(task_id))
        if task["status"] != "running":
            return task
        time.sleep(0.05)
    raise AssertionError("task did not finish")


def failed_ai_task(api, fake, mode):
    profile = ok(api.profile_create("Anna"))
    ok(api.profile_open(profile["id"]))
    assert ok(api.ai_status(True))["mode"] == "connected"
    prep = ok(api.ai_prepare("ping", {"language": "en"}))
    fake(mode)
    task = wait_final(api, ok(api.ai_run(prep["proposal_id"]))["task_id"])
    assert task["status"] == "failed"
    return task


# ---------- task errors are codes ----------


def test_ai_task_error_is_the_code_for_bad_output(api, fake):
    assert failed_ai_task(api, fake, "garbage")["error"] == "bad_output"


def test_ai_task_error_is_the_code_for_failed(api, fake):
    assert failed_ai_task(api, fake, "error")["error"] == "failed"


def test_ai_task_error_with_message_stores_only_the_code(api, fake, monkeypatch):
    # an answer that is JSON but misses a field: service raises bad_output with the
    # schema errors as an English message
    monkeypatch.setattr(
        api_module.service.claude_code, "complete", lambda prompt: '{"ok": true}'
    )
    assert failed_ai_task(api, fake, "ok")["error"] == "bad_output"


def test_ai_task_failed_with_message_stores_only_the_code(api, fake, monkeypatch):
    def fail(prompt):
        raise ClaudeError("failed", "[Errno 7] Argument list too long")

    monkeypatch.setattr(api_module.service.claude_code, "complete", fail)
    assert failed_ai_task(api, fake, "ok")["error"] == "failed"


def test_ai_task_unexpected_error_is_internal(api, fake, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("something private went wrong")

    monkeypatch.setattr(api_module.service, "run_connected", boom)
    assert failed_ai_task(api, fake, "ok")["error"] == "internal"


# ---------- diagnostics ----------

SELFCHECK_KEYS = {
    "macos", "arch", "python", "pywebview", "data_dir", "db_ok", "claude", "pdf_export"
}


def write_pdf(path, sizes):
    from pypdf import PdfWriter

    writer = PdfWriter()
    for width, height in sizes:
        writer.add_blank_page(width=width, height=height)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path), "wb") as handle:
        writer.write(handle)
    return path


def lock_free_from_another_thread():
    import threading

    from tailored import db

    seen = []

    def probe():
        got = db.LOCK.acquire(timeout=1)
        if got:
            db.LOCK.release()
        seen.append(got)

    thread = threading.Thread(target=probe)
    thread.start()
    thread.join()
    return seen[0]


@pytest.fixture
def export(monkeypatch):
    """Stand-in for the real export (it needs a window)."""
    state = {"sizes": [(595.28, 841.89)] * 3, "error": None, "lock_free": []}

    def fake_export(html_path, out_path, paper="A4", timeout=30.0):
        state["lock_free"].append(lock_free_from_another_thread())
        if state["error"] is not None:
            raise state["error"]
        return write_pdf(Path(out_path), state["sizes"])

    monkeypatch.setattr(pdf_export, "export_html_file", fake_export)
    return state


def test_selfcheck_returns_the_report_and_writes_it(api, data_dir, export):
    data = ok(api.selfcheck())
    assert set(data) == SELFCHECK_KEYS
    assert data["db_ok"] is True
    assert data["pdf_export"] == {
        "ok": True,
        "pages": 3,
        "page_size": [595.28, 841.89],
        "error": None,
    }
    saved = json.loads((data_dir / "selfcheck.json").read_text(encoding="utf-8"))
    assert saved == data
    assert export["lock_free"] == [True]


def test_export_pdf_proof(api, data_dir, export):
    data = ok(api.export_pdf_proof())
    target = data_dir / "exports-proof" / "three_pages.pdf"
    assert data == {"path": str(target), "pages": 3, "page_size": [595.28, 841.89]}
    assert target.is_file()
    assert export["lock_free"] == [True]


def test_export_pdf_proof_failure(api, export):
    export["error"] = ExportError("timeout")
    e = err(api.export_pdf_proof())
    assert e["code"] == "export_failed"
    assert "print" in e["message"].lower()


def test_export_pdf_proof_unexpected_error(api, export):
    export["error"] = RuntimeError("boom")
    assert err(api.export_pdf_proof())["code"] == "export_failed"


def test_diagnostics_take_no_arguments_from_js(api, export):
    assert err(api.export_pdf_proof("x"))["code"] == "internal"
    assert err(api.selfcheck("x"))["code"] == "internal"


def test_export_failed_is_a_declared_code():
    assert "export_failed" in api_module.ERROR_CODES


@pytest.mark.parametrize(
    "sizes,pages,size_text",
    [
        ([(595.28, 841.89)] * 2, "2 pages", "595.28 x 841.89 pt"),
        ([(612.0, 792.0)] * 3, "3 pages", "612.0 x 792.0 pt"),
    ],
)
def test_export_pdf_proof_wrong_result_is_an_error(api, export, sizes, pages, size_text):
    export["sizes"] = sizes
    e = err(api.export_pdf_proof())
    assert e["code"] == "export_failed"
    assert pages in e["message"]
    assert size_text in e["message"]
    assert "3 pages of 595 x 842 pt" in e["message"]
