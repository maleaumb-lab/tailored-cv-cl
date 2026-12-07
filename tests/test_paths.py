from __future__ import annotations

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


SUPPORT = ("Library", "Application Support")


def home_with(tmp_path, monkeypatch):
    monkeypatch.delenv("TAILORED_DATA_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    support = tmp_path.joinpath(*SUPPORT)
    support.mkdir(parents=True)
    return support


def test_default_location(tmp_path, monkeypatch):
    support = home_with(tmp_path, monkeypatch)
    assert paths.data_dir() == support / "Tailored CV + CL"
    assert (support / "Tailored CV + CL").is_dir()


# ---------- one-time move from the working name "CV Tailor" ----------------


def make_old_folder(support):
    old = support / "CV Tailor"  # LEGACY name, by design
    (old / "files" / "p1").mkdir(parents=True)
    (old / "app.db").write_bytes(b"old database")
    (old / "files" / "p1" / "x").write_text("kept")
    return old


def test_old_data_folder_is_moved_when_the_new_one_does_not_exist(tmp_path, monkeypatch):
    support = home_with(tmp_path, monkeypatch)
    old = make_old_folder(support)
    d = paths.data_dir()
    assert d == support / "Tailored CV + CL"
    assert not old.exists()
    assert (d / "app.db").read_bytes() == b"old database"
    assert (d / "files" / "p1" / "x").read_text() == "kept"


def test_old_folder_is_left_alone_when_the_new_one_exists(tmp_path, monkeypatch):
    support = home_with(tmp_path, monkeypatch)
    old = make_old_folder(support)
    (support / "Tailored CV + CL").mkdir()
    d = paths.data_dir()
    assert not (d / "app.db").exists()
    assert (old / "app.db").exists()


def test_env_override_never_moves_anything(tmp_path, monkeypatch):
    support = home_with(tmp_path, monkeypatch)
    old = make_old_folder(support)
    monkeypatch.setenv("TAILORED_DATA_DIR", str(tmp_path / "elsewhere"))
    assert paths.data_dir() == tmp_path / "elsewhere"
    assert (old / "app.db").exists()
    assert not (support / "Tailored CV + CL").exists()


def test_failed_move_warns_and_uses_the_new_empty_folder(tmp_path, monkeypatch, caplog):
    support = home_with(tmp_path, monkeypatch)
    old = make_old_folder(support)

    def refuse(src, dst):
        raise PermissionError("no")

    monkeypatch.setattr(paths.os, "rename", refuse)
    with caplog.at_level("WARNING"):
        d = paths.data_dir()
    assert d == support / "Tailored CV + CL" and d.is_dir()
    assert not (d / "app.db").exists()
    assert (old / "app.db").exists()
    assert any("could not move" in r.getMessage() for r in caplog.records)


def test_nothing_to_move_on_a_fresh_mac(tmp_path, monkeypatch):
    support = home_with(tmp_path, monkeypatch)
    assert paths.data_dir() == support / "Tailored CV + CL"
    assert not (support / "CV Tailor").exists()


def test_profile_photos_dir(data_dir):
    d = paths.profile_photos_dir("p1")
    assert d == data_dir / "files" / "p1" / "photos"
    assert d.is_dir()
