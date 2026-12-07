"""Résumé photo and PDF export: file names, photo reading, the print-page hand-off, the Api."""
from __future__ import annotations

import base64
import re
import threading
from datetime import datetime
from pathlib import Path

import pytest

from sample_content import sample
from tailored import api as api_module
from tailored import db, doc_export, documents, paths, pdf_export, profiles
from tailored.api import Api

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32


@pytest.fixture
def api(conn, monkeypatch):
    monkeypatch.setattr(api_module, "system_language", lambda: "en")
    monkeypatch.setenv("TAILORED_NO_REVEAL", "1")
    return Api(conn)


def ok(env):
    assert env["ok"] is True, env
    return env["data"]


def err(env):
    assert env["ok"] is False, env
    return env["error"]


def open_profile(api, name="Camille"):
    profile = ok(api.profile_create(name))
    ok(api.profile_open(profile["id"]))
    return profile["id"]


def make_doc(conn, profile_id, title="Sample résumé (Camille Durand)", photo=None, template="modern"):
    content = sample()
    content["header"]["photo"] = photo
    return documents.create(conn, profile_id, "resume", title, "en", content, template=template)


# ---------- file names ----------

@pytest.mark.parametrize(
    "title, expected",
    [
        ("Sample résumé (Camille Durand)", "Sample résumé Camille Durand"),
        ("../../etc/passwd", "etcpasswd"),
        ("a/b\\c:d*?<>|\"e", "abcde"),
        ("Sales_2026 - v2", "Sales_2026 - v2"),
        ("tab\tand\nnewline   spaces", "tab and newline spaces"),
        ("", "resume"),
        ("  ...  ", "resume"),
        ("x" * 100, "x" * 60),
        ("Émoji 🚀 CV", "Émoji CV"),
    ],
)
def test_safe_title(title, expected):
    assert doc_export.safe_title(title) == expected


def test_export_name_has_the_minute():
    when = datetime(2026, 12, 7, 9, 5)
    assert doc_export.export_name("My CV", when) == "My CV-20261207-0905.pdf"


def test_export_path_stays_in_the_exports_folder_and_never_overwrites(data_dir):
    when = datetime(2026, 12, 7, 9, 5)
    first = doc_export.export_path("p1", "../../My CV", when)
    exports = (paths.profile_files_dir("p1") / "exports").resolve()
    assert first.parent == exports and first.name == "My CV-20261207-0905.pdf"
    first.write_bytes(b"%PDF")
    second = doc_export.export_path("p1", "My CV", when)
    assert second.parent == exports and second.name == "My CV-20261207-0905-2.pdf"


# ---------- photo ----------

def put_photo(profile_id, name, data):
    path = paths.profile_photos_dir(profile_id) / name
    path.write_bytes(data)
    return path


@pytest.mark.parametrize("name, data, mime", [("p.png", PNG, "image/png"), ("p.JPG", JPEG, "image/jpeg"), ("p.jpeg", JPEG, "image/jpeg")])
def test_photo_data_url(data_dir, name, data, mime):
    put_photo("p1", name, data)
    url = doc_export.photo_data_url("p1", name)
    assert url == "data:%s;base64,%s" % (mime, base64.b64encode(data).decode("ascii"))


def test_photo_type_comes_from_the_bytes_not_the_name(data_dir):
    put_photo("p1", "p.png", JPEG)
    assert doc_export.photo_data_url("p1", "p.png").startswith("data:image/jpeg;base64,")


@pytest.mark.parametrize(
    "name",
    ["../p.png", "p.gif", "p.webp", "p.png\n", ".p.png", "p", "sub/p.png", "p p.png", "", None, 3, "p.svg"],
)
def test_photo_name_must_match_the_strict_pattern(data_dir, name):
    with pytest.raises(doc_export.PhotoError) as info:
        doc_export.photo_data_url("p1", name)
    assert info.value.code == "bad_photo"


def test_photo_refuses_non_images_big_files_and_missing_files(data_dir):
    put_photo("p1", "fake.png", b"<svg onload=alert(1)>")
    put_photo("p1", "big.png", PNG + b"\x00" * (2 * 1024 * 1024))
    for name, code in (("fake.png", "bad_photo"), ("big.png", "bad_photo"), ("missing.png", "not_found")):
        with pytest.raises(doc_export.PhotoError) as info:
            doc_export.photo_data_url("p1", name)
        assert info.value.code == code, name


def test_photo_refuses_a_link_out_of_the_folder(data_dir, tmp_path):
    outside = tmp_path / "outside.png"
    outside.write_bytes(PNG)
    link = paths.profile_photos_dir("p1") / "link.png"
    link.symlink_to(outside)
    with pytest.raises(doc_export.PhotoError) as info:
        doc_export.photo_data_url("p1", "link.png")
    assert info.value.code == "not_found"


def test_api_document_photo(api, conn):
    pid = open_profile(api)
    put_photo(pid, "photo-1.png", PNG)
    with_photo = make_doc(conn, pid, photo="photo-1.png")
    without = make_doc(conn, pid, photo=None)
    assert ok(api.document_photo(with_photo["id"]))["data_url"].startswith("data:image/png;base64,")
    assert err(api.document_photo(without["id"]))["code"] == "not_found"
    other = open_profile(api, "Other")
    assert other != pid
    assert err(api.document_photo(with_photo["id"]))["code"] == "not_found"


def test_api_photo_and_export_need_a_profile(api):
    assert err(api.document_photo("x"))["code"] == "no_profile"
    assert err(api.document_export_pdf("x"))["code"] == "no_profile"


def test_new_error_code_is_registered():
    assert "bad_photo" in api_module.ERROR_CODES


# ---------- export ----------

