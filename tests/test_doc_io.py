from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from sample_content import sample
from tailored import content, db, doc_io, documents, paths, profiles

from tailored.doc_templates import TEMPLATES

SRC = Path(__file__).resolve().parents[1] / "src"


@pytest.fixture
def profile(conn):
    return profiles.create(conn, "Camille Durand Profile")


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "resume.json"
    path.write_text(json.dumps(sample(), ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def photo(tmp_path):
    path = tmp_path / "me.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    return path


def run(argv, capsys):
    code = doc_io.main(argv)
    out = capsys.readouterr()
    return code, out.out, out.err


def only_document(conn, profile_id):
    rows = documents.list_all(conn, profile_id, "resume")
    assert len(rows) == 1
    return documents.get(conn, profile_id, rows[0]["id"])


# ---------- import ----------


def test_import_then_export_gives_equal_content(conn, profile, source, tmp_path, capsys):
    code, out, err = run(["import", "--profile", profile["id"], "--title", "Imported", str(source)], capsys)
    assert (code, err) == (0, "")
    doc = only_document(conn, profile["id"])
    assert doc["title"] == "Imported" and doc["template"] == "classic" and doc["language"] == "en"
    assert doc["id"] in out
    target = tmp_path / "out.json"
    code, _, err = run(["export", "--profile", profile["id"], "--document", doc["id"], str(target)], capsys)
    assert (code, err) == (0, "")
    assert json.loads(target.read_text(encoding="utf-8")) == sample()
    assert target.read_text(encoding="utf-8").endswith("\n")


def test_profile_is_found_by_name_case_insensitively(conn, profile, source, capsys):
    code, _, _ = run(["import", "--profile", "camille DURAND profile", "--title", "T", str(source)], capsys)
    assert code == 0
    assert len(documents.list_all(conn, profile["id"], "resume")) == 1


def test_id_wins_over_a_name_that_looks_like_it(conn, profile, source, capsys):
    decoy = profiles.create(conn, profile["id"])  # a profile whose NAME is the other one's id
    code, _, _ = run(["import", "--profile", profile["id"], "--title", "T", str(source)], capsys)
    assert code == 0
    assert len(documents.list_all(conn, profile["id"], "resume")) == 1
    assert documents.list_all(conn, decoy["id"], "resume") == []


def test_unknown_profile_exits_1(conn, source, capsys):
    code, out, err = run(["import", "--profile", "nobody", "--title", "T", str(source)], capsys)
    assert code == 1 and out == "" and "nobody" in err and "Traceback" not in err


def test_ambiguous_profile_name_exits_1(conn, source, capsys, monkeypatch):
    rows = [{"id": "a", "name": "Same"}, {"id": "b", "name": "SAME"}]
    monkeypatch.setattr(profiles, "list_all", lambda c: rows)
    code, _, err = run(["import", "--profile", "same", "--title", "T", str(source)], capsys)
    assert code == 1 and "more than one" in err.lower()


def test_import_repairs_old_content_and_says_so(conn, profile, tmp_path, capsys):
    old = tmp_path / "old.json"
    old.write_text(json.dumps({"sections": [{"type": "work", "entries": [{"title": "Clerk"}]}]}))
    code, out, err = run(["import", "--profile", profile["id"], "--title", "Old", str(old)], capsys)
    assert code == 0
    assert "repair" in (out + err).lower()
    doc = only_document(conn, profile["id"])
    assert content.validate(doc["content"]) == []
    assert doc["content"]["sections"][0]["type"] == "custom"


@pytest.mark.parametrize(
    "text",
    ["not json", "[]", '"x"', '{"no": "sections"}', "", "[" * 100000],
    ids=["not-json", "list", "string", "no-sections", "empty", "too-deep"],
)
def test_import_of_unusable_file_exits_1_and_creates_nothing(conn, profile, tmp_path, capsys, text):
    bad = tmp_path / "bad.json"
    bad.write_text(text)
    code, out, err = run(["import", "--profile", profile["id"], "--title", "T", str(bad)], capsys)
    assert code == 1 and err and "Traceback" not in err
    assert documents.list_all(conn, profile["id"], "resume") == []


def test_import_missing_file_exits_1(conn, profile, tmp_path, capsys):
    code, _, err = run(["import", "--profile", profile["id"], "--title", "T", str(tmp_path / "x.json")], capsys)
    assert code == 1 and "x.json" in err


def test_import_still_invalid_after_repair_exits_1(conn, profile, source, tmp_path, capsys):
    code, _, err = run(
        ["import", "--profile", profile["id"], "--title", "x" * 121, str(source)], capsys
    )
    assert code == 1 and err
    assert documents.list_all(conn, profile["id"], "resume") == []


def test_import_with_photo_copies_it_and_sets_the_header(conn, profile, source, photo, capsys):
    code, _, err = run(
        ["import", "--profile", profile["id"], "--title", "T", "--photo", str(photo), str(source)],
        capsys,
    )
    assert (code, err) == (0, "")
    doc = only_document(conn, profile["id"])
    name = doc["content"]["header"]["photo"]
    assert name and name.endswith(".png") and "/" not in name
    copied = paths.profile_photos_dir(profile["id"]) / name
    assert copied.read_bytes() == photo.read_bytes()
    assert photo.exists()


def test_import_accepts_a_jpeg_photo(conn, profile, source, tmp_path, capsys):
    jpeg = tmp_path / "me.JPEG"
    jpeg.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 64)
    code, _, err = run(
        ["import", "--profile", profile["id"], "--title", "T", "--photo", str(jpeg), str(source)],
        capsys,
    )
    assert (code, err) == (0, "")
    assert only_document(conn, profile["id"])["content"]["header"]["photo"].endswith(".jpeg")


BAD_PHOTOS = {
    "missing": None,
    "notes.txt": b"hello",
    "me.webp": b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"0" * 32,
    "me.gif": b"GIF89a" + b"0" * 32,
    "text.png": b"hello, not an image",
    "gif-named.jpg": b"GIF89a" + b"0" * 32,
    "big.png": b"\x89PNG\r\n\x1a\n" + b"0" * (2 * 1024 * 1024),
}


@pytest.mark.parametrize("bad", sorted(BAD_PHOTOS))
def test_import_with_bad_photo_exits_1_and_creates_nothing(conn, profile, source, tmp_path, capsys, bad):
    target = tmp_path / bad
    if BAD_PHOTOS[bad] is not None:
        target.write_bytes(BAD_PHOTOS[bad])
    code, _, err = run(
        ["import", "--profile", profile["id"], "--title", "T", "--photo", str(target), str(source)],
        capsys,
    )
    assert code == 1 and err
    assert documents.list_all(conn, profile["id"], "resume") == []
    assert list(paths.profile_photos_dir(profile["id"]).iterdir()) == []
    if bad in ("me.webp", "me.gif", "text.png", "gif-named.jpg", "notes.txt"):
        assert err == "error: The photo must be a PNG or JPEG image\n"
    if bad == "big.png":
        assert err == "error: The photo is larger than 2 MB\n"


def test_failed_import_removes_the_copied_photo(conn, profile, source, photo, capsys):
    code, _, _ = run(
        ["import", "--profile", profile["id"], "--title", "x" * 121, "--photo", str(photo), str(source)],
        capsys,
    )
    assert code == 1
    assert list(paths.profile_photos_dir(profile["id"]).iterdir()) == []


@pytest.mark.parametrize("template", TEMPLATES)
def test_template_option(conn, profile, source, capsys, template):
    code, _, _ = run(
        ["import", "--profile", profile["id"], "--title", "T", "--template", template, str(source)],
        capsys,
    )
    assert code == 0 and only_document(conn, profile["id"])["template"] == template


# ---------- export ----------


def test_export_unknown_document_exits_1(conn, profile, tmp_path, capsys):
    code, _, err = run(
        ["export", "--profile", profile["id"], "--document", "nope", str(tmp_path / "o.json")], capsys
    )
    assert code == 1 and err and not (tmp_path / "o.json").exists()


def test_export_of_another_profiles_document_exits_1(conn, profile, source, tmp_path, capsys):
    other = profiles.create(conn, "Someone else")
    run(["import", "--profile", profile["id"], "--title", "T", str(source)], capsys)
    doc_id = documents.list_all(conn, profile["id"], "resume")[0]["id"]
    code, _, _ = run(
        ["export", "--profile", other["id"], "--document", doc_id, str(tmp_path / "o.json")], capsys
    )
    assert code == 1 and not (tmp_path / "o.json").exists()


def test_export_to_an_unwritable_path_exits_1(conn, profile, source, tmp_path, capsys):
    run(["import", "--profile", profile["id"], "--title", "T", str(source)], capsys)
    doc_id = documents.list_all(conn, profile["id"], "resume")[0]["id"]
    code, _, err = run(
        ["export", "--profile", profile["id"], "--document", doc_id, str(tmp_path / "no" / "dir" / "o.json")],
        capsys,
    )
    assert code == 1 and err


# ---------- arguments and process ----------


@pytest.mark.parametrize("argv", [[], ["frobnicate"], ["import"], ["import", "--profile", "x"]])
def test_bad_arguments_exit_1_with_a_plain_message(data_dir, capsys, argv):
    code, _, err = run(argv, capsys)
    assert code == 1 and err


def test_runs_as_a_module_with_the_data_dir_variable(data_dir, source):
    conn = db.open_db()
    profile = profiles.create(conn, "Subprocess profile")
    conn.close()
    env = dict(os.environ, TAILORED_DATA_DIR=str(data_dir), PYTHONPATH=str(SRC))
    done = subprocess.run(
        [sys.executable, "-m", "tailored.doc_io", "import", "--profile", "subprocess PROFILE",
         "--title", "Via CLI", str(source)],
        env=env, capture_output=True, text=True,
    )
    assert done.returncode == 0, done.stderr
    conn = db.open_db()
    assert [d["title"] for d in documents.list_all(conn, profile["id"], "resume")] == ["Via CLI"]
    conn.close()
    missing = subprocess.run(
        [sys.executable, "-m", "tailored.doc_io", "export", "--profile", "nobody", "--document", "x", "o.json"],
        env=env, capture_output=True, text=True, cwd=str(data_dir),
    )
    assert missing.returncode == 1 and missing.stderr.strip()


def test_an_imported_document_is_recorded_in_the_app_log(conn, profile, source, capsys):
    from tailored import activity

    code, _, err = run(["import", "--profile", profile["id"], "--title", "Imported", str(source)], capsys)
    assert (code, err) == (0, "")
    doc = only_document(conn, profile["id"])
    events = activity.list_events(conn, profile["id"])
    assert [(e["kind"], e["ref_id"], e["data"]) for e in events] == [
        ("document_created", doc["id"], {"title": "Imported"}),
    ]


def test_a_failed_import_records_nothing(conn, profile, tmp_path, capsys):
    from tailored import activity

    bad = tmp_path / "bad.json"
    bad.write_text("not json", encoding="utf-8")
    code, _, _ = run(["import", "--profile", profile["id"], "--title", "X", str(bad)], capsys)
    assert code == 1
    assert activity.list_events(conn, profile["id"]) == []
