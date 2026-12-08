from __future__ import annotations

import json
import sqlite3

import pytest

from sample_content import clone, sample
from tailored import content, db, documents, paths, profiles
from tailored.documents import DocumentError


@pytest.fixture
def pid(conn):
    return profiles.create(conn, "Camille")["id"]


@pytest.fixture
def other(conn):
    return profiles.create(conn, "Other profile")["id"]


def make(conn, pid, title="Sales résumé", language="en", **kwargs):
    doc = content.new_resume(language, "Camille Durand")
    return documents.create(conn, pid, "resume", title, language, doc, **kwargs)


def code_of(fn, *args, **kwargs):
    with pytest.raises(DocumentError) as info:
        fn(*args, **kwargs)
    return info.value.code


def raw(conn, document_id):
    return conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()


def version_count(conn, document_id):
    return conn.execute(
        "SELECT COUNT(*) FROM document_versions WHERE document_id = ?", (document_id,)
    ).fetchone()[0]


# ---------- migration ----------


def test_migration_from_version_1_keeps_data_and_backs_up(tmp_path_factory, data_dir):
    only_v1 = tmp_path_factory.mktemp("v1")
    (only_v1 / "001_init.sql").write_text(
        (db.MIGRATIONS_DIR / "001_init.sql").read_text(encoding="utf-8"), encoding="utf-8"
    )
    conn = db.connect()
    assert db.migrate(conn, migrations_dir=only_v1) == 1
    profile = profiles.create(conn, "Existing")
    conn.execute("INSERT INTO settings (key, value) VALUES ('theme', '\"dark\"')")
    conn.close()

    conn = db.open_db()
    latest = max(int(f.name[:3]) for f in db.MIGRATIONS_DIR.glob("*.sql"))
    assert latest >= 5
    assert conn.execute("PRAGMA user_version").fetchone()[0] == latest
    assert (paths.data_dir() / "app.db.bak-1").exists()
    assert profiles.get(conn, profile["id"])["name"] == "Existing"
    assert conn.execute("SELECT value FROM settings WHERE key = 'theme'").fetchone()[0] == '"dark"'
    created = make(conn, profile["id"])
    assert documents.get(conn, profile["id"], created["id"])["title"] == "Sales résumé"
    conn.close()


def test_schema_has_meta_columns_and_indexes(conn):
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(documents)")}
    assert columns >= {
        "id", "profile_id", "kind", "title", "language", "template", "content_json",
        "created_at", "updated_at", "category", "company", "role", "industry",
    }
    names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"documents_by_profile", "document_versions_by_document"} <= names


# ---------- create, list, get ----------


def test_create_returns_summary_without_content(conn, pid):
    doc = make(conn, pid)
    assert set(doc) == {
        "id", "kind", "title", "language", "template", "category", "company", "role",
        "industry", "created_at", "updated_at",
    }
    assert doc["kind"] == "resume" and doc["template"] == "classic" and doc["language"] == "en"
    assert doc["category"] is None and doc["company"] is None


def test_round_trip_keeps_content_identical(conn, pid):
    doc = sample()
    doc["header"]["name"] = "Camille Durand 😀 Éléonore Ça-va"
    doc["sections"][0]["entries"][0]["text"] = "é😀" * 1000  # 2,000 characters
    created = documents.create(conn, pid, "resume", "Round trip", "en", clone(doc))
    assert documents.get(conn, pid, created["id"])["content"] == doc
    saved = clone(doc)
    saved["sections"][1]["entries"][0]["bullets"][0]["text"] = "Changed ✓ **bold**"
    documents.save(conn, pid, created["id"], clone(saved), "modern")
    got = documents.get(conn, pid, created["id"])
    assert got["content"] == saved and got["template"] == "modern"
    assert "repair_notes" not in got


