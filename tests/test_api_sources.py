from __future__ import annotations

import base64
from pathlib import Path

import pytest

from tailored import api as api_module
from tailored import db, paths, source_files
from tailored.api import Api

NEW_CODES = ("bad_type", "bad_file", "too_big", "empty_file", "cancelled")


class FakeWindow:
    """Stands in for the pywebview window: records the dialog request, answers with a path."""

    def __init__(self, answer=None, boom=False):
        self.answer = answer
        self.boom = boom
        self.calls = []
        self.lock_held = []

    def create_file_dialog(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        self.lock_held.append(db.LOCK._is_owned())
        if self.boom:
            raise RuntimeError("no dialog")
        return self.answer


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
    assert set(env["error"]) >= {"code", "message"}
    return env["error"]


def open_new(api, name="Camille"):
    profile = ok(api.profile_create(name))
    ok(api.profile_open(profile["id"]))
    return profile


def b64(data):
    return base64.b64encode(data).decode("ascii")


def test_new_error_codes_are_registered():
    for code in NEW_CODES:
        assert code in api_module.ERROR_CODES


def test_every_method_needs_an_open_profile(api, tmp_path):
    window = FakeWindow((str(tmp_path / "a.pdf"),))
    api.attach_window(window)
    calls = [
        lambda: api.source_choose("resume"),
        lambda: api.source_add_dropped("resume", "a.pdf", b64(b"x")),
        lambda: api.source_list(),
        lambda: api.source_delete("x"),
        lambda: api.source_reveal("x"),
    ]
    for call in calls:
        assert err(call())["code"] == "no_profile"
    assert window.calls == []  # no dialog was opened for nobody


# ---------- source_choose ----------


def test_choose_adds_the_picked_file(api, tmp_path):
    open_new(api)
    picked = tmp_path / "My CV.pdf"
    picked.write_bytes(b"pdf bytes")
    window = FakeWindow((str(picked),))
    api.attach_window(window)
    row = ok(api.source_choose("resume"))
    assert row["original_name"] == "My CV.pdf" and row["kind"] == "resume" and row["duplicate"] is False
    assert [r["id"] for r in ok(api.source_list())] == [row["id"]]
    call_args, call_kwargs = window.calls[0]
    assert call_kwargs["allow_multiple"] is False
    flat = repr((call_args, call_kwargs))
    for ext in ("docx", "pdf", "pages"):
        assert "*.%s" % ext in flat


def test_choose_cancelled(api):
    open_new(api)
    api.attach_window(FakeWindow(None))
    assert err(api.source_choose("resume"))["code"] == "cancelled"
    api.attach_window(FakeWindow(()))
    assert err(api.source_choose("resume"))["code"] == "cancelled"
    assert ok(api.source_list()) == []


def test_choose_refuses_what_the_dialog_should_not_have_let_through(api, tmp_path):
    open_new(api)
    bad = tmp_path / "notes.txt"
    bad.write_bytes(b"x")
    api.attach_window(FakeWindow((str(bad),)))
    assert err(api.source_choose("resume"))["code"] == "bad_type"


def test_choose_without_a_window_or_with_a_broken_dialog(api):
    open_new(api)
    assert err(api.source_choose("resume"))["code"] == "bad_request"
    api.attach_window(FakeWindow(boom=True))
    assert err(api.source_choose("resume"))["code"] == "internal"


def test_choose_rejects_a_bad_kind_before_opening_the_dialog(api):
    open_new(api)
    window = FakeWindow(("/x.pdf",))
    api.attach_window(window)
    assert err(api.source_choose("photo"))["code"] == "bad_request"
    assert err(api.source_choose(None))["code"] == "bad_request"
    assert window.calls == []


def test_the_dialog_runs_without_the_database_lock(api):
    open_new(api)
    window = FakeWindow(None)
    api.attach_window(window)
    api.source_choose("letter")
    assert window.lock_held == [False]


# ---------- source_add_dropped ----------


def test_dropped_file_is_added(api):
    open_new(api)
    row = ok(api.source_add_dropped("letter", "Lettre.docx", b64(b"docx bytes")))
    assert row["original_name"] == "Lettre.docx" and row["kind"] == "letter" and row["size"] == 10
    stored = source_files.path_of(api._conn, api._active_id, row["id"])
    assert stored.read_bytes() == b"docx bytes"
    assert [r["id"] for r in ok(api.source_list())] == [row["id"]]


def test_dropped_twice_is_a_duplicate(api):
    open_new(api)
    first = ok(api.source_add_dropped("resume", "a.pdf", b64(b"same")))
    second = ok(api.source_add_dropped("resume", "b.pdf", b64(b"same")))
    assert second["duplicate"] is True and second["id"] == first["id"]


def test_dropped_name_with_a_folder_part_keeps_only_the_file_name(api):
    open_new(api)
    row = ok(api.source_add_dropped("resume", "../../etc/evil.pdf", b64(b"x")))
    assert row["original_name"] == "evil.pdf"
    stored = source_files.path_of(api._conn, api._active_id, row["id"])
    assert stored.parent == paths.profile_files_dir(api._active_id) / "originals"


def test_dropped_oversized(api, monkeypatch):
    open_new(api)
    monkeypatch.setattr(source_files, "MAX_BYTES", 100)
    assert err(api.source_add_dropped("resume", "a.pdf", b64(b"x" * 101)))["code"] == "too_big"
    # refused from its length alone, before decoding
    assert err(api.source_add_dropped("resume", "a.pdf", "A" * 10000))["code"] == "too_big"
    assert ok(api.source_list()) == []


def test_dropped_garbage_base64(api):
    open_new(api)
    for junk in ("not base64 !!!", "abc", "====", 12, None):
        assert err(api.source_add_dropped("resume", "a.pdf", junk))["code"] == "bad_payload", junk
    assert ok(api.source_list()) == []


def test_dropped_empty_and_bad_type_and_bad_arguments(api):
    open_new(api)
    assert err(api.source_add_dropped("resume", "a.pdf", ""))["code"] == "empty_file"
    assert err(api.source_add_dropped("resume", "a.txt", b64(b"x")))["code"] == "bad_type"
    assert err(api.source_add_dropped("resume", "noext", b64(b"x")))["code"] == "bad_type"
    assert err(api.source_add_dropped("resume", 5, b64(b"x")))["code"] == "bad_request"
    assert err(api.source_add_dropped("photo", "a.pdf", b64(b"x")))["code"] == "bad_request"


def test_dropped_leaves_no_temporary_file_behind(api, monkeypatch):
    import tempfile

    open_new(api)
    seen = []
    real = tempfile.TemporaryDirectory

    def spy(*a, **k):
        folder = real(*a, **k)
        seen.append(Path(folder.name))
        return folder

    monkeypatch.setattr(api_module.tempfile, "TemporaryDirectory", spy)
    ok(api.source_add_dropped("resume", "a.pdf", b64(b"x")))
    err(api.source_add_dropped("resume", "b.pdf", "!!"))
    assert seen and not any(p.exists() for p in seen)


# ---------- list, delete, reveal ----------


def test_list_is_for_the_active_profile_only(api):
    open_new(api, "Camille")
    ok(api.source_add_dropped("resume", "a.pdf", b64(b"1")))
    other = ok(api.profile_create("Alex"))
    ok(api.profile_open(other["id"]))
    assert ok(api.source_list()) == []
    ok(api.source_add_dropped("resume", "b.pdf", b64(b"2")))
    assert [r["original_name"] for r in ok(api.source_list())] == ["b.pdf"]


def test_delete(api):
    open_new(api)
    row = ok(api.source_add_dropped("resume", "a.pdf", b64(b"1")))
    assert err(api.source_delete(None))["code"] == "not_found"
    ok(api.source_delete(row["id"]))
    assert ok(api.source_list()) == []
    assert err(api.source_delete(row["id"]))["code"] == "not_found"


def test_another_profile_cannot_delete_or_reveal(api):
    open_new(api, "Camille")
    row = ok(api.source_add_dropped("resume", "a.pdf", b64(b"1")))
    other = ok(api.profile_create("Alex"))
    ok(api.profile_open(other["id"]))
    assert err(api.source_delete(row["id"]))["code"] == "not_found"
    assert err(api.source_reveal(row["id"]))["code"] == "not_found"


def test_reveal_is_skipped_with_the_env_flag(api, monkeypatch):
    open_new(api)
    row = ok(api.source_add_dropped("resume", "a.pdf", b64(b"1")))
    calls = []
    monkeypatch.setattr(api_module.subprocess, "run", lambda *a, **k: calls.append(a))
    ok(api.source_reveal(row["id"]))
    assert calls == []


def test_reveal_runs_open_dash_r(api, monkeypatch):
    open_new(api)
    row = ok(api.source_add_dropped("resume", "a.pdf", b64(b"1")))
    monkeypatch.delenv("TAILORED_NO_REVEAL")
    calls = []
    monkeypatch.setattr(api_module.subprocess, "run", lambda *a, **k: calls.append(a[0]))
    ok(api.source_reveal(row["id"]))
    stored = source_files.path_of(api._conn, api._active_id, row["id"])
    assert calls == [["open", "-R", str(stored)]]


def test_reveal_failure_is_not_an_error(api, monkeypatch):
    open_new(api)
    row = ok(api.source_add_dropped("resume", "a.pdf", b64(b"1")))
    monkeypatch.delenv("TAILORED_NO_REVEAL")

    def boom(*a, **k):
        raise OSError("no open")

    monkeypatch.setattr(api_module.subprocess, "run", boom)
    ok(api.source_reveal(row["id"]))


# ---------- the App log (Your Data) records the files brought in and removed ----------

def _source_events(api):
    from tailored import activity

    return [
        (e["kind"], e["ref_id"], e["data"])
        for e in reversed(activity.list_events(api._conn, api._active_id))
        if e["kind"].startswith("source_")
    ]


def test_adding_and_removing_files_is_recorded(api, tmp_path):
    open_new(api)
    dropped = ok(api.source_add_dropped("resume", "My CV.docx", b64(b"docx bytes")))
    picked = tmp_path / "Lettre.pdf"
    picked.write_bytes(b"pdf bytes")
    api.attach_window(FakeWindow((str(picked),)))
    chosen = ok(api.source_choose("letter"))
    ok(api.source_add_dropped("resume", "Copy.docx", b64(b"docx bytes")))  # a duplicate: nothing new
    ok(api.source_delete(dropped["id"]))
    assert _source_events(api) == [
        ("source_added", dropped["id"], {"file": "My CV.docx", "kind": "resume"}),
        ("source_added", chosen["id"], {"file": "Lettre.pdf", "kind": "letter"}),
        ("source_deleted", dropped["id"], {"file": "My CV.docx", "kind": "resume"}),
    ]


def test_a_refused_file_records_nothing(api):
    open_new(api)
    err(api.source_add_dropped("resume", "x.exe", b64(b"MZ")))
    err(api.source_add_dropped("resume", "a.pdf", b64(b"")))
    err(api.source_delete("nope"))
    assert _source_events(api) == []
