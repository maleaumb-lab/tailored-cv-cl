"""Keep JS modules parseable on the oldest supported WKWebView."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

UI = Path(__file__).resolve().parents[1] / "src/tailored/ui/js"
# Acorn 8.19.0, vendored (MIT, header kept): the check runs wherever Node is installed.
ACORN = Path(__file__).resolve().parent / "vendor" / "acorn.js"

# Parses each file given on argv[2:] as an ES2020 module with the Acorn file at argv[1].
_PARSE_SCRIPT = r"""
const acorn = require(process.argv[1]);
const fs = require('fs');
const bad = [];
for (const file of process.argv.slice(2)) {
  try { acorn.parse(fs.readFileSync(file, 'utf8'), { ecmaVersion: 2020, sourceType: 'module' }); }
  catch (err) { bad.push(file + ': ' + err.message); }
}
process.stdout.write(JSON.stringify(bad));
"""


def strict() -> bool:
    """In CI, or with TAILORED_STRICT_UI=1, a missing Node fails instead of skipping."""
    return os.environ.get("TAILORED_STRICT_UI") == "1" or bool(os.environ.get("CI"))


def node_or_skip() -> str:
    node = shutil.which("node")
    if node is None:
        message = "Install Node to validate the UI's ES2020 syntax"
        if strict():
            pytest.fail(message)
        pytest.skip(message)
    return node


def parse_errors(files):
    done = subprocess.run(
        [node_or_skip(), "-e", _PARSE_SCRIPT, str(ACORN), *map(str, files)],
        capture_output=True, text=True, timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_ui_does_not_use_regex_lookbehind():
    offenders = [
        path.relative_to(UI)
        for path in sorted(UI.rglob("*.js"))
        if re.search(r"\(\?< [=!]", path.read_text(encoding="utf-8"), re.X)
    ]
    assert offenders == []


def test_the_vendored_acorn_is_there_with_its_licence():
    head = ACORN.read_text(encoding="utf-8")[:2000]
    assert "Acorn 8.19.0" in head and "MIT License" in head and "Permission is hereby granted" in head


def test_ui_parses_as_es2020():
    assert parse_errors(sorted(UI.rglob("*.js"))) == []


def test_es2020_check_rejects_newer_syntax(tmp_path):
    """The parse check itself catches post-ES2020 syntax (a class field)."""
    sample = tmp_path / "newer.js"
    sample.write_text("export class A { #x = 1; }\n", encoding="utf-8")
    assert len(parse_errors([sample])) == 1


def test_strict_mode_fails_without_node(monkeypatch):
    monkeypatch.setenv("TAILORED_STRICT_UI", "1")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(pytest.fail.Exception):
        node_or_skip()
    monkeypatch.delenv("TAILORED_STRICT_UI")
    monkeypatch.delenv("CI", raising=False)
    with pytest.raises(pytest.skip.Exception):
        node_or_skip()
