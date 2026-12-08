"""Start-up: a crash leaves crash.log and a dialog; warnings go to tailored.log."""
from __future__ import annotations

import logging
import subprocess

import pytest

from tailored import __main__ as entry
from tailored import __version__, app, startup


@pytest.fixture(autouse=True)
def no_log_handler_left():
    yield
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, startup.HANDLER_MARK, False):
            root.removeHandler(handler)
            handler.close()


@pytest.fixture
def calls(monkeypatch):
    """Every subprocess.run call; ``defaults`` answers with the language in ``calls.lang``."""
    class Recorder(list):
        lang = "en-GB"

    recorder = Recorder()

    def fake_run(argv, *args, **kwargs):
        recorder.append(list(argv))
        out = b""
        if argv[:2] == ["defaults", "read"]:
            out = ('(\n    "%s"\n)\n' % recorder.lang).encode("utf-8")
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    # The pyobjc route to the system language is the one that may be broken; skip it.
    monkeypatch.setattr(startup, "_appkit_languages", lambda: [])
    return recorder


def osascript_message(calls):
    dialogs = [argv for argv in calls if argv and argv[0] == "osascript"]
    assert len(dialogs) == 1, calls
    return dialogs[0][-1]


def crash_with(monkeypatch, exc):
    def boom():
        raise exc

    monkeypatch.setattr(app, "main", boom)
    with pytest.raises(SystemExit) as stopped:
        entry.main()
    return stopped.value.code


def test_crash_writes_crash_log_shows_dialog_and_exits_nonzero(data_dir, calls, monkeypatch):
    code = crash_with(monkeypatch, RuntimeError("the web view library is broken"))
    assert code not in (0, None)
    text = (data_dir / "crash.log").read_text(encoding="utf-8")
    assert "RuntimeError: the web view library is broken" in text
    assert "Traceback" in text
    assert "Tailored CV + CL %s" % __version__ in text
    assert "macOS" in text
    assert "Python 3." in text
    message = osascript_message(calls)
    assert "Tailored CV + CL could not start" in message
    assert "crash.log" in message
    assert str(data_dir) in message


def test_crash_log_is_appended(data_dir, calls, monkeypatch):
    crash_with(monkeypatch, RuntimeError("first"))
    crash_with(monkeypatch, ImportError("No module named 'objc'"))
    text = (data_dir / "crash.log").read_text(encoding="utf-8")
    assert "RuntimeError: first" in text
    assert "ImportError: No module named 'objc'" in text


def test_crash_dialog_follows_a_french_system(data_dir, calls, monkeypatch):
    calls.lang = "fr-FR"
    crash_with(monkeypatch, RuntimeError("x"))
    message = osascript_message(calls)
    assert "Tailored CV + CL n'a pas pu démarrer" in message
    assert "crash.log" in message
    assert "—" not in message


def test_crash_dialog_never_raises(data_dir, monkeypatch):
    def broken_run(*args, **kwargs):
        raise OSError("no osascript here")

    monkeypatch.setattr(subprocess, "run", broken_run)
    monkeypatch.setattr(startup, "_appkit_languages", lambda: [])
    assert crash_with(monkeypatch, RuntimeError("x")) not in (0, None)
    assert (data_dir / "crash.log").is_file()


def test_clean_start_exits_zero_without_crash_log(data_dir, calls, monkeypatch):
    monkeypatch.setattr(app, "main", lambda: None)
    with pytest.raises(SystemExit) as stopped:
        entry.main()
    assert stopped.value.code in (0, None)
    assert not (data_dir / "crash.log").exists()
    assert [argv for argv in calls if argv[0] == "osascript"] == []


def test_logging_writes_warnings_and_above_to_tailored_log(data_dir):
    startup.setup_logging()
    logger = logging.getLogger("tailored.some_module")
    logger.info("routine detail")
    logger.warning("export went wrong")
    for handler in logging.getLogger().handlers:
        handler.flush()
    text = (data_dir / "tailored.log").read_text(encoding="utf-8")
    assert "export went wrong" in text
    assert "routine detail" not in text


