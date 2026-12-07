"""The JS bridge: every public method returns an envelope and never raises.

pywebview calls these methods on worker threads, so each body runs under
``db.LOCK`` unless it starts a background task or runs an external program
(``claude``, the browser), which must never happen while the lock is held.
"""
from __future__ import annotations

import base64
import binascii
import functools
import json
import logging
import os
import sqlite3
import subprocess
import tempfile
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional
from urllib.parse import urlencode

from . import __version__, clipboard, db, doc_export, documents, paths, pdf_export, profiles
from . import settings, source_files, tasks
from . import content as content_model
from . import selfcheck as diagnostics
from .ai import claude_code, prompting, proposals, registry, service
from .ai.claude_code import ClaudeError
from .ai.copy_paste import correction_request, parse_answer
from .documents import DocumentError
from .profiles import ProfileError
from .source_files import SourceFileError

log = logging.getLogger(__name__)

LANGUAGES = ("en", "fr")
THEMES = ("light", "dark", "system")
# Allowed values per key; a value must also have the same type (True is not 1).
ALLOWED_SETTINGS = {"language": LANGUAGES, "theme": THEMES, "splash": (True, False)}

EXTERNAL_TARGETS = {
    "claude": "https://claude.ai/new",
    "chatgpt": "https://chatgpt.com/",
    "claude_code_install": "https://code.claude.com/docs/en/setup",
}

# Every code an envelope can carry; the UI has an "error.<code>" message for each.
ERROR_CODES = (
    # profiles.ProfileError
    "name_empty",
    "name_too_long",
    "name_taken",
    "confirm_mismatch",
    "not_found",
    # documents.DocumentError (not_found is shared with the profile errors above)
    "invalid_content",
    "title_empty",
    "title_too_long",
    "invalid_meta",
    # source_files.SourceFileError (not_found and bad_request are shared with other errors)
    "bad_type",
    "bad_file",
    "too_big",
    "empty_file",
    "cancelled",
    # claude_code.ClaudeError
    "not_installed",
    "not_logged_in",
    "timeout",
    "failed",
    "bad_output",
    # this module
    "no_profile",
    "bad_setting",
    "bad_target",
    "bad_mode",
    "bad_task",
    "bad_payload",
    "no_ai",
    "bad_answer",
    "not_pending",
    "not_retryable",
    "task_running",
    "unsupported_os",
    "export_failed",
    "bad_request",
    "too_long",
    "copy_failed",
    "bad_photo",
    "internal",
)


class ApiError(Exception):
    def __init__(self, code: str, message: str = "", data: Any = None) -> None:
        super().__init__(message or code)
        self.code = code
        self.data = data


class TaskFailed(Exception):
    """Raised by a task worker; its text is only the error code."""


def reduce_language(preferred: Iterable[str]) -> str:
    """First of the user's languages that the app speaks, else English."""
    for tag in preferred:
        base = str(tag).replace("_", "-").split("-")[0].lower()
        if base in LANGUAGES:
            return base
    return "en"


def system_language() -> str:
    preferred: List[str] = []
    try:
        from Foundation import NSLocale  # pyobjc, installed with pywebview on macOS

        preferred = [str(x) for x in NSLocale.preferredLanguages()]
    except Exception:
        pass
    if not preferred:
        for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
            if os.environ.get(var):
                preferred.append(os.environ[var])
                break
    return reduce_language(preferred)


def _error(code: str, message: str, data: Any = None) -> Dict[str, Any]:
    body: Dict[str, Any] = {"code": code, "message": message or code}
    if data is not None:
        body["data"] = data
    return {"ok": False, "error": body}


