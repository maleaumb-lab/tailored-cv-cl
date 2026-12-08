"""Résumé photo and PDF export: file names, photo reading, the print-page hand-off, the Api."""
from __future__ import annotations

import base64
import os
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
    first = doc_export.reserve_export_path("p1", "../../My CV", when)
    exports = (paths.profile_files_dir("p1") / "exports").resolve()
    assert first.parent == exports and first.name == "My CV-20261207-0905.pdf"
    first.write_bytes(b"%PDF")
    second = doc_export.reserve_export_path("p1", "My CV", when)
    assert second.parent == exports and second.name == "My CV-20261207-0905-2.pdf"
    assert first.read_bytes() == b"%PDF"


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
             "js_api": js_api, "wait_ready": wait_ready, "lock_free": lock_is_free(), "paper": kw.get("paper")}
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


def test_export_passes_letter_paper_to_the_print_page_and_native_writer(api, conn, fake_export):
    pid = open_profile(api)
    doc = make_doc(conn, pid)
    assert err(api.document_export_pdf(doc["id"], "unknown"))["code"] == "bad_request"
    assert fake_export == []
    ok(api.document_export_pdf(doc["id"], "Letter"))
    assert fake_export[0]["query"] == "?doc=%s&template=modern&paper=Letter#desktop" % doc["id"]
    assert fake_export[0]["paper"] == "Letter"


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


def test_unexpected_export_error_gives_a_fixed_message_and_logs_the_detail(api, conn, monkeypatch, caplog):
    pid = open_profile(api)
    doc = make_doc(conn, pid)

    def boom(*a, **kw):
        raise OSError("[Errno 13] Permission denied: '/Users/someone/Library/x.pdf'")

    monkeypatch.setattr(pdf_export, "export_page", boom)
    with caplog.at_level("ERROR"):
        error = err(api.document_export_pdf(doc["id"]))
    assert error == {"code": "export_failed", "message": "The PDF could not be made."}
    assert "Permission denied" in caplog.text


class FixedNow(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 7, 9, 5)


def exports_in(pid):
    folder = paths.profile_files_dir(pid) / "exports"
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def run_in_thread(fn):
    box = {}
    t = threading.Thread(target=lambda: box.update(result=fn()))
    t.start()
    return t, box


@pytest.fixture
def same_minute(monkeypatch):
    monkeypatch.setattr(api_module, "datetime", FixedNow)


def test_two_exports_in_the_same_minute_get_two_files_that_both_survive(api, conn, monkeypatch, same_minute):
    pid = open_profile(api)
    doc_a = make_doc(conn, pid, title="My CV")
    doc_b = make_doc(conn, pid, title="My CV")
    a_started = threading.Event()
    b_done = threading.Event()

    def export_page(html_path, out_path, query="", **kw):
        if doc_a["id"] in query:
            a_started.set()
            assert b_done.wait(5), "the second export did not finish"
            write_pdf(out_path, 1)  # A finishes last
        else:
            write_pdf(out_path, 3)
        return Path(out_path)

    monkeypatch.setattr(pdf_export, "export_page", export_page)
    thread, box = run_in_thread(lambda: api.document_export_pdf(doc_a["id"]))
    try:
        assert a_started.wait(5)  # A is printing: its file is not written yet
        second = ok(api.document_export_pdf(doc_b["id"]))
    finally:
        b_done.set()
        thread.join(5)
    first = ok(box["result"])
    assert first["path"] != second["path"]
    assert Path(first["path"]).name == "My CV-20261207-0905.pdf"
    assert Path(second["path"]).name == "My CV-20261207-0905-2.pdf"
    assert pdf_export.measure(first["path"])["pages"] == 1
    assert pdf_export.measure(second["path"])["pages"] == 3
    assert exports_in(pid) == ["My CV-20261207-0905-2.pdf", "My CV-20261207-0905.pdf"]


def test_a_failing_export_never_deletes_another_exports_file(api, conn, monkeypatch, same_minute):
    pid = open_profile(api)
    doc_a = make_doc(conn, pid, title="My CV")
    doc_b = make_doc(conn, pid, title="My CV")
    a_started = threading.Event()
    a_may_finish = threading.Event()
    b_started = threading.Event()
    b_may_fail = threading.Event()

    def export_page(html_path, out_path, query="", **kw):
        if doc_a["id"] in query:
            a_started.set()
            assert a_may_finish.wait(5)
            write_pdf(out_path, 2)
            return Path(out_path)
        b_started.set()
        assert b_may_fail.wait(5)
        Path(out_path).write_bytes(b"%PDF half")
        raise pdf_export.ExportError("timeout")

    monkeypatch.setattr(pdf_export, "export_page", export_page)
    thread_a, box_a = run_in_thread(lambda: api.document_export_pdf(doc_a["id"]))
    assert a_started.wait(5)  # B starts while A is still printing
    thread_b, box_b = run_in_thread(lambda: api.document_export_pdf(doc_b["id"]))
    try:
        assert b_started.wait(5)
        a_may_finish.set()
        thread_a.join(5)
        b_may_fail.set()
        thread_b.join(5)
    finally:
        a_may_finish.set()
        b_may_fail.set()
    first = ok(box_a["result"])
    assert err(box_b["result"])["code"] == "export_failed"
    assert pdf_export.measure(first["path"])["pages"] == 2
    assert exports_in(pid) == [Path(first["path"]).name], "no placeholder or half file left"


