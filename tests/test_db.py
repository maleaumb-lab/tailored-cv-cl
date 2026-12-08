from __future__ import annotations

import sqlite3

import pytest

from tailored import db, paths


# The newest migration number in the folder (numbers may skip: other features reserve some).
LATEST = max(int(f.name[:3]) for f in db.MIGRATIONS_DIR.glob("*.sql"))


def test_latest_migration_is_at_least_006():
    # A fixed floor, so a lost migration file cannot make every version check pass quietly.
    # 004 stays unused: the owner's database was already at 5 when job ads came (006).
    assert LATEST >= 6
    names = {f.name[:3] for f in db.MIGRATIONS_DIR.glob("*.sql")}
    assert {"001", "002", "003", "005", "006"} <= names and "004" not in names


def _tables(conn):
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {r["name"] for r in rows}


def test_open_db_fresh(data_dir):
    conn = db.open_db()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == LATEST
    assert {"profiles", "settings", "tasks", "proposals"} <= _tables(conn)
    assert {"documents", "document_versions", "events"} <= _tables(conn)
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()


def test_migrate_twice_is_noop(conn):
    assert db.migrate(conn) == LATEST
    assert db.migrate(conn) == LATEST
    assert not (paths.data_dir() / "app.db.bak-1").exists()
    assert not (paths.data_dir() / "app.db.bak-2").exists()
    assert not (paths.data_dir() / "app.db.bak-3").exists()


def test_new_migration_backs_up(conn, tmp_path_factory):
    mig = tmp_path_factory.mktemp("mig")
    real = db.MIGRATIONS_DIR
    for f in real.glob("*.sql"):
        (mig / f.name).write_text(f.read_text())
    (mig / ("%03d_x.sql" % (LATEST + 1))).write_text("CREATE TABLE extra (id INTEGER);")
    assert db.migrate(conn, migrations_dir=mig) == LATEST + 1
    assert conn.execute("PRAGMA user_version").fetchone()[0] == LATEST + 1
    assert "extra" in _tables(conn)
    assert (paths.data_dir() / ("app.db.bak-%d" % LATEST)).exists()


def test_failing_migration_leaves_version(conn, tmp_path_factory):
    mig = tmp_path_factory.mktemp("mig")
    for f in db.MIGRATIONS_DIR.glob("*.sql"):
        (mig / f.name).write_text(f.read_text())
    (mig / ("%03d_bad.sql" % (LATEST + 1))).write_text(
        "CREATE TABLE half (id INTEGER);\nTHIS IS NOT SQL;"
    )
    with pytest.raises(sqlite3.Error):
        db.migrate(conn, migrations_dir=mig)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == LATEST
    assert "half" not in _tables(conn)


def test_lock_is_reentrant():
    with db.LOCK:
        with db.LOCK:
            pass