def _endpoint(locked: bool = True) -> Callable:
    """Wrap a method so it returns the envelope, under the db lock if asked."""

    def decorate(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def wrapper(self: "Api", *args: Any, **kwargs: Any) -> Dict[str, Any]:
            try:
                if locked:
                    with db.LOCK:
                        data = fn(self, *args, **kwargs)
                else:
                    data = fn(self, *args, **kwargs)
                return {"ok": True, "data": data}
            except ApiError as exc:
                return _error(exc.code, str(exc), exc.data)
            except DocumentError as exc:
                return _error(exc.code, str(exc), {"errors": exc.errors} if exc.errors else None)
            except (ProfileError, ClaudeError, SourceFileError) as exc:
                return _error(exc.code, str(exc))
            except Exception as exc:
                log.exception("Api.%s failed", fn.__name__)
                return _error("internal", "%s: %s" % (exc.__class__.__name__, exc))

        return wrapper

    return decorate


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _source_kind(kind: Any) -> str:
    if kind not in source_files.KINDS:
        raise ApiError("bad_request", "The kind must be resume or letter")
    return str(kind)


def _decode_upload(data: Any) -> bytes:
    """Bytes from the page's base64 text. The size is checked before and after decoding."""
    if not isinstance(data, str):
        raise ApiError("bad_payload", "The file data must be text")
    if len(data) > (source_files.MAX_BYTES + 2) // 3 * 4 + 4:
        raise ApiError("too_big", "The file is larger than 25 MB")
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise ApiError("bad_payload", "The file data is not valid")
    if len(raw) > source_files.MAX_BYTES:
        raise ApiError("too_big", "The file is larger than 25 MB")
    if not raw:
        raise ApiError("empty_file", "The file is empty")
    return raw


def _proof_mismatch(measured: Dict[str, Any]) -> str:
    """Why a PDF proof does not count as working, with what was measured."""
    count = measured.get("pages") or 0
    pages = "1 page" if count == 1 else "%d pages" % count
    size = measured.get("page_size")
    if size:
        found = "%s, first page %s x %s pt" % (pages, size[0], size[1])
    else:
        found = pages
    width, height = pdf_export.paper_size("A4")
    return "The PDF came out wrong: it has %s; expected 3 pages of %d x %d pt." % (
        found, round(width), round(height)
    )


class Api:
    def __init__(self, conn: Optional[sqlite3.Connection] = None) -> None:
        self._conn = conn if conn is not None else db.open_db()
        tasks.mark_interrupted(self._conn)
        self._runner = tasks.TaskRunner(self._conn)
        self._active_id: Optional[str] = None
        self._ai_cache: Optional[dict] = None
        self._window: Any = None
        # task kind -> factory(input) -> fn(report), used by task_retry
        self._task_factories: Dict[str, Callable[[Any], Callable]] = {
            "ai": self._ai_task_fn,
        }

    def attach_window(self, window: Any) -> None:
        self._window = window

    # pywebview exposes every public method to JS; this one stays Python-only.
    attach_window._serializable = False  # type: ignore[attr-defined]

    # ---------- internals ----------

    def _refresh_ai(self) -> dict:
        state = service.ai_state(self._conn)
        self._ai_cache = state
        return state

    def _profile_id(self) -> str:
        if self._active_id is None:
            raise ApiError("no_profile", "Open a profile first")
        return self._active_id

    def _owns(self, profile_id: Optional[str]) -> bool:
        return profile_id is None or profile_id == self._active_id

    def _owned_task(self, task_id: Any) -> Dict[str, Any]:
        if not isinstance(task_id, str):
            raise ApiError("not_found", "Task not found")
        try:
            view = self._runner.get(task_id)
        except KeyError:
            raise ApiError("not_found", "Task not found")
        if not self._owns(view["profile_id"]):
            raise ApiError("not_found", "Task not found")
        return view

    def _owned_proposal(self, proposal_id: Any) -> Dict[str, Any]:
        if not isinstance(proposal_id, str):
            raise ApiError("not_found", "Proposal not found")
        try:
            proposal = proposals.get(self._conn, proposal_id)
        except KeyError:
            raise ApiError("not_found", "Proposal not found")
        if not self._owns(proposal["profile_id"]):
            raise ApiError("not_found", "Proposal not found")
        return proposal

    def _ai_task_fn(self, input: Any) -> Callable:
        proposal_id = input.get("proposal_id") if isinstance(input, dict) else None

        def run(report: Callable[[str, Optional[float]], None]) -> dict:
            # TaskRunner stores str(exc) as the task error: keep it a code the UI translates.
            try:
                proposal = proposals.get(self._conn, proposal_id)
                value = service.run_connected(proposal["task"], proposal["request"], report)
                proposals.record_answer(self._conn, proposal_id, json.dumps(value), value)
                return value
            except ClaudeError as exc:
                raise TaskFailed(exc.code) from exc
            except Exception as exc:
                log.exception("AI task failed")
                raise TaskFailed("internal") from exc

        return run

    # ---------- launch ----------

    @_endpoint(locked=False)
    def boot(self) -> Dict[str, Any]:
        ai = self._refresh_ai()  # runs `claude auth status`: outside the lock
        with db.LOCK:
            self._active_id = None  # the picker always shows at launch
            language = settings.get(self._conn, "language")
            if language not in LANGUAGES:
                language = system_language()
            theme = settings.get(self._conn, "theme", "system")
            if theme not in THEMES:
                theme = "system"
            return {
                "version": __version__,
                "language": language,
                "theme": theme,
                "splash": settings.get(self._conn, "splash", True) is not False,
                "profiles": profiles.list_all(self._conn),
                "active_profile": None,
                "ai": ai,
                "interrupted": tasks.list_interrupted(self._conn, None),
                "data_dir": str(paths.data_dir()),
            }

    # ---------- profiles ----------

    @_endpoint()
    def profiles_list(self) -> List[Dict[str, object]]:
        return profiles.list_all(self._conn)

    @_endpoint()
    def profile_create(self, name: Any) -> Dict[str, object]:
        return profiles.create(self._conn, _text(name))

    @_endpoint()
    def profile_open(self, profile_id: Any) -> Dict[str, Any]:
        profile = profiles.mark_opened(self._conn, _text(profile_id))
        self._active_id = str(profile["id"])
        interrupted = tasks.list_interrupted(self._conn, None)
        interrupted += tasks.list_interrupted(self._conn, self._active_id)
        return {"profile": profile, "interrupted": interrupted}

    @_endpoint()
    def profile_rename(self, profile_id: Any, name: Any) -> Dict[str, object]:
        return profiles.rename(self._conn, _text(profile_id), _text(name))

    @_endpoint()
    def profile_delete(self, profile_id: Any, typed_name: Any) -> None:
        profiles.delete(self._conn, _text(profile_id), _text(typed_name))
        if profile_id == self._active_id:
            self._active_id = None

    # ---------- documents (the active profile's résumés) ----------

    @_endpoint()
    def documents_list(self, kind: Any) -> List[Dict[str, Any]]:
        return documents.list_all(self._conn, self._profile_id(), kind)

    @_endpoint()
    def document_get(self, document_id: Any) -> Dict[str, Any]:
        return documents.get(self._conn, self._profile_id(), document_id)

    @_endpoint()
    def document_create(self, kind: Any, title: Any, language: Any) -> Dict[str, Any]:
        profile_id = self._profile_id()
        if kind != "resume" or language not in content_model.LANGUAGES:
            raise ApiError("bad_request", "Only résumés in English or French can be created")
        blank = content_model.new_resume(language)
        return documents.create(self._conn, profile_id, kind, title, language, blank)

    @_endpoint()
    def document_save(
        self, document_id: Any, content: Any, template: Any, note: Any = None
    ) -> Dict[str, Any]:
        return documents.save(self._conn, self._profile_id(), document_id, content, template, note)

    @_endpoint()
    def document_rename(self, document_id: Any, title: Any) -> Dict[str, Any]:
        return documents.rename(self._conn, self._profile_id(), document_id, title)

    @_endpoint()
    def document_duplicate(self, document_id: Any, title: Any) -> Dict[str, Any]:
        return documents.duplicate(self._conn, self._profile_id(), document_id, title)

    @_endpoint()
    def document_delete(self, document_id: Any) -> None:
        documents.delete(self._conn, self._profile_id(), document_id)

    @_endpoint()
    def document_set_meta(self, document_id: Any, meta: Any) -> Dict[str, Any]:
        profile_id = self._profile_id()
        if not isinstance(meta, dict) or not set(meta) <= set(documents.META_FIELDS):
            raise ApiError(
                "invalid_meta", "meta must be an object with only: %s" % ", ".join(documents.META_FIELDS)
            )
        return documents.set_meta(
            self._conn, profile_id, document_id, **{k: meta.get(k) for k in documents.META_FIELDS}
        )

    @_endpoint()
    def document_versions(self, document_id: Any) -> List[Dict[str, Any]]:
        return documents.versions(self._conn, self._profile_id(), document_id)

    @_endpoint()
    def document_version_get(self, document_id: Any, version_id: Any) -> Dict[str, Any]:
        return documents.version_get(self._conn, self._profile_id(), document_id, version_id)

    # ---------- source files (the résumé and cover letter files the user brings in) ----------

    @_endpoint(locked=False)
    def source_choose(self, kind: Any) -> Dict[str, Any]:
        """Open the Mac file window, then keep a copy of the chosen file (never under the lock)."""
        profile_id = self._profile_id()
        kind = _source_kind(kind)
        path = self._ask_for_source_file()
        return source_files.add(self._conn, profile_id, kind, path)

    @_endpoint(locked=False)
    def source_add_dropped(self, kind: Any, name: Any, data_base64: Any) -> Dict[str, Any]:
        """A dropped file reaches the page, not Python: the page sends its bytes, base64 encoded."""
        profile_id = self._profile_id()
        kind = _source_kind(kind)
        if not isinstance(name, str):
            raise ApiError("bad_request", "The file name must be text")
        # A name from the page is only ever text: keep the last part, drop any folder.
        clean = name.replace("\\", "/").rsplit("/", 1)[-1]
        extension = source_files.extension_of(clean)
        if extension not in source_files.ALLOWED:
            raise ApiError("bad_type", "Only Word, PDF and Pages files can be added")
        data = _decode_upload(data_base64)
        with tempfile.TemporaryDirectory(prefix="tailored-drop-") as folder:
            staged = Path(folder) / ("upload" + extension)
            staged.write_bytes(data)
            del data
            return source_files.add(self._conn, profile_id, kind, staged, original_name=clean)

    @_endpoint()
    def source_list(self) -> List[Dict[str, Any]]:
        return source_files.list_all(self._conn, self._profile_id())

    @_endpoint()
    def source_delete(self, file_id: Any) -> None:
        source_files.delete(self._conn, self._profile_id(), file_id)

    @_endpoint(locked=False)
    def source_reveal(self, file_id: Any) -> None:
        """Show the stored copy in Finder. Best effort: a failure is logged, not reported."""
        path = source_files.path_of(self._conn, self._profile_id(), file_id)
        if os.environ.get("TAILORED_NO_REVEAL") == "1":
            return
        try:
            subprocess.run(["open", "-R", str(path)], check=False, timeout=10)
        except Exception as exc:
            log.warning("could not show %s in Finder: %s", path.name, exc)

    def _ask_for_source_file(self) -> Path:
        if self._window is None:
            raise ApiError("bad_request", "There is no window to show the file chooser in")
        import webview  # pywebview: only inside the app, and only when the window exists

        dialog_type = getattr(getattr(webview, "FileDialog", None), "OPEN", None)
        if dialog_type is None:
            dialog_type = webview.OPEN_DIALOG  # pywebview 5.0 before FileDialog
        types = "Word PDF or Pages (%s)" % ";".join("*" + e for e in sorted(source_files.ALLOWED))
        chosen = self._window.create_file_dialog(dialog_type, allow_multiple=False, file_types=(types,))
        if not chosen:
            raise ApiError("cancelled", "No file was chosen")
        return Path(chosen[0] if isinstance(chosen, (list, tuple)) else chosen)

    # ---------- settings ----------

    @_endpoint()
    def settings_set(self, key: Any, value: Any) -> Dict[str, Any]:
        allowed = ALLOWED_SETTINGS.get(key) if isinstance(key, str) else None
        if allowed is None or not any(type(value) is type(a) and value == a for a in allowed):
            raise ApiError("bad_setting", "Unknown setting or value")
        settings.set(self._conn, key, value)
        return {"key": key, "value": value}

    # ---------- AI ----------

    @_endpoint(locked=False)
    def ai_status(self, refresh: Any = False) -> dict:
        if refresh or self._ai_cache is None:
            return self._refresh_ai()
        return self._ai_cache

    @_endpoint(locked=False)
    def ai_connect_claude(self) -> None:
        if not claude_code.os_supported():
            raise ApiError("unsupported_os", "This macOS version cannot run Claude Code")
        claude_code.login()  # opens Terminal: never under the lock

    @_endpoint(locked=False)
    def ai_set_mode(self, mode: Any) -> dict:
        if not isinstance(mode, str) or mode not in service.MODES:
            raise ApiError("bad_mode", "Unknown AI mode")
        service.set_mode(self._conn, mode)
        return self._refresh_ai()

    @_endpoint(locked=False)
    def ai_prepare(self, task: Any, payload: Any) -> Dict[str, Any]:
        if not isinstance(task, str) or task not in registry.TASKS:
            raise ApiError("bad_task", "Unknown AI task")
        if not isinstance(payload, dict):
            raise ApiError("bad_payload", "The request data must be an object")
        state = self._ai_cache if self._ai_cache is not None else self._refresh_ai()
        mode = state["mode"]
        if mode == "none":
            raise ApiError("no_ai", "No AI is connected")
        provider = "claude_code" if mode == "connected" else "copy_paste"
        definition = registry.get(task)
        with db.LOCK:
            proposal_id = proposals.create(
                self._conn, self._active_id, task, provider, payload
            )
        return {
            "proposal_id": proposal_id,
            "prompt": prompting.build_prompt(definition, payload),
            "sent": prompting.sent_summary(definition, payload),
            "mode": mode,
        }

    @_endpoint()
    def ai_run(self, proposal_id: Any) -> Dict[str, str]:
        proposal = self._owned_proposal(proposal_id)
        if proposal["status"] != "pending":
            raise ApiError("not_pending", "This request was already decided")
        task_input = {"proposal_id": proposal["id"]}
        task_id = self._runner.start(
            "ai",
            self._task_factories["ai"](task_input),
            profile_id=proposal["profile_id"],
            input=task_input,
        )
        return {"task_id": task_id}

    @_endpoint()
    def ai_submit_answer(self, proposal_id: Any, text: Any) -> Dict[str, Any]:
        proposal = self._owned_proposal(proposal_id)
        if proposal["status"] != "pending":
            raise ApiError("not_pending", "This request was already decided")
        definition = registry.get(str(proposal["task"]))
        answer = _text(text)
        value, errors = parse_answer(definition, answer)
        if value is None:
            raise ApiError(
                "bad_answer",
                "\n".join(errors),
                {"errors": errors, "correction": correction_request(definition, answer, errors)},
            )
        proposals.record_answer(self._conn, str(proposal["id"]), answer, value)
        return {"value": value}

    # ---------- tasks ----------

    @_endpoint()
    def task_get(self, task_id: Any) -> Dict[str, Any]:
        return self._owned_task(task_id)

    @_endpoint()
    def task_retry(self, task_id: Any) -> Dict[str, str]:
        view = self._owned_task(task_id)
        if view["status"] == "running":
            raise ApiError("task_running", "The task is still running")
        factory = self._task_factories.get(view["kind"])
        if factory is None or view["status"] not in ("failed", "interrupted"):
            raise ApiError("not_retryable", "This task cannot be retried")
        new_id = self._runner.retry(view["id"], factory(view["input"]))
        self._runner.discard(view["id"])  # the new task replaces it
        return {"task_id": new_id}

    @_endpoint()
    def task_discard(self, task_id: Any) -> None:
        view = self._owned_task(task_id)
        if view["status"] == "running":
            raise ApiError("task_running", "The task is still running")
        self._runner.discard(view["id"])

    # ---------- outside the app ----------

    @_endpoint(locked=False)
    def open_external(self, target: Any) -> None:
        url = EXTERNAL_TARGETS.get(target) if isinstance(target, str) else None
        if url is None:
            raise ApiError("bad_target", "Unknown link")
        webbrowser.open(url)

    @_endpoint(locked=False)
    def copy_text(self, text: Any) -> None:
        """Put ``text`` on the system clipboard (the UI tries this before its own ways)."""
        if not isinstance(text, str):
            raise ApiError("bad_request", "The text to copy must be a string")
        if len(text) > clipboard.MAX_CHARS:
            raise ApiError(
                "too_long", "The text to copy is longer than %d characters" % clipboard.MAX_CHARS
            )
        try:
            clipboard.copy(text)
        except clipboard.ClipboardError as exc:
            raise ApiError("copy_failed", str(exc))

    # ---------- diagnostics ----------
    # Both run a print job in a hidden window: never under db.LOCK.

    @_endpoint(locked=False)
    def selfcheck(self) -> Dict[str, Any]:
        report = diagnostics.run()
        diagnostics.write(report)
        return report

    @_endpoint(locked=False)
    def export_pdf_proof(self) -> Dict[str, Any]:
        try:
            measured = pdf_export.run_proof()
        except Exception as exc:
            if not isinstance(exc, pdf_export.ExportError):
                log.exception("PDF export failed")
            raise ApiError(
                "export_failed",
                "The PDF could not be made (%s). Use the system print dialog "
                "and choose Save as PDF instead." % exc,
            )
        if not pdf_export.matches_proof(measured):
            raise ApiError("export_failed", _proof_mismatch(measured))
        return {
            "path": measured["path"],
            "pages": measured["pages"],
            "page_size": measured["page_size"],
        }

    # ---------- résumé rendering: photo and PDF ----------

    @_endpoint()
    def document_photo(self, document_id: Any) -> Dict[str, str]:
        """The header photo as a data: URL (no file path ever goes to the page)."""
        profile_id = self._profile_id()
        doc = documents.get(self._conn, profile_id, document_id)
        name = doc["content"]["header"]["photo"]
        if not name:
            raise ApiError("not_found", "This document has no photo")
        try:
            return {"data_url": doc_export.photo_data_url(profile_id, name)}
        except doc_export.PhotoError as exc:
            raise ApiError(exc.code, str(exc))

    @_endpoint(locked=False)
    def document_export_pdf(self, document_id: Any) -> Dict[str, Any]:
        """Print the saved document to files/<profile>/exports/ and show it in Finder.

        The hidden print window asks for the document through this same Api, so db.LOCK is
        held only to look the document up, never during the export.
        """
        with db.LOCK:
            profile_id = self._profile_id()
            doc = documents.get(self._conn, profile_id, document_id)
        query = "?%s#desktop" % urlencode({"doc": doc["id"], "template": doc["template"]})
        try:
            # The file name is reserved before printing; a failure removes only this export's file.
            report: Dict[str, Any] = {}
            with doc_export.reserved_export(profile_id, doc["title"], datetime.now()) as (out, printed):
                pdf_export.export_page(
                    doc_export.PRINT_PAGE, printed, query=query, js_api=self, wait_ready=True, report=report
                )
                pages = pdf_export.measure(printed)["pages"]
        except pdf_export.ExportError as exc:
            raise ApiError("export_failed", "The PDF could not be made: %s" % exc)
        except Exception:
            log.exception("Document PDF export failed")  # the detail can hold a file path: log only
            raise ApiError("export_failed", "The PDF could not be made.")
        predicted = report.get("predicted_pages")
        if predicted is not None and predicted != pages:
            # The screen's page guides (and Modern's tint) follow the prediction: say so in the log.
            log.warning("PDF export: the print page predicted %d pages, printed %d", predicted, pages)
        doc_export.reveal(out)
        return {"path": str(out), "pages": pages}

    # ---------- the Résumé Editor: Show in Finder, and quitting with unsaved changes ----------

    @_endpoint(locked=False)
    def document_reveal_export(self, path: Any) -> None:
        """Show an exported PDF in Finder again; only files of the profile's exports folder."""
        try:
            real = doc_export.existing_export(self._profile_id(), path)
        except doc_export.ExportFileError as exc:
            raise ApiError(exc.code, str(exc))
        doc_export.reveal(real)

    @_endpoint(locked=False)
    def editor_set_unsaved(self, unsaved: Any) -> None:
        """The page says whether the editor holds changes that are not saved (app.py asks)."""
        self._editor_unsaved = unsaved is True

    @_endpoint(locked=False)
    def app_quit(self) -> None:
        """The page answered "Save" or "Discard" to the quit question: close for good."""
        self._quit_confirmed = True
        if self._window is not None:
            self._window.destroy()

    def _close_allowed(self) -> bool:
        return getattr(self, "_quit_confirmed", False) or not getattr(self, "_editor_unsaved", False)
