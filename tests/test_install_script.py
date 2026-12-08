"""scripts/install.sh: helpers run on their own in bash, and checks of the script's text."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "install.sh"
TEXT = SCRIPT.read_text(encoding="utf-8")


def _function(name: str) -> str:
    """The text of a top-level shell function of install.sh (from ``name() {`` to its ``}``)."""
    match = re.search(r"^%s\(\) \{\n.*?^\}\n" % re.escape(name), TEXT, re.M | re.S)
    assert match, name
    return match.group(0)


def _run(functions, body, cwd):
    script = "say() { printf '%s\\n' \"$*\"; }\n" + "".join(_function(f) for f in functions) + body
    return subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True, cwd=str(cwd), timeout=30)


@pytest.mark.skipif(sys.platform != "darwin" or not Path("/usr/libexec/PlistBuddy").exists(),
                    reason="PlistBuddy is part of macOS")
def test_bundle_id_reads_a_plist_without_plutil_raw(tmp_path):
    plist = tmp_path / "Info.plist"
    plist.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict>'
        "<key>CFBundleIdentifier</key><string>io.example.app</string></dict></plist>\n",
        encoding="utf-8",
    )
    done = _run(["bundle_id"], 'bundle_id "%s"\n' % plist, tmp_path)
    assert done.stdout.strip() == "io.example.app"
    missing = _run(["bundle_id"], 'bundle_id "%s" || echo none\n' % (tmp_path / "nope.plist"), tmp_path)
    assert missing.stdout.strip() == "none"


def test_install_script_avoids_plutil_raw():
    # "plutil -extract ... raw" needs macOS 12; the app supports Big Sur (11).
    assert not re.search(r"plutil\s+-extract\b[^\n]*\braw\b", TEXT)


def _fake_python(tmp_path):
    calls = tmp_path / "calls.txt"
    fake = tmp_path / "python"
    fake.write_text('#!/bin/bash\nprintf "%%s\\n" "$*" >> "%s"\n' % calls, encoding="utf-8")
    fake.chmod(0o755)
    return fake, calls


def test_restore_libraries_reinstalls_the_installed_versions_requirements(tmp_path):
    fake, calls = _fake_python(tmp_path)
    (tmp_path / "old.txt").write_text("lxml==6.0.0\n", encoding="utf-8")
    (tmp_path / "new.txt").write_text("lxml==6.2.1\n", encoding="utf-8")
    done = _run(["restore_libraries"], 'restore_libraries "%s" old.txt new.txt log.txt\n' % fake, tmp_path)
    assert done.returncode == 0, done.stderr
    assert calls.read_text(encoding="utf-8").split() == [
        "-m", "pip", "install", "--disable-pip-version-check", "-r", "old.txt"]


def test_restore_libraries_does_nothing_when_nothing_changed_or_nothing_was_installed(tmp_path):
    fake, calls = _fake_python(tmp_path)
    (tmp_path / "same.txt").write_text("lxml==6.2.1\n", encoding="utf-8")
    _run(["restore_libraries"], 'restore_libraries "%s" same.txt same.txt log.txt\n' % fake, tmp_path)
    _run(["restore_libraries"], 'restore_libraries "%s" missing.txt same.txt log.txt\n' % fake, tmp_path)
    assert not calls.exists()


def test_every_failure_after_pip_puts_the_libraries_back():
    main = TEXT[TEXT.index("step \"Installing the libraries"):TEXT.index("mv \"$RUNTIME/launch.py.new\"")]
    # pip failing, the load check failing, the launcher check failing: three ways out
    assert main.count("restore_libraries ") == 3


def test_final_message_does_not_promise_an_update_at_every_launch():
    assert "updates itself each time you open it" not in TEXT
    assert "updates itself when a new version is out" in TEXT


def test_an_install_drops_any_update_watch():
    assert '"$RUNTIME/update-watch.json"' in TEXT


def test_every_requirement_is_pinned_so_a_restore_brings_back_the_exact_set():
    # restore_libraries (and the launcher's rollback) reinstall the old requirements.txt over
    # the newer libraries: only exact pins, transitive ones included, give back the old set.
    lines = [line.split("#")[0].strip() for line in (ROOT / "requirements.txt").read_text().splitlines()]
    lines = [line for line in lines if line]
    assert lines and all(re.fullmatch(r"[A-Za-z0-9_.-]+==[0-9][A-Za-z0-9.]*", line) for line in lines), lines
