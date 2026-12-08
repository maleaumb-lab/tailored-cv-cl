"""Files around a résumé's rendering: the export file name and place, the photo, Finder.

Nothing here touches the database or the GUI; ``api.py`` calls it, and ``pdf_export``
prints ``PRINT_PAGE``.
"""
from __future__ import annotations

import base64
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, List, Tuple

from . import paths

# The bare page that renders one document for the PDF (ui/print.html + js/print.js).
PRINT_PAGE = Path(__file__).resolve().parent / "ui" / "print.html"

MAX_TITLE_CHARS = 60
MAX_PHOTO_BYTES = 2 * 1024 * 1024
# Photo names the app makes ("photo-1a2b3c4d.png"); anything else is refused before a path
# is built from it. fullmatch, so a trailing newline does not pass.
PHOTO_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.(?:png|jpe?g)", re.IGNORECASE)
PHOTO_TYPES = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"))


class PhotoError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def safe_title(title: Any, fallback: str = "resume") -> str:
    """The title reduced to letters, digits, spaces, "-" and "_", at most 60 characters."""
    text = title if isinstance(title, str) else ""
    kept = "".join(ch if ch.isalnum() or ch in "-_" else " " if ch.isspace() else "" for ch in text)
    clean = " ".join(kept.split())[:MAX_TITLE_CHARS].strip()
    return clean or fallback  # "resume", or "letter" for a cover letter


def export_name(title: Any, when: datetime, fallback: str = "resume") -> str:
    return "%s-%s.pdf" % (safe_title(title, fallback), when.strftime("%Y%m%d-%H%M"))


