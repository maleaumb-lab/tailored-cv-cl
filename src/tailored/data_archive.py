"""Download a profile's data as one .zip, and import such a file into a profile.

The archive holds ``manifest.json`` (``{"app": "tailored-cv-cl", "format": 1, ...}``),
``notes/<key>.md`` for every topic with notes, ``documents/<title>.json`` (résumé content
JSON) for each résumé and ``letters/<title>.json`` for each cover letter (its manifest entry
says ``"kind": "letter"``; an archive made before letters has no letters/ and imports as
before). Import never extracts: it reads each allowed member into memory within
fixed limits, checks it, then appends notes through ``notes.append`` (built from a fixed topic
key) and adds documents through ``documents.create``. Nothing from the archive becomes a path.
"""
from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import content as content_model
from . import documents, label_groups, notes, paths
from .content import ContentError
from .documents import DocumentError
from .label_groups import LabelGroupError
from .notes import NotesError
from . import job_spotter  # Job Spotter: spotter/ holds the offers and the targets

APP_ID = "tailored-cv-cl"
FORMAT = 1
MAX_MEMBER = 5 * 1024 * 1024
MAX_TOTAL = 50 * 1024 * 1024
MAX_MEMBERS = 500
MAX_NAME = 80

_UNSAFE_CHARS = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]')
_TEMPLATE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")  # as documents.py
_NOTE_KEYS = notes.TOPIC_KEYS + (notes.INBOX,)


class ArchiveError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


def _file_name(name: str) -> str:
    """A name safe for a file: no separators, no control characters, not hidden."""
    clean = _UNSAFE_CHARS.sub("-", name).strip().strip(".").strip()
    return clean[:MAX_NAME].strip()


def archive_name(profile_name: str, stamp: str) -> str:
    """``tailored-data-<profile name>-<YYYYMMDD>.zip``."""
    return "tailored-data-%s-%s.zip" % (_file_name(profile_name) or "profile", stamp)


# ---------- export ----------


