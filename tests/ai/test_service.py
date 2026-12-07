from __future__ import annotations

from pathlib import Path

import pytest

from tailored import settings
from tailored.ai import claude_code, service
from tailored.ai.claude_code import ClaudeError

FAKE = str(Path(__file__).with_name("fake_claude.py"))


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("TAILORED_CLAUDE_BIN", FAKE)

    def set_mode(mode):
        monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)

    set_mode("ok")
    return set_mode


@pytest.mark.parametrize(
    "claude_mode,setting,expected",
    [
        ("ok", None, "connected"),
        ("ok", "auto", "connected"),
        ("ok", "copy_paste", "copy_paste"),
        ("logged_out", None, "none"),
        ("logged_out", "copy_paste", "copy_paste"),
    ],
)
def test_ai_state(conn, fake, claude_mode, setting, expected):
    fake(claude_mode)
    if setting:
        service.set_mode(conn, setting)
    state = service.ai_state(conn)
    assert state["mode"] == expected
    assert state["claude"]["logged_in"] is (claude_mode == "ok")
    assert state["can_connect"] is claude_code.os_supported()


def test_ai_state_not_installed(conn, monkeypatch, tmp_path):
    monkeypatch.delenv("TAILORED_CLAUDE_BIN", raising=False)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(claude_code, "_FIXED_PATHS", [])
    assert service.ai_state(conn)["mode"] == "none"


def test_ai_state_survives_status_failure(conn, monkeypatch):
    def boom():
        raise RuntimeError("x")

    monkeypatch.setattr(claude_code, "status", boom)
    state = service.ai_state(conn)
    assert state["mode"] == "none" and state["claude"]["logged_in"] is False


def test_set_mode(conn):
    service.set_mode(conn, "copy_paste")
    assert settings.get(conn, "ai_mode") == "copy_paste"
    service.set_mode(conn, "auto")
    assert settings.get(conn, "ai_mode") == "auto"
    with pytest.raises(ValueError):
        service.set_mode(conn, "other")


def test_run_connected_ok(fake):
    stages = []
    out = service.run_connected(
        "ping", {"language": "en"}, lambda s, p: stages.append((s, p))
    )
    assert out == {"ok": True, "assistant": "Fake", "greeting": "hi"}
    assert stages == [("ai.stage.sending", None), ("ai.stage.reading_answer", None)]


def test_run_connected_schema_error(fake, monkeypatch):
    monkeypatch.setattr(
        claude_code, "complete", lambda *a, **k: '{"ok": true}'
    )
    with pytest.raises(ClaudeError) as e:
        service.run_connected("ping", {"language": "en"}, lambda s, p: None)
    assert e.value.code == "bad_output"
    assert str(e.value)


def test_run_connected_propagates_claude_error(fake):
    fake("logged_out")
    with pytest.raises(ClaudeError) as e:
        service.run_connected("ping", {"language": "en"}, lambda s, p: None)
    assert e.value.code == "not_logged_in"
