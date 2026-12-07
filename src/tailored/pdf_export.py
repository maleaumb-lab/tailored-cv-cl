"""Paginated PDF export through the window's own WKWebView (macOS only).

The page is printed by WebKit's native print operation, saved straight to a
file: no print panel, no progress panel, zero margins, one PDF page per paper
page. Every AppKit call runs on the main thread (``AppHelper.callAfter``); the
calling thread waits on an event with a timeout, so it must never be the main
thread while the GUI loop is running.

APIs used, with their minimum macOS version (SDK headers):
- ``-[WKWebView printOperationWithPrintInfo:]``: macOS 11.0. On older systems
  the private ``_printOperationWithPrintInfo:`` (the one pywebview itself uses
  for ``window.print()``) is tried instead.
- ``NSPrintInfo`` paper size, margins, ``NSPrintSaveJob``: macOS 10.0;
  ``initWithDictionary:``: 10.0; ``NSPaperOrientationPortrait``: 10.9 (enum);
  ``NSPrintingPaginationMode*`` enum values (0 and 1, the same values as the
  older ``NSAutoPagination``/``NSFitPagination``): compile-time constants.
- ``NSPrintJobSavingURL``: macOS 10.6.
- ``CGSessionCopyCurrentDictionary`` (Quartz, GUI session test): macOS 10.3.
- ``-[NSPrintOperation runOperationModalForWindow:delegate:didRunSelector:contextInfo:]``,
  ``setShowsPrintPanel:``, ``setShowsProgressPanel:``: macOS 10.0.
"""
from __future__ import annotations

import logging
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Set

from . import paths

log = logging.getLogger(__name__)

PAPERS = {"A4": (595.0, 842.0), "Letter": (612.0, 792.0)}
DEFAULT_TIMEOUT = 30.0
FIXTURE = Path(__file__).resolve().parent / "ui" / "fixtures" / "three_pages.html"

ERROR_MESSAGES = {
    "no_webview": "The app window has no web view to print from.",
    "print_failed": "The web view could not print the page to a PDF file.",
    "timeout": "The PDF export did not finish in time.",
}

# One export at a time: each one runs a modal print session on the main thread.
_EXPORT_LOCK = threading.Lock()
# Operations and delegates of print sessions still running. AppKit does not
# retain the delegate, so Python must, until the completion arrives, even after
# the caller gave up waiting (a freed delegate crashes the app).
_IN_FLIGHT: Set[Any] = set()
_delegate_class: Any = None


class ExportError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or ERROR_MESSAGES.get(code, code))
        self.code = code


def paper_size(paper: str) -> tuple:
    try:
        return PAPERS[paper]
    except KeyError:
        raise ValueError("Unknown paper: %r" % (paper,))


def gui_session_available() -> bool:
    """True when this process can reach a logged-in window server session."""
    try:
        import Quartz

        session = Quartz.CGSessionCopyCurrentDictionary()
        return bool(session) and bool(session.get("kCGSessionOnConsoleKey", True))
    except Exception:
        return False


def _print_delegate_class() -> Any:
    """The NSObject subclass that receives the print operation's completion."""
    global _delegate_class
    if _delegate_class is None:
        import objc
        from Foundation import NSObject

        class TailoredPrintDelegate(NSObject):
            def initWithCallback_(self, callback):
                self = objc.super(TailoredPrintDelegate, self).init()
                if self is None:
                    return None
                self.callback = callback
                return self

            @objc.typedSelector(b"v@:@Z^v")
            def printOperationDidRun_success_contextInfo_(self, operation, success, info):
                self.callback(bool(success))

        _delegate_class = TailoredPrintDelegate
    return _delegate_class


def _native_view(window: Any) -> Any:
    # Only look the backend up once pywebview has loaded it: importing it here
    # would set up an NSApplication in a process that has no window.
    cocoa = sys.modules.get("webview.platforms.cocoa")
    if cocoa is None:
        raise ExportError("no_webview")
    instance = cocoa.BrowserView.instances.get(getattr(window, "uid", None))
    if instance is None or getattr(instance, "webview", None) is None:
        raise ExportError("no_webview")
    return instance


def _print_info(width: float, height: float, out_path: Path) -> Any:
    import AppKit
    from Foundation import NSURL, NSMakeSize, NSMutableDictionary

    # An NSDictionary, not a Python dict: AppKit looks keys up and a dict raises KeyError.
    info = AppKit.NSPrintInfo.alloc().initWithDictionary_(NSMutableDictionary.dictionary())
    info.setPaperSize_(NSMakeSize(width, height))
    info.setOrientation_(AppKit.NSPaperOrientationPortrait)
    info.setTopMargin_(0.0)
    info.setBottomMargin_(0.0)
    info.setLeftMargin_(0.0)
    info.setRightMargin_(0.0)
    info.setHorizontalPagination_(AppKit.NSPrintingPaginationModeFit)
    info.setVerticalPagination_(AppKit.NSPrintingPaginationModeAutomatic)
    info.setHorizontallyCentered_(False)
    info.setVerticallyCentered_(False)
    info.setJobDisposition_(AppKit.NSPrintSaveJob)
    info.dictionary()[AppKit.NSPrintJobSavingURL] = NSURL.fileURLWithPath_(str(out_path))
    return info


