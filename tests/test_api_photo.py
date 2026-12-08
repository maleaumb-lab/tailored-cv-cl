"""The editor's photo: choose one (the file window) or drop one, kept in the profile's photos
folder under an app-made name, made smaller with macOS's sips when it is large; shown or
kept off the page (header.photo_visible)."""
from __future__ import annotations

import base64
import os
import re
import struct
import subprocess
import zlib

import pytest

from sample_content import sample
from tailored import api as api_module
from tailored import db, doc_export, documents, paths
from tailored.api import Api

HAS_SIPS = os.path.isfile(doc_export.SIPS)
needs_sips = pytest.mark.skipif(not HAS_SIPS, reason="macOS sips is not here")
APP_NAME = re.compile(r"photo-[0-9a-f]{8}\.(png|jpg)\Z")


def png(width, height, noisy=False):
    """A real PNG of a plain colour (or random noise, which does not compress)."""
    row = (lambda: os.urandom(width * 3)) if noisy else (lambda: bytes((200, 120, 80)) * width)
    raw = b"".join(b"\x00" + row() for _ in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 1)) + chunk(b"IEND", b"")


def converted(source, target, fmt):
    subprocess.run([doc_export.SIPS, "-s", "format", fmt, str(source), "--out", str(target)], check=False, capture_output=True, timeout=60)
    return target.is_file() and target.stat().st_size > 0


def size_of(path):
    out = subprocess.run([doc_export.SIPS, "-g", "pixelWidth", "-g", "pixelHeight", str(path)], capture_output=True, text=True, timeout=60).stdout
    found = dict(re.findall(r"pixel(Width|Height):\s*(\d+)", out))
    return int(found["Width"]), int(found["Height"])


