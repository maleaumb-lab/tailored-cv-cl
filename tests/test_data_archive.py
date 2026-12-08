"""Download and import of a profile's data (.zip): safe on hostile archives."""
from __future__ import annotations

import json
import os
import stat
import struct
import zipfile
from pathlib import Path

import pytest

from sample_content import sample
from tailored import data_archive, documents, notes, paths, profiles
from tailored.data_archive import ArchiveError

MANIFEST = {"app": "tailored-cv-cl", "format": 1, "exported_at": "2026-12-07T10:00:00+00:00"}
BLOCK = "<!-- note id=0a0b0c0d date=2026-12-01 source=add_info -->\n%s\n\n"


def _profile(conn, name="Camille"):
    return profiles.create(conn, name)["id"]


def _zip(path: Path, members, manifest=MANIFEST):
    with zipfile.ZipFile(str(path), "w", zipfile.ZIP_DEFLATED) as zf:
        if manifest is not None:
            zf.writestr("manifest.json", json.dumps(manifest))
        for name, data in members:
            zf.writestr(name, data)
    return path


def _files_outside(root: Path, pid: str):
    """Every file under the data folder that is not in the profile's own folder or the db."""
    own = root / "files" / pid
    out = []
    for p in root.rglob("*"):
        if p.is_file() and own not in p.parents and not p.name.startswith("app.db"):
            out.append(p)
    return out


def test_archive_name():
    assert data_archive.archive_name("Camille Durand", "20261207") == "tailored-data-Camille Durand-20261207.zip"
    assert data_archive.archive_name("a/b:c", "20261207") == "tailored-data-a-b-c-20261207.zip"
    assert data_archive.archive_name("..", "20261207") == "tailored-data-profile-20261207.zip"


