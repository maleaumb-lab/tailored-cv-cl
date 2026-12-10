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
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional
from urllib.parse import urlencode

from . import __version__, clipboard, db, doc_export, documents, paths, pdf_export, profiles
from . import settings, source_files, tasks, tour
from . import content as content_model
from . import letter_content  # Cover Letter Editor
from . import selfcheck as diagnostics
from .ai import claude_code, prompting, proposals, registry, service
from .ai.claude_code import ClaudeError
from .ai.copy_paste import correction_request, parse_answer
from .documents import DocumentError
from .profiles import ProfileError
from .source_files import SourceFileError
# Your Data
from . import activity, data_archive, dialogs, notes
from .data_archive import ArchiveError
from .notes import NotesError
# Tailor a résumé to a job ad
from . import job_ads, tailoring
from .job_ads import JobAdError
from .tailoring import TailoringError
from . import letter_tailoring  # Write a cover letter for a job ad

# The AI tasks of a tailoring: the résumé, the cover letter, or both in one request.
TAILOR_TASKS = (tailoring.TASK, letter_tailoring.TASK_LETTER, letter_tailoring.TASK_BOTH)

from . import analytics, applications  # Analytics
from .applications import ApplicationError
from . import import_ai, imports  # Import a file into an editable document
from . import update_watch
# Keyword labels: the profile's groups, the view switches, AI suggestions
from . import label_groups, label_suggest
from .label_groups import LabelGroupError
from . import job_spotter, spotter_text  # Job Spotter
from .job_spotter import SpotterError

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

MAX_PAGE = 5000  # the most applications one applications_list call returns
MAX_LABEL_REQUESTS = 20  # keyword labels: "Suggest labels" requests kept in memory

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
    "photo_unreadable",
    "internal",
    # Your Data: notes.NotesError, data_archive.ArchiveError and its own methods
    # (a cancelled dialog shares "cancelled" with the source files above)
    "bad_topic",
    "bad_source",
    "empty_text",
    "notes_too_long",
    "note_too_long",
    "too_many_pieces",
    "topic_full",
    "file_too_big",
    "no_window",
    "write_failed",
    "bad_archive",
    "not_our_archive",
    "archive_too_big",
    "too_many_files",
    # Tailor a résumé to a job ad: job_ads.JobAdError, tailoring.TailoringError (the other codes
    # they use, such as not_found, bad_type, too_big, empty_text, bad_answer, are listed above)
    "no_text",
    "unreadable",
    # Analytics: applications.ApplicationError (its not_found is listed above)
    "invalid",
    # Import a file: import_extract.ImportError (too_big, empty_file, bad_type, not_found above)
    "import_no_text",
    "import_unreadable",
    "import_macros",
    "import_too_long",
    "import_encrypted",
    "import_pages_export",
    "import_too_long_letter",
    "import_too_long_resume",
    "import_cancelled",
    "import_timeout",
    "check_failed",
    # Keyword labels: label_groups.LabelGroupError (name_empty, name_too_long, name_taken,
    # not_found and bad_request are listed above)
    "bad_color",
    "too_many_groups",
    # Job Spotter: job_spotter.SpotterError (its other codes are listed above)
    "bad_link",
    "too_many",
    "no_targets",
)


# The AI tasks ai_prepare accepts with a payload from the page (label_notes is withheld there).
PAGE_AI_TASKS = ("ping", "label_notes")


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
            except (ProfileError, ClaudeError, SourceFileError, NotesError, ArchiveError, LabelGroupError) as exc:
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


