"""Migration 005 (source files) and the runner's handling of a gap in the numbers."""
from __future__ import annotations

import shutil
import sqlite3

import pytest

from tailored import db, profiles


def _columns(conn, table):
    return {r["name"]: r for r in conn.execute("PRAGMA table_info(%s)" % table)}


def test_the_005_file_exists():
    names = sorted(f.name for f in db.MIGRATIONS_DIR.glob("*.sql"))
    assert "005_source_files.sql" in names


def test_source_files_table_shape(conn):
    cols = _columns(conn, "source_files")
    assert list(cols) == [
        "id", "profile_id", "kind", "original_name", "stored_name", "size",
        "extension", "sha256", "created_at",
    ]
    assert all(cols[name]["notnull"] for name in cols if name != "id")
    indexes = [r["name"] for r in conn.execute("PRAGMA index_list(source_files)")]
    on_columns = [
        [c["name"] for c in conn.execute("PRAGMA index_info(%s)" % name)] for name in indexes
    ]
    assert ["profile_id", "kind", "created_at"] in on_columns


def test_kind_is_checked(conn):
    pid = profiles.create(conn, "Camille")["id"]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO source_files VALUES ('a', ?, 'photo', 'n', 's', 1, '.pdf', 'h', 't')", (pid,)
        )


def test_rows_go_with_their_profile(conn):
    pid = profiles.create(conn, "Camille")["id"]
    conn.execute("INSERT INTO source_files VALUES ('a', ?, 'resume', 'n', 's', 1, '.pdf', 'h', 't')", (pid,))
    conn.execute("DELETE FROM profiles WHERE id = ?", (pid,))
    assert conn.execute("SELECT COUNT(*) FROM source_files").fetchone()[0] == 0


def test_a_database_at_version_2_upgrades_across_the_gap(data_dir, tmp_path_factory):
    old = tmp_path_factory.mktemp("old")
    for name in ("001_init.sql", "002_documents.sql"):
        shutil.copyfile(str(db.MIGRATIONS_DIR / name), str(old / name))
    conn = db.connect()
    assert db.migrate(conn, migrations_dir=old) == 2
    pid = profiles.create(conn, "Camille")["id"]
    # now the full folder: 003 applies, 004 does not exist, 005 must still apply
    assert db.migrate(conn) >= 5
    assert _columns(conn, "source_files")
    assert _columns(conn, "events")
    assert profiles.get(conn, pid)["name"] == "Camille"
    assert (data_dir / "app.db.bak-2").exists()
    conn.close()