def test_a_failed_export_leaves_no_placeholder(api, conn, monkeypatch):
    pid = open_profile(api)
    doc = make_doc(conn, pid)

    def boom(html_path, out_path, **kw):
        Path(out_path).write_bytes(b"%PDF half")
        raise pdf_export.ExportError("timeout")

    monkeypatch.setattr(pdf_export, "export_page", boom)
    err(api.document_export_pdf(doc["id"]))
    assert exports_in(pid) == []


def test_reserve_export_path_creates_the_file_and_skips_taken_names(data_dir):
    when = datetime(2026, 12, 7, 9, 5)
    first = doc_export.reserve_export_path("p1", "My CV", when)
    second = doc_export.reserve_export_path("p1", "My CV", when)
    assert first.name == "My CV-20261207-0905.pdf" and first.is_file()
    assert second.name == "My CV-20261207-0905-2.pdf" and second.is_file()
    assert first.read_bytes() == b"" and second.read_bytes() == b""


@pytest.mark.parametrize("predicted, warned", [(3, True), (2, False), (None, False)])
def test_export_warns_when_the_printed_pages_differ_from_the_prediction(api, conn, monkeypatch, caplog, predicted, warned):
    pid = open_profile(api)
    doc = make_doc(conn, pid)

    def export_page(html_path, out_path, report=None, **kw):
        if report is not None and predicted is not None:
            report["predicted_pages"] = predicted
        write_pdf(out_path, 2)
        return Path(out_path)

    monkeypatch.setattr(pdf_export, "export_page", export_page)
    with caplog.at_level("WARNING", logger="tailored.api"):
        assert ok(api.document_export_pdf(doc["id"]))["pages"] == 2  # never fails the export
    warnings = [r for r in caplog.records if r.levelname == "WARNING" and r.name == "tailored.api"]
    assert bool(warnings) is warned
    if warned:
        assert "predicted 3" in warnings[0].getMessage() and "printed 2" in warnings[0].getMessage()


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
    def __init__(self, answers, print_pages=None):
        self.answers = list(answers)
        self.print_pages = print_pages
        self.destroyed = False
        self.events = type("E", (), {"loaded": threading.Event()})()
        self.events.loaded.set()

    def evaluate_js(self, script):
        if script == pdf_export.PRINT_PAGES_SCRIPT:
            return self.print_pages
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


@pytest.mark.parametrize("answer, expected", [(2, 2), (None, None), ("2", None), (True, None), (0, None)])
def test_export_page_reports_the_pages_the_print_page_predicted(monkeypatch, tmp_path, answer, expected):
    import webview

    window = FakeWindow(["ready"], print_pages=answer)
    monkeypatch.setattr(pdf_export, "_loop_running", lambda: True)
    monkeypatch.setattr(webview, "create_window", lambda title, url, **kw: window)
    monkeypatch.setattr(pdf_export, "_export_pdf", lambda win, out, paper, timeout: (write_pdf(out, 1), Path(out))[1])
    report = {}
    pdf_export.export_page(doc_export.PRINT_PAGE, tmp_path / "x.pdf", wait_ready=True, report=report)
    assert report == {"predicted_pages": expected}


def test_export_page_keeps_an_unexpected_error_detail_out_of_the_message(monkeypatch, tmp_path, caplog):
    import webview

    window = FakeWindow(["ready"])

    def broken_export_pdf(win, out_path, paper, timeout):
        raise RuntimeError("cannot write /Users/someone/secret/x.pdf")

    monkeypatch.setattr(pdf_export, "_loop_running", lambda: True)
    monkeypatch.setattr(webview, "create_window", lambda title, url, **kw: window)
    monkeypatch.setattr(pdf_export, "_export_pdf", broken_export_pdf)
    with caplog.at_level("ERROR"), pytest.raises(pdf_export.ExportError) as info:
        pdf_export.export_page(doc_export.PRINT_PAGE, tmp_path / "x.pdf", wait_ready=True)
    assert info.value.code == "print_failed"
    assert "/Users/" not in str(info.value)
    assert "secret" in caplog.text
    assert window.destroyed and not pdf_export._EXPORT_LOCK.locked()


# ---------- integration: the export is recorded for Your Data ----------

def test_a_successful_export_is_recorded_in_the_activity_log(api, conn, fake_export):
    from tailored import activity

    pid = open_profile(api)
    doc = make_doc(conn, pid)
    path = ok(api.document_export_pdf(doc["id"]))["path"]
    exports = activity.list_events(conn, pid, "document_exported")
    assert len(exports) == 1
    assert exports[0]["ref_id"] == doc["id"]
    assert exports[0]["data"] == {"path": path, "file": Path(path).name}
    production = activity.production(conn, pid)
    assert [e["file"] for e in production[0]["exports"]] == [Path(path).name]


