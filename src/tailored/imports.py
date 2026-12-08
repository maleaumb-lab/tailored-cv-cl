"""Make a kept file (source_files.py) editable: read it, structure it, show it, save it.

An import lives in memory until it is confirmed or discarded; nothing is written to the
profile before ``confirm``. ``Store`` keeps the imports of the running app; every call names
the profile, and an import of another profile is ``not_found``.

    start     -> reading the file (a task: import_extract + import_parse), then ``view``
    update    -> another kind, language, template, or the photo left out (local parse again)
    move      -> a line moved by hand to another part (import_moves.py); ``undo_move`` goes back
    use_ai    -> the document an AI answer gives (import_ai.py); ``undo_ai`` goes back
    confirm   -> documents.create (+ the photo), the App log entry with the source file;
                 refused with ``check_failed`` while the words differ, unless the person
                 confirmed after seeing what differs (``save_anyway``)
"""
from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import activity, documents, import_ai, import_extract, import_moves, import_parse, paths, source_files
from . import content as model
from .doc_templates import TEMPLATES

KINDS = ("resume", "letter")
MAX_KEPT = 6  # imports kept in memory per profile (the least recently used is dropped, never the one shown)
MAX_UNDO = 50
PHOTO_PLACEHOLDER = "imported-photo.png"  # in the review only; confirm writes the real file
_TITLE_CLEAN = re.compile(r"[\x00-\x1f\x7f]+")
_I18N = Path(__file__).resolve().parent / "ui" / "i18n"
UNTITLED_KEY = "import.untitled"
_UNTITLED_FALLBACK = {"en": "Imported document", "fr": "Document importé"}


class ImportFailure(Exception):
    def __init__(self, code: str, message: str = "", data: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message or code)
        self.code = code
        self.data = data


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def untitled(language: str) -> str:
    """The interface's word for an imported document without a name, in ``language``."""
    try:
        table = json.loads((_I18N / ("%s.json" % language)).read_text(encoding="utf-8"))
        return str(table[UNTITLED_KEY])
    except Exception:
        return _UNTITLED_FALLBACK.get(language, _UNTITLED_FALLBACK["en"])


def title_from_name(name: str, language: str = "en") -> str:
    stem = Path(str(name)).stem if name else ""
    stem = " ".join(_TITLE_CLEAN.sub(" ", stem.replace("_", " ")).split())
    return stem[: documents.MAX_TITLE_LENGTH].strip() or untitled(language)


class Import:
    def __init__(self, profile_id: str, file_row: Dict[str, Any], kind: str) -> None:
        self.id = uuid.uuid4().hex
        self.profile_id = profile_id
        self.file_id = file_row["id"]
        self.file_name = file_row["original_name"]
        self.extension = file_row["extension"]
        self.zone_kind = file_row["kind"]
        self.kind = kind
        self.language = "en"
        self.template = "classic"
        self.use_photo = True
        self.extracted: Optional[Dict[str, Any]] = None
        self.guessed_kind: Optional[str] = None
        self.local: Optional[Dict[str, Any]] = None
        self.result: Optional[Dict[str, Any]] = None
        self.ai: Optional[Dict[str, Any]] = None  # the AI's report when its version is shown
        self.proposal_id: Optional[str] = None
        self.ai_task: Optional[str] = None
        self.history: List[Dict[str, Any]] = []  # the states before each move (undo)
        self.moves = 0
        self.created = _now()
        self.used = self.created
        self.cancel = threading.Event()
        self.dropped: List[str] = []  # older imports dropped to make room (told once)

    @property
    def wrapped(self) -> bool:
        return bool(self.extracted) and self.extracted["file_type"] in ("pdf", "pages")


