from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from tailored.ai import claude_code
from tailored.ai.claude_code import ClaudeError

FAKE = str(Path(__file__).with_name("fake_claude.py"))


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("TAILORED_CLAUDE_BIN", FAKE)

    def set_mode(mode):
        monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)

    set_mode("ok")
    return set_mode


def test_status_ok(fake):
    s = claude_code.status()
    assert s["installed"] is True
    assert s["logged_in"] is True
    assert s["auth_method"] == "claude.ai"
    assert isinstance(s["os_supported"], bool)


def test_status_logged_out(fake):
    fake("logged_out")
    s = claude_code.status()
    assert s["installed"] is True and s["logged_in"] is False


@pytest.mark.parametrize("mode", ["error", "garbage"])
def test_status_never_raises(fake, mode):
    fake(mode)
    s = claude_code.status()
    assert s["installed"] is True
    assert s["auth_method"] is None
    assert s["logged_in"] is (mode == "garbage")


def test_status_timeout(fake, monkeypatch):
    fake("hang")
    monkeypatch.setattr(claude_code, "STATUS_TIMEOUT", 1)
    s = claude_code.status()
    assert s["installed"] is True and s["logged_in"] is False


def test_status_not_installed(monkeypatch, tmp_path):
    monkeypatch.delenv("TAILORED_CLAUDE_BIN", raising=False)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(claude_code, "_FIXED_PATHS", [])
    s = claude_code.status()
    assert s["installed"] is False and s["logged_in"] is False


def test_status_unrunnable_binary(monkeypatch, tmp_path):
    bad = tmp_path / "claude"
    bad.write_text("not a program")
    bad.chmod(0o755)
    monkeypatch.setenv("TAILORED_CLAUDE_BIN", str(bad))
    s = claude_code.status()
    assert s["logged_in"] is False


def test_find_claude_in_fake_home(monkeypatch, tmp_path):
    monkeypatch.delenv("TAILORED_CLAUDE_BIN", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(claude_code, "_FIXED_PATHS", [])
    assert claude_code.find_claude() is None
    target = tmp_path / ".local" / "bin" / "claude"
    target.parent.mkdir(parents=True)
    target.write_text("#!/bin/sh\n")
    target.chmod(0o755)
    assert claude_code.find_claude() == str(target)


def test_find_claude_env_override(monkeypatch):
    monkeypatch.setenv("TAILORED_CLAUDE_BIN", "/some/where")
    assert claude_code.find_claude() == "/some/where"


def test_complete_ok(fake):
    out = claude_code.complete("hello")
    assert '"greeting": "hi"' in out


def test_complete_prompt_on_stdin_not_argv(fake):
    fake("echo")
    prompt = "x" * 5000 + " secret-marker"
    info = json.loads(claude_code.complete(prompt, model="sonnet"))
    assert info["stdin_len"] == len(prompt)
    assert not any("secret-marker" in a for a in info["argv"])
    assert info["argv"][:5] == ["-p", "--output-format", "json", "--tools", ""]
    assert info["argv"][-2:] == ["--model", "sonnet"]


def test_complete_no_model_flag_by_default(fake):
    fake("echo")
    info = json.loads(claude_code.complete("hi"))
    assert "--model" not in info["argv"]


def test_complete_timeout(fake):
    fake("hang")
    with pytest.raises(ClaudeError) as e:
        claude_code.complete("hi", timeout=1)
    assert e.value.code == "timeout"


@pytest.mark.parametrize(
    "mode,code",
    [
        ("garbage", "bad_output"),
        ("badresult", "bad_output"),
        ("logged_out", "not_logged_in"),
        ("error", "failed"),
    ],
)
def test_complete_error_codes(fake, mode, code):
    fake(mode)
    with pytest.raises(ClaudeError) as e:
        claude_code.complete("hi")
    assert e.value.code == code


def test_complete_not_installed(monkeypatch, tmp_path):
    monkeypatch.delenv("TAILORED_CLAUDE_BIN", raising=False)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(claude_code, "_FIXED_PATHS", [])
    with pytest.raises(ClaudeError) as e:
        claude_code.complete("hi")
    assert e.value.code == "not_installed"


@pytest.mark.parametrize(
    "version,expected",
    [("11.7.10", False), ("13.0", True), ("26.4.1", True), ("", False), ("10.16", False)],
)
def test_os_supported(monkeypatch, version, expected):
    monkeypatch.setattr("platform.mac_ver", lambda: (version, ("", "", ""), ""))
    assert claude_code.os_supported() is expected


@pytest.mark.parametrize(
    "version,expected",
    [
        ("10.16", 11),  # macOS 11 seen through the compatibility shim
        ("10.16.1", 11),
        ("10.15.7", 10),
        ("11.7.10", 11),
        ("26.4.1", 26),
        ("", None),
        ("abc", None),
    ],
)
def test_macos_major(version, expected):
    assert claude_code.macos_major(version) == expected


def test_login_opens_command_file(fake, monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append((a, k)))
    claude_code.login()
    argv = calls[0][0][0]
    assert argv[0] == "open"
    path = Path(argv[1])
    try:
        assert path.suffix == ".command"
        assert os.access(str(path), os.X_OK)
        text = path.read_text()
        assert "auth login" in text and FAKE in text
    finally:
        path.unlink()


def test_login_not_installed(monkeypatch, tmp_path):
    monkeypatch.delenv("TAILORED_CLAUDE_BIN", raising=False)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(claude_code, "_FIXED_PATHS", [])
    called = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: called.append(a))
    with pytest.raises(ClaudeError) as e:
        claude_code.login()
    assert e.value.code == "not_installed" and not called