def _write_members(path: Path, members: List[Tuple[str, bytes]]) -> None:
    with zipfile.ZipFile(str(path), "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members:
            zf.writestr(name, data)


def export_zip(conn, profile_id: str, out_path: Path) -> Dict[str, Any]:
    out_path = Path(out_path)
    members: List[Tuple[str, bytes]] = []
    note_count = 0
    note_keys = []
    for key in _NOTE_KEYS:
        blocks = notes.read_topic(profile_id, key)["blocks"]
        if blocks:
            members.append(("notes/%s.md" % key, notes.serialise(key, blocks).encode("utf-8")))
            note_count += len(blocks)
            note_keys.append(key)

    listed = documents.list_all(conn, profile_id, "resume")
    letters = documents.list_all(conn, profile_id, "letter")  # Cover Letter Editor
    described = []
    # Résumés in documents/, cover letters in letters/ (an archive made before letters existed
    # has only documents/ and no "kind" in its manifest: it imports as before).
    for kind, folder, fallback, summaries in (
        ("resume", "documents", "resume", listed),
        ("letter", "letters", "letter", letters),
    ):
        used = set()
        for summary in summaries:
            full = documents.get(conn, profile_id, summary["id"])
            base = _file_name(summary["title"]) or fallback
            name, n = base, 2
            while name.casefold() in used:
                name, n = "%s (%d)" % (base, n), n + 1
            used.add(name.casefold())
            member = "%s/%s.json" % (folder, name)
            members.append((member, json.dumps(full["content"], ensure_ascii=False, indent=2).encode("utf-8")))
            described.append(
                {
                    "file": member,
                    "kind": kind,
                    "title": summary["title"],
                    "language": summary["language"],
                    "template": summary["template"],
                    "category": summary["category"],
                    "company": summary["company"],
                    "role": summary["role"],
                    "industry": summary["industry"],
                }
            )

    spotter = job_spotter.archive_members(conn, profile_id)  # Job Spotter (none: as before)
    members.extend(spotter)
    manifest = {
        "app": APP_ID,
        "format": FORMAT,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "notes": note_keys,
        "documents": described,
    }
    if spotter:
        manifest["spotter"] = [name for name, _ in spotter]
    # Keyword labels: the profile's groups (the labels are in each document's content and name
    # their group by id). Left out when there is none, so the manifest is as before.
    groups = label_groups.list_groups(conn, profile_id)
    if groups:
        manifest["label_groups"] = [{"id": g["id"], "name": g["name"], "color": g["color"]} for g in groups]
    members.insert(0, ("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(out_path.parent), prefix=".tailored-data-", suffix=".tmp")
    os.close(fd)
    try:
        _write_members(Path(tmp), members)
        os.replace(tmp, str(out_path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    result = {"path": str(out_path), "notes": note_count, "documents": len(listed), "letters": len(letters)}
    if spotter:
        result["offers"] = conn.execute("SELECT COUNT(*) FROM job_offers WHERE profile_id = ?", (profile_id,)).fetchone()[0]
    return result


# ---------- import ----------


def _ignored(name: str) -> bool:
    """Files the Finder adds when zipping, and folder entries: skipped without a word."""
    base = name.rstrip("/").rsplit("/", 1)[-1]
    return name.endswith("/") or name.startswith("__MACOSX/") or base in (".DS_Store", "Thumbs.db")


def _safe_name(name: str) -> bool:
    if not name or "\x00" in name or "\\" in name or name.startswith("/"):
        return False
    parts = name.split("/")
    if ":" in parts[0]:
        return False
    return all(part not in ("", ".", "..") for part in parts)


def _classify(rel: str) -> Optional[Tuple[str, str]]:
    parts = rel.split("/")
    if len(parts) != 2:
        return None
    folder, file = parts
    if folder == "notes" and file.endswith(".md") and file[:-3] in _NOTE_KEYS:
        return ("note", file[:-3])
    if folder == "documents" and file.endswith(".json") and len(file) > 5 and not file.startswith("."):
        return ("document", file[:-5])
    if folder == "letters" and file.endswith(".json") and len(file) > 5 and not file.startswith("."):
        return ("letter", file[:-5])
    if job_spotter.is_archive_member(rel):
        return ("spotter", file[:-5])
    return None


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    return stat.S_ISLNK(info.external_attr >> 16)


def _read(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> Optional[bytes]:
    """The member's bytes, at most MAX_MEMBER + 1 of them; None when it cannot be read."""
    try:
        with zf.open(info) as fh:
            return fh.read(MAX_MEMBER + 1)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError, ValueError):
        return None


def _manifest(zf: zipfile.ZipFile, info: Optional[zipfile.ZipInfo]) -> Dict[str, Any]:
    refused = ArchiveError("not_our_archive", "This file was not made by Tailored CV + CL's Download my data")
    if info is None or info.file_size > MAX_MEMBER:
        raise refused
    data = _read(zf, info)
    try:
        value = json.loads(data.decode("utf-8-sig")) if data is not None else None
    except (UnicodeDecodeError, ValueError, RecursionError):  # RecursionError: nested too deep
        raise refused
    if (
        not isinstance(value, dict)
        or value.get("app") != APP_ID
        or type(value.get("format")) is not int
        or value.get("format") != FORMAT
    ):
        raise refused
    return value


def _meta_text(value: Any, limit: int) -> Optional[str]:
    if not isinstance(value, str):
        return None
    clean = value.strip()
    return clean if clean and len(clean) <= limit else None


def _document_meta(entry: Any, stem: str, untitled: str = "Imported résumé") -> Dict[str, Any]:
    entry = entry if isinstance(entry, dict) else {}
    category = _meta_text(entry.get("category"), documents.MAX_META_LENGTH)
    template = entry.get("template")
    return {
        "title": _meta_text(entry.get("title"), documents.MAX_TITLE_LENGTH)
        or (stem.strip()[: documents.MAX_TITLE_LENGTH].strip() or untitled),
        "template": template if isinstance(template, str) and _TEMPLATE_RE.match(template) else "classic",
        "category": category if category in documents.CATEGORIES else None,
        "company": _meta_text(entry.get("company"), documents.MAX_META_LENGTH),
        "role": _meta_text(entry.get("role"), documents.MAX_META_LENGTH),
        "industry": _meta_text(entry.get("industry"), documents.MAX_META_LENGTH),
    }


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _import_groups(conn, profile_id: str, manifest: Dict[str, Any], warnings: List[Dict[str, str]]) -> Dict[str, str]:
    """Keyword labels: the archive's groups, each attached to the profile's group of the same
    name (ignoring case) or made. Returns archive group id -> this profile's group id. An
    archive without groups gives {} (its documents' labels are then dropped on import)."""
    raw = manifest.get("label_groups")
    raw = raw if isinstance(raw, list) else []
    out: Dict[str, str] = {}
    # A profile holds at most MAX_GROUPS groups: a longer list is never read past that, and
    # whatever is not imported is one summary warning (a hostile list costs nothing).
    skipped = max(0, len(raw) - label_groups.MAX_GROUPS)
    for i, item in enumerate(raw[: label_groups.MAX_GROUPS]):
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not isinstance(item.get("name"), str):
            skipped += 1
            continue
        try:
            group = label_groups.find_or_create(conn, profile_id, item["name"], item.get("color"))
        except LabelGroupError as exc:
            if exc.code == "too_many_groups":
                skipped += label_groups.MAX_GROUPS - i
                break
            skipped += 1
            continue
        out[item["id"]] = group["id"]
    if skipped:
        warnings.append({"code": "label_groups_skipped", "name": str(skipped)})
    return out


def _attach_labels(content: Dict[str, Any], groups: Dict[str, str]) -> None:
    """A document's labels name this profile's groups; a label of an unknown group goes."""
    if not isinstance(content.get("labels"), list):
        return
    kept = []
    for label in content["labels"]:
        if label.get("group_id") in groups:
            kept.append(dict(label, group_id=groups[label["group_id"]]))
    content["labels"] = kept


def import_zip(conn, profile_id: str, zip_path: Path) -> Dict[str, Any]:
    """Append the archive's notes to the same topics and add its résumés as new documents.

    Refused as a whole (``ArchiveError``): not a zip, more than MAX_MEMBERS members, more than
    MAX_TOTAL bytes (on disk or unpacked), no manifest of this app. Skipped with a warning ``{"code", "name"}``: any
    other member that is unsafe, unknown, a link, too big, not text, or not a résumé.
    Notes already there (same text) and résumés already there (same title and content) are
    skipped, so importing the same file twice adds nothing.
    """
    unreadable = ArchiveError("bad_archive", "This file is not a .zip archive that can be read")
    try:
        size = os.path.getsize(str(zip_path))
    except OSError:
        raise unreadable
    if size > MAX_TOTAL:  # refused before zipfile reads anything
        raise ArchiveError("archive_too_big", "The archive is bigger than 50 MB")
    try:
        zf = zipfile.ZipFile(str(zip_path))
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile, ValueError):
        raise unreadable
    warnings: List[Dict[str, str]] = []
    note_items: List[Tuple[str, str, str]] = []
    doc_items: List[Tuple[str, str, Any]] = []
    spotter_items: List[Tuple[str, bytes]] = []
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_MEMBERS:
            raise ArchiveError("too_many_files", "The archive holds more than %d files" % MAX_MEMBERS)
        if sum(i.file_size for i in infos) > MAX_TOTAL:
            raise ArchiveError("archive_too_big", "The archive is bigger than 50 MB once unpacked")
        names = [i.filename for i in infos]
        prefix = ""
        if "manifest.json" not in names:
            # A Finder "Compress" of the unzipped folder puts everything under one folder.
            tops = [n for n in names if n.count("/") == 1 and n.endswith("/manifest.json")
                    and not n.startswith("__MACOSX/") and _safe_name(n)]
            if len(tops) == 1:
                prefix = tops[0][: -len("manifest.json")]
        manifest_name = prefix + "manifest.json"
        manifest = _manifest(zf, next((i for i in infos if i.filename == manifest_name), None))

        total = 0
        for info in infos:
            name = info.filename
            if name == manifest_name or _ignored(name):
                continue
            if not _safe_name(name):
                warnings.append({"code": "unsafe_name", "name": name})
                continue
            found = _classify(name[len(prefix):]) if name.startswith(prefix) else None
            if found is None:
                warnings.append({"code": "unknown_file", "name": name})
                continue
            if _is_symlink(info):
                warnings.append({"code": "symlink", "name": name})
                continue
            if info.file_size > MAX_MEMBER:
                warnings.append({"code": "too_big", "name": name})
                continue
            data = _read(zf, info)
            if data is None:
                warnings.append({"code": "unreadable", "name": name})
                continue
            if len(data) > MAX_MEMBER:
                warnings.append({"code": "too_big", "name": name})
                continue
            total += len(data)
            if total > MAX_TOTAL:
                raise ArchiveError("archive_too_big", "The archive is bigger than 50 MB once unpacked")
            kind, stem = found
            if kind == "spotter":  # Job Spotter: read after the documents
                spotter_items.append((name[len(prefix):], data))
                continue
            if kind == "note":
                try:
                    text = data.decode("utf-8-sig")
                except UnicodeDecodeError:
                    text = None
                if text is None or "\x00" in text:
                    warnings.append({"code": "not_text", "name": name})
                    continue
                note_items.append((stem, name, text))
            else:
                try:
                    doc_items.append((name[len(prefix):], stem, json.loads(data.decode("utf-8-sig")), kind))
                except (UnicodeDecodeError, ValueError, RecursionError):  # RecursionError: nested too deep
                    warnings.append({"code": "bad_letter" if kind == "letter" else "bad_document", "name": name})

    result = {
        "notes_added": 0, "notes_skipped": 0, "documents_added": 0, "documents_skipped": 0,
        "letters_added": 0, "letters_skipped": 0,
    }
    today = date.today().isoformat()
    for key, name, text in note_items:
        # The inbox keeps whole captured fields (up to MAX_INPUT), a topic notes of MAX_PIECE.
        limit = notes.MAX_INPUT if key == notes.INBOX else notes.MAX_PIECE
        items = []
        for block in notes.parse(text, key, today):
            if len(notes.clean_text(block["text"])) > limit:
                if {"code": "note_too_long", "name": name} not in warnings:
                    warnings.append({"code": "note_too_long", "name": name})
                continue
            items.append((block["text"], "import"))
        try:
            added = notes.append_many(profile_id, key, items, limit=limit)  # one write per file
        except NotesError as exc:
            if exc.code != "topic_full":
                raise
            warnings.append({"code": "topic_full", "name": name})
            continue
        for block in added:
            result["notes_added" if block else "notes_skipped"] += 1

    entries = manifest.get("documents")
    described = {}
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("file"), str):
            described[entry["file"]] = entry
    existing = {
        (kind, d["title"], _canonical(documents.get(conn, profile_id, d["id"])["content"]))
        for kind in ("resume", "letter")
        for d in documents.list_all(conn, profile_id, kind)
    }
    photos = paths.profile_photos_dir(profile_id)
    groups = _import_groups(conn, profile_id, manifest, warnings) if doc_items or manifest.get("label_groups") else {}
    for rel, stem, value, folder_kind in doc_items:
        name = (prefix + rel) if prefix else rel
        # documents/ holds résumés, letters/ cover letters (the folder decides, not the manifest)
        kind = "letter" if folder_kind == "letter" else "resume"
        bad = "bad_letter" if kind == "letter" else "bad_document"
        counter = "letters" if kind == "letter" else "documents"
        try:
            content, _ = content_model.repair_kind(value, kind)
        except ContentError:
            warnings.append({"code": bad, "name": name})
            continue
        if content_model.validate_kind(content, kind):
            warnings.append({"code": bad, "name": name})
            continue
        _attach_labels(content, groups)  # keyword labels: this profile's groups
        if kind == "resume":
            photo = content["header"].get("photo")
            if photo and not (photos / photo).is_file():
                content["header"]["photo"] = None
                content["header"].pop("photo_visible", None)  # nothing left to show or hide
                warnings.append({"code": "photo_dropped", "name": name})
        meta = _document_meta(described.get(rel), stem, "Imported letter" if kind == "letter" else "Imported résumé")
        key = (kind, meta["title"], _canonical(content))
        if key in existing:
            result[counter + "_skipped"] += 1
            continue
        try:
            documents.create(
                conn, profile_id, kind, meta["title"], content["language"], content,
                template=meta["template"], category=meta["category"], company=meta["company"],
                role=meta["role"], industry=meta["industry"],
            )
        except DocumentError:
            warnings.append({"code": bad, "name": name})
            continue
        existing.add(key)
        result[counter + "_added"] += 1
    if spotter_items:  # Job Spotter (an archive without spotter/ imports exactly as before)
        added, spotter_warnings = job_spotter.import_members(conn, profile_id, spotter_items)
        result.update(added)
        warnings.extend(spotter_warnings)
    out: Dict[str, Any] = dict(result)
    out["warnings"] = warnings
    return out
