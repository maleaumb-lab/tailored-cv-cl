from __future__ import annotations

import sqlite3

import pytest

from tailored import db, paths


def _tables(conn):
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {r["name"] for r in rows}


def test_open_db_fresh(data_dir):
    conn = db.open_db()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
    assert {"profiles", "settings", "tasks", "proposals"} <= _tables(conn)
    assert {"documents", "document_versions", "events"} <= _tables(conn)
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()


def test_migrate_twice_is_noop(conn):
    assert db.migrate(conn) == 3
    assert db.migrate(conn) == 3
    assert not (paths.data_dir() / "app.db.bak-1").exists()
    assert not (paths.data_dir() / "app.db.bak-2").exists()
    assert not (paths.data_dir() / "app.db.bak-3").exists()


def test_new_migration_backs_up(conn, tmp_path_factory):
    mig = tmp_path_factory.mktemp("mig")
    real = db.MIGRATIONS_DIR
    for f in real.glob("*.sql"):
        (mig / f.name).write_text(f.read_text())
    (mig / "004_x.sql").write_text("CREATE TABLE extra (id INTEGER);")
    assert db.migrate(conn, migrations_dir=mig) == 4
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
    assert "extra" in _tables(conn)
    assert (paths.data_dir() / "app.db.bak-3").exists()


def test_failing_migration_leaves_version(conn, tmp_path_factory):
    mig = tmp_path_factory.mktemp("mig")
    for f in db.MIGRATIONS_DIR.glob("*.sql"):
        (mig / f.name).write_text(f.read_text())
    (mig / "004_bad.sql").write_text(
        "CREATE TABLE half (id INTEGER);\nTHIS IS NOT SQL;"
    )
    with pytest.raises(sqlite3.Error):
        db.migrate(conn, migrations_dir=mig)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
    assert "half" not in _tables(conn)


def test_lock_is_reentrant():
    with db.LOCK:
        with db.LOCK:
            pass
