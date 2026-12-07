"""The files the user brings in (a résumé or a cover letter), kept as received.

Each file is copied into ``files/<profile_id>/originals/<id><extension>``. The name there is
built by the app; the name the user's file had is kept only as text. Nothing here reads the
content of a file: turning it into a document is a later step.

Every function takes the profile id and every query filters on it. Rows are read and written
under ``db.LOCK``; the copy itself (which can take a while for a large file) runs outside it.
"""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import stat
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import db, paths

KINDS = ("resume", "letter")
ALLOWED = {".docx", ".pdf", ".pages"}
MAX_BYTES = 25 * 1024 * 1024
MAX_NAME_LENGTH = 200

_CHUNK = 1024 * 1024
_ZIP_DATE = (1980, 1, 1, 0, 0, 0)  # fixed, so the same package always makes the same bytes
_CONTROL_RUN = re.compile(r"[\x00-\x1f\x7f]+")
_PUBLIC = "id, kind, original_name, extension, size, created_at"


class SourceFileError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _check_kind(kind: Any) -> str:
    if kind not in KINDS:
        raise SourceFileError("bad_request", "The kind must be resume or letter")
    return kind


def extension_of(name: Any) -> str:
    """The lower-case extension of a file name, or "" when it has none."""
    return Path(str(name)).suffix.lower()


def _clean_name(name: str, extension: str) -> str:
    cleaned = " ".join(_CONTROL_RUN.sub(" ", name).split())[:MAX_NAME_LENGTH].strip()
    return cleaned or ("document" + extension)


def _public(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "original_name": row["original_name"],
        "extension": row["extension"],
        "size": row["size"],
        "created_at": row["created_at"],
    }


# ---------- copying (never under the lock) ----------


def _copy_file(source: Path, target: Path) -> Tuple[str, int]:
    """Copy ``source`` to ``target`` in chunks; returns (sha256, size). Stops past the limit."""
    digest = hashlib.sha256()
    total = 0
    with open(str(source), "rb") as src, open(str(target), "xb") as out:
        while True:
            chunk = src.read(_CHUNK)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_BYTES:
                raise SourceFileError("too_big", "The file is larger than 25 MB")
            digest.update(chunk)
            out.write(chunk)
    return digest.hexdigest(), total


def _package_members(root: Path) -> List[Tuple[str, Path]]:
    """The regular files inside a package, sorted; symbolic links are skipped, never followed."""
    members: List[Tuple[str, Path]] = []
    for folder, dirs, files in os.walk(str(root), followlinks=False):
        dirs[:] = sorted(d for d in dirs if not os.path.islink(os.path.join(folder, d)))
        for name in sorted(files):
            full = os.path.join(folder, name)
            info = os.lstat(full)
            if stat.S_ISREG(info.st_mode):
                members.append((os.path.relpath(full, str(root)).replace(os.sep, "/"), Path(full)))
    members.sort(key=lambda item: item[0])
    return members


