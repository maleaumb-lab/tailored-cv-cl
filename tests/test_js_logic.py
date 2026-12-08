"""Runs the interface's JavaScript logic tests (tests/js/*.test.mjs) with Node, when it is installed.

Node is a developer tool only: the app never needs it. The tests import the ES modules from
src/tailored/ui/js directly, which needs Node 22 or newer (ES module syntax detection).
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TESTS = sorted((ROOT / "tests" / "js").glob("*.test.mjs"))
NODE = shutil.which("node")


def _node_major() -> int:
    if NODE is None:
        return 0
    out = subprocess.run([NODE, "--version"], capture_output=True, text=True, timeout=20).stdout
    match = re.match(r"v(\d+)", out.strip())
    return int(match.group(1)) if match else 0


pytestmark = pytest.mark.skipif(_node_major() < 22, reason="Node.js 22 or newer is not installed")


@pytest.mark.parametrize("path", TESTS, ids=lambda p: p.name)
def test_js(path):
    result = subprocess.run(
        [NODE, str(path)], capture_output=True, text=True, timeout=120, cwd=str(ROOT)
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "not ok" not in result.stdout, result.stdout
    assert result.stdout.count("ok - ") >= 1