def test_list_all_newest_first_without_content_and_by_kind(conn, pid):
    a = make(conn, pid, "A")
    b = make(conn, pid, "B")
    c = make(conn, pid, "C")
    documents.save(conn, pid, a["id"], content.new_resume("en", "x"), "classic")
    rows = documents.list_all(conn, pid, "resume")
    assert [r["title"] for r in rows] == ["A", "C", "B"]
    assert all("content" not in r and "content_json" not in r for r in rows)
    assert documents.list_all(conn, pid, "letter") == []
    assert {r["id"] for r in rows} == {a["id"], b["id"], c["id"]}


def test_list_rejects_unknown_kind(conn, pid):
    assert code_of(documents.list_all, conn, pid, "poster") == "bad_request"


def test_create_checks_inputs(conn, pid):
    ok = content.new_resume("en")
    assert code_of(documents.create, conn, pid, "poster", "T", "en", ok) == "bad_request"
    assert code_of(documents.create, conn, pid, "resume", "T", "de", ok) == "bad_request"
    assert code_of(documents.create, conn, pid, "resume", "T", "fr", ok) == "invalid_content"
    assert code_of(documents.create, conn, pid, "resume", "T", "en", ok, template="") == "bad_request"
    assert code_of(documents.create, conn, pid, "resume", "T", "en", ok, template="../x") == "bad_request"
    assert code_of(documents.create, conn, pid, "resume", "  ", "en", ok) == "title_empty"
    assert code_of(documents.create, conn, pid, "resume", "x" * 121, "en", ok) == "title_too_long"
    assert code_of(documents.create, conn, "no-such-profile", "resume", "T", "en", ok) == "not_found"
    assert documents.list_all(conn, pid, "resume") == []


def test_title_is_trimmed_and_120_is_allowed(conn, pid):
    assert make(conn, pid, "  " + "t" * 120 + "  ")["title"] == "t" * 120


def test_create_refuses_invalid_content(conn, pid):
    bad = content.new_resume("en")
    bad["header"]["name"] = "x" * 201
    with pytest.raises(DocumentError) as info:
        documents.create(conn, pid, "resume", "T", "en", bad)
    assert info.value.code == "invalid_content"
    assert "header.name" in str(info.value) and info.value.errors
    assert documents.list_all(conn, pid, "resume") == []


def test_get_unknown_document(conn, pid):
    assert code_of(documents.get, conn, pid, "nope") == "not_found"
    assert code_of(documents.get, conn, pid, None) == "not_found"


# ---------- corrupt content (Review Focus 5) ----------


def test_get_repairs_old_content_and_reports_notes(conn, pid):
    created = make(conn, pid)
    old = {"sections": [{"type": "work", "title": "Jobs", "entries": [{"title": "Clerk"}]}]}
    conn.execute(
        "UPDATE documents SET content_json = ? WHERE id = ?", (json.dumps(old), created["id"])
    )
    got = documents.get(conn, pid, created["id"])
    assert content.validate(got["content"]) == []
    assert got["content"]["sections"][0]["type"] == "custom"
    assert got["repair_notes"]
    # reading does not rewrite the stored row
    assert json.loads(raw(conn, created["id"])["content_json"]) == old


def test_get_unreadable_content_is_a_clear_error(conn, pid):
    created = make(conn, pid)
    for stored in ("{not json", "[]", '"text"', '{"sections": 3}', "[" * 100000):
        conn.execute(
            "UPDATE documents SET content_json = ? WHERE id = ?", (stored, created["id"])
        )
        assert code_of(documents.get, conn, pid, created["id"]) == "invalid_content"


# ---------- save and versions ----------


def test_save_updates_row_and_writes_a_version(conn, pid):
    created = make(conn, pid)
    new = content.new_resume("en", "Changed")
    saved = documents.save(conn, pid, created["id"], new, "modern", note="  first draft  ")
    assert saved["template"] == "modern"
    assert saved["updated_at"] >= created["updated_at"]
    assert "content" not in saved
    versions = documents.versions(conn, pid, created["id"])
    assert len(versions) == 1
    assert versions[0]["note"] == "first draft"
    assert set(versions[0]) == {"id", "note", "created_at"}
    got = documents.version_get(conn, pid, created["id"], versions[0]["id"])
    assert got["content"] == new and got["template"] == "modern" and got["note"] == "first draft"


