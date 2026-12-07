"""Every interface and migration file is declared as package data."""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "cvtailor"
DATA_SUFFIXES = {".html", ".css", ".js", ".json", ".sql"}


def package_data_globs():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    section = text.split("[tool.setuptools.package-data]", 1)[1]
    match = re.search(r"^cvtailor\s*=\s*(\[.*?\])", section, re.MULTILINE | re.DOTALL)
    assert match, "no cvtailor entry under [tool.setuptools.package-data]"
    return ast.literal_eval(match.group(1))


def test_package_data_covers_every_ui_and_migration_file():
    covered = set()
    for pattern in package_data_globs():
        covered.update(p for p in PACKAGE.glob(pattern) if p.is_file())
    wanted = {
        p
        for folder in ("ui", "migrations")
        for p in (PACKAGE / folder).rglob("*")
        if p.is_file() and p.suffix in DATA_SUFFIXES
    }
    assert (PACKAGE / "ui" / "fixtures" / "three_pages.html") in wanted
    assert sorted(str(p.relative_to(PACKAGE)) for p in wanted - covered) == []