def _zip_package(root: Path, target: Path) -> Tuple[str, int]:
    members = _package_members(root)
    if not members:
        raise SourceFileError("empty_file", "The document has nothing in it")
    if sum(path.stat().st_size for _, path in members) > MAX_BYTES:
        raise SourceFileError("too_big", "The file is larger than 25 MB")
    with zipfile.ZipFile(str(target), "x", zipfile.ZIP_DEFLATED) as archive:
        for arcname, path in members:
            info = zipfile.ZipInfo(arcname, _ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            with open(str(path), "rb") as src, archive.open(info, "w") as out:
                while True:
                    chunk = src.read(_CHUNK)
                    if not chunk:
                        break
                    out.write(chunk)
    size = target.stat().st_size
    if size > MAX_BYTES:
        raise SourceFileError("too_big", "The file is larger than 25 MB")
    digest = hashlib.sha256()
    with open(str(target), "rb") as written:
        for chunk in iter(lambda: written.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest(), size


def _copy_into(source: Path, target: Path, as_package: bool) -> Tuple[str, int]:
    return _zip_package(source, target) if as_package else _copy_file(source, target)


def _inspect(source: Path, extension: str) -> bool:
    """Checks that ``source`` can be stored; True when it is a package folder (``.pages`` only)."""
    try:
        info = os.stat(str(source))
    except OSError:
        raise SourceFileError("bad_file", "The file could not be found")
    if stat.S_ISDIR(info.st_mode):
        if extension != ".pages":
            raise SourceFileError("bad_file", "This is a folder, not a document")
        return True
    if not stat.S_ISREG(info.st_mode):
        raise SourceFileError("bad_file", "This is not an ordinary file")
    if info.st_size > MAX_BYTES:
        raise SourceFileError("too_big", "The file is larger than 25 MB")
    if info.st_size == 0:
        raise SourceFileError("empty_file", "The file is empty")
    return False


# ---------- public functions ----------


def add(
    conn: sqlite3.Connection,
    profile_id: str,
    kind: str,
    source_path: Path,
    original_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Copy a file into the profile's originals and record it.

    ``original_name`` replaces the file's own name in the record (used for a dropped file,
    which arrives under a temporary name). A file with the same content already stored for
    this profile and kind is not copied again: the existing row comes back with
    ``"duplicate": True``.
    """
    _check_kind(kind)
    source = Path(source_path)
    extension = extension_of(source.name)
    if extension not in ALLOWED:
        raise SourceFileError("bad_type", "Only Word, PDF and Pages files can be added")
    as_package = _inspect(source, extension)

    file_id = uuid.uuid4().hex
    stored_name = file_id + extension
    folder = paths.profile_files_dir(profile_id) / "originals"
    final = folder / stored_name
    partial = folder / (file_id + ".part")
    try:
        sha256, size = _copy_into(source, partial, as_package)
        if size == 0:
            raise SourceFileError("empty_file", "The file is empty")
        os.replace(str(partial), str(final))
    except BaseException:
        _remove(partial)
        raise
    display_name = _clean_name(original_name if original_name is not None else source.name, extension)

    created = _now()
    try:
        with db.LOCK:
            existing = conn.execute(
                "SELECT %s FROM source_files WHERE profile_id = ? AND kind = ? AND sha256 = ? "
                "ORDER BY created_at, rowid LIMIT 1" % _PUBLIC,
                (profile_id, kind, sha256),
            ).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO source_files (id, profile_id, kind, original_name, stored_name, "
                    "size, extension, sha256, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (file_id, profile_id, kind, display_name, stored_name, size, extension, sha256, created),
                )
    except sqlite3.IntegrityError:
        _remove(final)
        raise SourceFileError("not_found", "Profile not found")
    except BaseException:
        _remove(final)
        raise
    if existing is not None:
        _remove(final)
        result = _public(existing)
        result["duplicate"] = True
        return result
    return {
        "id": file_id,
        "kind": kind,
        "original_name": display_name,
        "extension": extension,
        "size": size,
        "created_at": created,
        "duplicate": False,
    }


def list_all(conn: sqlite3.Connection, profile_id: str, kind: Optional[str] = None) -> List[Dict[str, Any]]:
    """The profile's files, newest first; only one kind when ``kind`` is given."""
    if kind is not None:
        _check_kind(kind)
    sql = "SELECT %s FROM source_files WHERE profile_id = ?" % _PUBLIC
    args: Tuple[Any, ...] = (profile_id,)
    if kind is not None:
        sql += " AND kind = ?"
        args += (kind,)
    with db.LOCK:
        rows = conn.execute(sql + " ORDER BY created_at DESC, rowid DESC", args).fetchall()
    return [_public(r) for r in rows]


def _stored_name(conn: sqlite3.Connection, profile_id: str, file_id: Any) -> str:
    row = None
    if isinstance(file_id, str):
        with db.LOCK:
            row = conn.execute(
                "SELECT stored_name FROM source_files WHERE id = ? AND profile_id = ?",
                (file_id, profile_id),
            ).fetchone()
    if row is None or Path(row["stored_name"]).name != row["stored_name"]:
        raise SourceFileError("not_found", "File not found")
    return str(row["stored_name"])


def path_of(conn: sqlite3.Connection, profile_id: str, file_id: Any) -> Path:
    """Where the stored copy is; ``not_found`` when there is no such file or it was lost."""
    path = paths.profile_files_dir(profile_id) / "originals" / _stored_name(conn, profile_id, file_id)
    if not path.is_file():
        raise SourceFileError("not_found", "The stored file is missing")
    return path


def delete(conn: sqlite3.Connection, profile_id: str, file_id: Any) -> None:
    """Remove the row and the stored copy (the user's own file is not touched)."""
    stored = _stored_name(conn, profile_id, file_id)
    with db.LOCK:
        conn.execute("DELETE FROM source_files WHERE id = ? AND profile_id = ?", (file_id, profile_id))
    _remove(paths.profile_files_dir(profile_id) / "originals" / stored)


def _remove(path: Path) -> None:
    try:
        os.unlink(str(path))
    except OSError:
        pass