def test_save_without_note_stores_null(conn, pid):
    created = make(conn, pid)
    documents.save(conn, pid, created["id"], content.new_resume("en"), "classic")
    assert documents.versions(conn, pid, created["id"])[0]["note"] is None


def test_save_keeps_language_in_step_with_content(conn, pid):
    created = make(conn, pid)
    documents.save(conn, pid, created["id"], content.new_resume("fr", "x"), "classic")
    assert documents.get(conn, pid, created["id"])["language"] == "fr"


def test_versions_are_newest_first_and_trim_to_fifty(conn, pid):
    created = make(conn, pid)
    for i in range(51):
        doc = content.new_resume("en", "Name %d" % i)
        documents.save(conn, pid, created["id"], doc, "classic", note="save %d" % i)
    assert version_count(conn, created["id"]) == 50
    versions = documents.versions(conn, pid, created["id"])
    assert [v["note"] for v in versions][:2] == ["save 50", "save 49"]
    assert versions[-1]["note"] == "save 1"  # the oldest one was dropped


def test_trimming_one_document_leaves_another_alone(conn, pid):
    a, b = make(conn, pid, "A"), make(conn, pid, "B")
    documents.save(conn, pid, b["id"], content.new_resume("en"), "classic")
    for _ in range(52):
        documents.save(conn, pid, a["id"], content.new_resume("en"), "classic")
    assert version_count(conn, a["id"]) == 50 and version_count(conn, b["id"]) == 1


def test_invalid_save_changes_nothing(conn, pid):
    created = make(conn, pid)
    before = tuple(raw(conn, created["id"]))
    bad = content.new_resume("en")
    bad["sections"][0]["type"] = "banana"
    assert code_of(documents.save, conn, pid, created["id"], bad, "modern") == "invalid_content"
    assert code_of(documents.save, conn, pid, created["id"], "text", "classic") == "invalid_content"
    assert code_of(documents.save, conn, pid, created["id"], content.new_resume("en"), "") == "bad_request"
    assert tuple(raw(conn, created["id"])) == before
    assert version_count(conn, created["id"]) == 0


def test_save_is_atomic_when_the_version_insert_fails(conn, pid):
    created = make(conn, pid)
    before = tuple(raw(conn, created["id"]))
    conn.execute(
        "CREATE TRIGGER no_versions BEFORE INSERT ON document_versions "
        "BEGIN SELECT RAISE(ABORT, 'refused'); END"
    )
    with pytest.raises(sqlite3.Error):
        documents.save(conn, pid, created["id"], content.new_resume("en", "Z"), "modern")
    assert tuple(raw(conn, created["id"])) == before
    assert not conn.in_transaction


def test_version_get_repairs_old_versions(conn, pid):
    created = make(conn, pid)
    documents.save(conn, pid, created["id"], content.new_resume("en"), "classic")
    vid = documents.versions(conn, pid, created["id"])[0]["id"]
    conn.execute(
        "UPDATE document_versions SET content_json = ? WHERE id = ?",
        (json.dumps({"sections": [{"title": "Old"}]}), vid),
    )
    got = documents.version_get(conn, pid, created["id"], vid)
    assert content.validate(got["content"]) == [] and got["repair_notes"]


def test_version_get_checks_document_and_version(conn, pid):
    a, b = make(conn, pid, "A"), make(conn, pid, "B")
    documents.save(conn, pid, a["id"], content.new_resume("en"), "classic")
    vid = documents.versions(conn, pid, a["id"])[0]["id"]
    assert code_of(documents.version_get, conn, pid, b["id"], vid) == "not_found"
    assert code_of(documents.version_get, conn, pid, a["id"], "nope") == "not_found"