def _check_piece_count(count: int) -> None:
    """Your Data: the one message for too many notes at once, whoever cut the text."""
    if count > notes.MAX_PIECES:
        raise ApiError(
            "too_many_pieces",
            "This text makes %d notes; at most %d can be added at a time. Add it in two parts."
            % (count, notes.MAX_PIECES),
        )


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
        try:  # Tailor a résumé to a job ad: finished tailorings keep no copy of the résumé
            tailoring.trim_finished(self._conn)
        except Exception:
            log.exception("Trimming finished tailorings failed")
        try:  # requests kept longer than they can be used: dropped
            tailoring.clear_stale(self._conn)
        except Exception:
            log.exception("Clearing old AI requests failed")
        self._runner = tasks.TaskRunner(self._conn)
        self._active_id: Optional[str] = None
        self._ai_cache: Optional[dict] = None
        self._window: Any = None
        # Keyword labels: proposal id -> {mapping, kind} of a "Suggest labels" request
        self._label_requests: Dict[str, Dict[str, Any]] = {}
        self._spotter_rescores: Dict[str, str] = {}  # Job Spotter: profile id -> last rescore task
        # task kind -> factory(input) -> fn(report), used by task_retry
        self._task_factories: Dict[str, Callable[[Any], Callable]] = {
            "ai": self._ai_task_fn,
            "spotter_rescore": self._rescore_task_fn,  # Job Spotter
        }
        self._imports = imports.Store()  # Import a file: the imports not yet saved
        self._task_factories["import"] = self._import_task_fn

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
        # A fresh update counts as good once boot has worked; an error here is a failed start.
        try:
            data = self._boot()
        except Exception:
            update_watch.failed("boot")
            raise
        update_watch.started()
        return data

    def _boot(self) -> Dict[str, Any]:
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
                "tour_due": tour.is_due(self._conn),  # the welcome tour, once per app version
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
        activity.log(self._conn, self._active_id, "profile_opened")
        interrupted = tasks.list_interrupted(self._conn, None)
        interrupted += tasks.list_interrupted(self._conn, self._active_id)
        return {"profile": profile, "interrupted": interrupted}

    @_endpoint()
    def profile_rename(self, profile_id: Any, name: Any) -> Dict[str, object]:
        return profiles.rename(self._conn, _text(profile_id), _text(name))

    @_endpoint()
    def profile_delete(self, profile_id: Any, typed_name: Any) -> None:
        profiles.delete(self._conn, _text(profile_id), _text(typed_name))
        label_groups.forget_profile(self._conn, _text(profile_id))  # its groups went with it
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
    def document_create(
        self, kind: Any, title: Any, language: Any, from_resume_id: Any = None
    ) -> Dict[str, Any]:
        """A new résumé, or a new cover letter with placeholder wording. ``from_resume_id`` (a
        letter only) copies that résumé's name, title and contacts into the letter's sender;
        nothing else is copied and the résumé is not changed."""
        profile_id = self._profile_id()
        if kind not in documents.KINDS or language not in content_model.LANGUAGES:
            raise ApiError("bad_request", "Only résumés and letters in English or French can be created")
        if kind == "resume":
            if from_resume_id is not None:
                raise ApiError("bad_request", "A résumé cannot be made from another résumé here")
            blank = content_model.new_resume(language)
        else:
            sender = None
            if from_resume_id is not None:
                source = documents.get(self._conn, profile_id, from_resume_id)  # not_found: another profile's
                if source["kind"] != "resume":
                    raise ApiError("bad_request", "Choose a résumé to take the header from")
                sender = source["content"]["header"]
            blank = letter_content.new_letter(language, sender)
        created = documents.create(self._conn, profile_id, kind, title, language, blank)
        activity.log(self._conn, profile_id, "document_created", created["id"], {"title": created["title"]})
        return created

    @_endpoint()
    def document_save(
        self, document_id: Any, content: Any, template: Any, note: Any = None
    ) -> Dict[str, Any]:
        profile_id = self._profile_id()
        saved = documents.save(self._conn, profile_id, document_id, content, template, note)
        activity.log(self._conn, profile_id, "document_saved", saved["id"], {"title": saved["title"]})
        return saved

    @_endpoint()
    def document_rename(self, document_id: Any, title: Any) -> Dict[str, Any]:
        return documents.rename(self._conn, self._profile_id(), document_id, title)

    @_endpoint()
    def document_duplicate(self, document_id: Any, title: Any) -> Dict[str, Any]:
        profile_id = self._profile_id()
        copy = documents.duplicate(self._conn, profile_id, document_id, title)
        activity.log(self._conn, profile_id, "document_created", copy["id"], {"title": copy["title"]})
        return copy

    @_endpoint()
    def document_delete(self, document_id: Any) -> None:
        profile_id = self._profile_id()
        title = activity.document_title(self._conn, profile_id, document_id)
        documents.delete(self._conn, profile_id, document_id)
        activity.log(self._conn, profile_id, "document_deleted", document_id, {"title": title})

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
        return self._source_added(profile_id, source_files.add(self._conn, profile_id, kind, path))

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
            added = source_files.add(self._conn, profile_id, kind, staged, original_name=clean)
        return self._source_added(profile_id, added)

    @_endpoint()
    def source_list(self) -> List[Dict[str, Any]]:
        return source_files.list_all(self._conn, self._profile_id())

    @_endpoint()
    def source_delete(self, file_id: Any) -> None:
        profile_id = self._profile_id()
        row = next((f for f in source_files.list_all(self._conn, profile_id) if f["id"] == file_id), None)
        source_files.delete(self._conn, profile_id, file_id)
        if row is not None:
            activity.log(
                self._conn, profile_id, "source_deleted", row["id"],
                {"file": row["original_name"], "kind": row["kind"]},
            )

    def _source_added(self, profile_id: str, row: Dict[str, Any]) -> Dict[str, Any]:
        """Record a newly kept file in the App log (a duplicate adds nothing, so no event)."""
        if not row.get("duplicate"):
            activity.log(
                self._conn, profile_id, "source_added", row["id"],
                {"file": row["original_name"], "kind": row["kind"]},
            )
        return row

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

    # ---------- welcome tour ----------

    @_endpoint()
    def tour_mark_seen(self) -> Dict[str, Any]:
        """The welcome tour was skipped or finished: it does not start by itself again in this version."""
        tour.mark_seen(self._conn)
        return {"tour_due": False}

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
        # Only these come from the page. Every other task has its own prepare endpoint that
        # builds the request here with contact details withheld (tailoring_prepare,
        # labels_suggest_prepare, spotter_ai_prepare, import_ai_prepare).
        if task not in PAGE_AI_TASKS:
            raise ApiError("bad_task", "This request is prepared by its own feature")
        if not isinstance(payload, dict):
            raise ApiError("bad_payload", "The request data must be an object")
        clean = None
        if task == "label_notes":  # Your Data: the user's text, within the Add info limit
            if not isinstance(payload.get("text"), str) or not payload["text"].strip():
                raise ApiError("bad_payload", "The notes to sort must be text")
            clean = notes.check_piece(payload["text"], notes.MAX_INPUT)
        state = self._ai_cache if self._ai_cache is not None else self._refresh_ai()
        mode = state["mode"]
        if mode == "none":
            raise ApiError("no_ai", "No AI is connected")
        provider = "claude_code" if mode == "connected" else "copy_paste"
        definition = registry.get(task)
        contacts: Dict[str, str] = {}
        with db.LOCK:
            if clean is not None:
                profile_id = self._profile_id()
                resumes = documents.list_all(self._conn, profile_id, "resume")
                resume = documents.get(self._conn, profile_id, resumes[0]["id"])["content"] if resumes else None
                _, (withheld,) = tailoring.withhold_texts(resume, [clean], mapping=contacts)
                payload = {"language": self._language(), "text": withheld}
            proposal_id = proposals.create(
                self._conn, self._active_id, task, provider, payload, contacts=contacts
            )
            if self._active_id is not None:
                activity.log(
                    self._conn, self._active_id, "ai_request", proposal_id,
                    {"task": task, "provider": provider},
                )
        sent = prompting.sent_summary(definition, payload)
        if clean is not None:
            sent.append({"label_key": "ai.sent.notes_contacts_withheld", "chars": None})
        return {
            "proposal_id": proposal_id,
            "prompt": prompting.build_prompt(definition, payload),
            "sent": sent,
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
    def document_photo(self, document_id: Any, name: Any = None) -> Dict[str, str]:
        """The header photo as a data: URL (no file path ever goes to the page). With a name:
        that photo of the profile's photos folder instead (the editor's undo, redo and restored
        versions may name another photo than the saved one)."""
        profile_id = self._profile_id()
        doc = documents.get(self._conn, profile_id, document_id)
        if doc["kind"] != "resume":
            raise ApiError("not_found", "This document has no photo")  # a letter has none
        if name is None:
            name = doc["content"]["header"]["photo"]
        if not name:
            raise ApiError("not_found", "This document has no photo")
        try:
            return {"data_url": doc_export.photo_data_url(profile_id, name)}
        except doc_export.PhotoError as exc:
            raise ApiError(exc.code, str(exc))

    def _photo_resume(self, document_id: Any) -> str:
        """The open profile's id, once the document is one of its résumés (under the lock)."""
        with db.LOCK:
            profile_id = self._profile_id()
            if documents.get(self._conn, profile_id, document_id)["kind"] != "resume":
                raise ApiError("bad_request", "Only a résumé has a photo")
        return profile_id

    def _photo_stored(self, profile_id: str, path: Path) -> Dict[str, str]:
        """A clean copy of the image in the photos folder (doc_export.store_photo): {name, data_url}."""
        try:
            name = doc_export.store_photo(profile_id, path)
            return {"name": name, "data_url": doc_export.photo_data_url(profile_id, name)}
        except doc_export.PhotoError as exc:
            raise ApiError(exc.code, str(exc))

    @_endpoint(locked=False)
    def document_photo_choose(self, document_id: Any) -> Dict[str, Any]:
        """Open the Mac file window for a photo (never under the lock), keep a copy of it in the
        profile's photos folder: {name, data_url}, or {cancelled: true}. The document itself is
        not changed: the editor sets header.photo (one undo step) and saves it."""
        profile_id = self._photo_resume(document_id)
        if self._window is None:
            raise ApiError("no_window", "There is no window to show the file chooser in")
        import webview  # pywebview: only inside the app, and only when the window exists

        dialog_type = getattr(getattr(webview, "FileDialog", None), "OPEN", None)
        if dialog_type is None:
            dialog_type = webview.OPEN_DIALOG  # pywebview 5.0 before FileDialog
        types = "Photo (%s)" % ";".join("*" + e for e in doc_export.PHOTO_EXTENSIONS)
        chosen = self._window.create_file_dialog(dialog_type, allow_multiple=False, file_types=(types,))
        if isinstance(chosen, (list, tuple)):
            chosen = chosen[0] if chosen else None
        if not isinstance(chosen, str) or not chosen:
            return {"cancelled": True}
        return self._photo_stored(profile_id, Path(chosen))

    @_endpoint(locked=False)
    def document_photo_add_dropped(self, document_id: Any, name: Any, data_base64: Any) -> Dict[str, Any]:
        """A photo dropped on the page: the page sends its bytes, base64 encoded. {name, data_url}."""
        profile_id = self._photo_resume(document_id)
        if not isinstance(name, str):
            raise ApiError("bad_request", "The file name must be text")
        extension = os.path.splitext(name.replace("\\", "/").rsplit("/", 1)[-1])[1].lower()
        if extension not in doc_export.PHOTO_EXTENSIONS:
            raise ApiError("photo_unreadable", "Only PNG, JPEG and HEIC photos can be added")
        data = _decode_upload(data_base64)
        with tempfile.TemporaryDirectory(prefix="tailored-photo-") as folder:
            staged = Path(folder) / ("upload" + extension)
            staged.write_bytes(data)
            del data
            return self._photo_stored(profile_id, staged)

    @_endpoint(locked=False)
    def document_export_pdf(self, document_id: Any, paper: Any = "A4") -> Dict[str, Any]:
        """Print the saved document to files/<profile>/exports/ and show it in Finder.

        The hidden print window asks for the document through this same Api, so db.LOCK is
        held only to look the document up and to record the export, never during the export.
        """
        if not isinstance(paper, str) or paper not in pdf_export.PAPERS:
            raise ApiError("bad_request", "Unknown paper size")
        with db.LOCK:
            profile_id = self._profile_id()
            doc = documents.get(self._conn, profile_id, document_id)
        try:
            doc_export.sweep_stale_exports(profile_id)  # what a killed export left behind
        except Exception:
            log.exception("Sweeping old export files failed")
        query_params = {"doc": doc["id"], "template": doc["template"]}
        if paper != "A4":
            query_params["paper"] = paper
        query = "?%s#desktop" % urlencode(query_params)
        try:
            # The file name is reserved before printing; a failure removes only this export's file.
            report: Dict[str, Any] = {}
            fallback = "letter" if doc.get("kind") == "letter" else "resume"  # a title with no usable characters
            with doc_export.reserved_export(profile_id, doc["title"], datetime.now(), fallback) as (out, printed):
                pdf_export.export_page(
                    doc_export.PRINT_PAGE, printed, query=query, js_api=self, wait_ready=True, paper=paper, report=report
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
        with db.LOCK:
            try:
                activity.log_export(self._conn, profile_id, doc["id"], out)  # for Your Data
            except Exception:
                log.exception("The export was made but could not be recorded")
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

    # ---------- Your Data: notes about the user, activity, download and import ----------
    # Notes are files (notes.py); every topic key from JS is checked there. Dialogs and Finder
    # wait for the user, so those methods run unlocked and take db.LOCK around the work only.

    def _language(self) -> str:
        language = settings.get(self._conn, "language")
        return language if language in LANGUAGES else system_language()

    @_endpoint()
    def notes_overview(self) -> Dict[str, Any]:
        profile_id = self._profile_id()
        inbox = notes.read_topic(profile_id, notes.INBOX)["blocks"]
        resumes = len(documents.list_all(self._conn, profile_id, "resume"))  # also downloadable
        return {"topics": notes.overview(profile_id), "inbox": len(inbox), "documents": resumes}

    @_endpoint()
    def notes_topic(self, key: Any) -> Dict[str, Any]:
        topic = notes.read_topic(self._profile_id(), key)
        return {"key": topic["key"], "blocks": topic["blocks"]}

    @_endpoint(locked=False)
    def notes_prepare(self, text: Any, use_ai: Any = False, inbox_ids: Any = None) -> Dict[str, Any]:
        """Cut ``text`` into pieces with a suggested topic, here; or, only when ``use_ai`` is
        True, return the AI request for the AI panel (which shows what is sent first).

        Sorting the inbox: ``inbox_ids`` (from notes_inbox) replaces ``text``. The text is then
        those inbox notes joined by a blank line, and each local piece carries ``origins``: the
        id of the inbox note it was cut from, which notes_confirm uses to empty the inbox."""
        with db.LOCK:
            profile_id = self._profile_id()
            language = self._language()
        blocks = None if inbox_ids is None else self._inbox_blocks(profile_id, inbox_ids)
        if blocks is not None:
            if not blocks:
                raise NotesError("empty_text", "There is nothing waiting to be sorted")
            text = "\n\n".join(b["text"] for b in blocks)
        clean = notes.check_piece(text, notes.MAX_INPUT)
        if use_ai is True:
            state = self._ai_cache if self._ai_cache is not None else self._refresh_ai()
            if state["mode"] == "none":
                raise ApiError("no_ai", "No AI is connected")
            return {"mode": "ai", "task": "label_notes", "payload": {"language": language, "text": clean}}
        if blocks is None:
            cut = [(p, None) for p in notes.split_local(clean)]
        else:
            cut = [(p, [b["id"]]) for b in blocks for p in notes.split_local(b["text"])]
        _check_piece_count(len(cut))
        pieces = []
        for piece, origins in cut:
            item: Dict[str, Any] = {"text": piece, "topic": notes.suggest_topic(piece, language)}
            if origins is not None:
                item["origins"] = origins
            pieces.append(item)
        return {"mode": "local", "pieces": pieces}

    def _inbox_blocks(self, profile_id: str, inbox_ids: Any) -> List[Dict[str, str]]:
        """The active profile's inbox notes named by ``inbox_ids``, in that order; ids that are
        not in this inbox are left out."""
        if not isinstance(inbox_ids, list) or not all(isinstance(i, str) for i in inbox_ids):
            raise ApiError("bad_request", "inbox_ids must be a list of ids")
        by_id = {b["id"]: b for b in notes.read_topic(profile_id, notes.INBOX)["blocks"]}
        out, seen = [], set()
        for block_id in inbox_ids:
            if block_id in by_id and block_id not in seen:
                seen.add(block_id)
                out.append(by_id[block_id])
        return out

    @_endpoint()
    def notes_from_answer(self, proposal_id: Any, inbox_ids: Any = None) -> Dict[str, Any]:
        """The AI's pieces, each checked to be the user's own words, plus what it left out.

        Sorting the inbox: pass the same ``inbox_ids`` as notes_prepare. Each piece then carries
        ``origins``, the inbox notes its text overlaps in the text that was sent; [] when the
        inbox has changed since (then no inbox note is emptied by it)."""
        profile_id = self._profile_id()
        blocks = None if inbox_ids is None else self._inbox_blocks(profile_id, inbox_ids)
        proposal = self._owned_proposal(proposal_id)
        if proposal["profile_id"] != profile_id:
            raise ApiError("not_found", "Proposal not found")
        if proposal["task"] != "label_notes":
            raise ApiError("bad_task", "This request did not sort notes")
        if proposal["status"] != "pending":
            raise ApiError("not_pending", "This request was already decided")
        parsed = proposal["parsed"]
        request = proposal["request"]
        original = request.get("text") if isinstance(request, dict) else None
        if not (isinstance(parsed, dict) and isinstance(parsed.get("pieces"), list) and isinstance(original, str)):
            raise ApiError("bad_answer", "There is no answer to use yet")
        items = [p for p in parsed["pieces"] if isinstance(p, dict)]
        texts = [p.get("text") for p in items]
        contacts = proposal["contacts"]
        if contacts:
            literals = tailoring.sent_literals(request, contacts)
            original, _ = tailoring.restore_contacts(original, contacts, literals)
            texts, _ = tailoring.restore_contacts(texts, contacts, literals)
        bad = notes.check_verbatim(original, texts)
        if bad:
            proposals.decide(self._conn, str(proposal["id"]), "rejected")
            numbers = [i + 1 for i in bad]
            errors = ["Piece %d is not the text as you wrote it." % n for n in numbers]
            raise ApiError("bad_answer", "\n".join(errors), {"pieces": numbers, "errors": errors})
        ranges = None if blocks is None else notes.block_ranges(original, blocks)

        def piece(text: str, topic: str, span: Any, left_out: bool) -> Dict[str, Any]:
            item: Dict[str, Any] = {"text": text.strip(), "topic": topic, "left_out": left_out}
            if blocks is not None:
                item["origins"] = notes.origins_of(span, ranges)
            return item

        spans = notes.spans(original, texts)
        own = notes.own_words(original, texts)
        pieces = [piece(text, item["topic"], span, False) for text, item, span in zip(own, items, spans)]
        language = self._language()
        missing = notes.left_out_spans(original, texts)
        pieces += [piece(text, notes.suggest_topic(text, language), span, True) for text, span in missing]
        try:
            _check_piece_count(len(pieces))  # notes_confirm would refuse them all
        except ApiError:
            proposals.decide(self._conn, str(proposal["id"]), "rejected")
            raise
        proposals.decide(self._conn, str(proposal["id"]), "accepted")
        return {"pieces": pieces, "left_out": len(missing)}

    @_endpoint()
    def notes_confirm(self, pieces: Any, source: Any) -> Dict[str, int]:
        """Append the reviewed pieces to their topics. Sorting the inbox, a piece carries the
        ``origins`` it was given (edited text keeps them): each origin that is an inbox note of
        this profile gives the piece its source, and every inbox note named by a confirmed
        piece leaves the inbox. A note none of whose pieces was confirmed stays. Any other
        origin is ignored. Every piece is checked before anything is written."""
        profile_id = self._profile_id()
        notes.check_source(source)
        if not isinstance(pieces, list):
            raise ApiError("bad_request", "pieces must be a list")
        _check_piece_count(len(pieces))
        checked = []
        for piece in pieces:
            if not isinstance(piece, dict):
                raise ApiError("bad_request", "Each piece must be an object")
            topic = piece.get("topic")
            if topic not in notes.TOPIC_KEYS:
                raise NotesError("bad_topic", "Unknown topic")
            origins = piece.get("origins")
            origins = [o for o in origins if isinstance(o, str)] if isinstance(origins, list) else []
            checked.append((topic, notes.check_piece(piece.get("text")), origins))
        inbox = {b["id"]: b for b in notes.read_topic(profile_id, notes.INBOX)["blocks"]}
        by_topic: Dict[str, List[Any]] = {}
        used: List[str] = []  # inbox notes named by at least one confirmed piece
        for topic, text, origins in checked:
            known = [o for o in origins if o in inbox]
            used += [o for o in known if o not in used]
            by_topic.setdefault(topic, []).append((text, inbox[known[0]]["source"] if known else source))
        added = skipped = 0
        topics = set()
        for topic, items in by_topic.items():  # one write per topic file
            for block in notes.append_many(profile_id, topic, items):
                if block is None:
                    skipped += 1
                else:
                    added += 1
                    topics.add(topic)
        for block_id in used:
            try:
                notes.delete_block(profile_id, notes.INBOX, block_id)
            except NotesError:
                pass  # already gone
        if checked:
            activity.log(
                self._conn, profile_id, "notes_added", None,
                {"added": added, "skipped": skipped, "source": source, "topics": sorted(topics)},
            )
        return {"added": added, "skipped": skipped}

    @_endpoint()
    def notes_add_fact(self, fact: Any, verdict: Any, detail: Any) -> Dict[str, Any]:
        """A note about a fact to check (after a tailoring): ``verdict`` "true", "untrue",
        "partly" or None, and the user's plain-text details. Kept in the "facts" topic, which
        every later tailoring sends to the AI (tailoring.selected_notes). ``added`` is False
        when the same note is already there."""
        profile_id = self._profile_id()
        text = notes.fact_note_text(fact, verdict, detail, self._language())
        block = notes.append(profile_id, notes.FACT_TOPIC, text, notes.FACT_SOURCE)
        added = block is not None
        activity.log(
            self._conn, profile_id, "notes_added", None,
            {"added": int(added), "skipped": int(not added), "source": notes.FACT_SOURCE,
             "topics": [notes.FACT_TOPIC] if added else []},
        )
        return {"added": added, "topic": notes.FACT_TOPIC}

    @_endpoint()
    def notes_inbox(self) -> Dict[str, Any]:
        """The inbox, and the oldest of its notes that fit in one round of sorting."""
        blocks = notes.read_topic(self._profile_id(), notes.INBOX)["blocks"]
        chosen: List[Dict[str, str]] = []
        size = 0
        for block in blocks:
            extra = len(block["text"]) + (2 if chosen else 0)
            if chosen and size + extra > notes.MAX_INPUT:
                break
            chosen.append(block)
            size += extra
        return {
            "blocks": blocks,
            "count": len(blocks),
            "ids": [b["id"] for b in chosen],
            "text": "\n\n".join(b["text"] for b in chosen),
            "more": len(blocks) - len(chosen),
        }

    @_endpoint()
    def notes_block_replace(self, key: Any, block_id: Any, text: Any) -> Dict[str, str]:
        return notes.replace_block(self._profile_id(), key, block_id, text)

    @_endpoint()
    def notes_block_delete(self, key: Any, block_id: Any) -> None:
        notes.delete_block(self._profile_id(), key, block_id)

    @_endpoint()
    def activity_list(self, kind: Any, page: Any) -> Dict[str, Any]:
        profile_id = self._profile_id()
        if kind is not None and kind not in activity.KINDS:
            raise ApiError("bad_request", "Unknown kind of event")
        if type(page) is not int or page < 1:
            raise ApiError("bad_request", "page must be a whole number from 1")
        total = activity.count_events(self._conn, profile_id, kind)
        size = activity.PAGE_SIZE
        return {
            "events": activity.list_events(self._conn, profile_id, kind, size, (page - 1) * size),
            "page": page,
            "pages": max(1, -(-total // size)),
            "total": total,
        }

    @_endpoint()
    def activity_production(self) -> List[Dict[str, Any]]:
        return activity.production(self._conn, self._profile_id())

    @_endpoint(locked=False)
    def activity_reveal(self, event_id: Any) -> None:
        """Show an exported file in Finder; the path comes from the app's own event."""
        with db.LOCK:
            path = activity.export_path(self._conn, self._profile_id(), event_id)
        if not path or not os.path.isabs(path) or not os.path.isfile(path):
            raise ApiError("not_found", "This file is no longer there")
        dialogs.reveal(path)

    @_endpoint()
    def documents_by_industry(self) -> List[Dict[str, Any]]:
        """Résumés grouped by industry (case and spaces aside), then those without one."""
        groups: Dict[str, Dict[str, Any]] = {}
        for doc in documents.list_all(self._conn, self._profile_id(), "resume"):
            name = (doc["industry"] or "").strip()
            group = groups.setdefault(name.casefold(), {"names": set(), "documents": []})
            if name:
                group["names"].add(name)
            group["documents"].append(doc)
        keys = sorted(k for k in groups if k) + ([""] if "" in groups else [])
        return [
            {"industry": sorted(groups[k]["names"])[0] if k else None, "documents": groups[k]["documents"]}
            for k in keys
        ]

    def _dialog(self, ask: Callable[[], Optional[str]]) -> str:
        try:
            chosen = ask()
        except dialogs.NoWindow:
            raise ApiError("no_window", "There is no window to show the dialog in")
        if not chosen:
            raise ApiError("cancelled", "Cancelled")
        return chosen

    @_endpoint(locked=False)
    def data_export(self) -> Dict[str, Any]:
        """Save the profile's notes and résumés as one .zip, where the user chooses."""
        with db.LOCK:
            profile_id = self._profile_id()
            name = str(profiles.get(self._conn, profile_id)["name"])
        filename = data_archive.archive_name(name, date.today().strftime("%Y%m%d"))
        target = Path(self._dialog(lambda: dialogs.save_path(self._window, filename)))
        if target.suffix.lower() != ".zip":
            target = target.with_name(target.name + ".zip")
        with db.LOCK:
            if self._active_id != profile_id:
                raise ApiError("no_profile", "The profile changed while the dialog was open")
            try:
                result = data_archive.export_zip(self._conn, profile_id, target)
            except OSError as exc:
                raise ApiError("write_failed", "The file could not be written: %s" % exc)
            activity.log(
                self._conn, profile_id, "data_exported", None,
                {"file": target.name, "notes": result["notes"], "documents": result["documents"], "letters": result["letters"]},
            )
        result["file"] = target.name
        return result

    @_endpoint(locked=False)
    def data_import(self) -> Dict[str, Any]:
        """Add the notes and résumés of a downloaded .zip to this profile."""
        with db.LOCK:
            profile_id = self._profile_id()
        chosen = Path(self._dialog(lambda: dialogs.open_path(self._window)))
        with db.LOCK:
            if self._active_id != profile_id:
                raise ApiError("no_profile", "The profile changed while the dialog was open")
            result = data_archive.import_zip(self._conn, profile_id, chosen)
            activity.log(
                self._conn, profile_id, "data_imported", None,
                {
                    "file": chosen.name,
                    "notes_added": result["notes_added"],
                    "documents_added": result["documents_added"],
                    "letters_added": result["letters_added"],
                },
            )
        result["file"] = chosen.name
        return result

    # ---------- Tailor a résumé to a job ad (job_ads.py, tailoring.py) ----------
    # The ad and the typed fields are the user's; the base résumé is never changed. Reading a
    # file and the file dialog run without the lock; the AI request goes through the same
    # proposals as ai_prepare, so ai_run / ai_submit_answer / task_get work on it unchanged.

    def _tailor_errors(fn: Callable) -> Callable:  # type: ignore[misc]  # a decorator, class-body only
        @functools.wraps(fn)
        def wrapper(self: "Api", *args: Any, **kwargs: Any) -> Any:
            try:
                return fn(self, *args, **kwargs)
            except TailoringError as exc:
                raise ApiError(exc.code, str(exc), {"errors": exc.errors} if exc.code == "bad_answer" else None)
            except JobAdError as exc:
                raise ApiError(exc.code, str(exc))

        return wrapper

    def _job_ad_added(self, profile_id: str, ad: Dict[str, Any]) -> Dict[str, Any]:
        activity.log(
            self._conn, profile_id, "job_ad_added", ad["id"],
            {"company": ad.get("company"), "role": ad.get("role"), "file": ad.get("source_name")},
        )
        return ad

    def _job_ad_from_file(self, profile_id: str, path: Path, name: str) -> Dict[str, Any]:
        text = job_ads.from_file(path)  # never under the lock: a PDF can take a while
        with db.LOCK:
            if self._active_id != profile_id:
                raise ApiError("no_profile", "The profile changed while the file was read")
            return self._job_ad_added(profile_id, job_ads.add(self._conn, profile_id, text, source_name=name))

    @_endpoint()
    @_tailor_errors
    def job_ad_add_text(self, text: Any) -> Dict[str, Any]:
        profile_id = self._profile_id()
        return self._job_ad_added(profile_id, job_ads.add(self._conn, profile_id, text))

    @_endpoint(locked=False)
    @_tailor_errors
    def job_ad_choose_file(self) -> Dict[str, Any]:
        """The Mac file window (PDF, Word, text), then the ad's text from the chosen file."""
        with db.LOCK:
            profile_id = self._profile_id()
        types = ("Job ad (%s)" % ";".join("*" + e for e in job_ads.FILE_TYPES),)

        def ask() -> Optional[str]:
            if self._window is None:
                raise dialogs.NoWindow()
            chosen = self._window.create_file_dialog(dialogs.OPEN, allow_multiple=False, file_types=types)
            if isinstance(chosen, (list, tuple)):
                chosen = chosen[0] if chosen else None
            return chosen if isinstance(chosen, str) and chosen else None

        path = Path(self._dialog(ask))
        return self._job_ad_from_file(profile_id, path, path.name)

    @_endpoint(locked=False)
    @_tailor_errors
    def job_ad_add_dropped(self, name: Any, data_base64: Any) -> Dict[str, Any]:
        """A file dropped on the page: its bytes come as base64 (10 MB at most)."""
        with db.LOCK:
            profile_id = self._profile_id()
        if not isinstance(name, str):
            raise ApiError("bad_request", "The file name must be text")
        clean = name.replace("\\", "/").rsplit("/", 1)[-1]
        extension = Path(clean).suffix.lower()
        if extension not in job_ads.FILE_TYPES:
            raise ApiError("bad_type", "Only PDF, Word (.docx) and text files can be read")
        if not isinstance(data_base64, str):
            raise ApiError("bad_payload", "The file data must be text")
        if len(data_base64) > (job_ads.MAX_FILE_BYTES + 2) // 3 * 4 + 4:
            raise ApiError("too_big", "The file is larger than 10 MB")
        try:
            raw = base64.b64decode(data_base64, validate=True)
        except (binascii.Error, ValueError):
            raise ApiError("bad_payload", "The file data is not valid")
        if len(raw) > job_ads.MAX_FILE_BYTES:
            raise ApiError("too_big", "The file is larger than 10 MB")
        if not raw:
            raise ApiError("no_text", job_ads.NO_TEXT_FILE)
        with tempfile.TemporaryDirectory(prefix="tailored-ad-") as folder:
            staged = Path(folder) / ("ad" + extension)
            staged.write_bytes(raw)
            del raw
            return self._job_ad_from_file(profile_id, staged, clean)

    @_endpoint()
    @_tailor_errors
    def job_ad_update(self, job_ad_id: Any, fields: Any) -> Dict[str, Any]:
        return job_ads.update_fields(self._conn, self._profile_id(), job_ad_id, fields)

    @_endpoint()
    @_tailor_errors
    def job_ad_get(self, job_ad_id: Any) -> Dict[str, Any]:
        return job_ads.get(self._conn, self._profile_id(), job_ad_id)

    @_endpoint()
    def job_ads_list(self) -> List[Dict[str, Any]]:
        return job_ads.list_all(self._conn, self._profile_id())

    @_endpoint()
    def tailor_choices(self) -> Dict[str, Any]:
        """What the Tailor screen and the Home card offer: the résumés to start from, the Your
        Data topics that can be added (with how many notes each has), the open tailorings."""
        profile_id = self._profile_id()
        counts = {t["key"]: t["blocks"] for t in notes.overview(profile_id)}
        return {
            "documents": documents.list_all(self._conn, profile_id, "resume"),
            "topics": [{"key": key, "blocks": counts.get(key, 0)} for key in tailoring.TAILOR_TOPICS],
            "open": tailoring.list_open(self._conn, profile_id),
            "job_ads": job_ads.list_all(self._conn, profile_id),
            # Write a cover letter: the letters for the layout and as examples of tone, and
            # what "What do you want?" starts on
            "letters": documents.list_all(self._conn, profile_id, "letter"),
            "default_choice": tailoring.default_choice(self._conn, profile_id),
        }

    @_endpoint()
    @_tailor_errors
    def job_ad_delete(self, job_ad_id: Any) -> None:
        """Remove an ad and its tailorings; the résumés made from it stay."""
        profile_id = self._profile_id()
        job_ads.get(self._conn, profile_id, job_ad_id)  # not_found for another profile's ad
        tailoring.forget_proposals_of_ad(self._conn, profile_id, job_ad_id)
        job_ads.delete(self._conn, profile_id, job_ad_id)

    @_endpoint()
    @_tailor_errors
    def job_ad_removal(self, job_ad_id: Any) -> Dict[str, int]:
        """What removing the ad would take with it, for the question asked before:
        {"finished", "checks", "unfinished"}."""
        profile_id = self._profile_id()
        job_ads.get(self._conn, profile_id, job_ad_id)  # not_found for another profile's ad
        return tailoring.removal_counts(self._conn, profile_id, job_ad_id)

    @_endpoint()
    @_tailor_errors
    def tailoring_start(self, job_ad_id: Any, base_document_id: Any, inputs: Any) -> Dict[str, Any]:
        return tailoring.start(self._conn, self._profile_id(), job_ad_id, base_document_id, inputs)

    @_endpoint(locked=False)
    @_tailor_errors
    def tailoring_prepare(self, tailoring_id: Any) -> Dict[str, Any]:
        """The AI request for the panel, already made: proposal id, prompt, what is sent, mode.
        In copy-paste mode after a refused answer, the prompt is the correction request for
        the same chat."""
        with db.LOCK:
            profile_id = self._profile_id()
            language = self._language()
            before = tailoring.get(self._conn, profile_id, tailoring_id)
            if before["status"] == "done":
                raise ApiError("not_pending", "This résumé is already tailored")
        state = self._ai_cache if self._ai_cache is not None else self._refresh_ai()  # may run claude
        mode = state["mode"]
        if mode == "none":
            raise ApiError("no_ai", "No AI is connected")
        provider = "claude_code" if mode == "connected" else "copy_paste"
        with db.LOCK:
            if self._active_id != profile_id:
                raise ApiError("no_profile", "The profile changed")
            request = tailoring.prepare(self._conn, profile_id, tailoring_id, user_language=language)
            task = request["task"]  # the résumé, the letter or both (a "Both" asking again for one part)
            definition = registry.get(task)
            if request["fresh"]:  # what the user typed also goes to the Your Data inbox, once
                for key in ("emphasis", "angle", "notes"):
                    try:
                        if notes.capture(profile_id, request["inputs"].get(key, ""), key) is not None:
                            activity.log(
                                self._conn, profile_id, "notes_captured", None,
                                {"source": key, "characters": len(request["inputs"][key])},
                            )
                    except NotesError:
                        log.warning("a tailoring field could not be kept in the inbox")
            previous = None
            if before["status"] == "failed" and before["proposal_id"]:
                try:
                    previous = proposals.get(self._conn, before["proposal_id"])
                except KeyError:
                    previous = None
            proposal_id = proposals.create(self._conn, profile_id, task, provider, request["payload"])
            tailoring.set_proposal(self._conn, profile_id, tailoring_id, proposal_id)
            activity.log(self._conn, profile_id, "ai_request", proposal_id, {"task": task, "provider": provider})
        prompt = prompting.build_prompt(definition, request["payload"])
        if mode == "copy_paste" and previous is not None and previous.get("raw_answer"):
            errors = [line for line in (before["error"] or "").split("\n") if line] or ["The answer could not be used."]
            raw = str(previous["raw_answer"])
            parsed = previous.get("parsed")
            if previous.get("task") != task and isinstance(parsed, dict):
                # "Both" with one part made: the correction echoes only the part asked again
                raw = json.dumps({k: parsed[k] for k in request["parts"] if k in parsed}, ensure_ascii=False)
            prompt = correction_request(definition, raw, errors)
        sent = prompting.sent_summary(definition, request["payload"])
        sent.append({"label_key": "ai.sent.contacts_withheld", "chars": None})
        if task != tailoring.TASK:
            sent.append({"label_key": "ai.sent.letters_not_sent", "chars": None})
        return {
            "proposal_id": proposal_id,
            "prompt": prompt,
            "sent": sent,
            "mode": mode,
            "task": task,
            "tailoring_id": tailoring_id,
        }

    @_endpoint()
    @_tailor_errors
    def tailoring_complete(self, tailoring_id: Any, proposal_id: Any) -> Dict[str, Any]:
        """Use the answer of ``proposal_id`` (a request made for this tailoring). Once done,
        asking again returns the same record. All of it, the check included, runs under
        db.LOCK: two completions, or a new request made meanwhile, run one after the other."""
        profile_id = self._profile_id()
        record = tailoring.get(self._conn, profile_id, tailoring_id)
        proposal = self._owned_proposal(proposal_id)
        # Only the latest request made for this tailoring (an older one is rejected when a new
        # one is made), of this profile.
        if (
            proposal["profile_id"] != profile_id
            or proposal["task"] not in TAILOR_TASKS
            or proposal["id"] != record["proposal_id"]
        ):
            raise ApiError("not_found", "This answer is not for this job ad")
        if record["status"] == "done":
            return record
        if proposal["status"] != "pending" or proposal["parsed"] is None:
            raise ApiError("not_pending", "There is no answer to use yet")
        try:
            done = tailoring.complete(self._conn, profile_id, tailoring_id, proposal["parsed"])
        except TailoringError as exc:
            if exc.code != "bad_answer":
                raise
            proposals.decide(self._conn, str(proposal["id"]), "rejected")
            definition = registry.get(str(proposal["task"]))
            raw = proposal["raw_answer"] or json.dumps(proposal["parsed"], ensure_ascii=False)
            raise ApiError(
                "bad_answer", str(exc),
                {"errors": exc.errors, "correction": correction_request(definition, str(raw), exc.errors)},
            )
        # Accepted also when "Both" made one part and asks again for the other (a new request).
        proposals.decide(self._conn, str(proposal["id"]), "accepted")
        made = done.pop("made", None) or []
        company = (done["job_ad"] or {}).get("company")
        if "resume" in made:
            activity.log(
                self._conn, profile_id, "resume_tailored", done["result_document_id"],
                {
                    "title": activity.document_title(self._conn, profile_id, done["result_document_id"]),
                    "company": company,
                    "checks": len(done["checks"]),
                },
            )
        if "letter" in made:
            activity.log(
                self._conn, profile_id, "letter_tailored", done["letter_document_id"],
                {
                    "title": activity.document_title(self._conn, profile_id, done["letter_document_id"]),
                    "company": company,
                    "checks": len((done["letter"] or {}).get("checks") or []),
                },
            )
        return done

    @_endpoint()
    @_tailor_errors
    def tailoring_get(self, tailoring_id: Any) -> Dict[str, Any]:
        return tailoring.get(self._conn, self._profile_id(), tailoring_id)

    @_endpoint()
    def tailoring_for_document(self, document_id: Any) -> Optional[Dict[str, Any]]:
        return tailoring.for_document(self._conn, self._profile_id(), document_id)

    @_endpoint()
    @_tailor_errors
    def tailoring_discard(self, tailoring_id: Any) -> None:
        tailoring.discard(self._conn, self._profile_id(), tailoring_id)

    del _tailor_errors  # a decorator for the methods above, not a method of the bridge

    # ---------- Analytics (analytics.py, applications.py) ----------
    # One application per job applied to. Figures are computed for the active profile, with
    # today's date and the Mac's time zone.

    def _application_errors(fn: Callable) -> Callable:  # type: ignore[misc]  # a decorator, class-body only
        @functools.wraps(fn)
        def wrapper(self: "Api", *args: Any, **kwargs: Any) -> Any:
            try:
                return fn(self, *args, **kwargs)
            except ApplicationError as exc:
                raise ApiError(exc.code, str(exc), {"field": exc.field} if exc.code == "invalid" else None)

        return wrapper

    @staticmethod
    def _application_fields(fields: Any) -> Dict[str, Any]:
        if not isinstance(fields, dict) or not all(isinstance(k, str) for k in fields):
            raise ApiError("bad_request", "The fields must be an object")
        return dict(fields)

    @_endpoint()
    def analytics(self) -> Dict[str, Any]:
        return analytics.compute(self._conn, self._profile_id(), date.today())

    @_endpoint()
    def analytics_day(self, date_iso: Any, measure: Any) -> List[Dict[str, Any]]:
        profile_id = self._profile_id()
        if measure not in analytics.MEASURES:
            raise ApiError("bad_request", "Unknown measure")
        try:
            day = date.fromisoformat(date_iso) if isinstance(date_iso, str) and len(date_iso) == 10 else None
        except ValueError:
            day = None
        if day is None:
            raise ApiError("bad_request", "The day must be a date such as 2026-12-08")
        return analytics.day(self._conn, profile_id, day, measure)

    @_endpoint()
    @_application_errors
    def application_create(self, fields: Any) -> Dict[str, Any]:
        profile_id = self._profile_id()
        return applications.create(self._conn, profile_id, **self._application_fields(fields))

    @_endpoint()
    @_application_errors
    def application_update(self, application_id: Any, fields: Any) -> Dict[str, Any]:
        profile_id = self._profile_id()
        return applications.update(self._conn, profile_id, application_id, **self._application_fields(fields))

    @_endpoint()
    @_application_errors
    def application_set_status(self, application_id: Any, status: Any) -> Dict[str, Any]:
        return applications.set_status(self._conn, self._profile_id(), application_id, status)

    @_endpoint()
    def applications_list(self, limit: Any = 200, offset: Any = 0) -> Dict[str, Any]:
        """One page of the applications (drafts first, then the latest sent) and the total, so
        the view can reach every one of them."""
        profile_id = self._profile_id()
        for value, low in ((limit, 1), (offset, 0)):
            if isinstance(value, bool) or not isinstance(value, int) or value < low:
                raise ApiError("bad_request", "The page must be given as whole numbers")
        if limit > MAX_PAGE:
            raise ApiError("bad_request", "A page can hold at most %d applications" % MAX_PAGE)
        return {
            "items": applications.list_all(self._conn, profile_id, limit, offset),
            "total": applications.count(self._conn, profile_id),
        }

    @_endpoint()
    @_application_errors
    def application_delete(self, application_id: Any) -> None:
        applications.delete(self._conn, self._profile_id(), application_id)

    @_endpoint()
    def application_suggestions(self) -> Dict[str, List[str]]:
        return applications.suggestions(self._conn, self._profile_id())

    @_endpoint()
    def application_for_document(self, document_id: Any) -> Optional[Dict[str, Any]]:
        return applications.for_document(self._conn, self._profile_id(), document_id)

    del _application_errors  # a decorator for the methods above, not a method of the bridge

    # ---------- Import a file into an editable document (imports.py) ----------
    # A kept file is read and structured in the task runner (never on the UI's thread); the
    # result stays in memory until import_confirm saves it. The AI step goes through the same
    # proposals as ai_prepare, so ai_run / ai_submit_answer / task_get work on it unchanged.

    def _import_errors(fn: Callable) -> Callable:  # type: ignore[misc]  # a decorator, class-body only
        @functools.wraps(fn)
        def wrapper(self: "Api", *args: Any, **kwargs: Any) -> Any:
            try:
                return fn(self, *args, **kwargs)
            except imports.ImportFailure as exc:
                raise ApiError(exc.code, str(exc), exc.data)

        return wrapper

    def _import_task_fn(self, input: Any) -> Callable:
        """Read and structure the file. A retry after a restart makes a new import of the same
        file (the old one was only in memory); the result names the import to show."""
        data = input if isinstance(input, dict) else {}

        def run(report: Callable[[str, Optional[float]], None]) -> Dict[str, Any]:
            try:
                profile_id = self._profile_id()
                try:
                    item = self._imports.get(profile_id, data.get("import_id"))
                except imports.ImportFailure:
                    item = imports.new_import(self._conn, profile_id, data.get("file_id"), data.get("kind"))
                    self._imports.add(item)
                imports.read(self._conn, item, report)
                return {"import_id": item.id}
            except imports.ImportFailure as exc:
                raise TaskFailed(exc.code) from exc
            except ApiError as exc:
                raise TaskFailed(exc.code) from exc
            except Exception as exc:
                log.exception("Import task failed")
                raise TaskFailed("internal") from exc

        return run

    @_endpoint()
    @_import_errors
    def import_start(self, file_id: Any, kind: Any = None) -> Dict[str, str]:
        """Start reading a kept file (``kind``: resume or letter; the file's own by default)."""
        profile_id = self._profile_id()
        item = imports.new_import(self._conn, profile_id, file_id, kind)
        self._imports.add(item)
        task_input = {"import_id": item.id, "file_id": item.file_id, "kind": item.kind}
        task_id = self._runner.start("import", self._import_task_fn(task_input), profile_id=profile_id, input=task_input)
        return {"import_id": item.id, "task_id": task_id}

    @_endpoint()
    @_import_errors
    def import_get(self, import_id: Any) -> Dict[str, Any]:
        """The import on the review screen (it is never the one dropped to make room)."""
        return imports.view(self._imports.get(self._profile_id(), import_id, shown=True))

    @_endpoint()
    @_import_errors
    def import_move(self, import_id: Any, line: Any, target: Any) -> Dict[str, Any]:
        """Move one line of the file to another part of the document ("Move to…"; see
        import_moves.py). The document is built again from the lines; undo with import_move_undo."""
        item = self._imports.get(self._profile_id(), import_id)
        imports.move(item, line, target)
        return imports.view(item)

    @_endpoint()
    @_import_errors
    def import_move_undo(self, import_id: Any) -> Dict[str, Any]:
        item = self._imports.get(self._profile_id(), import_id)
        imports.undo_move(item)
        return imports.view(item)

    @_endpoint()
    @_import_errors
    def import_update(self, import_id: Any, choices: Any) -> Dict[str, Any]:
        """Another kind, language or template, or the photo left out: {kind, language, template,
        use_photo}, any of them."""
        item = self._imports.get(self._profile_id(), import_id)
        imports.update(item, choices)
        return imports.view(item)

    @_endpoint(locked=False)
    @_import_errors
    def import_ai_prepare(self, import_id: Any, layout: Any = False) -> Dict[str, Any]:
        """The AI request for the panel, already made (as tailoring_prepare): ``layout`` True
        also asks for the template and fonts."""
        with db.LOCK:
            profile_id = self._profile_id()
            item = self._imports.get(profile_id, import_id)
        state = self._ai_cache if self._ai_cache is not None else self._refresh_ai()  # may run claude
        mode = state["mode"]
        if mode == "none":
            raise ApiError("no_ai", "No AI is connected")
        provider = "claude_code" if mode == "connected" else "copy_paste"
        request = imports.ai_request(item, layout is True)
        definition = registry.get(request["task"])
        with db.LOCK:
            if self._active_id != profile_id:
                raise ApiError("no_profile", "The profile changed")
            if item.proposal_id:
                proposals.reject_pending(self._conn, profile_id, item.proposal_id)
            proposal_id = proposals.create(self._conn, profile_id, request["task"], provider, request["payload"])
            item.proposal_id = proposal_id
            item.ai_task = request["task"]
            activity.log(self._conn, profile_id, "ai_request", proposal_id, {"task": request["task"], "provider": provider})
        sent = prompting.sent_summary(definition, request["payload"])
        for row in sent:  # the file's lines: shown exactly as they are sent
            if row["label_key"] == definition.sent_labels.get("lines"):
                row["text"] = import_ai.sent_text(request["payload"])
        sent.append({"label_key": "import.sent.contacts_withheld", "chars": None})
        if request["withheld"]:
            sent.append({
                "label_key": "import.sent.withheld_list", "chars": None,
                "vars": {"list": "; ".join("%s %s" % (w["placeholder"], w["original"]) for w in request["withheld"])},
            })
        return {
            "withheld": request["withheld"],
            "proposal_id": proposal_id,
            "prompt": prompting.build_prompt(definition, request["payload"]),
            "sent": sent,
            "mode": mode,
            "task": request["task"],
            "import_id": item.id,
            "model": service.MODELS.get(request["task"]),
        }

    @_endpoint()
    @_import_errors
    def import_ai_apply(self, import_id: Any, proposal_id: Any) -> Dict[str, Any]:
        """Show the document the AI's answer gives (the latest request made for this import)."""
        profile_id = self._profile_id()
        item = self._imports.get(profile_id, import_id)
        proposal = self._owned_proposal(proposal_id)
        if proposal["profile_id"] != profile_id or proposal["id"] != item.proposal_id or proposal["task"] not in import_ai.TASKS:
            raise ApiError("not_found", "This answer is not for this import")
        if proposal["status"] != "pending" or proposal["parsed"] is None:
            raise ApiError("not_pending", "There is no answer to use yet")
        try:
            imports.use_ai(item, proposal["parsed"])
        except import_ai.ImportAnswerError as exc:
            proposals.decide(self._conn, str(proposal["id"]), "rejected")
            definition = registry.get(str(proposal["task"]))
            raw = proposal["raw_answer"] or json.dumps(proposal["parsed"], ensure_ascii=False)
            raise ApiError(
                "bad_answer", str(exc),
                {"errors": exc.errors, "correction": correction_request(definition, str(raw), exc.errors)},
            )
        proposals.decide(self._conn, str(proposal["id"]), "accepted")
        return imports.view(item)

    @_endpoint()
    @_import_errors
    def import_ai_undo(self, import_id: Any) -> Dict[str, Any]:
        item = self._imports.get(self._profile_id(), import_id)
        imports.undo_ai(item)
        return imports.view(item)

    @_endpoint()
    @_import_errors
    def import_confirm(self, import_id: Any, title: Any = None, save_anyway: Any = False) -> Dict[str, Any]:
        """Save the reviewed document (title: the file's name unless given) and forget the import.
        While the words of the document and the file differ: ``check_failed`` with what differs,
        unless ``save_anyway`` is true (sent by the second confirmation that listed them)."""
        profile_id = self._profile_id()
        item = self._imports.get(profile_id, import_id)
        created = imports.confirm(self._conn, item, title, save_anyway is True)
        self._imports.drop(profile_id, item.id)
        return created

    @_endpoint()
    @_import_errors
    def import_discard(self, import_id: Any) -> None:
        profile_id = self._profile_id()
        item = self._imports.get(profile_id, import_id)
        if item.proposal_id:
            proposals.reject_pending(self._conn, profile_id, item.proposal_id)
        self._imports.drop(profile_id, item.id)

    del _import_errors  # a decorator for the methods above, not a method of the bridge

    # ---------- Keyword labels (label_groups.py, labels.py, label_suggest.py) ----------
    # The profile's groups and its view switches ("Show labels", experience bands). The labels
    # themselves travel in each document's content and are saved with it.

    @_endpoint()
    def label_groups_list(self) -> Dict[str, Any]:
        profile_id = self._profile_id()
        return {
            "groups": label_groups.list_groups(self._conn, profile_id),
            "view": label_groups.get_view(self._conn, profile_id),
            "colors": list(label_groups.COLORS),
        }

    @_endpoint()
    def label_group_create(self, name: Any, color: Any = None) -> Dict[str, Any]:
        return label_groups.create(self._conn, self._profile_id(), name, color)

    @_endpoint()
    def label_group_update(self, group_id: Any, fields: Any) -> Dict[str, Any]:
        return label_groups.update(self._conn, self._profile_id(), group_id, fields)

    @_endpoint()
    def label_groups_reorder(self, ids: Any) -> List[Dict[str, Any]]:
        return label_groups.reorder(self._conn, self._profile_id(), ids)

    @_endpoint()
    def label_group_delete(self, group_id: Any) -> None:
        label_groups.delete(self._conn, self._profile_id(), group_id)

    @_endpoint()
    def label_groups_add_starters(self) -> List[Dict[str, Any]]:
        """Skills, Results, Leadership, Tools, Languages, in the interface language."""
        return label_groups.add_starters(self._conn, self._profile_id(), self._language())

    @_endpoint()
    def labels_set_view(self, view: Any) -> Dict[str, bool]:
        return label_groups.set_view(self._conn, self._profile_id(), view)

    @_endpoint(locked=False)
    def labels_suggest_prepare(self, content: Any, kind: Any) -> Dict[str, Any]:
        """The AI request for "Suggest labels" on the open document (unsaved changes
        included), contacts withheld: proposal id, prompt, what is sent, mode."""
        if kind not in documents.KINDS:
            raise ApiError("bad_request", "Unknown document kind")
        with db.LOCK:
            profile_id = self._profile_id()
            errors = content_model.validate_kind(content, kind)
            if errors:
                raise DocumentError("invalid_content", "; ".join(errors[:5]), errors)
            groups = label_groups.list_groups(self._conn, profile_id)
        if not groups:
            raise ApiError("bad_request", "Make a label group first")
        state = self._ai_cache if self._ai_cache is not None else self._refresh_ai()  # may run claude
        mode = state["mode"]
        if mode == "none":
            raise ApiError("no_ai", "No AI is connected")
        provider = "claude_code" if mode == "connected" else "copy_paste"
        payload, mapping = label_suggest.build_request(content, kind, [g["name"] for g in groups])
        definition = registry.get(label_suggest.TASK)
        with db.LOCK:
            if self._active_id != profile_id:
                raise ApiError("no_profile", "The profile changed")
            proposal_id = proposals.create(self._conn, profile_id, label_suggest.TASK, provider, payload)
            activity.log(self._conn, profile_id, "ai_request", proposal_id, {"task": label_suggest.TASK, "provider": provider})
            self._label_requests[proposal_id] = {"mapping": mapping, "kind": kind}
            # Bounded: the oldest requests go first (a forgotten one is rebuilt from the content).
            while len(self._label_requests) > MAX_LABEL_REQUESTS:
                self._label_requests.pop(next(iter(self._label_requests)))
        sent = prompting.sent_summary(definition, payload)
        sent.append({"label_key": "ai.sent.contacts_withheld", "chars": None})
        return {
            "proposal_id": proposal_id,
            "prompt": prompting.build_prompt(definition, payload),
            "sent": sent,
            "mode": mode,
            "task": label_suggest.TASK,
        }

    @_endpoint()
    def labels_suggest_check(self, proposal_id: Any, content: Any) -> Dict[str, Any]:
        """The usable suggestions of the answer to ``proposal_id``, placed in ``content`` (the
        open document as it is now): {"suggestions": [...], "dropped": n}. Nothing is stored."""
        profile_id = self._profile_id()
        proposal = self._owned_proposal(proposal_id)
        if proposal["profile_id"] != profile_id or proposal["task"] != label_suggest.TASK:
            raise ApiError("not_found", "This answer is not a label suggestion")
        if proposal["parsed"] is None:
            raise ApiError("not_pending", "There is no answer to use yet")
        known = self._label_requests.get(str(proposal["id"]))
        if known:
            kind = known["kind"]
        else:
            kind = "letter" if isinstance(content, dict) and content.get("kind") == "letter" else "resume"
        errors = content_model.validate_kind(content, kind)
        if errors:
            raise DocumentError("invalid_content", "; ".join(errors[:5]), errors)
        groups = label_groups.list_groups(self._conn, profile_id)
        # After a restart the placeholders are made again from the same document.
        if known:
            mapping = known["mapping"]
        else:
            mapping = label_suggest.build_request(content, kind, [g["name"] for g in groups])[1]
        # Still pending: the person accepts or rejects the suggestions afterwards
        # (labels_suggest_decide).
        return label_suggest.check_answer(proposal["parsed"], content, kind, groups, mapping)

    @_endpoint()
    def labels_suggest_decide(self, proposal_id: Any, accepted: Any) -> None:
        """The suggestions are resolved: accepted (at least one kept) or rejected (none)."""
        if type(accepted) is not bool:
            raise ApiError("bad_request", "accepted must be true or false")
        profile_id = self._profile_id()
        proposal = self._owned_proposal(proposal_id)
        if proposal["profile_id"] != profile_id or proposal["task"] != label_suggest.TASK:
            raise ApiError("not_found", "This answer is not a label suggestion")
        if proposal["status"] == "pending":
            proposals.decide(self._conn, str(proposal["id"]), "accepted" if accepted else "rejected")
        self._label_requests.pop(str(proposal["id"]), None)

    # ---------- Job Spotter (job_spotter.py, spotter_text.py, spotter_score.py) ----------
    # Offers come in by paste or by file only: no network call. Reading files and the file
    # dialog run without the lock; the AI score goes through the same proposals as ai_prepare.

    def _spotter_errors(fn: Callable) -> Callable:  # type: ignore[misc]  # a decorator, class-body only
        @functools.wraps(fn)
        def wrapper(self: "Api", *args: Any, **kwargs: Any) -> Any:
            try:
                return fn(self, *args, **kwargs)
            except SpotterError as exc:
                raise ApiError(exc.code, str(exc))
            except JobAdError as exc:
                raise ApiError(exc.code, str(exc))
            except ApplicationError as exc:
                raise ApiError(exc.code, str(exc), {"field": exc.field} if exc.code == "invalid" else None)

        return wrapper

    def _offers_added(self, profile_id: str, result: Dict[str, Any], source: str, name: Optional[str] = None) -> Dict[str, Any]:
        result.pop("added_from", None)
        if result["added"] or result["duplicates"]:
            activity.log(
                self._conn, profile_id, "offers_added", None,
                {"count": len(result["added"]), "duplicates": result["duplicates"], "source": source, "file": name},
            )
        return result

    def _offers_from_file(self, profile_id: str, path: Path, name: str) -> Dict[str, Any]:
        text = spotter_text.file_text(path)  # never under the lock: a PDF can take a while
        with db.LOCK:
            if self._active_id != profile_id:
                raise ApiError("no_profile", "The profile changed while the file was read")
            result = job_spotter.add_text(self._conn, profile_id, text, None, "file", name)
            return self._offers_added(profile_id, result, "file", name)

    @_endpoint()
    @_spotter_errors
    def spotter_overview(self) -> Dict[str, Any]:
        """Everything the Job Spotter view shows first: the first page of offers (best first,
        without their full text; the other pages come from spotter_list), the settings
        (targets, résumé compared with, view), the résumés, and the rescore under way if any."""
        profile_id = self._profile_id()
        return {
            "page": job_spotter.list_page(self._conn, profile_id, 0),
            "settings": job_spotter.settings(self._conn, profile_id),
            "resumes": documents.list_all(self._conn, profile_id, "resume"),
            "rescore_task": self._spotter_rescores.get(profile_id),
        }

    @_endpoint()
    @_spotter_errors
    def spotter_list(self, page: Any = 0) -> Dict[str, Any]:
        """One page of the ranked offers: {"offers", "total", "page", "pages"}."""
        return job_spotter.list_page(self._conn, self._profile_id(), page)

    @_endpoint()
    @_spotter_errors
    def spotter_get(self, offer_id: Any) -> Dict[str, Any]:
        return job_spotter.get(self._conn, self._profile_id(), offer_id)

    @_endpoint()
    @_spotter_errors
    def spotter_add_text(self, text: Any, link: Any = None) -> Dict[str, Any]:
        """Paste: one offer or several (split locally); {"added", "duplicates", "found"}."""
        profile_id = self._profile_id()
        result = job_spotter.add_text(self._conn, profile_id, text, link)
        return self._offers_added(profile_id, result, "paste")

    @_endpoint(locked=False)
    @_spotter_errors
    def spotter_add_dropped(self, name: Any, data_base64: Any) -> Dict[str, Any]:
        """A file dropped on the page (.txt, .md, .eml, .pdf, .docx): its bytes come as base64."""
        with db.LOCK:
            profile_id = self._profile_id()
        if not isinstance(name, str):
            raise ApiError("bad_request", "The file name must be text")
        clean = name.replace("\\", "/").rsplit("/", 1)[-1]
        extension = Path(clean).suffix.lower()
        if extension not in spotter_text.FILE_TYPES:
            raise ApiError("bad_type", "Only .txt, .md, .eml, PDF and Word (.docx) files can be read")
        if not isinstance(data_base64, str):
            raise ApiError("bad_payload", "The file data must be text")
        if len(data_base64) > (spotter_text.MAX_FILE_BYTES + 2) // 3 * 4 + 4:
            raise ApiError("too_big", "The file is larger than 10 MB")
        try:
            raw = base64.b64decode(data_base64, validate=True)
        except (binascii.Error, ValueError):
            raise ApiError("bad_payload", "The file data is not valid")
        if len(raw) > spotter_text.MAX_FILE_BYTES:
            raise ApiError("too_big", "The file is larger than 10 MB")
        if not raw:
            raise ApiError("no_text", job_ads.NO_TEXT_FILE)
        with tempfile.TemporaryDirectory(prefix="tailored-offer-") as folder:
            staged = Path(folder) / ("offer" + extension)
            staged.write_bytes(raw)
            del raw
            return self._offers_from_file(profile_id, staged, clean)

    @_endpoint(locked=False)
    @_spotter_errors
    def spotter_choose_files(self) -> Dict[str, Any]:
        """The Mac file window (several files at once), then the offers of each file. A file
        that cannot be read is said in its own line; the others are still added."""
        with db.LOCK:
            profile_id = self._profile_id()
        types = ("Job offers (%s)" % ";".join("*" + e for e in spotter_text.FILE_TYPES),)
        if self._window is None:
            raise ApiError("no_window", "There is no window to show the dialog in")
        chosen = self._window.create_file_dialog(dialogs.OPEN, allow_multiple=True, file_types=types)
        if isinstance(chosen, str):
            chosen = [chosen]
        picked = [c for c in (chosen or []) if isinstance(c, str) and c]
        if not picked:
            raise ApiError("cancelled", "No file was chosen")
        files = []
        skipped = max(0, len(picked) - 20)
        for item in picked[:20]:
            path = Path(item)
            try:
                result = self._offers_from_file(profile_id, path, path.name)
                files.append({"name": path.name, "ok": True, "added": result["added"],
                              "duplicates": result["duplicates"], "found": result["found"],
                              "duplicate_titles": result.get("duplicate_titles", [])})
            except (JobAdError, SpotterError) as exc:
                files.append({"name": path.name, "ok": False, "error": {"code": exc.code, "message": str(exc)}})
        return {"files": files, "skipped": skipped}  # more than 20 files: the rest are named as skipped

    @_endpoint()
    @_spotter_errors
    def spotter_update(self, offer_id: Any, fields: Any) -> Dict[str, Any]:
        return job_spotter.update(self._conn, self._profile_id(), offer_id, fields)

    def _log_stage(self, profile_id: str, before: str, offer: Dict[str, Any]) -> None:
        if before != offer["stage"]:
            activity.log(
                self._conn, profile_id, "offer_stage", offer["id"],
                {"title": offer["title"], "company": offer["company"], "stage": offer["stage"]},
            )

    @_endpoint()
    @_spotter_errors
    def spotter_set_stage(self, offer_id: Any, stage: Any) -> Dict[str, Any]:
        profile_id = self._profile_id()
        before = job_spotter.get(self._conn, profile_id, offer_id, with_text=False)["stage"]
        offer = job_spotter.set_stage(self._conn, profile_id, offer_id, stage)
        self._log_stage(profile_id, before, offer)
        return offer

    @_endpoint()
    @_spotter_errors
    def spotter_set_preference(self, offer_id: Any, preference: Any) -> Dict[str, Any]:
        return job_spotter.set_preference(self._conn, self._profile_id(), offer_id, preference)

    @_endpoint()
    @_spotter_errors
    def spotter_archive(self, offer_ids: Any) -> Dict[str, int]:
        return {"archived": job_spotter.archive(self._conn, self._profile_id(), offer_ids)}

    @_endpoint()
    @_spotter_errors
    def spotter_delete(self, offer_ids: Any) -> Dict[str, int]:
        """Remove offers; their job ads, tailored résumés, letters and applications stay."""
        return {"deleted": job_spotter.delete(self._conn, self._profile_id(), offer_ids)}

    @_endpoint()
    @_spotter_errors
    def spotter_set_targets(self, targets: Any, resume_id: Any = None) -> Dict[str, Any]:
        """Save My targets and the résumé to compare with. Every offer is scored again in a
        background task (its id comes back as ``task_id``, followed with task_get), a chunk at
        a time, so the list stays usable meanwhile."""
        profile_id = self._profile_id()
        saved = job_spotter.set_targets(self._conn, profile_id, targets, resume_id, rescore=False)
        return {"settings": saved, "task_id": self._start_rescore(profile_id)}

    def _rescore_task_fn(self, task_input: Any) -> Callable:
        profile_id = task_input.get("profile_id") if isinstance(task_input, dict) else None

        def run(report: Callable[[str, Optional[float]], None]) -> Dict[str, Any]:
            if not isinstance(profile_id, str):
                raise ValueError("bad_request")
            generation = job_spotter.new_rescore(profile_id)
            report("spotter.rescore.stage", 0.0)
            done = job_spotter.rescore_all(self._conn, profile_id, report=report, generation=generation)
            return {"rescored": done}

        return run

    def _start_rescore(self, profile_id: str) -> str:
        task_input = {"profile_id": profile_id}
        task_id = self._runner.start(
            "spotter_rescore", self._rescore_task_fn(task_input), profile_id=profile_id, input=task_input
        )
        self._spotter_rescores[profile_id] = task_id
        return task_id

    @_endpoint()
    @_spotter_errors
    def spotter_suggest_targets(self, resume_id: Any) -> Dict[str, Any]:
        """Targets proposed from a résumé ("Fill from my résumé"); nothing is saved."""
        return job_spotter.suggest_targets(self._conn, self._profile_id(), resume_id)

    @_endpoint()
    @_spotter_errors
    def spotter_set_view(self, view: Any) -> str:
        return job_spotter.set_view(self._conn, self._profile_id(), view)

    @_endpoint()
    @_spotter_errors
    def spotter_tailor(self, offer_id: Any) -> Dict[str, Any]:
        """The job ad for "Tailor my résumé for this offer" (made once, then reused)."""
        profile_id = self._profile_id()
        had = job_spotter.get(self._conn, profile_id, offer_id, with_text=False)["job_ad_id"]
        ad = job_spotter.job_ad_for(self._conn, profile_id, offer_id)
        if ad["id"] != had:
            self._job_ad_added(profile_id, ad)
        return {"job_ad_id": ad["id"]}

    @_endpoint()
    @_spotter_errors
    def spotter_mark_applied(self, offer_id: Any) -> Dict[str, Any]:
        """Applied: the linked application is marked sent; ``needs_form`` when there is none."""
        profile_id = self._profile_id()
        before = job_spotter.get(self._conn, profile_id, offer_id, with_text=False)["stage"]
        result = job_spotter.mark_applied(self._conn, profile_id, offer_id)
        self._log_stage(profile_id, before, result["offer"])
        return result

    @_endpoint()
    @_spotter_errors
    def spotter_link_application(self, offer_id: Any, application_id: Any) -> Dict[str, Any]:
        """After the Record an application form: the offer keeps the application it made."""
        return job_spotter.link_application(self._conn, self._profile_id(), offer_id, application_id)

    @_endpoint(locked=False)
    @_spotter_errors
    def spotter_open_link(self, offer_id: Any) -> None:
        """Open the offer's own link (http or https only) in the user's browser."""
        with db.LOCK:
            offer = job_spotter.get(self._conn, self._profile_id(), offer_id, with_text=False)
        link = spotter_text.clean_link(offer.get("link"))
        if link is None:
            raise ApiError("bad_link", "This offer has no web link")
        webbrowser.open(link)

    @_endpoint(locked=False)
    @_spotter_errors
    def spotter_ai_prepare(self, offer_ids: Any) -> Dict[str, Any]:
        """The AI request that rates up to 10 offers at once, for the AI panel."""
        task = job_spotter.scoring.TASK
        contacts: Dict[str, str] = {}
        with db.LOCK:
            profile_id = self._profile_id()
            payload = job_spotter.ai_payload(self._conn, profile_id, offer_ids, self._language(), mapping=contacts)
        state = self._ai_cache if self._ai_cache is not None else self._refresh_ai()  # may run claude
        mode = state["mode"]
        if mode == "none":
            raise ApiError("no_ai", "No AI is connected")
        provider = "claude_code" if mode == "connected" else "copy_paste"
        definition = registry.get(task)
        with db.LOCK:
            if self._active_id != profile_id:
                raise ApiError("no_profile", "The profile changed")
            proposal_id = proposals.create(self._conn, profile_id, task, provider, payload, contacts=contacts)
            activity.log(self._conn, profile_id, "ai_request", proposal_id, {"task": task, "provider": provider})
        sent = prompting.sent_summary(definition, payload)
        if "resume" in payload:
            sent.append({"label_key": "ai.sent.contacts_withheld", "chars": None})
        else:  # no résumé chosen: only emails and phone numbers are found
            sent.append({"label_key": "spotter.ai.sent_targets_withheld", "chars": None})
        return {
            "proposal_id": proposal_id,
            "prompt": prompting.build_prompt(definition, payload),
            "sent": sent,
            "mode": mode,
            "task": task,
            "count": len(job_spotter.scoring.sent_ids(payload)),
        }

    @_endpoint()
    @_spotter_errors
    def spotter_ai_apply(self, proposal_id: Any) -> Dict[str, Any]:
        """Keep the AI scores of an answered request; the rated offers come back (``offers``)."""
        profile_id = self._profile_id()
        proposal = self._owned_proposal(proposal_id)
        if proposal["profile_id"] != profile_id or proposal["task"] != job_spotter.scoring.TASK:
            raise ApiError("not_found", "This answer is not for Job Spotter")
        if proposal["status"] != "pending" or proposal["parsed"] is None:
            raise ApiError("not_pending", "There is no answer to use yet")
        sent = job_spotter.scoring.sent_ids(proposal["request"])
        try:
            contacts = proposal["contacts"]
            result = job_spotter.store_ai(
                self._conn, profile_id, proposal["parsed"], sent,
                contacts=contacts, literals=tailoring.sent_literals(proposal["request"], contacts),
            )
        except SpotterError:
            proposals.decide(self._conn, str(proposal["id"]), "rejected")
            raise
        proposals.decide(self._conn, str(proposal["id"]), "accepted")
        result["offers"] = [job_spotter.get(self._conn, profile_id, i, with_text=False) for i in result["rated"]]
        return result

    del _spotter_errors  # a decorator for the methods above, not a method of the bridge
