"""The invented sample résumé shared by the Python tests and the browser mock."""
from __future__ import annotations

import copy
import json
from pathlib import Path

SAMPLE_PATH = (
    Path(__file__).resolve().parents[1]
    / "src" / "tailored" / "ui" / "fixtures" / "sample_resume.json"
)


def sample():
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


def clone(value):
    return copy.deepcopy(value)
