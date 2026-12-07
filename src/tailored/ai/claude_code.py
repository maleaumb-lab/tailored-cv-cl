from __future__ import annotations

import json
import os
import platform
import shlex
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

STATUS_TIMEOUT = 10
MIN_MACOS_MAJOR = 13

_FIXED_PATHS = [
    "/opt/homebrew/bin/claude",
    "/usr/local/bin/claude",
]
_LOGIN_HINTS = ("log in", "login", "logged in", "authenticat", "api key")


class ClaudeError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


def _is_executable(path: Path) -> bool:
    return path.is_file() and os.access(str(path), os.X_OK)


def find_claude() -> Optional[str]:
    override = os.environ.get("TAILORED_CLAUDE_BIN")
    if override:
        return override
    found = shutil.which("claude")
    if found:
        return found
    home = Path.home()
    candidates = [home / ".local" / "bin" / "claude", home / ".claude" / "local" / "claude"]
    candidates += [Path(p) for p in _FIXED_PATHS]
    for path in candidates:
        if _is_executable(path):
            return str(path)
    return None


def macos_major(version: str) -> Optional[int]:
    """Major macOS version from ``platform.mac_ver()[0]``, or None.

    Some Python builds on macOS 11 and later see "10.16" (Apple's compatibility
    answer for old programs); that is macOS 11.
    """
    try:
        parts = [int(p) for p in str(version).split(".")[:2]]
    except (ValueError, TypeError):
        return None
    if not parts:
        return None
    if parts[0] == 10 and len(parts) > 1 and parts[1] >= 16:
        return 11
    return parts[0]


def os_supported() -> bool:
    try:
        major = macos_major(platform.mac_ver()[0])
    except Exception:
        return False
    return major is not None and major >= MIN_MACOS_MAJOR


def status() -> dict:
    result = {
        "os_supported": os_supported(),
        "installed": False,
        "logged_in": False,
        "auth_method": None,
    }
    try:
        binary = find_claude()
        if not binary:
            return result
        result["installed"] = True
        proc = subprocess.run(
            [binary, "auth", "status"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=STATUS_TIMEOUT,
        )
        if proc.returncode != 0:
            return result
        result["logged_in"] = True
        try:
            data = json.loads(proc.stdout)
            method = data.get("authMethod") if isinstance(data, dict) else None
            if isinstance(method, str):
                result["auth_method"] = method
        except ValueError:
            pass
    except Exception:
        result["logged_in"] = False
        result["auth_method"] = None
    return result


def login() -> None:
    binary = find_claude()
    if not binary:
        raise ClaudeError("not_installed")
    fd, name = tempfile.mkstemp(prefix="tailored-login-", suffix=".command")
    with os.fdopen(fd, "w") as handle:
        handle.write("#!/bin/bash\n%s auth login\n" % shlex.quote(binary))
    os.chmod(name, stat.S_IRWXU)
    try:
        subprocess.run(["open", name], check=False)
    except OSError as exc:
        raise ClaudeError("failed", str(exc))


def _looks_logged_out(text: str) -> bool:
    low = text.lower()
    return any(h in low for h in _LOGIN_HINTS)


def complete(prompt: str, model: Optional[str] = None, timeout: int = 300) -> str:
    binary = find_claude()
    if not binary:
        raise ClaudeError("not_installed")
    argv = [binary, "-p", "--output-format", "json", "--tools", ""]
    if model:
        argv += ["--model", model]
    try:
        proc = subprocess.run(
            argv,
            input=prompt,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise ClaudeError("timeout")
    except OSError as exc:
        raise ClaudeError("failed", str(exc))
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        data = None
    failed = proc.returncode != 0 or (isinstance(data, dict) and data.get("is_error") is True)
    if failed:
        text = proc.stderr or ""
        if isinstance(data, dict) and isinstance(data.get("result"), str):
            text += " " + data["result"]
        if _looks_logged_out(text):
            raise ClaudeError("not_logged_in")
        raise ClaudeError("failed")
    if not isinstance(data, dict) or not isinstance(data.get("result"), str):
        raise ClaudeError("bad_output")
    return data["result"]
