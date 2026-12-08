"""Keep JS modules parseable on the oldest supported WKWebView."""
import glob
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

UI = Path(__file__).resolve().parents[1] / "src/tailored/ui/js"

# Parses each file given on argv[2:] as an ES2020 module with the Acorn package at argv[1].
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


def _acorn_package():
    """An Acorn package already on this Mac (npx cache), or None."""
    pattern = os.path.expanduser("~/.npm/_npx/*/node_modules/acorn/package.json")
    found = sorted(glob.glob(pattern))
    return str(Path(found[-1]).parent) if found else None


def test_ui_does_not_use_regex_lookbehind():
    offenders = [
        path.relative_to(UI)
        for path in sorted(UI.rglob("*.js"))
        if re.search(r"\(\?< [=!]", path.read_text(encoding="utf-8"), re.X)
    ]
    assert offenders == []


def test_ui_parses_as_es2020():
    files = [str(p) for p in sorted(UI.rglob("*.js"))]
    acorn = shutil.which("acorn")
    if acorn is not None:
        result = subprocess.run(
            [acorn, "--ecma2020", "--module", "--silent", *files], capture_output=True, text=True,
        )
        assert result.returncode == 0, result.stderr
        return
    node, package = shutil.which("node"), _acorn_package()
    if node is None or package is None:
        pytest.skip("Install Node and Acorn to validate the UI's ES2020 syntax")
    result = subprocess.run(
        [node, "-e", _PARSE_SCRIPT, package, *files], capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == []


def test_es2020_check_rejects_newer_syntax(tmp_path):
    """The parse check itself catches post-ES2020 syntax (a class field)."""
    node, package = shutil.which("node"), _acorn_package()
    if node is None or package is None:
        pytest.skip("Install Node and Acorn to validate the UI's ES2020 syntax")
    sample = tmp_path / "newer.js"
    sample.write_text("export class A { #x = 1; }\n", encoding="utf-8")
    result = subprocess.run(
        [node, "-e", _PARSE_SCRIPT, package, str(sample)], capture_output=True, text=True, timeout=60,
    )
    assert len(json.loads(result.stdout)) == 1
