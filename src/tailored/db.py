from __future__ import annotations

import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from . import paths

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

# One shared connection is used from several threads; every writer takes this lock.
LOCK = threading.RLock()

_MIGRATION_RE = re.compile(r"^(\d{3})_.*\.sql$")


def connect(path: Optional[Path] = None) -> sqlite3.Connection:
    target = Path(path) if path is not None else paths.db_path()
    conn = sqlite3.connect(
        str(target), check_same_thread=False, isolation_level=None
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """BEGIN ... COMMIT under LOCK, rolled back on any error. Inside a transaction already
    open on ``conn``, a SAVEPOINT instead: the work then commits with the outer one."""
    with LOCK:
        if conn.in_transaction:
            name = "sp_" + uuid.uuid4().hex
            conn.execute("SAVEPOINT " + name)
            try:
                yield
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK TO " + name)
                    conn.execute("RELEASE " + name)
                raise
            conn.execute("RELEASE " + name)
            return
        conn.execute("BEGIN")
        try:
            yield
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")


def _split_statements(sql: str):
    # Split on complete statements so each runs inside our own transaction.
    buf = ""
    for line in sql.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            yield buf
            buf = ""
    if buf.strip():
        yield buf


def _backup_path(db_file: Path, version: int) -> Path:
    """``app.db.bak-<version>``; when that exists (an earlier attempt failed), the next free
    ``app.db.bak-<version>-<n>``, so the first backup is never overwritten."""
    path = db_file.with_name("%s.bak-%d" % (db_file.name, version))
    n = 2
    while path.exists():
        path = db_file.with_name("%s.bak-%d-%d" % (db_file.name, version, n))
        n += 1
    return path


def _backup(conn: sqlite3.Connection, db_file: Path, version: int) -> Path:
    """A consistent copy through SQLite's backup API: it includes what is still in the WAL,
    even when another connection's read snapshot blocks a checkpoint."""
    target = _backup_path(db_file, version)
    partial = target.with_name(target.name + ".partial")
    sidecars = [Path(str(partial) + suffix) for suffix in ("-wal", "-shm", "-journal")]
    for leftover in [partial] + sidecars:
        if leftover.exists():
            leftover.unlink()  # from an interrupted backup: never a database to keep
    out = sqlite3.connect(str(partial), isolation_level=None)
    try:
        conn.backup(out)
        # One self-contained file: the copy keeps the source's WAL mode otherwise, and
        # opening it would leave -wal and -shm files beside it.
        out.execute("PRAGMA journal_mode=DELETE")
    finally:
        out.close()
    for leftover in sidecars:  # SQLite may leave an empty -shm after leaving WAL mode
        if leftover.exists():
            leftover.unlink()
    partial.replace(target)
    return target


def migrate(conn: sqlite3.Connection, migrations_dir: Optional[Path] = None) -> int:
    mdir = Path(migrations_dir) if migrations_dir is not None else MIGRATIONS_DIR
    with LOCK:
        current = conn.execute("PRAGMA user_version").fetchone()[0]
        pending = []
        for f in sorted(mdir.glob("*.sql")):
            m = _MIGRATION_RE.match(f.name)
            if m and int(m.group(1)) > current:
                pending.append((int(m.group(1)), f))
        if not pending:
            return current

        if current > 0:
            db_file = conn.execute("PRAGMA database_list").fetchone()["file"]
            if db_file:
                _backup(conn, Path(db_file), current)

        for number, f in pending:
            try:
                conn.execute("BEGIN")
                for stmt in _split_statements(f.read_text(encoding="utf-8")):
                    conn.execute(stmt)
                conn.execute("PRAGMA user_version = %d" % number)
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
        return conn.execute("PRAGMA user_version").fetchone()[0]


def open_db() -> sqlite3.Connection:
    conn = connect()
    migrate(conn)
    return conn