def write_pdf(path, pages=2):
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595.28, height=841.89)
    with open(str(path), "wb") as fh:
        writer.write(fh)


def lock_is_free():
    got = {}

    def probe():
        got["free"] = db.LOCK.acquire(timeout=0)
        if got["free"]:
            db.LOCK.release()

    t = threading.Thread(target=probe)
    t.start()
    t.join()
    return got["free"]


@pytest.fixture
def fake_export(monkeypatch):
    calls = []

    def export_page(html_path, out_path, query="", js_api=None, wait_ready=False, **kw):
        calls.append(
            {"html_path": Path(html_path), "out_path": Path(out_path), "query": query,
             "js_api": js_api, "wait_ready": wait_ready, "lock_free": lock_is_free()}
        )
        write_pdf(out_path)
        return Path(out_path)

    monkeypatch.setattr(pdf_export, "export_page", export_page)
    return calls


def test_export_writes_into_the_profile_exports_folder(api, conn, fake_export):
    pid = open_profile(api)
    doc = make_doc(conn, pid, title="Sample résumé (Camille Durand)")
    data = ok(api.document_export_pdf(doc["id"]))
    path = Path(data["path"])
    assert data["pages"] == 2
    assert path.parent == (paths.profile_files_dir(pid) / "exports").resolve()
    assert re.fullmatch(r"Sample résumé Camille Durand-\d{8}-\d{4}\.pdf", path.name)
    assert path.is_file()
    call = fake_export[0]
    assert call["html_path"] == doc_export.PRINT_PAGE and call["html_path"].name == "print.html"
    assert call["query"] == "?doc=%s&template=modern#desktop" % doc["id"]
    assert call["js_api"] is api and call["wait_ready"] is True
    assert call["lock_free"], "the export must not hold db.LOCK"


def test_export_of_another_profiles_document_is_not_found(api, conn, fake_export):
    pid = open_profile(api)
    doc = make_doc(conn, pid)
    open_profile(api, "Other")
    assert err(api.document_export_pdf(doc["id"]))["code"] == "not_found"
    assert fake_export == []


def test_export_failure_is_a_plain_export_failed(api, conn, monkeypatch):
    pid = open_profile(api)
    doc = make_doc(conn, pid)

    def boom(*a, **kw):
        raise pdf_export.ExportError("timeout", "The page to export did not load in time.")

    monkeypatch.setattr(pdf_export, "export_page", boom)
    error = err(api.document_export_pdf(doc["id"]))
    assert error["code"] == "export_failed"
    assert "did not load in time" in error["message"]


def test_export_reveals_the_file_unless_told_not_to(api, conn, fake_export, monkeypatch):
    pid = open_profile(api)
    doc = make_doc(conn, pid)
    seen = []
    monkeypatch.setattr(doc_export, "_run_reveal", lambda argv: seen.append(argv))
    ok(api.document_export_pdf(doc["id"]))
    assert seen == []
    monkeypatch.delenv("TAILORED_NO_REVEAL")
    path = ok(api.document_export_pdf(doc["id"]))["path"]
    assert seen == [["open", "-R", path]]


def test_reveal_failure_does_not_fail_the_export(api, conn, fake_export, monkeypatch):
    pid = open_profile(api)
    doc = make_doc(conn, pid)
    monkeypatch.delenv("TAILORED_NO_REVEAL")

    def broken(argv):
        raise OSError("no open")

    monkeypatch.setattr(doc_export, "_run_reveal", broken)
    assert ok(api.document_export_pdf(doc["id"]))["pages"] == 2


# ---------- the print page hand-off (pdf_export) ----------

class FakeWindow:
    def __init__(self, answers):
        self.answers = list(answers)
        self.destroyed = False
        self.events = type("E", (), {"loaded": threading.Event()})()
        self.events.loaded.set()

    def evaluate_js(self, script):
        assert "__tailoredPrintReady" in script
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    def destroy(self):
        self.destroyed = True


def test_wait_until_ready_returns_when_the_page_says_so():
    pdf_export.wait_until_ready(FakeWindow(["", None, "ready"]), timeout=2, poll=0.01)


def test_wait_until_ready_reports_the_page_error():
    with pytest.raises(pdf_export.ExportError) as info:
        pdf_export.wait_until_ready(FakeWindow(["error:not_found"]), timeout=2, poll=0.01)
    assert info.value.code == "print_failed" and "not_found" in str(info.value)


def test_wait_until_ready_times_out():
    with pytest.raises(pdf_export.ExportError) as info:
        pdf_export.wait_until_ready(FakeWindow([""]), timeout=0.05, poll=0.01)
    assert info.value.code == "timeout"


def test_export_page_opens_a_hidden_window_with_the_bridge(monkeypatch, tmp_path):
    import webview

    created = {}
    window = FakeWindow(["ready"])

    def create_window(title, url, **kw):
        created.update(kw, url=url)
        return window

    def fake_export_pdf(win, out_path, paper, timeout):
        write_pdf(out_path, 1)
        return Path(out_path)

    monkeypatch.setattr(pdf_export, "_loop_running", lambda: True)
    monkeypatch.setattr(webview, "create_window", create_window)
    monkeypatch.setattr(pdf_export, "_export_pdf", fake_export_pdf)
    marker = object()
    out = pdf_export.export_page(
        doc_export.PRINT_PAGE, tmp_path / "x.pdf", query="?doc=d1#desktop", js_api=marker, wait_ready=True
    )
    assert out == tmp_path / "x.pdf" and out.is_file()
    assert created["url"] == str(doc_export.PRINT_PAGE) + "?doc=d1#desktop"
    assert created["hidden"] is True and created["js_api"] is marker
    assert window.destroyed
    assert not pdf_export._EXPORT_LOCK.locked()