# ---------- rename, duplicate, delete ----------


def test_rename(conn, pid):
    created = make(conn, pid)
    assert documents.rename(conn, pid, created["id"], "  New name ")["title"] == "New name"
    assert documents.get(conn, pid, created["id"])["title"] == "New name"
    assert code_of(documents.rename, conn, pid, created["id"], "") == "title_empty"
    assert code_of(documents.rename, conn, pid, created["id"], "x" * 121) == "title_too_long"
    assert code_of(documents.rename, conn, pid, "nope", "T") == "not_found"


def test_duplicate_copies_content_template_and_meta_not_history(conn, pid):
    created = make(conn, pid, "Original", template="modern")
    documents.save(conn, pid, created["id"], sample(), "modern")
    documents.set_meta(conn, pid, created["id"], category="specific", company="Acme", role="Rep")
    copy = documents.duplicate(conn, pid, created["id"], "Original copy")
    assert copy["id"] != created["id"] and copy["title"] == "Original copy"
    assert copy["template"] == "modern" and copy["category"] == "specific"
    assert copy["company"] == "Acme" and copy["role"] == "Rep"
    assert documents.get(conn, pid, copy["id"])["content"] == sample()
    assert version_count(conn, copy["id"]) == 0
    assert code_of(documents.duplicate, conn, pid, created["id"], " ") == "title_empty"
    assert code_of(documents.duplicate, conn, pid, "nope", "x") == "not_found"


def test_delete_removes_document_and_its_versions(conn, pid):
    a, b = make(conn, pid, "A"), make(conn, pid, "B")
    documents.save(conn, pid, a["id"], content.new_resume("en"), "classic")
    documents.save(conn, pid, b["id"], content.new_resume("en"), "classic")
    documents.delete(conn, pid, a["id"])
    assert code_of(documents.get, conn, pid, a["id"]) == "not_found"
    assert version_count(conn, a["id"]) == 0 and version_count(conn, b["id"]) == 1
    assert code_of(documents.delete, conn, pid, a["id"]) == "not_found"


# ---------- metadata ----------


def test_create_accepts_meta(conn, pid):
    doc = make(conn, pid, category="industry", industry=" Logistics ", company="", role=None)
    assert doc["category"] == "industry" and doc["industry"] == "Logistics"
    assert doc["company"] is None and doc["role"] is None
    assert documents.list_all(conn, pid, "resume")[0]["industry"] == "Logistics"
    assert documents.get(conn, pid, doc["id"])["category"] == "industry"


def test_create_refuses_invalid_meta_and_creates_nothing(conn, pid):
    assert code_of(make, conn, pid, category="weird") == "invalid_meta"
    assert code_of(make, conn, pid, company="x" * 121) == "invalid_meta"
    assert documents.list_all(conn, pid, "resume") == []


def test_set_meta_trims_clears_and_leaves_unspecified_fields(conn, pid):
    created = make(conn, pid)
    out = documents.set_meta(conn, pid, created["id"], category="generic", company="  Acme  ")
    assert out["category"] == "generic" and out["company"] == "Acme" and out["role"] is None
    out = documents.set_meta(conn, pid, created["id"], role="Sales", industry="x" * 120)
    assert out["company"] == "Acme" and out["role"] == "Sales" and len(out["industry"]) == 120
    out = documents.set_meta(conn, pid, created["id"], category="", company="   ")
    assert out["category"] is None and out["company"] is None and out["role"] == "Sales"
    assert raw(conn, created["id"])["company"] is None  # NULL, not an empty string
    assert documents.get(conn, pid, created["id"])["role"] == "Sales"


