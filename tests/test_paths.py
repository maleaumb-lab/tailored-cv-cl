from __future__ import annotations

from pathlib import Path

from tailored import paths


def test_data_dir_env(data_dir):
    d = paths.data_dir()
    assert d == data_dir
    assert d.exists()
    assert paths.db_path() == data_dir / "app.db"


def test_profile_files_dir(data_dir):
    d = paths.profile_files_dir("p1")
    assert d == data_dir / "files" / "p1"
    assert (d / "originals").is_dir()
    assert (d / "exports").is_dir()


def test_runtime_dir(data_dir):
    assert paths.runtime_dir() == data_dir / "runtime"
    assert (data_dir / "runtime").is_dir()


def test_default_location(monkeypatch):
    monkeypatch.delenv("TAILORED_DATA_DIR", raising=False)
    monkeypatch.setattr(Path, "mkdir", lambda self, *a, **k: None)
    assert str(paths.data_dir()).endswith("Library/Application Support/Tailored CV + CL")