class Store:
    def __init__(self) -> None:
        self._items: Dict[str, Import] = {}
        self._shown: Dict[str, str] = {}  # profile -> the import on the review screen
        self._lock = threading.Lock()

    def add(self, item: Import) -> None:
        """Keep ``item``; past MAX_KEPT, the least recently used import of the profile is
        dropped (never the one shown on the review screen), and the new one says so."""
        with self._lock:
            mine = [i for i in self._items.values() if i.profile_id == item.profile_id]
            shown = self._shown.get(item.profile_id)
            spare = sorted((i for i in mine if i.id != shown), key=lambda i: i.used)
            for old in spare[: max(0, len(mine) - MAX_KEPT + 1)]:
                self._items.pop(old.id, None)
                old.cancel.set()
                if old.result is not None:
                    item.dropped.append(old.file_name)
            self._items[item.id] = item

    def get(self, profile_id: str, import_id: Any, shown: bool = False) -> Import:
        with self._lock:
            item = self._items.get(import_id) if isinstance(import_id, str) else None
            if item is None or item.profile_id != profile_id:
                raise ImportFailure("not_found", "This import is no longer open")
            item.used = _now()
            if shown:
                self._shown[profile_id] = item.id
        return item

    def drop(self, profile_id: str, import_id: Any) -> None:
        item = self.get(profile_id, import_id)
        with self._lock:
            self._items.pop(item.id, None)
            if self._shown.get(profile_id) == item.id:
                self._shown.pop(profile_id, None)
        item.cancel.set()

    def pending(self, profile_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            mine = [i for i in self._items.values() if i.profile_id == profile_id and i.result is not None]
        return [{"id": i.id, "file_name": i.file_name, "kind": i.kind} for i in sorted(mine, key=lambda i: i.created)]

    def any_pending(self) -> bool:
        """An import read but neither saved nor discarded (asked about before quitting)."""
        with self._lock:
            return any(i.result is not None for i in self._items.values())


# ---------------------------------------------------------------------------
# Reading and structuring


def new_import(conn: sqlite3.Connection, profile_id: str, file_id: Any, kind: Any = None) -> Import:
    row = next((f for f in source_files.list_all(conn, profile_id) if f["id"] == file_id), None)
    if row is None:
        raise ImportFailure("not_found", "File not found")
    if kind is not None and kind not in KINDS:
        raise ImportFailure("bad_request", "The kind must be resume or letter")
    return Import(profile_id, row, kind or row["kind"])


def read(conn: sqlite3.Connection, item: Import, report: Callable[[str, Optional[float]], None]) -> None:
    """Read the stored file and structure it (in the task runner, never on the UI's thread)."""
    report("import.stage.reading", 0.1)
    try:
        path = source_files.path_of(conn, item.profile_id, item.file_id)
    except source_files.SourceFileError as exc:
        raise ImportFailure(exc.code, str(exc))
    try:
        extracted = import_extract.extract(path, item.extension, stop=item.cancel.is_set)
    except import_extract.ImportError as exc:
        raise ImportFailure(exc.code, str(exc))
    if item.cancel.is_set():
        raise ImportFailure("import_cancelled", "The import was cancelled.")
    report("import.stage.structuring", 0.6)
    item.extracted = extracted
    item.guessed_kind = import_parse.guess_kind(extracted["lines"])
    item.language = import_parse.guess_language_of(extracted["lines"])
    _parse(item)
    report("import.stage.structuring", 0.9)


def _parse(item: Import) -> None:
    assert item.extracted is not None
    try:
        item.local = import_parse.parse(item.extracted["lines"], item.kind, item.language, wrapped=item.wrapped)
    except import_parse.TooLong as exc:
        raise ImportFailure("import_too_long_" + item.kind, str(exc))
    item.result = item.local
    item.ai = None
    item.history = []


def update(item: Import, choices: Any) -> None:
    if item.extracted is None:
        raise ImportFailure("not_pending", "The file is still being read")
    if not isinstance(choices, dict):
        raise ImportFailure("bad_request", "The choices must be an object")
    kind = choices.get("kind", item.kind)
    language = choices.get("language", item.language)
    template = choices.get("template", item.template)
    use_photo = choices.get("use_photo", item.use_photo)
    if kind not in KINDS or language not in model.LANGUAGES or template not in TEMPLATES or not isinstance(use_photo, bool):
        raise ImportFailure("bad_request", "Unknown choice")
    if kind != item.kind or language != item.language:
        before = (item.kind, item.language, item.local, item.result, item.ai, item.history)
        item.kind, item.language = kind, language
        try:
            _parse(item)
        except ImportFailure:
            item.kind, item.language, item.local, item.result, item.ai, item.history = before
            raise
    item.template, item.use_photo = template, use_photo


def _build(item: Import, roles: Dict[str, Any]) -> Dict[str, Any]:
    assert item.extracted is not None
    lines = item.extracted["lines"]
    try:
        if item.kind == "letter":
            return import_parse.build_letter(lines, item.language, roles, wrapped=item.wrapped)
        return import_parse.build_resume(lines, item.language, roles, wrapped=item.wrapped)
    except import_parse.TooLong as exc:
        raise ImportFailure("import_too_long_" + item.kind, str(exc))


def move(item: Import, n: Any, target: Any) -> None:
    """Line ``n`` moved by hand to ``target`` (see import_moves.py); undoable."""
    if item.result is None or item.extracted is None:
        raise ImportFailure("not_pending", "The file is still being read")
    order = [line["n"] for line in item.extracted["lines"]]
    if not isinstance(n, int) or isinstance(n, bool) or n not in order:
        raise ImportFailure("bad_request", "No such line")
    try:
        roles = import_moves.move(item.result.get("roles") or {}, item.kind, n, target, order)
    except import_moves.MoveError as exc:
        raise ImportFailure("bad_request", str(exc))
    result = _build(item, roles)
    item.history.append({"result": item.result})
    del item.history[:-MAX_UNDO]
    item.result = result
    item.moves += 1


def undo_move(item: Import) -> None:
    if not item.history:
        raise ImportFailure("not_pending", "Nothing to undo")
    item.result = item.history.pop()["result"]


def use_ai(item: Import, answer: Any) -> None:
    """Show the document the AI's answer gives (it replaces the local one; undo_ai goes back)."""
    if item.extracted is None or item.local is None:
        raise ImportFailure("not_pending", "The file is still being read")
    answer = dict(answer) if isinstance(answer, dict) else answer
    model_used = answer.pop("_model", None) if isinstance(answer, dict) else None
    try:
        result = import_ai.apply_answer(item.extracted, answer, item.language, wrapped=item.wrapped)
    except import_parse.TooLong as exc:
        raise import_ai.ImportAnswerError([str(exc)])
    report = dict(result["ai"])
    report["changes"] = import_ai.changes(item.local, result)
    report["model"] = model_used
    report["task"] = item.ai_task
    item.kind = result["kind"]
    item.language = result["language"]
    if report.get("template") in TEMPLATES:
        item.template = report["template"]
    item.result = result
    item.ai = report
    item.history = []


def undo_ai(item: Import) -> None:
    """Back to the local parser's document (its kind and language)."""
    if item.local is None:
        raise ImportFailure("not_pending", "The file is still being read")
    item.kind = item.local["kind"]
    item.language = item.local["language"]
    item.result = item.local
    item.ai = None
    item.history = []


def ai_request(item: Import, layout: bool) -> Dict[str, Any]:
    """The task, the request's data for the AI (contact details withheld) and what was withheld."""
    if item.extracted is None or item.local is None:
        raise ImportFailure("not_pending", "The file is still being read")
    payload, mapping = import_ai.build_payload(item.extracted, item.local, item.kind, item.language)
    return {"task": import_ai.LAYOUT_TASK if layout else import_ai.TASK, "payload": payload,
            "withheld": import_ai.withheld_summary(mapping)}


# ---------------------------------------------------------------------------
# What the review screen shows


def _photo_url(item: Import) -> Optional[str]:
    photo = (item.extracted or {}).get("photo")
    if not photo or item.kind != "resume":
        return None
    return "data:%s;base64,%s" % (photo["mime"], base64.b64encode(photo["data"]).decode("ascii"))


def _literal(text: str) -> bool:
    return any(mark in text for mark in ("*", "[", "]"))


def view(item: Import) -> Dict[str, Any]:
    if item.result is None or item.extracted is None:
        return {"id": item.id, "ready": False, "file_name": item.file_name}
    result = item.result
    content = dict(result["content"])
    photo_url = _photo_url(item)
    if item.kind == "resume":
        header = dict(content["header"])
        header["photo"] = PHOTO_PLACEHOLDER if (photo_url and item.use_photo) else None
        content["header"] = header
    lines = [
        {
            "n": line["n"],
            "page": line["page"],
            "text": line["text"],
            "source": line.get("source") or "body",
            "literal": "rich" not in line and _literal(line["text"]),
            "paths": result["placement"].get(str(line["n"]), []),
            "to_sort": line["n"] in result["to_sort"],
        }
        for line in item.extracted["lines"]
    ]
    texts = {line["n"]: line["text"] for line in item.extracted["lines"]}
    dropped, item.dropped = item.dropped, []
    return {
        "id": item.id,
        "ready": True,
        "file_id": item.file_id,
        "file_name": item.file_name,
        "file_type": item.extracted["file_type"],
        "pages": item.extracted["pages"],
        "title": title_from_name(item.file_name, item.language),
        "kind": item.kind,
        "zone_kind": item.zone_kind,
        "guessed_kind": item.guessed_kind,
        "language": item.language,
        "template": item.template,
        "content": content,
        "lines": lines,
        "to_sort": len(result["to_sort"]),
        "to_sort_lines": list(result["to_sort"]),
        "dropped_words": result["separators"],
        "notes": result["notes"],
        "check": result["check"],
        "source_check": item.extracted.get("source_check") or {"kind": item.extracted["file_type"], "ok": None},
        "warnings": list(item.extracted.get("warnings") or []),
        "hyphen_joins": result.get("hyphen_joins", 0),
        "outline": import_moves.outline(result.get("roles") or {}, item.kind, texts),
        "can_undo_move": bool(item.history),
        "photo_url": photo_url,
        "use_photo": item.use_photo,
        "layout_warning": item.extracted["file_type"] in ("pdf", "pages"),
        "ai": item.ai,
        "dropped_imports": dropped,
    }


# ---------------------------------------------------------------------------
# Saving


def differences(item: Import) -> Dict[str, Any]:
    """What differs between the file and the document, for the second confirmation; empty
    when both checks pass."""
    assert item.result is not None and item.extracted is not None
    out: Dict[str, Any] = {}
    check = item.result["check"]
    if not check["ok"]:
        out["document"] = {"missing": check["missing"], "extra": check["extra"]}
    source = item.extracted.get("source_check") or {}
    if source.get("ok") is False:
        out["file"] = {"missing": source.get("missing", []), "extra": source.get("extra", [])}
    return out


def _write_photo(profile_id: str, photo: Dict[str, Any]) -> str:
    suffix = ".png" if photo["mime"] == "image/png" else ".jpg"
    name = "photo-%s%s" % (uuid.uuid4().hex[:8], suffix)
    target = paths.profile_photos_dir(profile_id) / name
    with open(str(target), "xb") as handle:
        handle.write(photo["data"])
    return name


def confirm(conn: sqlite3.Connection, item: Import, title: Any, save_anyway: bool = False) -> Dict[str, Any]:
    """Save the reviewed document in the profile (with the photo when kept) and log it with the
    file it came from. Returns the new document's summary. While the words of the file and of
    the document differ, refused with ``check_failed`` (its data: what differs) unless
    ``save_anyway`` is True (the person saw the differences and confirmed)."""
    if item.result is None or item.extracted is None:
        raise ImportFailure("not_pending", "The file is still being read")
    differ = differences(item)
    if differ and save_anyway is not True:
        raise ImportFailure("check_failed", "The words of the document differ from the file's", differ)
    clean = title.strip() if isinstance(title, str) and title.strip() else title_from_name(item.file_name, item.language)
    content = dict(item.result["content"])
    photo_name = None
    photo = item.extracted.get("photo")
    try:
        if item.kind == "resume":
            header = dict(content["header"])
            if photo and item.use_photo:
                photo_name = _write_photo(item.profile_id, photo)
            header["photo"] = photo_name
            content["header"] = header
        created = documents.create(
            conn, item.profile_id, item.kind, clean, item.language, content, template=item.template
        )
    except BaseException:
        if photo_name:
            try:
                os.unlink(str(paths.profile_photos_dir(item.profile_id) / photo_name))
            except OSError:
                pass
        raise
    activity.log(
        conn, item.profile_id, "document_created", created["id"],
        {
            "title": created["title"],
            "imported_from": item.file_id,
            "file": item.file_name,
            "to_sort": len(item.result["to_sort"]),
            "ai": bool(item.ai),
            "moves": item.moves,
            "saved_despite_differences": bool(differ),
        },
    )
    return created