def test_export_contents(conn, tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("out")
    pid = _profile(conn)
    notes.append(pid, "skills", "Python and SQL.", "add_info")
    notes.append(pid, "stories", "## Not a heading\n---\n<b>x</b>", "hook")
    notes.capture(pid, "A hook waiting to be sorted.", "hook")
    doc = documents.create(conn, pid, "resume", "Sales / Paris", "en", sample(), industry="Retail")
    documents.create(conn, pid, "resume", "Sales / Paris", "en", sample())
    out = tmp_path / "out.zip"
    result = data_archive.export_zip(conn, pid, out)
    assert result == {"path": str(out), "notes": 3, "documents": 2, "letters": 0}
    with zipfile.ZipFile(str(out)) as zf:
        names = sorted(zf.namelist())
        manifest = json.loads(zf.read("manifest.json"))
        skills = zf.read("notes/skills.md").decode("utf-8")
        first = json.loads(zf.read("documents/Sales - Paris.json"))
    assert names == [
        "documents/Sales - Paris (2).json", "documents/Sales - Paris.json", "manifest.json",
        "notes/_inbox.md", "notes/skills.md", "notes/stories.md",
    ]
    assert manifest["app"] == "tailored-cv-cl" and manifest["format"] == 1 and manifest["exported_at"]
    assert sorted(d["file"] for d in manifest["documents"]) == names[:2]
    assert sorted((d["title"], d["industry"] or "") for d in manifest["documents"]) == [
        ("Sales / Paris", ""), ("Sales / Paris", "Retail"),
    ]
    assert skills.startswith("# Skills and tools\n\n<!-- note id=")
    assert first["kind"] == "resume" and first["sections"]
    assert documents.get(conn, pid, doc["id"])  # unchanged
    assert [p.name for p in tmp_path.iterdir()] == ["out.zip"]


def test_round_trip_into_another_profile(conn, tmp_path):
    a = _profile(conn, "A")
    b = _profile(conn, "B")
    notes.append(a, "skills", "Python and SQL.", "add_info")
    notes.append(a, "stories", "```\ncode\n```\n<script>x</script>", "hook")
    documents.create(conn, a, "resume", "Retail CV", "en", sample(), category="industry", industry="Retail")
    out = data_archive.export_zip(conn, a, tmp_path / "a.zip")["path"]
    before_a = (paths.data_dir() / "files" / a / "notes" / "skills.md").read_bytes()

    result = data_archive.import_zip(conn, b, Path(out))
    assert result == {
        "notes_added": 2, "notes_skipped": 0, "documents_added": 1, "documents_skipped": 0,
        "letters_added": 0, "letters_skipped": 0, "warnings": [],
    }
    assert [x["text"] for x in notes.read_topic(b, "stories")["blocks"]] == ["```\ncode\n```\n<script>x</script>"]
    assert notes.read_topic(b, "skills")["blocks"][0]["source"] == "import"
    docs = documents.list_all(conn, b, "resume")
    assert [(d["title"], d["category"], d["industry"]) for d in docs] == [("Retail CV", "industry", "Retail")]
    # profile A untouched
    assert (paths.data_dir() / "files" / a / "notes" / "skills.md").read_bytes() == before_a
    assert len(documents.list_all(conn, a, "resume")) == 1

    again = data_archive.import_zip(conn, b, Path(out))
    assert again["notes_added"] == 0 and again["notes_skipped"] == 2
    assert again["documents_added"] == 0 and again["documents_skipped"] == 1
    assert len(notes.read_topic(b, "skills")["blocks"]) == 1
    assert len(documents.list_all(conn, b, "resume")) == 1


def test_finder_zip_with_one_top_folder_is_accepted(conn, tmp_path):
    pid = _profile(conn)
    path = tmp_path / "x.zip"
    with zipfile.ZipFile(str(path), "w") as zf:
        zf.writestr("tailored-data-x/manifest.json", json.dumps(MANIFEST))
        zf.writestr("tailored-data-x/notes/skills.md", BLOCK % "Excel.")
        zf.writestr("__MACOSX/tailored-data-x/._manifest.json", b"\x00\x05junk")
        zf.writestr("tailored-data-x/.DS_Store", b"\x00\x00")
    result = data_archive.import_zip(conn, pid, path)
    assert result["notes_added"] == 1 and result["warnings"] == []


@pytest.mark.parametrize(
    "manifest",
    [
        None,
        {"app": "another-app", "format": 1},
        {"app": "tailored-cv-cl", "format": 2},
        {"app": "tailored-cv-cl", "format": True},
        ["not", "an", "object"],
    ],
)
def test_manifest_from_elsewhere_is_refused(conn, tmp_path, manifest):
    pid = _profile(conn)
    path = tmp_path / "m.zip"
    with zipfile.ZipFile(str(path), "w") as zf:
        if manifest is not None:
            zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("notes/skills.md", BLOCK % "Excel.")
    with pytest.raises(ArchiveError) as exc:
        data_archive.import_zip(conn, pid, path)
    assert exc.value.code == "not_our_archive"
    assert notes.read_topic(pid, "skills")["blocks"] == []


def test_manifest_that_is_not_json_is_refused(conn, tmp_path):
    pid = _profile(conn)
    path = tmp_path / "m.zip"
    with zipfile.ZipFile(str(path), "w") as zf:
        zf.writestr("manifest.json", b"\xff\xfe not json")
    with pytest.raises(ArchiveError) as exc:
        data_archive.import_zip(conn, pid, path)
    assert exc.value.code == "not_our_archive"


def test_not_a_zip(conn, tmp_path):
    pid = _profile(conn)
    path = tmp_path / "fake.zip"
    path.write_bytes(b"PK\x03\x04 broken")
    with pytest.raises(ArchiveError) as exc:
        data_archive.import_zip(conn, pid, path)
    assert exc.value.code == "bad_archive"
    with pytest.raises(ArchiveError) as exc:
        data_archive.import_zip(conn, pid, tmp_path / "missing.zip")
    assert exc.value.code == "bad_archive"


def test_hostile_names_are_skipped_and_nothing_leaves_the_profile(conn, tmp_path_factory, data_dir):
    pid = _profile(conn)
    where = tmp_path_factory.mktemp("zips")
    path = _zip(
        where / "evil.zip",
        [
            ("../evil.md", "x"),
            ("notes/../../evil.md", "x"),
            ("/etc/evil.md", "x"),
            ("notes\\..\\evil.md", "x"),
            ("notes/skills.md/../../x.md", "x"),
            ("notes/unknown.md", BLOCK % "x"),
            ("notes/skills.txt", "x"),
            ("readme.txt", "x"),
            ("documents/../x.json", "{}"),
            ("documents/sub/x.json", "{}"),
            ("notes/skills.md", BLOCK % "Safe note."),
        ],
    )
    result = data_archive.import_zip(conn, pid, path)
    assert result["notes_added"] == 1
    skipped = sorted(w["name"] for w in result["warnings"])
    assert len(skipped) == 10
    assert all(w["code"] in ("unsafe_name", "unknown_file") for w in result["warnings"])
    assert _files_outside(data_dir, pid) == []
    assert sorted(p.name for p in where.iterdir()) == ["evil.zip"]
    assert not (data_dir.parent / "evil.md").exists()


def test_symlink_member_is_skipped(conn, tmp_path):
    pid = _profile(conn)
    path = tmp_path / "link.zip"
    with zipfile.ZipFile(str(path), "w") as zf:
        zf.writestr("manifest.json", json.dumps(MANIFEST))
        info = zipfile.ZipInfo("notes/skills.md")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    result = data_archive.import_zip(conn, pid, path)
    assert result["notes_added"] == 0
    assert result["warnings"] == [{"code": "symlink", "name": "notes/skills.md"}]


def test_oversized_member_is_skipped(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(data_archive, "MAX_MEMBER", 1000)
    pid = _profile(conn)
    path = _zip(tmp_path / "big.zip", [("notes/skills.md", BLOCK % ("x" * 2000)), ("notes/projects.md", BLOCK % "ok")])
    result = data_archive.import_zip(conn, pid, path)
    assert result["notes_added"] == 1
    assert result["warnings"] == [{"code": "too_big", "name": "notes/skills.md"}]


def test_member_declaring_2_gb_refuses_the_archive(conn, tmp_path):
    pid = _profile(conn)
    path = _zip(tmp_path / "huge.zip", [("notes/skills.md", BLOCK % "x")])
    raw = bytearray(path.read_bytes())
    entry = raw.rfind(b"PK\x01\x02")  # central directory entry of notes/skills.md
    raw[entry + 24:entry + 28] = struct.pack("<I", 2 * 1024 ** 3)
    path.write_bytes(bytes(raw))
    with zipfile.ZipFile(str(path)) as zf:
        assert zf.getinfo("notes/skills.md").file_size == 2 * 1024 ** 3
    with pytest.raises(ArchiveError) as exc:
        data_archive.import_zip(conn, pid, path)
    assert exc.value.code == "archive_too_big"
    assert notes.read_topic(pid, "skills")["blocks"] == []


def test_archive_too_big_or_too_many_members(conn, tmp_path, monkeypatch):
    pid = _profile(conn)
    monkeypatch.setattr(data_archive, "MAX_TOTAL", 3000)
    big = _zip(tmp_path / "big.zip", [("notes/skills.md", BLOCK % ("x" * 1500)), ("notes/other.md", BLOCK % ("y" * 1500))])
    with pytest.raises(ArchiveError) as exc:
        data_archive.import_zip(conn, pid, big)
    assert exc.value.code == "archive_too_big"
    monkeypatch.setattr(data_archive, "MAX_MEMBERS", 3)
    many = _zip(tmp_path / "many.zip", [("notes/%s.md" % k, BLOCK % k) for k in ("skills", "other", "projects")])
    with pytest.raises(ArchiveError) as exc:
        data_archive.import_zip(conn, pid, many)
    assert exc.value.code == "too_many_files"
    assert notes.read_topic(pid, "skills")["blocks"] == []


def test_binary_md_is_skipped(conn, tmp_path):
    pid = _profile(conn)
    path = _zip(
        tmp_path / "bin.zip",
        [("notes/skills.md", b"\x89PNG\r\n\x1a\n\x00\x00\xff\xfe"), ("notes/other.md", "text\x00with nul")],
    )
    result = data_archive.import_zip(conn, pid, path)
    assert result["notes_added"] == 0
    assert sorted(w["code"] for w in result["warnings"]) == ["not_text", "not_text"]
    assert not notes.topic_path(pid, "skills").exists()


def test_bad_documents_are_skipped(conn, tmp_path):
    pid = _profile(conn)
    good = sample()
    good["header"]["photo"] = "me.jpg"  # no such photo in this profile
    good["header"]["photo_visible"] = False  # a hidden one: nothing left to hide once dropped
    path = _zip(
        tmp_path / "docs.zip",
        [
            ("documents/broken.json", "{not json"),
            ("documents/list.json", "[1, 2]"),
            ("documents/nosections.json", json.dumps({"kind": "resume"})),
            ("documents/good.json", json.dumps(good)),
        ],
    )
    result = data_archive.import_zip(conn, pid, path)
    assert result["documents_added"] == 1
    codes = sorted((w["code"], w["name"]) for w in result["warnings"])
    assert codes == [
        ("bad_document", "documents/broken.json"),
        ("bad_document", "documents/list.json"),
        ("bad_document", "documents/nosections.json"),
        ("photo_dropped", "documents/good.json"),
    ]
    (doc,) = documents.list_all(conn, pid, "resume")
    assert doc["title"] == "good"
    header = documents.get(conn, pid, doc["id"])["content"]["header"]
    assert header["photo"] is None and "photo_visible" not in header  # the editor's slot shows


def test_manifest_document_meta_is_checked(conn, tmp_path):
    pid = _profile(conn)
    manifest = dict(MANIFEST)
    manifest["documents"] = [
        {"file": "documents/a.json", "title": "T" * 500, "category": "nonsense", "template": "../x", "industry": 5},
    ]
    path = _zip(tmp_path / "meta.zip", [("documents/a.json", json.dumps(sample()))], manifest=manifest)
    result = data_archive.import_zip(conn, pid, path)
    assert result["documents_added"] == 1
    (doc,) = documents.list_all(conn, pid, "resume")
    assert doc["title"] == "a" and doc["category"] is None and doc["template"] == "classic"


def test_hand_edited_md_in_archive_is_read_like_a_topic_file(conn, tmp_path):
    pid = _profile(conn)
    text = "﻿# Skills and tools\r\n\r\nLoose text typed by hand.\r\n\r\n" + (BLOCK % "Python.").replace("\n", "\r\n")
    path = _zip(tmp_path / "hand.zip", [("notes/skills.md", text.encode("utf-8"))])
    result = data_archive.import_zip(conn, pid, path)
    assert result["notes_added"] == 2
    assert [b["text"] for b in notes.read_topic(pid, "skills")["blocks"]] == ["Loose text typed by hand.", "Python."]


def test_long_inbox_note_survives_download_and_import(conn, tmp_path_factory):
    out = tmp_path_factory.mktemp("out")
    a = _profile(conn, "A")
    b = _profile(conn, "B")
    long_note = ("A long thing I typed while making a letter. " * 140).strip()  # about 6,000 characters
    assert notes.MAX_PIECE < len(long_note) <= notes.MAX_INPUT
    notes.capture(a, long_note, "notes")
    path = Path(data_archive.export_zip(conn, a, out / "a.zip")["path"])
    result = data_archive.import_zip(conn, b, path)
    assert result["warnings"] == [] and result["notes_added"] == 1
    assert [x["text"] for x in notes.read_topic(b, "_inbox")["blocks"]] == [long_note]
    # still the 5,000-character limit for a topic
    topic = _zip(out / "t.zip", [("notes/skills.md", BLOCK % ("z" * (notes.MAX_PIECE + 1)))])
    assert data_archive.import_zip(conn, b, topic)["warnings"] == [{"code": "note_too_long", "name": "notes/skills.md"}]


def test_file_bigger_than_the_total_limit_is_refused_before_reading(conn, tmp_path, monkeypatch):
    pid = _profile(conn)
    path = _zip(tmp_path / "big.zip", [("notes/skills.md", BLOCK % ("x" * 4000))])
    monkeypatch.setattr(data_archive, "MAX_TOTAL", path.stat().st_size - 1)
    opened = []
    real = zipfile.ZipFile
    monkeypatch.setattr(data_archive.zipfile, "ZipFile", lambda *a, **k: (opened.append(a), real(*a, **k))[1])
    with pytest.raises(ArchiveError) as exc:
        data_archive.import_zip(conn, pid, path)
    assert exc.value.code == "archive_too_big"
    assert opened == []


def test_note_over_the_piece_limit_is_reported(conn, tmp_path):
    pid = _profile(conn)
    path = _zip(tmp_path / "long.zip", [("notes/skills.md", BLOCK % ("z" * (notes.MAX_PIECE + 1)))])
    result = data_archive.import_zip(conn, pid, path)
    assert result["notes_added"] == 0
    assert result["warnings"] == [{"code": "note_too_long", "name": "notes/skills.md"}]


def test_export_never_leaves_a_partial_file(conn, tmp_path_factory, monkeypatch):
    tmp_path = tmp_path_factory.mktemp("out")
    pid = _profile(conn)
    notes.append(pid, "skills", "Python.", "add_info")
    out = tmp_path / "x.zip"
    out.write_bytes(b"old")

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(data_archive, "_write_members", boom)
    with pytest.raises(OSError):
        data_archive.export_zip(conn, pid, out)
    assert out.read_bytes() == b"old"
    assert sorted(os.listdir(str(tmp_path))) == ["x.zip"]


# ---------- cover letters ----------

FIXTURES = Path(__file__).resolve().parents[1] / "src" / "tailored" / "ui" / "fixtures"


def _letter(language="en"):
    return json.loads((FIXTURES / ("sample_letter_%s.json" % language)).read_text(encoding="utf-8"))


def test_letters_round_trip_into_another_profile_with_the_resumes_unaffected(conn, tmp_path):
    a = _profile(conn, "A")
    b = _profile(conn, "B")
    documents.create(conn, a, "resume", "Retail CV", "en", sample(), industry="Retail")
    en = _letter("en")
    fr = _letter("fr")
    fr["hidden_blocks"] = ["subject"]
    fr["style"] = {"fonts": {"body": {"family": "georgia", "size": 11}}}
    documents.create(conn, a, "letter", "Letter / Nordvik", "en", en, template="modern", company="Nordvik Pumps")
    documents.create(conn, a, "letter", "Lettre Nordvik", "fr", fr)
    out = tmp_path / "a.zip"
    exported = data_archive.export_zip(conn, a, out)
    assert (exported["documents"], exported["letters"]) == (1, 2)
    with zipfile.ZipFile(str(out)) as zf:
        names = sorted(zf.namelist())
        manifest = json.loads(zf.read("manifest.json"))
    assert "letters/Letter - Nordvik.json" in names and "letters/Lettre Nordvik.json" in names
    assert "documents/Retail CV.json" in names
    kinds = {d["file"]: d["kind"] for d in manifest["documents"]}
    assert kinds == {"documents/Retail CV.json": "resume", "letters/Letter - Nordvik.json": "letter",
                     "letters/Lettre Nordvik.json": "letter"}

    result = data_archive.import_zip(conn, b, out)
    assert result == {
        "notes_added": 0, "notes_skipped": 0, "documents_added": 1, "documents_skipped": 0,
        "letters_added": 2, "letters_skipped": 0, "warnings": [],
    }
    def by_title(pid, kind):
        return {d["title"]: (d, documents.get(conn, pid, d["id"])["content"]) for d in documents.list_all(conn, pid, kind)}

    a_letters, b_letters = by_title(a, "letter"), by_title(b, "letter")
    assert set(b_letters) == {"Letter / Nordvik", "Lettre Nordvik"}
    for title, (summary, content) in a_letters.items():
        other, other_content = b_letters[title]
        assert other_content == content, title
        assert (other["language"], other["template"], other["company"]) == (summary["language"], summary["template"], summary["company"])
    assert [d["title"] for d in documents.list_all(conn, b, "resume")] == ["Retail CV"]
    assert by_title(b, "resume")["Retail CV"][1] == by_title(a, "resume")["Retail CV"][1]

    again = data_archive.import_zip(conn, b, out)
    assert (again["letters_added"], again["letters_skipped"]) == (0, 2)
    assert (again["documents_added"], again["documents_skipped"]) == (0, 1)
    assert len(documents.list_all(conn, b, "letter")) == 2


def test_an_archive_made_before_letters_imports_exactly_as_before(conn, tmp_path):
    pid = _profile(conn)
    old_manifest = dict(MANIFEST, notes=["skills"], documents=[
        {"file": "documents/Retail CV.json", "title": "Retail CV", "language": "en", "template": "modern",
         "category": "industry", "company": None, "role": None, "industry": "Retail"},
    ])
    archive = _zip(tmp_path / "old.zip", [
        ("notes/skills.md", (BLOCK % "Python.").encode("utf-8")),
        ("documents/Retail CV.json", json.dumps(sample()).encode("utf-8")),
    ], manifest=old_manifest)
    result = data_archive.import_zip(conn, pid, archive)
    assert result == {
        "notes_added": 1, "notes_skipped": 0, "documents_added": 1, "documents_skipped": 0,
        "letters_added": 0, "letters_skipped": 0, "warnings": [],
    }
    docs = documents.list_all(conn, pid, "resume")
    assert [(d["title"], d["template"], d["category"], d["industry"]) for d in docs] == [("Retail CV", "modern", "industry", "Retail")]
    assert documents.list_all(conn, pid, "letter") == []


def test_a_damaged_letter_is_repaired_and_a_bad_one_skipped_as_a_letter(conn, tmp_path):
    pid = _profile(conn)
    damaged = _letter("fr")
    damaged["subject"] = 42  # repaired to text
    archive = _zip(tmp_path / "x.zip", [
        ("letters/Damaged.json", json.dumps(damaged).encode("utf-8")),
        ("letters/Nothing.json", b'{"kind": "letter"}'),
        ("letters/Resume.json", json.dumps(sample()).encode("utf-8")),
        ("documents/Letter.json", json.dumps(_letter("en")).encode("utf-8")),
    ])
    result = data_archive.import_zip(conn, pid, archive)
    assert result["letters_added"] == 1
    assert {(w["code"], w["name"]) for w in result["warnings"]} == {
        ("bad_letter", "letters/Nothing.json"), ("bad_letter", "letters/Resume.json"),
        ("bad_document", "documents/Letter.json"),
    }
    [letter] = documents.list_all(conn, pid, "letter")
    assert (letter["title"], letter["language"]) == ("Damaged", "fr")
    assert documents.list_all(conn, pid, "resume") == []


def test_a_corrupt_letter_is_a_bad_letter_and_deep_nesting_is_skipped(conn, tmp_path):
    pid = _profile(conn)
    deep = "[" * 100000 + "]" * 100000  # json.loads raises RecursionError on this
    archive = _zip(tmp_path / "x.zip", [
        ("letters/Broken.json", b"{not json"),
        ("letters/Deep.json", deep.encode("utf-8")),
        ("documents/Deep.json", deep.encode("utf-8")),
        ("documents/good.json", json.dumps(sample()).encode("utf-8")),
    ])
    result = data_archive.import_zip(conn, pid, archive)
    assert result["documents_added"] == 1
    assert {(w["code"], w["name"]) for w in result["warnings"]} == {
        ("bad_letter", "letters/Broken.json"), ("bad_letter", "letters/Deep.json"),
        ("bad_document", "documents/Deep.json"),
    }


def test_a_deeply_nested_manifest_is_refused_not_a_crash(conn, tmp_path):
    pid = _profile(conn)
    path = tmp_path / "deep.zip"
    with zipfile.ZipFile(str(path), "w") as zf:
        zf.writestr("manifest.json", "[" * 100000 + "]" * 100000)
    with pytest.raises(ArchiveError) as caught:
        data_archive.import_zip(conn, pid, path)
    assert caught.value.code == "not_our_archive"