class FakeWindow:
    """Stands in for the pywebview window: records the dialog request, answers with a path."""

    def __init__(self, answer=None):
        self.answer = answer
        self.calls = []
        self.lock_held = []

    def create_file_dialog(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        self.lock_held.append(db.LOCK._is_owned())
        return self.answer


@pytest.fixture
def api(conn, monkeypatch):
    monkeypatch.setattr(api_module, "system_language", lambda: "en")
    monkeypatch.setenv("TAILORED_NO_REVEAL", "1")
    import sys
    import types

    # document_photo_choose imports pywebview for the dialog type; a stand-in, never the real one.
    fake = types.ModuleType("webview")
    fake.FileDialog = types.SimpleNamespace(OPEN=10)
    monkeypatch.setitem(sys.modules, "webview", fake)
    return Api(conn)


def ok(env):
    assert env["ok"] is True, env
    return env["data"]


def err(env):
    assert env["ok"] is False, env
    assert set(env["error"]) >= {"code", "message"}
    return env["error"]


def open_resume(api, conn, name="Camille"):
    profile = ok(api.profile_create(name))
    ok(api.profile_open(profile["id"]))
    doc = documents.create(conn, profile["id"], "resume", "Sample résumé (Camille Durand)", "en", sample())
    return profile["id"], doc["id"]


def photos(profile_id):
    return sorted(p.name for p in paths.profile_photos_dir(profile_id).iterdir())


def choose(api, path):
    window = FakeWindow((str(path),))
    api.attach_window(window)
    return api.document_photo_choose, window


# ---------- the file window ----------


def test_choose_copies_a_small_png_under_an_app_name(api, conn, tmp_path, data_dir):
    pid, doc_id = open_resume(api, conn)
    picked = tmp_path / "My photo.PNG"
    picked.write_bytes(png(40, 30))
    method, window = choose(api, picked)
    got = ok(method(doc_id))
    assert set(got) == {"name", "data_url"}  # never a path
    assert APP_NAME.match(got["name"]) and got["name"].endswith(".png")
    assert got["data_url"].startswith("data:image/png;base64,")
    stored = paths.profile_photos_dir(pid) / got["name"]
    assert stored.read_bytes() == picked.read_bytes()  # small enough: copied as it is
    assert str(data_dir) in str(stored)  # the temp data folder, never the real one
    assert window.lock_held == [False]  # the dialog waits for the user: never under the lock
    args, kwargs = window.calls[0]
    assert kwargs["allow_multiple"] is False
    for ext in ("png", "jpg", "jpeg", "heic"):
        assert "*.%s" % ext in repr(kwargs["file_types"])
    # The document is not changed: the editor names the photo and saves it.
    assert documents.get(conn, pid, doc_id)["content"]["header"]["photo"] is None


@needs_sips
def test_choose_keeps_a_small_jpeg(api, conn, tmp_path):
    pid, doc_id = open_resume(api, conn)
    source = tmp_path / "plain.png"
    source.write_bytes(png(60, 80))
    picked = tmp_path / "face.jpeg"
    assert converted(source, picked, "jpeg")
    method, _ = choose(api, picked)
    got = ok(method(doc_id))
    assert APP_NAME.match(got["name"]) and got["name"].endswith(".jpg")
    assert got["data_url"].startswith("data:image/jpeg;base64,")
    assert (paths.profile_photos_dir(pid) / got["name"]).read_bytes() == picked.read_bytes()


@needs_sips
def test_choose_makes_a_large_photo_a_jpeg_of_at_most_1200_px(api, conn, tmp_path):
    pid, doc_id = open_resume(api, conn)
    picked = tmp_path / "phone.png"
    picked.write_bytes(png(2400, 1600))
    method, _ = choose(api, picked)
    got = ok(method(doc_id))
    assert got["name"].endswith(".jpg") and got["data_url"].startswith("data:image/jpeg;base64,")
    stored = paths.profile_photos_dir(pid) / got["name"]
    assert size_of(stored) == (1200, 800)
    assert stored.stat().st_size <= doc_export.MAX_PHOTO_BYTES
    assert photos(pid) == [got["name"]]  # nothing else left behind


@needs_sips
def test_choose_makes_a_file_over_2_mb_fit(api, conn, tmp_path):
    pid, doc_id = open_resume(api, conn)
    picked = tmp_path / "noisy.png"
    picked.write_bytes(png(1000, 1000, noisy=True))
    assert picked.stat().st_size > doc_export.MAX_PHOTO_BYTES
    method, _ = choose(api, picked)
    got = ok(method(doc_id))
    stored = paths.profile_photos_dir(pid) / got["name"]
    assert got["name"].endswith(".jpg")
    assert stored.stat().st_size <= doc_export.MAX_PHOTO_BYTES
    assert size_of(stored) == (1000, 1000)  # never enlarged


@needs_sips
def test_choose_converts_heic(api, conn, tmp_path):
    pid, doc_id = open_resume(api, conn)
    source = tmp_path / "plain.png"
    source.write_bytes(png(64, 64))
    picked = tmp_path / "IMG_0001.HEIC"
    if not converted(source, picked, "heic"):
        pytest.skip("this Mac's sips cannot write HEIC")
    method, _ = choose(api, picked)
    got = ok(method(doc_id))
    assert got["name"].endswith(".jpg") and got["data_url"].startswith("data:image/jpeg;base64,")


@pytest.mark.parametrize(
    "name, data",
    [
        ("notes.png", b"this is not an image at all"),
        ("broken.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 64),  # a JPEG start, nothing after
        ("empty.png", b""),
        ("letter.pdf", b"%PDF-1.4 nothing"),
    ],
)
def test_choose_refuses_what_is_not_a_readable_image(api, conn, tmp_path, name, data):
    pid, doc_id = open_resume(api, conn)
    picked = tmp_path / name
    picked.write_bytes(data)
    method, _ = choose(api, picked)
    error = err(method(doc_id))
    if HAS_SIPS or not data.startswith(b"\xff\xd8\xff"):
        assert error["code"] == "photo_unreadable"
    assert "/" not in error["message"]  # no path in the message
    assert photos(pid) == []


def test_choose_cancelled_is_not_an_error(api, conn):
    pid, doc_id = open_resume(api, conn)
    for answer in (None, (), [], ""):
        api.attach_window(FakeWindow(answer))
        assert ok(api.document_photo_choose(doc_id)) == {"cancelled": True}
    assert photos(pid) == []


def test_choose_needs_a_profile_a_window_and_one_of_its_resumes(api, conn, tmp_path):
    window = FakeWindow((str(tmp_path / "a.png"),))
    api.attach_window(window)
    assert err(api.document_photo_choose("x"))["code"] == "no_profile"
    pid, doc_id = open_resume(api, conn)
    assert err(api.document_photo_choose("missing"))["code"] == "not_found"
    letter = ok(api.document_create("letter", "Letter", "en"))
    assert err(api.document_photo_choose(letter["id"]))["code"] == "bad_request"
    other = ok(api.profile_create("Other"))
    ok(api.profile_open(other["id"]))
    assert err(api.document_photo_choose(doc_id))["code"] == "not_found"  # another profile's
    assert window.calls == []  # no dialog for any of these
    api.attach_window(None)
    ok(api.profile_open(pid))
    assert err(api.document_photo_choose(doc_id))["code"] == "no_window"


# ---------- a dropped photo ----------


def b64(data):
    return base64.b64encode(data).decode("ascii")


def test_dropped_photo_is_kept_like_a_chosen_one(api, conn):
    pid, doc_id = open_resume(api, conn)
    got = ok(api.document_photo_add_dropped(doc_id, "../../me.png", b64(png(30, 30))))
    assert APP_NAME.match(got["name"]) and got["data_url"].startswith("data:image/png;base64,")
    assert photos(pid) == [got["name"]]


def test_dropped_photo_refusals(api, conn):
    pid, doc_id = open_resume(api, conn)
    assert err(api.document_photo_add_dropped(doc_id, "cv.pdf", b64(b"%PDF")))["code"] == "photo_unreadable"
    assert err(api.document_photo_add_dropped(doc_id, "me.png", "not base64!"))["code"] == "bad_payload"
    assert err(api.document_photo_add_dropped(doc_id, "me.png", ""))["code"] == "empty_file"
    assert err(api.document_photo_add_dropped(doc_id, 4, b64(b"x")))["code"] == "bad_request"
    assert err(api.document_photo_add_dropped(doc_id, "me.png", b64(b"hello")))["code"] == "photo_unreadable"
    assert photos(pid) == []


# ---------- the editor's photo, saved and read back ----------


def test_a_chosen_photo_saved_in_the_document_is_served_and_named_photos_too(api, conn, tmp_path):
    pid, doc_id = open_resume(api, conn)
    picked = tmp_path / "me.png"
    picked.write_bytes(png(20, 20))
    method, _ = choose(api, picked)
    first = ok(method(doc_id))
    second = ok(method(doc_id))
    assert first["name"] != second["name"]
    content = ok(api.document_get(doc_id))["content"]
    content["header"]["photo"] = second["name"]
    content["header"]["photo_visible"] = False
    ok(api.document_save(doc_id, content, "classic", None))
    saved = ok(api.document_get(doc_id))["content"]["header"]
    assert saved["photo"] == second["name"] and saved["photo_visible"] is False  # kept, off the page
    assert ok(api.document_photo(doc_id))["data_url"] == second["data_url"]
    # Undo in the editor may name the other one: served by name, from this profile's folder only.
    assert ok(api.document_photo(doc_id, first["name"]))["data_url"] == first["data_url"]
    assert err(api.document_photo(doc_id, "../secret.png"))["code"] == "bad_photo"
    assert err(api.document_photo(doc_id, "photo-00000000.png"))["code"] == "not_found"


def test_an_older_document_without_photo_visible_opens_unchanged(api, conn):
    pid, doc_id = open_resume(api, conn)
    got = ok(api.document_get(doc_id))
    assert "photo_visible" not in got["content"]["header"]
    assert not got.get("repair_notes")


def test_new_error_code_is_registered():
    assert "photo_unreadable" in api_module.ERROR_CODES
