"""Keep JS modules parseable on the oldest supported WKWebView."""
import re
from pathlib import Path


def test_ui_does_not_use_regex_lookbehind():
    ui = Path(__file__).resolve().parents[1] / "src/tailored/ui/js"
    offenders = [
        path.relative_to(ui)
        for path in sorted(ui.rglob("*.js"))
        if re.search(r"\(\?< [=!]", path.read_text(encoding="utf-8"), re.X)
    ]
    assert offenders == []


def test_ui_parses_as_es2020():
    import shutil
    import subprocess

    import pytest

    acorn = shutil.which("acorn")
    if acorn is None:
        pytest.skip("Install Acorn on PATH to validate the UI's ES2020 syntax")
    ui = Path(__file__).resolve().parents[1] / "src/tailored/ui/js"
    result = subprocess.run(
        [acorn, "--ecma2020", "--module", "--silent", *map(str, sorted(ui.rglob("*.js")))],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
