from __future__ import annotations

import json
from pathlib import Path

import pytest
from pypdf import PdfWriter

from tailored import pdf_export, selfcheck
from tailored.pdf_export import ExportError

FAKE = str(Path(__file__).parent / "ai" / "fake_claude.py")

TOP_KEYS = {"macos", "arch", "python", "pywebview", "data_dir", "db_ok", "claude", "pdf_export"}
PDF_KEYS = {"ok", "pages", "page_size", "error"}


def write_pdf(path, sizes):
    writer = PdfWriter()
    for width, height in sizes:
        writer.add_blank_page(width=width, height=height)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path), "wb") as handle:
        writer.write(handle)
    return path


@pytest.fixture
def fake_claude(monkeypatch):
    monkeypatch.setenv("TAILORED_CLAUDE_BIN", FAKE)
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")


@pytest.fixture
def good_export(monkeypatch):
    """Stand-in for the real export (it needs a window): writes 3 A4 pages."""
    calls = []

    def fake_export(html_path, out_path, paper="A4", timeout=30.0):
        calls.append((Path(html_path), Path(out_path)))
        return write_pdf(Path(out_path), [(595.28, 841.89)] * 3)

    monkeypatch.setattr(pdf_export, "export_html_file", fake_export)
    return calls


def test_run_returns_every_key(data_dir, fake_claude, good_export):
    result = selfcheck.run()
    assert set(result) == TOP_KEYS
    assert result["db_ok"] is True
    assert result["data_dir"] == str(data_dir)
    assert result["claude"]["installed"] is True
    assert result["python"].count(".") == 2
    assert result["pywebview"]
    assert result["arch"]
    assert result["pdf_export"] == {
        "ok": True,
        "pages": 3,
        "page_size": [595.28, 841.89],
        "error": None,
    }
    assert good_export[0][0] == pdf_export.FIXTURE
    assert good_export[0][1] == data_dir / "exports-proof" / "three_pages.pdf"


def test_fixture_has_three_tinted_pages():
    html = pdf_export.FIXTURE.read_text(encoding="utf-8")
    assert html.count("<section") == 3
    assert "page-break-after: always" in html
    assert "-webkit-print-color-adjust: exact" in html
    assert "@page { size: A4; margin: 0; }" in html


def test_export_error_becomes_a_value(data_dir, fake_claude, monkeypatch):
    def fail(*args, **kwargs):
        raise ExportError("timeout")

    monkeypatch.setattr(pdf_export, "export_html_file", fail)
    check = selfcheck.run()["pdf_export"]
    assert set(check) == PDF_KEYS
    assert check["ok"] is False
    assert check["pages"] == 0
    assert check["page_size"] is None
    assert check["error"].startswith("timeout")


def test_wrong_page_count_is_not_ok(data_dir, fake_claude, monkeypatch):
    def one_tall_page(html_path, out_path, paper="A4", timeout=30.0):
        return write_pdf(Path(out_path), [(595.28, 2525.67)])

    monkeypatch.setattr(pdf_export, "export_html_file", one_tall_page)
    check = selfcheck.run()["pdf_export"]
    assert check["ok"] is False
    assert check["pages"] == 1
    assert check["page_size"] == [595.28, 2525.67]
    assert "3" in check["error"]


def test_run_never_raises(data_dir, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(selfcheck.claude_code, "status", boom)
    monkeypatch.setattr(selfcheck.db, "open_db", boom)
    monkeypatch.setattr(selfcheck.platform, "mac_ver", boom)
    monkeypatch.setattr(pdf_export, "export_html_file", boom)
    result = selfcheck.run()
    assert set(result) == TOP_KEYS
    assert result["db_ok"] is False
    assert result["macos"] == ""
    assert "boom" in result["claude"]["error"]
    assert result["pdf_export"]["ok"] is False
    assert "boom" in result["pdf_export"]["error"]


def test_cli_prints_json_and_writes_file(data_dir, fake_claude, good_export, capsys):
    selfcheck.main()
    printed = json.loads(capsys.readouterr().out)
    saved = json.loads((data_dir / "selfcheck.json").read_text(encoding="utf-8"))
    assert printed == saved
    assert set(saved) == TOP_KEYS
    assert saved["db_ok"] is True


def test_measure_and_match(tmp_path):
    good = pdf_export.measure(write_pdf(tmp_path / "a.pdf", [(595.28, 841.89)] * 3))
    assert good["pages"] == 3
    assert good["page_size"] == [595.28, 841.89]
    assert pdf_export.matches_proof(good) is True
    letter = pdf_export.measure(write_pdf(tmp_path / "b.pdf", [(612, 792)] * 3))
    assert pdf_export.matches_proof(letter) is False
    assert pdf_export.matches_proof(letter, "Letter") is True
    two = pdf_export.measure(write_pdf(tmp_path / "c.pdf", [(595, 842)] * 2))
    assert pdf_export.matches_proof(two) is False


def test_export_pdf_without_webview(tmp_path):
    class NoWindow:
        uid = "missing"

    with pytest.raises(ExportError) as info:
        pdf_export.export_pdf(NoWindow(), tmp_path / "x.pdf")
    assert info.value.code == "no_webview"


def test_export_html_file_missing_page(tmp_path):
    with pytest.raises(ExportError) as info:
        pdf_export.export_html_file(tmp_path / "nope.html", tmp_path / "x.pdf")
    assert info.value.code == "print_failed"


def test_unknown_paper(tmp_path):
    with pytest.raises(ValueError):
        pdf_export.export_html_file(pdf_export.FIXTURE, tmp_path / "x.pdf", paper="A3")


def test_command_line_export_without_gui_session(tmp_path, monkeypatch):
    monkeypatch.setattr(pdf_export, "_loop_running", lambda: False)
    monkeypatch.setattr(pdf_export, "gui_session_available", lambda: False)
    with pytest.raises(ExportError) as info:
        pdf_export.export_html_file(pdf_export.FIXTURE, tmp_path / "x.pdf")
    assert info.value.code == "no_webview"
    assert "graphical session" in str(info.value)


def test_command_line_export_off_the_main_thread(tmp_path, monkeypatch):
    import threading

    monkeypatch.setattr(pdf_export, "_loop_running", lambda: False)
    seen = []

    def attempt():
        try:
            pdf_export.export_html_file(pdf_export.FIXTURE, tmp_path / "x.pdf")
        except ExportError as exc:
            seen.append(exc.code)

    thread = threading.Thread(target=attempt)
    thread.start()
    thread.join()
    assert seen == ["no_webview"]
