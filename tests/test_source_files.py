from __future__ import annotations

import hashlib
import os
import zipfile
from pathlib import Path

import pytest

from tailored import db, paths, profiles, source_files
from tailored.source_files import SourceFileError


@pytest.fixture
def profile(conn):
    return profiles.create(conn, "Camille Durand")["id"]


@pytest.fixture
def inbox(tmp_path_factory):
    return tmp_path_factory.mktemp("inbox")


def make(inbox, name, data=b"hello"):
    path = inbox / name
    path.write_bytes(data)
    return path


def make_package(inbox, name="cv.pages", files=None):
    root = inbox / name
    for rel, data in (files or {"Index/Document.iwa": b"abc", "preview.jpg": b"jpg"}).items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return root


def code_of(call):
    with pytest.raises(SourceFileError) as info:
        call()
    return info.value.code


def stored_files(profile_id):
    return sorted(p.name for p in (paths.profile_files_dir(profile_id) / "originals").iterdir())


def test_allowed_types():
    assert source_files.ALLOWED == {".docx", ".pdf", ".pages"}


@pytest.mark.parametrize("name", ["cv.docx", "cv.pdf", "cv.pages", "CV.PDF", "My CV.Docx"])
def test_add_copies_the_file_under_a_name_the_app_builds(conn, profile, inbox, name):
    src = make(inbox, name, b"some bytes")
    row = source_files.add(conn, profile, "resume", src)
    assert row["original_name"] == name
    assert row["kind"] == "resume"
    assert row["extension"] == Path(name).suffix.lower()
    assert row["size"] == len(b"some bytes")
    assert row["duplicate"] is False
    assert "stored_name" not in row
    stored = source_files.path_of(conn, profile, row["id"])
    assert stored.parent == paths.profile_files_dir(profile) / "originals"
    assert stored.name == row["id"] + row["extension"]
    assert stored.read_bytes() == b"some bytes"
    assert src.read_bytes() == b"some bytes"  # the original stays where it was


def test_the_row_records_the_hash(conn, profile, inbox):
    row = source_files.add(conn, profile, "resume", make(inbox, "a.pdf", b"xyz"))
    stored = conn.execute("SELECT sha256 FROM source_files WHERE id = ?", (row["id"],)).fetchone()
    assert stored["sha256"] == hashlib.sha256(b"xyz").hexdigest()


def test_the_original_name_is_trimmed_to_200_characters(conn, profile, inbox):
    long_name = "n" * 240 + ".pdf"  # the longest name a Mac file can have is 255
    row = source_files.add(conn, profile, "resume", make(inbox, long_name))
    assert len(row["original_name"]) == 200
    other = source_files.add(conn, profile, "letter", make(inbox, "b.pdf"), original_name="m" * 400)
    assert len(other["original_name"]) == 200
    # the stored name does not use it
    assert len(source_files.path_of(conn, profile, row["id"]).name) < 60


def test_a_given_original_name_replaces_the_path_name(conn, profile, inbox):
    row = source_files.add(
        conn, profile, "letter", make(inbox, "upload.pdf"), original_name="Lettre\n\x00 Camille.pdf"
    )
    assert row["original_name"] == "Lettre Camille.pdf"


@pytest.mark.parametrize("name", ["cv.doc", "cv.txt", "cv.exe", "cv", "cv.docx.exe", ".pdf"])
def test_other_types_are_refused(conn, profile, inbox, name):
    assert code_of(lambda: source_files.add(conn, profile, "resume", make(inbox, name))) == "bad_type"
    assert stored_files(profile) == []


def test_a_missing_path_is_refused(conn, profile, inbox):
    assert code_of(lambda: source_files.add(conn, profile, "resume", inbox / "nope.pdf")) == "bad_file"


def test_a_folder_that_is_not_a_pages_package_is_refused(conn, profile, inbox):
    folder = inbox / "folder.pdf"
    folder.mkdir()
    assert code_of(lambda: source_files.add(conn, profile, "resume", folder)) == "bad_file"


def test_a_special_file_is_refused(conn, profile, inbox):
    fifo = inbox / "pipe.pdf"
    os.mkfifo(str(fifo))
    assert code_of(lambda: source_files.add(conn, profile, "resume", fifo)) == "bad_file"


def test_an_empty_file_is_refused(conn, profile, inbox):
    assert code_of(lambda: source_files.add(conn, profile, "resume", make(inbox, "e.pdf", b""))) == "empty_file"
    assert stored_files(profile) == []


def test_the_size_limit(conn, profile, inbox, monkeypatch):
    monkeypatch.setattr(source_files, "MAX_BYTES", 100)
    assert source_files.add(conn, profile, "resume", make(inbox, "ok.pdf", b"x" * 100))["size"] == 100
    assert code_of(lambda: source_files.add(conn, profile, "resume", make(inbox, "big.pdf", b"x" * 101))) == "too_big"
    assert len(stored_files(profile)) == 1  # no leftover copy of the refused file


