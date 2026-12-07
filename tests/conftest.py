from __future__ import annotations

import pytest

from tailored import db


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("TAILORED_DATA_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def conn(data_dir):
    c = db.open_db()
    yield c
    c.close()