def reserve_export_path(profile_id: str, title: Any, when: datetime, fallback: str = "resume") -> Path:
    """Create a new, empty file in the profile's exports folder and return its path.

    The name is taken atomically (O_CREAT | O_EXCL), with "-2", "-3"... when it is taken, so
    two exports in the same minute never share a file. Never an existing file, never elsewhere.
    """
    folder = (paths.profile_files_dir(profile_id) / "exports").resolve()
    stem = export_name(title, when, fallback)[: -len(".pdf")]
    for n in range(1, 1000):
        name = "%s.pdf" % stem if n == 1 else "%s-%d.pdf" % (stem, n)
        candidate = folder / name
        if candidate.parent != folder:  # cannot happen with safe_title; checked anyway
            raise ValueError("export path outside the exports folder")
        try:
            fd = os.open(str(candidate), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            continue
        os.close(fd)
        return candidate
    raise ValueError("too many exports with the same name in one minute")


@contextmanager
def reserved_export(profile_id: str, title: Any, when: datetime, fallback: str = "resume") -> Iterator[Tuple[Path, Path]]:
    """Yield (final path, file to print into) for one export.

    The final path is reserved at once (an empty placeholder). The PDF is printed into a
    private folder next to it and moved over the placeholder only when the block ends without
    an error. On an error the placeholder is removed, but only while it is still the file
    this call created, and the private folder always goes.
    """
    final = reserve_export_path(profile_id, title, when, fallback)
    created = os.stat(str(final))
    staging = None
    try:
        staging = Path(tempfile.mkdtemp(prefix=".export-", dir=str(final.parent)))
        printed = staging / "export.pdf"
        yield final, printed
        os.replace(str(printed), str(final))
    except BaseException:
        try:
            now = os.stat(str(final))
            if (now.st_dev, now.st_ino) == (created.st_dev, created.st_ino):
                os.unlink(str(final))
        except OSError:
            pass
        raise
    finally:
        if staging is not None:
            shutil.rmtree(str(staging), ignore_errors=True)


# What an export killed mid-way (the app quit or crashed) leaves in exports/: its hidden
# staging folder and its empty placeholder. Older than this, no export can still be using them.
STALE_EXPORT_SECONDS = 10 * 60


def sweep_stale_exports(profile_id: str) -> int:
    """Remove stale ``.export-*`` folders and empty placeholder PDFs; return how many went.

    Best effort, only directly inside this profile's exports folder, which must be a real
    folder (not a link). Links inside it are never followed or removed. Never raises.
    """
    folder = paths.data_dir() / "files" / profile_id / "exports"
    removed = 0
    try:
        if not stat.S_ISDIR(os.lstat(str(folder)).st_mode):
            return 0
        entries = list(os.scandir(str(folder)))
    except OSError:
        return 0
    limit = time.time() - STALE_EXPORT_SECONDS
    for entry in entries:
        try:
            info = entry.stat(follow_symlinks=False)
            if info.st_mtime > limit:
                continue
            if entry.name.startswith(".export-") and stat.S_ISDIR(info.st_mode):
                shutil.rmtree(entry.path)  # does not follow links inside the folder
                removed += 1
            elif stat.S_ISREG(info.st_mode) and info.st_size == 0 and entry.name.lower().endswith(".pdf"):
                os.unlink(entry.path)
                removed += 1
        except OSError:
            continue
    return removed


def photo_data_url(profile_id: str, name: Any) -> str:
    """The photo as a data: URL, read only from the profile's photos folder.

    PhotoError codes: ``bad_photo`` (name not allowed, not a PNG or JPEG, over 2 MB),
    ``not_found`` (no such file in the folder).
    """
    if not isinstance(name, str) or not PHOTO_NAME.fullmatch(name):
        raise PhotoError("bad_photo", "The photo name is not one the app makes")
    folder = paths.profile_photos_dir(profile_id).resolve()
    path = folder / name
    try:
        real = path.resolve()
        if real.parent != folder or not real.is_file():
            raise FileNotFoundError(name)
        if real.stat().st_size > MAX_PHOTO_BYTES:
            raise PhotoError("bad_photo", "The photo is larger than 2 MB")
        with open(str(real), "rb") as fh:
            data = fh.read(MAX_PHOTO_BYTES + 1)
    except OSError:
        raise PhotoError("not_found", "The photo file is missing")
    if len(data) > MAX_PHOTO_BYTES:
        raise PhotoError("bad_photo", "The photo is larger than 2 MB")
    for magic, mime in PHOTO_TYPES:
        if data.startswith(magic):
            return "data:%s;base64,%s" % (mime, base64.b64encode(data).decode("ascii"))
    raise PhotoError("bad_photo", "The photo is not a PNG or JPEG image")


# A photo the person picks (or drops) in the editor: phone pictures are often larger than the
# page needs, or HEIC. macOS's own `sips` (on every macOS since 10.x) reads them and makes a
# JPEG of at most PHOTO_MAX_SIDE pixels on its long side.
SIPS = "/usr/bin/sips"
PHOTO_MAX_SIDE = 1200
PHOTO_MAX_SOURCE_BYTES = 60 * 1024 * 1024  # a larger file is not a photo worth reading
PHOTO_EXTENSIONS = (".png", ".jpg", ".jpeg", ".heic")
_SIPS_SIZE = re.compile(r"pixel(Width|Height):\s*(\d+)")


def _sips(args: List[str]) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(
        [SIPS] + args, capture_output=True, text=True, timeout=60, check=False
    )


def _image_size(path: Path) -> Any:
    """(width, height) in pixels as `sips` reads them, or None when it cannot read the file."""
    if not os.path.isfile(SIPS):
        return None
    try:
        result = _sips(["-g", "pixelWidth", "-g", "pixelHeight", str(path)])
    except (OSError, subprocess.SubprocessError):
        return None
    found = dict(_SIPS_SIZE.findall(result.stdout or ""))
    if result.returncode != 0 or "Width" not in found or "Height" not in found:
        return None
    width, height = int(found["Width"]), int(found["Height"])
    return (width, height) if width > 0 and height > 0 else None


def _new_photo_name(folder: Path, suffix: str) -> Path:
    for _ in range(20):
        target = folder / ("photo-%s%s" % (uuid.uuid4().hex[:8], suffix))
        if not target.exists():
            return target
    raise PhotoError("write_failed", "No free photo name")


def store_photo(profile_id: str, source: Path) -> str:
    """Copy an image into the profile's photos folder under a new app-made name and return
    that name. A PNG or JPEG of 2 MB or less and at most PHOTO_MAX_SIDE pixels is copied as it
    is; anything else `sips` can read (a larger photo, HEIC) becomes a JPEG of at most
    PHOTO_MAX_SIDE pixels. PhotoError ``photo_unreadable`` when it is not an image."""
    try:
        size = source.stat().st_size
        with open(str(source), "rb") as fh:
            head = fh.read(16)
    except OSError:
        raise PhotoError("photo_unreadable", "The file cannot be read")
    if size == 0 or size > PHOTO_MAX_SOURCE_BYTES:
        raise PhotoError("photo_unreadable", "The file is not a photo the app can read")
    mime = next((m for magic, m in PHOTO_TYPES if head.startswith(magic)), None)
    dims = _image_size(source)
    folder = paths.profile_photos_dir(profile_id)
    fits = size <= MAX_PHOTO_BYTES and (dims is None or max(dims) <= PHOTO_MAX_SIDE)
    if mime is not None and fits and (dims is not None or not os.path.isfile(SIPS)):
        # As it is (without sips, as on a test machine with no macOS tools, unchecked).
        target = _new_photo_name(folder, ".png" if mime == "image/png" else ".jpg")
        shutil.copyfile(str(source), str(target))
        return target.name
    if dims is None:
        raise PhotoError("photo_unreadable", "The file is not a photo the app can read")
    target = _new_photo_name(folder, ".jpg")
    for quality, side in (("85", PHOTO_MAX_SIDE), ("70", 900)):
        args = ["-s", "format", "jpeg", "-s", "formatOptions", quality]
        if max(dims) > side:
            args += ["-Z", str(side)]  # -Z also enlarges: only ever to shrink
        try:
            result = _sips(args + [str(source), "--out", str(target)])
        except (OSError, subprocess.SubprocessError):
            result = None
        ok = (
            result is not None and result.returncode == 0 and target.is_file()
            and 0 < target.stat().st_size <= MAX_PHOTO_BYTES
        )
        if ok:
            with open(str(target), "rb") as fh:
                ok = fh.read(3) == b"\xff\xd8\xff"
        if ok:
            return target.name
        try:
            target.unlink()
        except OSError:
            pass
    raise PhotoError("photo_unreadable", "The photo could not be made smaller than 2 MB")


def _run_reveal(argv: List[str]) -> None:
    subprocess.run(argv, timeout=10, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def reveal(path: Path) -> None:
    """Show the file in Finder, best effort; skipped when TAILORED_NO_REVEAL=1."""
    if os.environ.get("TAILORED_NO_REVEAL") == "1":
        return
    try:
        _run_reveal(["open", "-R", str(path)])
    except Exception:
        pass


class ExportFileError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def existing_export(profile_id: str, path: Any) -> Path:
    """``path`` resolved, when it is a PDF directly inside the profile's exports folder.

    ExportFileError codes: ``bad_request`` (anything else: another folder, another profile's
    exports, not a PDF), ``not_found`` (the file is no longer there).
    """
    if not isinstance(path, str) or not path:
        raise ExportFileError("bad_request", "Only an exported PDF can be shown")
    folder = (paths.profile_files_dir(profile_id) / "exports").resolve()
    real = Path(path).resolve()
    if real.parent != folder or real.suffix.lower() != ".pdf":
        raise ExportFileError("bad_request", "Only an exported PDF can be shown")
    if not real.is_file():
        raise ExportFileError("not_found", "The exported file is no longer there")
    return real