def test_a_failed_export_records_nothing(api, conn, monkeypatch):
    from tailored import activity

    pid = open_profile(api)
    doc = make_doc(conn, pid)

    def boom(*a, **kw):
        raise pdf_export.ExportError("timeout", "The page to export did not load in time.")

    monkeypatch.setattr(pdf_export, "export_page", boom)
    err(api.document_export_pdf(doc["id"]))
    assert activity.list_events(conn, pid, "document_exported") == []


def test_recording_the_export_never_fails_it(api, conn, fake_export, monkeypatch, caplog):
    from tailored import activity

    pid = open_profile(api)
    doc = make_doc(conn, pid)

    def broken(*a, **kw):
        raise RuntimeError("events table missing")

    monkeypatch.setattr(activity, "log_export", broken)
    data = ok(api.document_export_pdf(doc["id"]))
    assert data["pages"] == 2 and Path(data["path"]).is_file()
    assert "events table missing" in caplog.text


def test_the_export_is_recorded_under_the_db_lock(api, conn, fake_export, monkeypatch):
    from tailored import activity

    pid = open_profile(api)
    doc = make_doc(conn, pid)
    seen = []
    real = activity.log_export
    monkeypatch.setattr(activity, "log_export", lambda *a: (seen.append(not lock_is_free()), real(*a)))
    ok(api.document_export_pdf(doc["id"]))
    assert seen == [True]


# ---------- integration: what a killed export left behind is swept away ----------

def _age(path, seconds):
    old = path.lstat().st_mtime - seconds
    os.utime(str(path), (old, old), follow_symlinks=False)


def test_sweep_removes_old_staging_folders_and_empty_placeholders_only(data_dir, tmp_path):
    folder = paths.profile_files_dir("p1") / "exports"
    folder.mkdir(parents=True, exist_ok=True)
    stale_dir = folder / ".export-abc123"
    stale_dir.mkdir()
    (stale_dir / "export.pdf").write_bytes(b"%PDF half")
    _age(stale_dir / "export.pdf", 3600)
    _age(stale_dir, 3600)
    stale_placeholder = folder / "My CV-20261207-0905.pdf"
    stale_placeholder.write_bytes(b"")
    _age(stale_placeholder, 3600)
    fresh_dir = folder / ".export-fresh"  # an export running now
    fresh_dir.mkdir()
    fresh_placeholder = folder / "My CV-20261208-1200.pdf"
    fresh_placeholder.write_bytes(b"")
    real_pdf = folder / "Kept CV-20261201-0900.pdf"
    real_pdf.write_bytes(b"%PDF-1.4 a real export")
    _age(real_pdf, 3600)
    other_empty = folder / "notes.txt"  # not ours: never touched
    other_empty.write_bytes(b"")
    _age(other_empty, 3600)
    other_hidden = folder / ".exporter"
    other_hidden.mkdir()
    _age(other_hidden, 3600)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.pdf").write_bytes(b"")
    link_dir = folder / ".export-link"  # a symlink is never followed nor removed
    link_dir.symlink_to(outside, target_is_directory=True)
    link_pdf = folder / "Link-20261201-0900.pdf"
    link_pdf.symlink_to(outside / "keep.pdf")
    for link in (link_dir, link_pdf):
        _age(link, 3600)

    removed = doc_export.sweep_stale_exports("p1")

    assert removed == 2
    assert not stale_dir.exists() and not stale_placeholder.exists()
    for kept in (fresh_dir, fresh_placeholder, real_pdf, other_empty, other_hidden):
        assert kept.exists(), kept
    assert link_dir.is_symlink() and link_pdf.is_symlink()
    assert (outside / "keep.pdf").exists()


def test_sweep_never_follows_a_symlinked_exports_folder(data_dir, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    victim = elsewhere / ".export-victim"
    victim.mkdir()
    _age(victim, 3600)
    profile_dir = paths.data_dir() / "files" / "p1"
    profile_dir.mkdir(parents=True)
    (profile_dir / "exports").symlink_to(elsewhere, target_is_directory=True)
    assert doc_export.sweep_stale_exports("p1") == 0
    assert victim.exists()


def test_sweep_without_an_exports_folder_does_nothing(data_dir):
    assert doc_export.sweep_stale_exports("nobody") == 0
    assert not (paths.data_dir() / "files" / "nobody").exists()


def test_each_export_sweeps_first_and_a_sweep_failure_never_fails_it(api, conn, fake_export, monkeypatch):
    pid = open_profile(api)
    doc = make_doc(conn, pid)
    folder = paths.profile_files_dir(pid) / "exports"
    folder.mkdir(parents=True, exist_ok=True)
    left = folder / ".export-left"
    left.mkdir()
    _age(left, 3600)
    ok(api.document_export_pdf(doc["id"]))
    assert not left.exists()

    def broken(profile_id):
        raise OSError("disk gone")

    monkeypatch.setattr(doc_export, "sweep_stale_exports", broken)
    assert ok(api.document_export_pdf(doc["id"]))["pages"] == 2