def _print_operation(webview: Any, info: Any) -> Any:
    if webview.respondsToSelector_(b"printOperationWithPrintInfo:"):  # macOS 11+
        return webview.printOperationWithPrintInfo_(info)
    if webview.respondsToSelector_(b"_printOperationWithPrintInfo:"):
        return webview._printOperationWithPrintInfo_(info)
    return None


def export_pdf(
    window: Any, out_path: Path, paper: str = "A4", timeout: float = DEFAULT_TIMEOUT
) -> Path:
    """Print the window's current page to a paginated PDF at ``out_path``."""
    if not _EXPORT_LOCK.acquire(timeout=timeout):
        raise ExportError("timeout", "An earlier PDF export has not finished yet.")
    try:
        return _export_pdf(window, out_path, paper, timeout)
    finally:
        _EXPORT_LOCK.release()


def _export_pdf(window: Any, out_path: Path, paper: str, timeout: float) -> Path:
    """export_pdf without the export lock: the caller holds it."""
    width, height = paper_size(paper)
    out_path = Path(out_path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()
    instance = _native_view(window)

    from Foundation import NSMakeRect
    from PyObjCTools import AppHelper

    done = threading.Event()
    abandoned = threading.Event()
    outcome: Dict[str, Any] = {}
    held: Dict[str, Any] = {}

    def finished(success: bool) -> None:  # main thread
        outcome["success"] = success
        _IN_FLIGHT.discard(held.get("operation"))
        _IN_FLIGHT.discard(held.get("delegate"))
        done.set()

    def start() -> None:  # main thread
        if abandoned.is_set():
            return
        try:
            webview = instance.webview
            if webview is None:
                outcome["code"] = "no_webview"
                done.set()
                return
            operation = _print_operation(webview, _print_info(width, height, out_path))
            if operation is None:
                outcome["code"] = "print_failed"
                outcome["message"] = "This macOS version cannot print a web view to a file."
                done.set()
                return
            operation.setShowsPrintPanel_(False)
            operation.setShowsProgressPanel_(False)
            # Without a frame the print view has no size and the PDF comes out blank.
            operation.view().setFrame_(NSMakeRect(0.0, 0.0, width, height))
            delegate = _print_delegate_class().alloc().initWithCallback_(finished)
            held.update(operation=operation, delegate=delegate)
            _IN_FLIGHT.update((operation, delegate))
            operation.runOperationModalForWindow_delegate_didRunSelector_contextInfo_(
                instance.window, delegate, b"printOperationDidRun:success:contextInfo:", None
            )
        except Exception:
            _IN_FLIGHT.discard(held.get("operation"))
            _IN_FLIGHT.discard(held.get("delegate"))
            log.exception("The print operation could not start")  # the detail stays in the log
            outcome["code"] = "print_failed"
            done.set()

    if _IN_FLIGHT:
        raise ExportError("timeout", "An earlier PDF export has not finished yet.")
    AppHelper.callAfter(start)
    if not done.wait(timeout):
        abandoned.set()
        raise ExportError("timeout")
    if "code" in outcome:
        raise ExportError(outcome["code"], outcome.get("message", ""))
    if not outcome.get("success"):
        raise ExportError("print_failed", "The print operation reported a failure.")
    if not out_path.is_file() or out_path.stat().st_size == 0:
        raise ExportError("print_failed", "The print operation wrote no PDF file.")
    return out_path


def _loop_running() -> bool:
    import webview

    return webview.guilib is not None and bool(webview.windows)


# The print page (ui/print.html) sets one of these when it has drawn the document or failed.
READY_SCRIPT = (
    "(window.__tailoredPrintError ? 'error:' + String(window.__tailoredPrintError) : "
    "(window.__tailoredPrintReady === true ? 'ready' : ''))"
)
READY_POLL = 0.1
# The page count the print page predicted (render.layoutPages), read before the window closes.
PRINT_PAGES_SCRIPT = "window.__tailoredPrintPages"


def predicted_pages(window: Any) -> Optional[int]:
    """The print page's own page count, or None when it gave none (never fails the export)."""
    try:
        value = window.evaluate_js(PRINT_PAGES_SCRIPT)
    except Exception:
        return None
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def wait_until_ready(window: Any, timeout: float = DEFAULT_TIMEOUT, poll: float = READY_POLL) -> None:
    """Wait for the page in ``window`` to set ``window.__tailoredPrintReady``."""
    deadline = time.monotonic() + timeout
    while True:
        state = window.evaluate_js(READY_SCRIPT)
        if state == "ready":
            return
        if isinstance(state, str) and state.startswith("error:"):
            raise ExportError(
                "print_failed", "The page could not show the document (%s)." % state[len("error:"):]
            )
        if time.monotonic() >= deadline:
            raise ExportError("timeout", "The document page was not ready in time.")
        time.sleep(poll)


def export_page(
    html_path: Path,
    out_path: Path,
    query: str = "",
    js_api: Any = None,
    wait_ready: bool = False,
    paper: str = "A4",
    timeout: float = DEFAULT_TIMEOUT,
    report: Optional[Dict[str, Any]] = None,
) -> Path:
    """Open ``html_path`` + ``query`` in a hidden window, export it to ``out_path``, close it.

    ``js_api`` is given to the hidden window as its bridge (window.pywebview.api). With
    ``wait_ready`` the export waits up to ``timeout`` for the page's ready flag (see
    READY_SCRIPT) after it has loaded, and a ``report`` dict gets ``predicted_pages``: the
    page count the page predicted (PRINT_PAGES_SCRIPT), or None. One export at a time: the
    whole run, window included, holds the export lock.

    Inside the app (GUI loop running) call it from a worker thread. Outside the app (command
    line) call it from the main thread: it starts the GUI loop for the export and returns
    once the loop has stopped.
    """
    paper_size(paper)
    html_path = Path(html_path).resolve()
    if not html_path.is_file():
        raise ExportError("print_failed", "The page to export does not exist.")

    import webview

    outcome: Dict[str, Any] = {}

    def run(window: Any) -> None:  # holds _EXPORT_LOCK
        try:
            if not window.events.loaded.wait(timeout):
                raise ExportError("timeout", "The page to export did not load in time.")
            if wait_ready:
                wait_until_ready(window, timeout)
                if report is not None:
                    report["predicted_pages"] = predicted_pages(window)
            outcome["path"] = _export_pdf(window, out_path, paper, timeout)
        except ExportError as exc:
            outcome["error"] = exc
        except Exception:
            log.exception("The PDF export failed")  # the detail can hold a file path: log only
            outcome["error"] = ExportError("print_failed")
        finally:
            try:
                window.destroy()
            except Exception:
                pass

    def locked_run(window: Any) -> None:
        with _EXPORT_LOCK:
            run(window)

    in_app = _loop_running()
    if not in_app:
        if threading.current_thread() is not threading.main_thread():
            raise ExportError("no_webview", "The export must start on the main thread.")
        if not gui_session_available():
            raise ExportError("no_webview", "No graphical session is available.")
    options: Dict[str, Any] = {"hidden": True, "width": 820, "height": 1100}
    if js_api is not None:
        options["js_api"] = js_api
    if in_app:
        if not _EXPORT_LOCK.acquire(timeout=timeout):
            raise ExportError("timeout", "An earlier PDF export has not finished yet.")
        try:
            window = webview.create_window("Tailored CV + CL export", str(html_path) + query, **options)
            run(window)
        finally:
            _EXPORT_LOCK.release()
    else:
        window = webview.create_window("Tailored CV + CL export", str(html_path) + query, **options)
        webview.start(locked_run, window, private_mode=True)  # returns when the window closes

    if "error" in outcome:
        raise outcome["error"]
    if "path" not in outcome:
        raise ExportError("print_failed", "The export window closed before the PDF was written.")
    return outcome["path"]


def export_html_file(
    html_path: Path, out_path: Path, paper: str = "A4", timeout: float = DEFAULT_TIMEOUT
) -> Path:
    """Export a self-contained page (no bridge, no ready flag): the PDF proof."""
    return export_page(html_path, out_path, paper=paper, timeout=timeout)


def measure(pdf_path: Path) -> Dict[str, Any]:
    """Page count and the size of each page, in points (from the media box)."""
    from pypdf import PdfReader

    reader = PdfReader(str(pdf_path))
    sizes = [
        [round(float(page.mediabox.width), 2), round(float(page.mediabox.height), 2)]
        for page in reader.pages
    ]
    return {"pages": len(sizes), "page_size": sizes[0] if sizes else None, "sizes": sizes}


def proof_path() -> Path:
    return paths.data_dir() / "exports-proof" / "three_pages.pdf"


def matches_proof(measured: Dict[str, Any], paper: str = "A4") -> bool:
    """3 pages, each the paper size within 1 pt."""
    width, height = paper_size(paper)
    sizes = measured.get("sizes") or []
    return len(sizes) == 3 and all(
        abs(w - width) <= 1.0 and abs(h - height) <= 1.0 for w, h in sizes
    )


def run_proof(out_path: Optional[Path] = None) -> Dict[str, Any]:
    """Export the three-page fixture and measure it."""
    target = Path(out_path) if out_path is not None else proof_path()
    written = export_html_file(FIXTURE, target)
    result = measure(written)
    result["path"] = str(written)
    return result