def test_set_meta_does_not_reorder_the_list(conn, pid):
    a, b = make(conn, pid, "A"), make(conn, pid, "B")
    before = raw(conn, a["id"])["updated_at"]
    documents.set_meta(conn, pid, a["id"], company="Acme")
    assert raw(conn, a["id"])["updated_at"] == before
    assert [r["title"] for r in documents.list_all(conn, pid, "resume")] == ["B", "A"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"category": "other"}, {"category": 5}, {"company": "x" * 121}, {"role": "y" * 121},
        {"industry": "z" * 121}, {"company": 5}, {"role": ["a"]},
    ],
)
def test_set_meta_rejects_bad_values_and_changes_nothing(conn, pid, kwargs):
    created = make(conn, pid, category="generic")
    before = tuple(raw(conn, created["id"]))
    assert code_of(documents.set_meta, conn, pid, created["id"], **kwargs) == "invalid_meta"
    assert tuple(raw(conn, created["id"])) == before


def test_set_meta_unknown_document(conn, pid):
    assert code_of(documents.set_meta, conn, pid, "nope", company="x") == "not_found"


# ---------- two profiles never cross (Review Focus 6) ----------


def test_same_title_in_two_profiles_stays_apart(conn, pid, other):
    a = make(conn, pid, "My résumé")
    b = make(conn, other, "My résumé")
    assert [r["id"] for r in documents.list_all(conn, pid, "resume")] == [a["id"]]
    assert [r["id"] for r in documents.list_all(conn, other, "resume")] == [b["id"]]
    documents.save(conn, pid, a["id"], sample(), "modern")
    assert documents.get(conn, other, b["id"])["content"] != sample()


def test_every_function_refuses_a_document_of_another_profile(conn, pid, other):
    mine = make(conn, pid, "Mine")
    documents.save(conn, pid, mine["id"], content.new_resume("en", "Private"), "classic")
    vid = documents.versions(conn, pid, mine["id"])[0]["id"]
    before = tuple(raw(conn, mine["id"]))
    doc = content.new_resume("en", "Intruder")
    calls = [
        (documents.get, (conn, other, mine["id"])),
        (documents.save, (conn, other, mine["id"], doc, "modern")),
        (documents.rename, (conn, other, mine["id"], "Hijacked")),
        (documents.duplicate, (conn, other, mine["id"], "Copy")),
        (documents.delete, (conn, other, mine["id"])),
        (documents.versions, (conn, other, mine["id"])),
        (documents.version_get, (conn, other, mine["id"], vid)),
        (documents.set_meta, (conn, other, mine["id"])),
    ]
    for fn, args in calls:
        assert code_of(fn, *args) == "not_found", fn.__name__
    assert tuple(raw(conn, mine["id"])) == before
    assert version_count(conn, mine["id"]) == 1
    assert documents.list_all(conn, other, "resume") == []


# ---------- profile deletion ----------


def test_deleting_a_profile_removes_documents_and_versions(conn, pid, other):
    a, b = make(conn, pid, "A"), make(conn, other, "B")
    documents.save(conn, pid, a["id"], content.new_resume("en"), "classic")
    documents.save(conn, other, b["id"], content.new_resume("en"), "classic")
    profiles.delete(conn, pid, "Camille")
    assert conn.execute("SELECT COUNT(*) FROM documents WHERE profile_id = ?", (pid,)).fetchone()[0] == 0
    assert version_count(conn, a["id"]) == 0
    assert documents.get(conn, other, b["id"])["title"] == "B"
    assert version_count(conn, b["id"]) == 1


# ---------- threads ----------


def test_saves_from_several_threads_keep_the_database_consistent(conn, pid):
    import threading

    created = make(conn, pid)
    errors = []

    def worker(n):
        try:
            for i in range(20):
                documents.save(
                    conn, pid, created["id"], content.new_resume("en", "T%d-%d" % (n, i)), "classic"
                )
        except Exception as exc:  # pragma: no cover - only on failure
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert version_count(conn, created["id"]) == 50
    assert not conn.in_transaction
