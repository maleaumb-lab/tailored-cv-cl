from __future__ import annotations

import os
from pathlib import Path


def data_dir() -> Path:
    env = os.environ.get("TAILORED_DATA_DIR")
    if env:
        p = Path(env)
    else:
        p = Path.home() / "Library" / "Application Support" / "Tailored CV + CL"
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    return data_dir() / "app.db"


def profile_files_dir(profile_id: str) -> Path:
    base = data_dir() / "files" / profile_id
    (base / "originals").mkdir(parents=True, exist_ok=True)
    (base / "exports").mkdir(parents=True, exist_ok=True)
    return base


def runtime_dir() -> Path:
    p = data_dir() / "runtime"
    p.mkdir(parents=True, exist_ok=True)
    return p