def test_the_limit_is_25_megabytes():
    assert source_files.MAX_BYTES == 25 * 1024 * 1024


def test_an_unknown_kind_is_refused(conn, profile, inbox):
    assert code_of(lambda: source_files.add(conn, profile, "photo", make(inbox, "a.pdf"))) == "bad_request"


def test_an_unknown_profile_is_refused_and_leaves_no_file(conn, profile, inbox):
    assert code_of(lambda: source_files.add(conn, "nobody", "resume", make(inbox, "a.pdf"))) == "not_found"
    folder = paths.data_dir() / "files" / "nobody" / "originals"
    assert not folder.exists() or list(folder.iterdir()) == []


def test_the_same_content_twice_is_one_copy(conn, profile, inbox):
    first = source_files.add(conn, profile, "resume", make(inbox, "a.pdf", b"same"))
    second = source_files.add(conn, profile, "resume", make(inbox, "b.pdf", b"same"))
    assert second["duplicate"] is True
    assert second["id"] == first["id"]
    assert second["original_name"] == "a.pdf"
    assert len(stored_files(profile)) == 1
    assert len(source_files.list_all(conn, profile)) == 1


def test_the_same_content_as_another_kind_is_not_a_duplicate(conn, profile, inbox):
    a = source_files.add(conn, profile, "resume", make(inbox, "a.pdf", b"same"))
    b = source_files.add(conn, profile, "letter", make(inbox, "a.pdf", b"same"))
    assert b["duplicate"] is False and b["id"] != a["id"]


def test_the_same_content_in_another_profile_is_not_a_duplicate(conn, profile, inbox):
    other = profiles.create(conn, "Alex Martin")["id"]
    a = source_files.add(conn, profile, "resume", make(inbox, "a.pdf", b"same"))
    b = source_files.add(conn, other, "resume", make(inbox, "a.pdf", b"same"))
    assert b["duplicate"] is False and b["id"] != a["id"]


# ---------- Pages: a package folder or a zip file ----------


def test_a_pages_zip_file_is_stored_as_is(conn, profile, inbox):
    src = inbox / "cv.pages"
    with zipfile.ZipFile(str(src), "w") as z:
        z.writestr("Index/Document.iwa", "abc")
    row = source_files.add(conn, profile, "resume", src)
    stored = source_files.path_of(conn, profile, row["id"])
    assert stored.read_bytes() == src.read_bytes()
    assert row["extension"] == ".pages"


def test_a_pages_package_is_stored_as_a_zip(conn, profile, inbox):
    package = make_package(inbox)
    row = source_files.add(conn, profile, "resume", package)
    stored = source_files.path_of(conn, profile, row["id"])
    assert stored.is_file() and stored.name == row["id"] + ".pages"
    with zipfile.ZipFile(str(stored)) as z:
        assert sorted(z.namelist()) == ["Index/Document.iwa", "preview.jpg"]
        assert z.read("Index/Document.iwa") == b"abc"
    assert row["size"] == stored.stat().st_size
    assert row["original_name"] == "cv.pages"
    assert stored_files(profile) == [stored.name]  # no temporary file left


def test_the_same_package_twice_is_a_duplicate(conn, profile, inbox):
    package = make_package(inbox)
    first = source_files.add(conn, profile, "resume", package)
    os.utime(str(package / "preview.jpg"), (1, 1))  # a later copy of the same files
    second = source_files.add(conn, profile, "resume", package)
    assert second["duplicate"] is True and second["id"] == first["id"]


def test_a_symlink_in_a_package_is_not_followed(conn, profile, inbox):
    secret = make(inbox, "secret.txt", b"TOP SECRET")
    package = make_package(inbox)
    os.symlink(str(secret), str(package / "link.txt"))
    outside = inbox / "outside"
    outside.mkdir()
    (outside / "inner.txt").write_bytes(b"INNER")
    os.symlink(str(outside), str(package / "linked_dir"))
    row = source_files.add(conn, profile, "resume", package)
    with zipfile.ZipFile(str(source_files.path_of(conn, profile, row["id"]))) as z:
        names = z.namelist()
        assert sorted(names) == ["Index/Document.iwa", "preview.jpg"]
        assert b"TOP SECRET" not in b"".join(z.read(n) for n in names)


def test_an_empty_package_is_refused(conn, profile, inbox):
    package = inbox / "empty.pages"
    package.mkdir()
    assert code_of(lambda: source_files.add(conn, profile, "resume", package)) == "empty_file"
    assert stored_files(profile) == []