def test_logging_rotates_at_one_megabyte(data_dir):
    handler = startup.setup_logging()
    assert handler.maxBytes == 1024 * 1024
    assert handler.backupCount == 2


def test_logging_set_up_twice_keeps_one_handler(data_dir):
    startup.setup_logging()
    startup.setup_logging()
    marked = [h for h in logging.getLogger().handlers if getattr(h, startup.HANDLER_MARK, False)]
    assert len(marked) == 1


def test_run_sets_up_logging_before_the_app(data_dir, calls, monkeypatch):
    def warn_then_stop():
        logging.getLogger("tailored.app").warning("seen during start-up")

    monkeypatch.setattr(app, "main", warn_then_stop)
    assert startup.run() == 0
    for handler in logging.getLogger().handlers:
        handler.flush()
    assert "seen during start-up" in (data_dir / "tailored.log").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "output,expected",
    [
        ('(\n    "fr-FR",\n    "en-FR"\n)\n', ["fr-FR", "en-FR"]),
        ('(\n    en\n)\n', ["en"]),
        ("", []),
    ],
)
def test_parse_apple_languages(output, expected):
    assert startup.parse_apple_languages(output) == expected


# ---------- the update watch: the app tells the next launch whether a fresh update started ----------

from tailored import update_watch  # noqa: E402


@pytest.fixture
def watch(tmp_path, monkeypatch):
    path = tmp_path / "update-watch.json"
    path.write_text('{"tag": "v0.2.0", "user_version": 11, "state": "pending"}', encoding="utf-8")
    monkeypatch.setenv(update_watch.ENV, str(path))
    return path


def test_a_crash_marks_the_watch_failed_before_the_dialog(data_dir, calls, monkeypatch, watch):
    import json

    states = []
    monkeypatch.setattr(startup, "show_crash_dialog", lambda folder: states.append(json.loads(watch.read_text())["state"]))
    assert crash_with(monkeypatch, RuntimeError("boom")) == 1
    assert states == ["failed"], "written before the dialog waits for the user"


def _window_open_for(monkeypatch, seconds):
    clock = iter([1000.0, 1000.0 + seconds])
    monkeypatch.setattr(startup.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(app, "main", lambda: None)


def test_a_window_left_open_without_its_page_starting_marks_the_watch_failed(data_dir, calls, monkeypatch, watch):
    import json

    _window_open_for(monkeypatch, startup.NO_START_SECONDS)
    assert startup.run() == 0
    assert json.loads(watch.read_text())["state"] == "failed"


def test_a_window_closed_quickly_during_a_slow_start_leaves_the_watch_pending(data_dir, calls, monkeypatch, watch):
    import json

    _window_open_for(monkeypatch, startup.NO_START_SECONDS - 1)
    assert startup.run() == 0
    assert json.loads(watch.read_text())["state"] == "pending"


def test_a_started_page_clears_the_watch(data_dir, calls, monkeypatch, watch):
    def main():
        update_watch.started()  # what Api.boot does once the page has loaded

    monkeypatch.setattr(app, "main", main)
    assert startup.run() == 0
    assert not watch.exists()


def test_without_a_watch_nothing_is_written(data_dir, calls, monkeypatch, tmp_path):
    monkeypatch.delenv(update_watch.ENV, raising=False)
    update_watch.failed("crash")
    update_watch.started()
    assert not (tmp_path / "update-watch.json").exists()


def test_boot_clears_the_watch(conn, watch):
    from tailored.api import Api

    assert Api(conn).boot()["ok"] is True
    assert not watch.exists()


def test_an_error_inside_boot_marks_the_watch_failed(conn, watch, monkeypatch):
    import json

    from tailored.api import Api

    api = Api(conn)
    monkeypatch.setattr(api, "_refresh_ai", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert api.boot()["ok"] is False
    assert json.loads(watch.read_text())["state"] == "failed"
