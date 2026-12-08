"""Tailored CV + CL launcher.

Standard library only, Python 3.9. It must work before any app code is
installed, so it never imports ``tailored``.

At every launch it asks GitHub for the latest release. If that release is
newer than the installed one it downloads it, checks it, swaps the code and
starts the app. Any problem along the way keeps the installed version: no
network, a rate limit, a damaged download, a release that does not import.
Data (``app.db``, ``files/``) lives outside ``runtime/`` and is never touched
here.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Tuple
from urllib.parse import urlparse

REPO = "maleaumb-lab/tailored-cv-cl"
API_URL = "https://api.github.com/repos/%s/releases/latest"
USER_AGENT = "tailored-cv-cl-launcher"

CHECK_TIMEOUT = 3.0  # seconds to wait for the release information
DOWNLOAD_TIMEOUT = 30.0
MAX_JSON_BYTES = 1024 * 1024
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
MAX_UNPACKED_BYTES = 300 * 1024 * 1024
PIP_TIMEOUT = 30 * 60
CHECK_MARKER = "Tailored launcher checks passed"
LOG_LIMIT_BYTES = 100 * 1024


class UpdateError(Exception):
    """An update step failed; the installed version stays in place."""


class BrokenInstall(Exception):
    """The installed version itself no longer starts; only a reinstall can help."""


# ---------------------------------------------------------------------------
# Paths and logging
# ---------------------------------------------------------------------------


APP_FOLDER = "Tailored CV + CL"
# LEGACY: the app's working name before it was renamed; used only by the one-time folder move below.
LEGACY_APP_FOLDER = "CV Tailor"


def migrate_legacy_folder(support: Path) -> None:
    """Same one-time move as ``tailored.paths`` (which we cannot import): the old data folder
    becomes the new one, by an atomic rename, only when the new one does not exist yet."""
    new = support / APP_FOLDER
    old = support / LEGACY_APP_FOLDER
    if new.exists() or not old.is_dir():
        return
    try:
        os.rename(str(old), str(new))
    except OSError as exc:
        sys.stderr.write("warning: could not move %s to %s: %s\n" % (old, new, exc))


def runtime_dir(*, migrate: bool = True) -> Path:
    """Same rule as ``tailored.paths.runtime_dir()`` (which we cannot import)."""
    env = os.environ.get("TAILORED_DATA_DIR")
    if env:
        base = Path(env)
    else:
        support = Path.home() / "Library" / "Application Support"
        if migrate:
            migrate_legacy_folder(support)
        base = support / APP_FOLDER
    return base / "runtime"


def venv_python(runtime: Path) -> Path:
    return runtime / "venv" / "bin" / "python"


def venv_is_stale(runtime: Path) -> bool:
    """True when the environment was made at another location (the data folder was moved or
    renamed since): its scripts still name the old path, so only the installer can fix it.
    ``bin/python`` itself may still run, so the path recorded in ``bin/activate`` is what tells.
    When that file cannot be read there is nothing to compare, so it is not called stale."""
    venv = Path(runtime) / "venv"
    try:
        text = (venv / "bin" / "activate").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return str(venv) not in text and os.path.realpath(str(venv)) not in text


def log(runtime: Path, message: str) -> None:
    """Best-effort log next to the runtime, so a failure can be diagnosed later."""
    line = "%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message)
    try:
        sys.stderr.write(line)
    except Exception:
        pass
    try:
        path = Path(runtime) / "launch.log"
        if path.exists() and path.stat().st_size > LOG_LIMIT_BYTES:
            tail = path.read_bytes()[-LOG_LIMIT_BYTES // 2:]
            path.write_bytes(tail)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line)
    except Exception:
        pass


def show_error(message: str) -> None:
    """Tell the user in a macOS dialog (a double-clicked app has no terminal)."""
    try:
        subprocess.run(
            [
                "osascript",
                "-e", "on run argv",
                "-e", 'display dialog (item 1 of argv) with title "Tailored CV + CL" buttons {"OK"} default button "OK" with icon stop',
                "-e", "end run",
                message,
            ],
            timeout=600,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        sys.stderr.write(message + "\n")


def notify(message: str) -> None:
    """Best-effort macOS notification; never fatal, silenced by TAILORED_NO_NOTIFY=1."""
    if os.environ.get("TAILORED_NO_NOTIFY") == "1":
        return
    try:
        subprocess.run(
            [
                "osascript",
                "-e", "on run argv",
                "-e", 'display notification (item 1 of argv) with title "Tailored CV + CL"',
                "-e", "end run",
                message,
            ],
            timeout=10,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Versions and release lookup
# ---------------------------------------------------------------------------

_VERSION_RE = re.compile(r"^v?(\d+(?:\.\d+)*)$")


def parse_version(tag: Optional[str]) -> Tuple[int, ...]:
    """``"v0.2.1"`` gives ``(0, 2, 1)``; anything unparsable gives ``()``."""
    if not isinstance(tag, str):
        return ()
    m = _VERSION_RE.match(tag.strip())
    if not m:
        return ()
    return tuple(int(p) for p in m.group(1).split("."))


def _looks_like_cert_error(exc: BaseException) -> bool:
    if isinstance(exc, ssl.SSLError):
        return True
    return isinstance(getattr(exc, "reason", None), ssl.SSLError)


def _fetch_with_curl(url: str, timeout: float, max_bytes: int) -> bytes:
    curl = shutil.which("curl") or "/usr/bin/curl"
    try:
        done = subprocess.run(
            [curl, "-fsSL", "--max-time", str(int(timeout) + 2), "--max-filesize", str(max_bytes), url],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout + 5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise UpdateError("curl failed: %s" % exc)
    if done.returncode != 0:
        raise UpdateError("curl exited with %s" % done.returncode)
    return done.stdout


def fetch(url: str, timeout: float, max_bytes: int = MAX_DOWNLOAD_BYTES) -> bytes:
    """Download ``url`` (http, https or file). Anything but a clean 200 raises UpdateError.

    Python from python.org often has no root certificates until the user runs
    its "Install Certificates" step; in that case the system ``curl`` is used.
    """
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            code = resp.getcode()
            if code not in (None, 200):
                raise UpdateError("HTTP %s" % code)
            data = resp.read(max_bytes + 1)
    except UpdateError:
        raise
    except urllib.error.HTTPError as exc:
        raise UpdateError("HTTP %s" % exc.code)
    except (urllib.error.URLError, ssl.SSLError) as exc:
        if _looks_like_cert_error(exc):
            return _fetch_with_curl(url, timeout, max_bytes)
        raise UpdateError("network error: %s" % exc)
    except (OSError, ValueError) as exc:
        raise UpdateError("network error: %s" % exc)
    if len(data) > max_bytes:
        raise UpdateError("download too large")
    return data


def is_allowed_tarball_url(url: object, overridden: bool) -> bool:
    """Real answers must point at https; the test override may also use http or file."""
    if not isinstance(url, str):
        return False
    scheme = urlparse(url).scheme
    if scheme == "https":
        return True
    return overridden and scheme in ("http", "file")


def latest_release(
    repo: str, timeout: float = CHECK_TIMEOUT, *, metadata: Optional[bytes] = None,
) -> Optional[Dict[str, str]]:
    """``{"tag": ..., "tarball_url": ...}`` for the latest release, or None on any problem."""
    override = os.environ.get("TAILORED_UPDATE_URL")
    url = override or (API_URL % repo)
    try:
        if metadata is None:
            metadata = fetch(url, timeout, MAX_JSON_BYTES)
        data = json.loads(metadata.decode("utf-8"))
        tag = data.get("tag_name")
        tarball = data.get("tarball_url")
    except Exception:
        return None
    if not isinstance(tag, str) or not tag:
        return None
    if not is_allowed_tarball_url(tarball, bool(override)):
        return None
    return {"tag": tag, "tarball_url": tarball}


# ---------------------------------------------------------------------------
# Unpacking and swapping
# ---------------------------------------------------------------------------


def safe_extract(tar_path: Path, dest: Path) -> Path:
    """Unpack a release archive into ``dest``, dropping its single top-level folder.

    Refuses absolute paths, ``..`` segments, links and special files, an
    archive with more than one top-level entry, and one without the package.
    Nothing is written unless every member passed.
    """
    dest = Path(dest)
    if dest.exists():
        raise UpdateError("destination already exists")
    try:
        tf = tarfile.open(str(tar_path), "r:*")
    except (tarfile.TarError, OSError, EOFError, zlib.error) as exc:
        raise UpdateError("not a readable archive: %s" % exc)
    with tf:
        try:
            members = tf.getmembers()
        except (tarfile.TarError, OSError, EOFError, zlib.error) as exc:
            raise UpdateError("damaged archive: %s" % exc)

        top = None  # type: Optional[str]
        plan = []  # type: List[Tuple[tarfile.TarInfo, Tuple[str, ...]]]
        total = 0
        for m in members:
            parts = [p for p in m.name.split("/") if p not in ("", ".")]
            if m.name.startswith("/") or ".." in parts:
                raise UpdateError("unsafe path in archive: %r" % m.name)
            if m.issym() or m.islnk():
                raise UpdateError("link in archive: %r" % m.name)
            if not (m.isfile() or m.isdir()):
                raise UpdateError("special file in archive: %r" % m.name)
            if not parts:
                continue
            if top is None:
                top = parts[0]
            elif parts[0] != top:
                raise UpdateError("archive has more than one top-level entry")
            rel = tuple(parts[1:])
            if not rel:
                if not m.isdir():
                    raise UpdateError("archive has no top-level folder")
                continue
            total += m.size if m.isfile() else 0
            if total > MAX_UNPACKED_BYTES:
                raise UpdateError("archive unpacks to too much data")
            plan.append((m, rel))

        files = {rel for m, rel in plan if m.isfile()}
        if ("src", "tailored", "__init__.py") not in files:
            raise UpdateError("archive does not contain src/tailored/__init__.py")

        try:
            dest.mkdir(parents=True)
            root = dest.resolve()
            for m, rel in plan:
                target = dest.joinpath(*rel)
                resolved = target.resolve()
                if resolved != root and root not in resolved.parents:
                    raise UpdateError("path escapes destination: %r" % m.name)
                if m.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(m)
                if src is None:
                    raise UpdateError("cannot read %r" % m.name)
                with src, open(str(target), "wb") as out:
                    shutil.copyfileobj(src, out)
                os.chmod(str(target), 0o755 if m.mode & 0o111 else 0o644)
        except BaseException as exc:
            shutil.rmtree(str(dest), ignore_errors=True)
            if isinstance(exc, UpdateError):
                raise
            if isinstance(exc, (OSError, tarfile.TarError, EOFError, zlib.error)):
                raise UpdateError("unpacking failed: %s" % exc)
            raise
    return dest


def installed_version(current: Path) -> Tuple[int, ...]:
    """Version of the code in ``current``: the recorded release tag, else ``__version__``."""
    current = Path(current)
    try:
        recorded = parse_version((current / ".release-tag").read_text(encoding="utf-8").strip())
        if recorded:
            return recorded
    except OSError:
        pass
    try:
        text = (current / "src" / "tailored" / "__init__.py").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ()
    m = re.search(r"""^__version__\s*=\s*["']([^"']+)["']""", text, re.MULTILINE)
    return parse_version(m.group(1)) if m else ()


def _requirement_lines(path: Path) -> List[str]:
    lines = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            lines.append(line)
    return lines


def needs_pip(current: Path, previous: Path) -> bool:
    """True when ``current`` needs its requirements installed (they differ from ``previous``)."""
    cur = Path(current) / "requirements.txt"
    prev = Path(previous) / "requirements.txt"
    if not cur.is_file():
        return False
    if not prev.is_file():
        return True
    return _requirement_lines(cur) != _requirement_lines(prev)


def apply_update(runtime: Path, new_dir: Path) -> None:
    """Move ``current`` to ``previous`` and ``new_dir`` to ``current``; undo on any failure."""
    runtime = Path(runtime)
    current = runtime / "current"
    previous = runtime / "previous"
    moved_current = False
    try:
        if previous.exists():
            shutil.rmtree(str(previous))
        if current.exists():
            shutil.move(str(current), str(previous))
            moved_current = True
        shutil.move(str(new_dir), str(current))
    except Exception as exc:
        if moved_current:
            try:
                if current.exists():
                    shutil.rmtree(str(current))
                shutil.move(str(previous), str(current))
            except Exception as undo_exc:
                raise UpdateError("update failed (%s) and the old version could not be restored: %s" % (exc, undo_exc))
        raise UpdateError("update failed: %s" % exc)


def _bad_release_file(runtime: Path) -> Path:
    return Path(runtime) / "bad-release"


def record_bad_release(runtime: Path, tag: str) -> None:
    """Remember a release that did not work, so it is not downloaded again at every launch."""
    try:
        _bad_release_file(runtime).write_text(tag + "\n", encoding="utf-8")
    except OSError:
        pass


def _bad_release(runtime: Path) -> Tuple[int, ...]:
    try:
        return parse_version(_bad_release_file(runtime).read_text(encoding="utf-8").strip())
    except OSError:
        return ()


# ---------------------------------------------------------------------------
# Running the venv python
# ---------------------------------------------------------------------------


def build_launch(
    runtime: Path, environ: Mapping[str, str], src: Optional[Path] = None
) -> Tuple[str, List[str], Dict[str, str]]:
    """The interpreter, argument list and environment that start the app.

    ``src`` is the folder holding the ``tailored`` package (default: the installed one).
    """
    runtime = Path(runtime)
    python = str(venv_python(runtime))
    env = dict(environ)
    src = str(src if src is not None else runtime / "current" / "src")
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = src + (os.pathsep + existing if existing else "")
    # Ask macOS for its real version: some Python builds on macOS 11 see "10.16".
    env["SYSTEM_VERSION_COMPAT"] = "0"
    return python, [python, "-m", "tailored"], env


def ui_syntax_ok(src: Path) -> bool:
    """Check Big Sur's lookbehind restriction, using Acorn too when installed."""
    files = sorted((src / "tailored" / "ui" / "js").rglob("*.js"))
    try:
        if any(re.search(rb"\(\?<[=!]", path.read_bytes()) for path in files):
            return False
        acorn = shutil.which("acorn")
        if acorn and files:
            return subprocess.run(
                [acorn, "--ecma2020", "--module", "--silent", *map(str, files)],
                timeout=15, check=False,
            ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def import_ok(runtime: Path, src: Optional[Path] = None) -> bool:
    """Load the entry module and check the staged or installed UI."""
    src = src if src is not None else runtime / "current" / "src"
    if not ui_syntax_ok(src):
        return False
    python, _, env = build_launch(runtime, os.environ, src)
    try:
        done = subprocess.run(
            [python, "-c", "import tailored.app"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def run_pip(runtime: Path, requirements: Path) -> bool:
    """Upgrade pip, then install the requirements into the app's venv.

    The pip that ships with older Pythons cannot build pyobjc-core, so it is
    upgraded first; failing to upgrade is not fatal, failing to install is.
    """
    python = str(venv_python(runtime))
    steps = [
        (["-m", "pip", "install", "--disable-pip-version-check", "--upgrade", "pip"], False),
        (["-m", "pip", "install", "--disable-pip-version-check", "-r", str(requirements)], True),
    ]
    for args, required in steps:
        try:
            done = subprocess.run(
                [python] + args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=PIP_TIMEOUT,
                check=False,
            )
            ok = done.returncode == 0
            output = done.stdout.decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError) as exc:
            ok, output = False, str(exc)
        if not ok:
            log(runtime, "pip step failed (%s): %s" % (" ".join(args[2:4]), output[-1500:]))
            if required:
                return False
    return True


def refresh_launcher(runtime: Path) -> bool:
    """Replace ``runtime/launch.py`` with the new release's launcher, if that launcher works.

    The new file must compile and must pass ``--check`` when run by the venv python.
    The old copy is kept as ``launch.py.previous``. True when the copy was replaced.
    """
    runtime = Path(runtime)
    source = runtime / "current" / "bootstrap" / "launch.py"
    if not source.is_file():
        return False
    staging = runtime / "launch.py.new"
    try:
        text = source.read_text(encoding="utf-8")
        compile(text, str(source), "exec")
        staging.write_text(text, encoding="utf-8")
        done = subprocess.run(
            [str(venv_python(runtime)), str(staging), "--check"],
            env=dict(os.environ, TAILORED_DATA_DIR=str(runtime.parent)),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=60,
            check=False,
            text=True,
        )
        if done.returncode != 0 or done.stdout.strip() != CHECK_MARKER:
            raise ValueError("the new launcher failed its own check (exit %s)" % done.returncode)
        target = runtime / "launch.py"
        if target.exists():
            shutil.copy2(str(target), str(runtime / "launch.py.previous"))
        os.replace(str(staging), str(target))
        return True
    except (OSError, SyntaxError, ValueError, subprocess.SubprocessError) as exc:
        log(runtime, "launcher copy not refreshed: %s" % exc)
        try:
            staging.unlink()
        except OSError:
            pass
        return False


# ---------------------------------------------------------------------------
# The update step and main
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def update_lock(runtime: Path) -> Iterator[bool]:
    """Exclusive, non-blocking lock so two launches never update at the same time."""
    runtime = Path(runtime)
    try:
        runtime.mkdir(parents=True, exist_ok=True)
        handle = open(str(runtime / "update.lock"), "w")
    except OSError:
        yield False
        return
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    finally:
        handle.close()  # closing releases the lock


def update_if_newer(runtime: Path, repo: str = REPO) -> bool:
    """Install the latest release when it is strictly newer. True when one was applied.

    Everything is checked on the staged folder (libraries installed, package
    imports) before the code is swapped, so a failed or interrupted update
    leaves the installed version and its tag untouched. If another launcher is
    already updating, this one skips the update.
    """
    runtime = Path(runtime)
    with update_lock(runtime) as have_lock:
        if not have_lock:
            log(runtime, "another launcher is updating; starting the installed version")
            return False
        return _update_locked(runtime, repo)


def _update_locked(runtime: Path, repo: str) -> bool:
    release = latest_release(repo)
    if release is None:
        return False
    tag = release["tag"]
    wanted = parse_version(tag)
    if not wanted:
        return False
    current = runtime / "current"
    if wanted <= installed_version(current) or wanted <= _bad_release(runtime):
        return False

    log(runtime, "updating to %s" % tag)
    notify("Updating Tailored CV + CL\u2026")
    incoming = runtime / "incoming"
    shutil.rmtree(str(incoming), ignore_errors=True)
    try:
        incoming.mkdir(parents=True)
        archive = incoming / "release.tar.gz"
        try:
            archive.write_bytes(fetch(release["tarball_url"], DOWNLOAD_TIMEOUT))
            new_dir = safe_extract(archive, incoming / "new")
        except (UpdateError, OSError) as exc:
            log(runtime, "update to %s not applied: %s" % (tag, exc))
            return False

        # Verify the staged release before it replaces anything.
        pip_ran = False
        working = True
        if needs_pip(new_dir, current):
            pip_ran = True
            working = run_pip(runtime, new_dir / "requirements.txt")
        if working:
            working = import_ok(runtime, new_dir / "src")
        if not working:
            log(runtime, "%s does not work here; keeping the installed version" % tag)
            record_bad_release(runtime, tag)
            if pip_ran:
                restored = run_pip(runtime, current / "requirements.txt")
                log(runtime, "libraries of the installed version restored: %s" % restored)
            if not import_ok(runtime):
                raise BrokenInstall("the installed version does not start after a failed update")
            return False

        (new_dir / ".release-tag").write_text(tag + "\n", encoding="utf-8")
        try:
            apply_update(runtime, new_dir)
        except (UpdateError, OSError) as exc:
            log(runtime, "update to %s not applied: %s" % (tag, exc))
            return False
    finally:
        shutil.rmtree(str(incoming), ignore_errors=True)

    refresh_launcher(runtime)
    log(runtime, "updated to %s" % tag)
    return True


# ---------------------------------------------------------------------------
# Watching the first start of a fresh update (the app side is tailored/update_watch.py)
# ---------------------------------------------------------------------------

WATCH_NAME = "update-watch.json"
WATCH_ENV = "TAILORED_UPDATE_WATCH"


def _watch_file(runtime: Path) -> Path:
    return Path(runtime) / WATCH_NAME


def db_user_version(runtime: Path) -> int:
    """The schema version of ``app.db`` beside the runtime folder, read only (0 when none)."""
    path = Path(runtime).parent / "app.db"
    if not path.is_file():
        return 0
    try:
        import sqlite3
        from urllib.request import pathname2url

        # Escaped: a folder name may hold "#", "%" or "?".
        conn = sqlite3.connect("file:%s?mode=ro" % pathname2url(str(path)), uri=True)
        try:
            return int(conn.execute("PRAGMA user_version").fetchone()[0])
        finally:
            conn.close()
    except Exception:
        return 0


def _release_tag(folder: Path) -> str:
    try:
        return (Path(folder) / ".release-tag").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def start_watch(runtime: Path) -> None:
    """After an update: watch the first start of the new version. The app clears the file
    when its page starts, or marks it failed when it cannot start."""
    data = {"tag": _release_tag(Path(runtime) / "current"), "user_version": db_user_version(runtime),
            "state": "pending"}
    try:
        _watch_file(runtime).write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def read_watch(runtime: Path) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(_watch_file(runtime).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _drop_watch(runtime: Path) -> None:
    try:
        _watch_file(runtime).unlink()
    except OSError:
        pass


def check_watch(runtime: Path) -> bool:
    """At launch: go back to the previous version when the freshly updated one reported that it
    could not start. Never for a version that was only killed (still "pending"), and never when
    that start upgraded the database (the previous version cannot read it). True on rollback."""
    runtime = Path(runtime)
    watch = read_watch(runtime)
    if watch is None:
        if _watch_file(runtime).exists():
            _drop_watch(runtime)
        return False
    current, previous = runtime / "current", runtime / "previous"
    tag = _release_tag(current)
    if not tag or watch.get("tag") != tag:
        _drop_watch(runtime)  # another version was installed since
        return False
    if watch.get("state") != "failed":
        return False
    with update_lock(runtime) as have_lock:
        if not have_lock:
            return False
        # Read again under the lock: another launcher may have handled this watch meanwhile.
        watch = read_watch(runtime)
        if watch is None or watch.get("state") != "failed" or watch.get("tag") != _release_tag(current):
            return False
        if not previous.is_dir():
            log(runtime, "%s could not start and there is no previous version to go back to" % tag)
            _drop_watch(runtime)
            return False
        recorded = watch.get("user_version")
        if not isinstance(recorded, int) or db_user_version(runtime) > recorded:
            log(runtime, "%s could not start but upgraded the database; keeping it" % tag)
            _drop_watch(runtime)
            return False
        log(runtime, "%s could not start (%s); going back to the previous version" % (tag, watch.get("reason", "")))
        if needs_pip(previous, current) and not run_pip(runtime, previous / "requirements.txt"):
            raise BrokenInstall("could not restore the previous release's libraries")
        # Move the previous release out of the way before apply_update rotates current.
        rollback = runtime / "rollback"
        previous.rename(rollback)
        try:
            apply_update(runtime, rollback)
        except (UpdateError, OSError):
            if rollback.exists() and not previous.exists():
                rollback.rename(previous)
            raise
        record_bad_release(runtime, tag)
        _drop_watch(runtime)
        return True


def main(argv: Optional[List[str]] = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 2 and args[0] == "--check-ui":
        sys.exit(0 if ui_syntax_ok(Path(args[1])) else 1)

    checking = "--check" in args
    runtime = runtime_dir(migrate=not checking)
    python = venv_python(runtime)
    stale = venv_is_stale(runtime)
    if checking:
        installed_version(runtime / "current")
        metadata = b'{"tag_name":"v0.1.0","tarball_url":"https://example.com/release.tgz"}'
        release = latest_release(REPO, metadata=metadata)
        if release is None or parse_version(release["tag"]) != (0, 1, 0):
            raise UpdateError("launcher could not read release metadata")
        build_launch(runtime, os.environ)
        print(CHECK_MARKER)
        sys.exit(0)

    if not python.exists() or stale or not (runtime / "current" / "src" / "tailored").is_dir():
        show_error(
            "Tailored CV + CL is not installed correctly.\n\n"
            "Please run the install line from the README again (it keeps your data)."
        )
        sys.exit(1)

    try:
        check_watch(runtime)
    except BrokenInstall as exc:
        log(runtime, str(exc))
        show_error(
            "Tailored CV + CL could not start after an update attempt.\n\n"
            "Please run the install line from the README again (it keeps your data)."
        )
        sys.exit(1)
    except Exception as exc:  # going back must never stop the app
        log(runtime, "rollback check failed: %s" % exc)

    if os.environ.get("TAILORED_NO_UPDATE") != "1":
        try:
            if update_if_newer(runtime):
                start_watch(runtime)
        except BrokenInstall as exc:
            log(runtime, str(exc))
            show_error(
                "Tailored CV + CL could not start after an update attempt.\n\n"
                "Please run the install line from the README again (it keeps your data)."
            )
            sys.exit(1)
        except Exception as exc:  # an update problem must never stop the app
            log(runtime, "update check failed: %s" % exc)

    program, argv_out, env = build_launch(runtime, os.environ)
    env.pop(WATCH_ENV, None)
    if read_watch(runtime) is not None:
        env[WATCH_ENV] = str(_watch_file(runtime))
    # exec, never a child process: the window belongs to the app the user opened
    os.execve(program, argv_out, env)


if __name__ == "__main__":
    main()