def test_a_package_with_only_a_symlink_is_refused(conn, profile, inbox):
    secret = make(inbox, "secret.txt", b"x")
    package = inbox / "p.pages"
    package.mkdir()
    os.symlink(str(secret), str(package / "link.txt"))
    assert code_of(lambda: source_files.add(conn, profile, "resume", package)) == "empty_file"


def test_a_package_over_the_limit_is_refused(conn, profile, inbox, monkeypatch):
    monkeypatch.setattr(source_files, "MAX_BYTES", 100)
    package = make_package(inbox, files={"a.bin": b"x" * 60, "b.bin": b"y" * 60})
    assert code_of(lambda: source_files.add(conn, profile, "resume", package)) == "too_big"
    assert stored_files(profile) == []


# ---------- listing, profile separation, delete ----------


def test_list_all_filters_on_the_profile_and_the_kind(conn, profile, inbox):
    other = profiles.create(conn, "Alex Martin")["id"]
    r1 = source_files.add(conn, profile, "resume", make(inbox, "a.pdf", b"1"))
    r2 = source_files.add(conn, profile, "letter", make(inbox, "b.pdf", b"2"))
    source_files.add(conn, other, "resume", make(inbox, "c.pdf", b"3"))
    assert {r["id"] for r in source_files.list_all(conn, profile)} == {r1["id"], r2["id"]}
    assert [r["id"] for r in source_files.list_all(conn, profile, "letter")] == [r2["id"]]
    assert [r["original_name"] for r in source_files.list_all(conn, other)] == ["c.pdf"]
    assert code_of(lambda: source_files.list_all(conn, profile, "photo")) == "bad_request"


def test_list_all_is_newest_first_and_leaves_out_internal_columns(conn, profile, inbox):
    a = source_files.add(conn, profile, "resume", make(inbox, "a.pdf", b"1"))
    b = source_files.add(conn, profile, "resume", make(inbox, "b.pdf", b"2"))
    rows = source_files.list_all(conn, profile, "resume")
    assert [r["id"] for r in rows] == [b["id"], a["id"]]
    assert set(rows[0]) == {"id", "kind", "original_name", "extension", "size", "created_at"}


def test_another_profile_cannot_reach_a_file(conn, profile, inbox):
    other = profiles.create(conn, "Alex Martin")["id"]
    row = source_files.add(conn, profile, "resume", make(inbox, "a.pdf"))
    assert code_of(lambda: source_files.path_of(conn, other, row["id"])) == "not_found"
    assert code_of(lambda: source_files.delete(conn, other, row["id"])) == "not_found"
    assert len(source_files.list_all(conn, profile)) == 1
    assert source_files.path_of(conn, profile, row["id"]).exists()


def test_delete_removes_the_row_and_the_stored_file(conn, profile, inbox):
    row = source_files.add(conn, profile, "resume", make(inbox, "a.pdf"))
    stored = source_files.path_of(conn, profile, row["id"])
    source_files.delete(conn, profile, row["id"])
    assert source_files.list_all(conn, profile) == []
    assert not stored.exists()
    assert code_of(lambda: source_files.delete(conn, profile, row["id"])) == "not_found"
    # the same content can be added again afterwards
    assert source_files.add(conn, profile, "resume", make(inbox, "a.pdf"))["duplicate"] is False


def test_delete_with_the_stored_file_already_gone(conn, profile, inbox):
    row = source_files.add(conn, profile, "resume", make(inbox, "a.pdf"))
    source_files.path_of(conn, profile, row["id"]).unlink()
    source_files.delete(conn, profile, row["id"])
    assert source_files.list_all(conn, profile) == []


def test_path_of_a_missing_stored_file_is_not_found(conn, profile, inbox):
    row = source_files.add(conn, profile, "resume", make(inbox, "a.pdf"))
    source_files.path_of(conn, profile, row["id"]).unlink()
    assert code_of(lambda: source_files.path_of(conn, profile, row["id"])) == "not_found"
    assert code_of(lambda: source_files.path_of(conn, profile, 12)) == "not_found"


def test_deleting_the_profile_removes_the_rows(conn, profile, inbox):
    source_files.add(conn, profile, "resume", make(inbox, "a.pdf"))
    profiles.delete(conn, profile, "Camille Durand")
    assert conn.execute("SELECT COUNT(*) FROM source_files").fetchone()[0] == 0
    assert not (paths.data_dir() / "files" / profile).exists()


def test_the_copy_runs_outside_the_database_lock(conn, profile, inbox, monkeypatch):
    held = []
    real = source_files._copy_into

    def spy(*args, **kwargs):
        held.append(db.LOCK._is_owned())  # RLock: True only when this thread holds it
        return real(*args, **kwargs)

    monkeypatch.setattr(source_files, "_copy_into", spy)
    source_files.add(conn, profile, "resume", make(inbox, "a.pdf"))
    assert held == [False]
