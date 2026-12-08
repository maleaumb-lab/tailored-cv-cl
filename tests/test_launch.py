from __future__ import annotations

import fcntl
import importlib.util
import io
import json
import os
import ssl
import subprocess
import sys
import tarfile
import time
import urllib.error
from pathlib import Path

import pytest

LAUNCH_PATH = Path(__file__).resolve().parent.parent / "bootstrap" / "launch.py"


@pytest.fixture(scope="module")
def launch():
    spec = importlib.util.spec_from_file_location("tailored_launch", LAUNCH_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def no_notifications(monkeypatch):
    monkeypatch.setenv("TAILORED_NO_NOTIFY", "1")


# ---------- helpers -------------------------------------------------------


def make_release_tree(root: Path, version: str, requirements: str = "pypdf\n", broken: bool = False) -> Path:
    pkg = root / "src" / "tailored"
    pkg.mkdir(parents=True)
    if broken:
        (pkg / "__init__.py").write_text("def broken(:\n")
    else:
        (pkg / "__init__.py").write_text('__version__ = "%s"\n' % version)
    (pkg / "app.py").write_text("# Importing the application never starts a window.\n")
    (root / "requirements.txt").write_text(requirements)
    (root / "bootstrap").mkdir()
    (root / "bootstrap" / "launch.py").write_text("# launcher copy\n")
    return root


def make_tarball(tar_path: Path, tree: Path, top: str = "owner-repo-abc123") -> Path:
    with tarfile.open(tar_path, "w:gz") as tf:
        tf.add(tree, arcname=top)
    return tar_path


def add_member(tf: tarfile.TarFile, name: str, data: bytes = b"x") -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tf.addfile(info, io.BytesIO(data))


def write_release_json(path: Path, tag: str, tarball_url: str) -> Path:
    path.write_text(json.dumps({"tag_name": tag, "tarball_url": tarball_url, "name": "x"}))
    return path


def make_runtime(tmp_path: Path, version: str = "0.1.0", requirements: str = "pypdf\n") -> Path:
    runtime = tmp_path / "runtime"
    make_release_tree(runtime / "current", version, requirements)
    # A "venv" whose python is the interpreter running the tests.
    (runtime / "venv" / "bin").mkdir(parents=True)
    (runtime / "venv" / "bin" / "python").symlink_to(sys.executable)
    return runtime


# ---------- parse_version -------------------------------------------------


@pytest.mark.parametrize(
    "tag,expected",
    [
        ("v0.2.1", (0, 2, 1)),
        ("0.2.1", (0, 2, 1)),
        ("v1.10", (1, 10)),
        ("v0.2.0-beta", ()),
        ("latest", ()),
        ("", ()),
        (None, ()),
    ],
)
def test_parse_version(launch, tag, expected):
    assert launch.parse_version(tag) == expected


def test_parse_version_orders_numerically(launch):
    assert launch.parse_version("v0.10.0") > launch.parse_version("v0.9.0")


# ---------- runtime folder ------------------------------------------------


def test_runtime_dir_follows_env(launch, tmp_path, monkeypatch):
    monkeypatch.setenv("TAILORED_DATA_DIR", str(tmp_path))
    assert launch.runtime_dir() == tmp_path / "runtime"


def test_runtime_dir_matches_paths_module(launch, tmp_path, monkeypatch):
    monkeypatch.setenv("TAILORED_DATA_DIR", str(tmp_path))
    monkeypatch.syspath_prepend(str(LAUNCH_PATH.parent.parent / "src"))
    from tailored import paths

    assert launch.runtime_dir() == paths.runtime_dir()


def test_runtime_dir_default_is_application_support(launch, tmp_path, monkeypatch):
    monkeypatch.delenv("TAILORED_DATA_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    expected = tmp_path / "Library" / "Application Support" / "Tailored CV + CL" / "runtime"
    assert launch.runtime_dir() == expected


def old_support(tmp_path, monkeypatch):
    monkeypatch.delenv("TAILORED_DATA_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    support = tmp_path / "Library" / "Application Support"
    old = support / "CV Tailor"  # LEGACY name, by design
    (old / "files").mkdir(parents=True)
    (old / "app.db").write_bytes(b"old database")
    return support, old


def test_runtime_dir_moves_the_old_data_folder_once(launch, tmp_path, monkeypatch):
    support, old = old_support(tmp_path, monkeypatch)
    assert launch.runtime_dir() == support / "Tailored CV + CL" / "runtime"
    assert not old.exists()
    assert (support / "Tailored CV + CL" / "app.db").read_bytes() == b"old database"
    assert launch.runtime_dir() == support / "Tailored CV + CL" / "runtime"  # second call: nothing more


def test_runtime_dir_leaves_the_old_folder_when_the_new_one_exists(launch, tmp_path, monkeypatch):
    support, old = old_support(tmp_path, monkeypatch)
    (support / "Tailored CV + CL").mkdir()
    launch.runtime_dir()
    assert (old / "app.db").exists()


def test_runtime_dir_survives_a_failed_move(launch, tmp_path, monkeypatch, capsys):
    support, old = old_support(tmp_path, monkeypatch)

    def refuse(src, dst):
        raise PermissionError("no")

    monkeypatch.setattr(launch.os, "rename", refuse)
    assert launch.runtime_dir() == support / "Tailored CV + CL" / "runtime"
    assert (old / "app.db").exists()
    assert "could not move" in capsys.readouterr().err


def test_runtime_dir_env_override_moves_nothing(launch, tmp_path, monkeypatch):
    support, old = old_support(tmp_path, monkeypatch)
    monkeypatch.setenv("TAILORED_DATA_DIR", str(tmp_path / "else"))
    launch.runtime_dir()
    assert (old / "app.db").exists()


# ---------- a venv made at another location --------------------------------


def write_activate(runtime: Path, recorded: str) -> None:
    (runtime / "venv" / "bin" / "activate").write_text('VIRTUAL_ENV="%s"\nexport VIRTUAL_ENV\n' % recorded)


def test_venv_is_stale_when_it_records_another_location(launch, tmp_path):
    runtime = make_runtime(tmp_path)
    write_activate(runtime, "/Users/x/Library/Application Support/old-name/runtime/venv")
    assert launch.venv_is_stale(runtime) is True


def test_venv_is_not_stale_at_its_own_location(launch, tmp_path):
    runtime = make_runtime(tmp_path)
    write_activate(runtime, str(runtime / "venv"))
    assert launch.venv_is_stale(runtime) is False


def test_main_shows_the_reinstall_dialog_for_a_stale_venv(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    write_activate(runtime, "/old/place/runtime/venv")  # bin/python still runs: only the record is wrong
    monkeypatch.setenv("TAILORED_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TAILORED_NO_UPDATE", "1")
    shown = []
    monkeypatch.setattr(launch, "show_error", lambda msg: shown.append(msg))
    monkeypatch.setattr(launch.os, "execve", lambda *a: pytest.fail("must not start"))
    with pytest.raises(SystemExit) as e:
        launch.main()
    assert e.value.code != 0
    assert shown and "install line" in shown[0]


# ---------- latest_release ------------------------------------------------


def test_latest_release_reads_local_json(launch, tmp_path, monkeypatch):
    url = "https://example.invalid/tarball/v0.2.0"
    f = write_release_json(tmp_path / "rel.json", "v0.2.0", url)
    monkeypatch.setenv("TAILORED_UPDATE_URL", f.as_uri())
    assert launch.latest_release("o/r") == {"tag": "v0.2.0", "tarball_url": url}


def test_latest_release_unreachable_is_none_and_fast(launch, monkeypatch):
    monkeypatch.setenv("TAILORED_UPDATE_URL", "http://127.0.0.1:1/releases/latest")
    start = time.monotonic()
    assert launch.latest_release("o/r") is None
    assert time.monotonic() - start < 4


def test_latest_release_malformed_json_is_none(launch, tmp_path, monkeypatch):
    f = tmp_path / "rel.json"
    f.write_text("{not json")
    monkeypatch.setenv("TAILORED_UPDATE_URL", f.as_uri())
    assert launch.latest_release("o/r") is None


@pytest.mark.parametrize(
    "payload",
    [
        {"tag_name": "v1.0.0"},
        {"tarball_url": "https://x.invalid/t"},
        {"tag_name": 5, "tarball_url": "https://x.invalid/t"},
        ["v1.0.0"],
        {"message": "API rate limit exceeded"},
    ],
)
def test_latest_release_wrong_shape_is_none(launch, tmp_path, monkeypatch, payload):
    f = tmp_path / "rel.json"
    f.write_text(json.dumps(payload))
    monkeypatch.setenv("TAILORED_UPDATE_URL", f.as_uri())
    assert launch.latest_release("o/r") is None


def test_latest_release_missing_file_is_none(launch, tmp_path, monkeypatch):
    monkeypatch.setenv("TAILORED_UPDATE_URL", (tmp_path / "nope.json").as_uri())
    assert launch.latest_release("o/r") is None


def test_latest_release_refuses_non_https_tarball_without_override(launch, tmp_path, monkeypatch):
    """The override URL is only for tests; a real API answer must point at https."""
    f = write_release_json(tmp_path / "rel.json", "v0.2.0", "http://example.invalid/t.tgz")
    monkeypatch.setenv("TAILORED_UPDATE_URL", f.as_uri())
    # Override set: allowed (tests use file:// tarballs).
    assert launch.latest_release("o/r") is not None
    assert launch.is_allowed_tarball_url("http://example.invalid/t.tgz", overridden=False) is False
    assert launch.is_allowed_tarball_url("file:///etc/passwd", overridden=False) is False
    assert launch.is_allowed_tarball_url("https://codeload.github.com/o/r/legacy.tar.gz/v1", overridden=False) is True


def test_fetch_falls_back_to_curl_on_certificate_error(launch, tmp_path, monkeypatch):
    """python.org Python often lacks root certificates; curl (system) still works."""
    target = tmp_path / "data.bin"
    target.write_bytes(b"hello")

    def boom(*a, **k):
        raise urllib.error.URLError(ssl.SSLCertVerificationError("no certs"))

    monkeypatch.setattr(launch.urllib.request, "urlopen", boom)
    assert launch.fetch(target.as_uri(), timeout=3) == b"hello"


# ---------- safe_extract --------------------------------------------------


def test_safe_extract_strips_top_folder(launch, tmp_path):
    tree = make_release_tree(tmp_path / "tree", "0.2.0")
    tar = make_tarball(tmp_path / "r.tgz", tree)
    out = launch.safe_extract(tar, tmp_path / "new")
    assert out == tmp_path / "new"
    assert (out / "src" / "tailored" / "__init__.py").read_text() == '__version__ = "0.2.0"\n'
    assert (out / "requirements.txt").exists()
    assert (out / "bootstrap" / "launch.py").exists()


def test_safe_extract_refuses_parent_segment(launch, tmp_path):
    tar = tmp_path / "bad.tgz"
    with tarfile.open(tar, "w:gz") as tf:
        add_member(tf, "top/src/tailored/__init__.py")
        add_member(tf, "top/../x")
    with pytest.raises(launch.UpdateError):
        launch.safe_extract(tar, tmp_path / "new")
    assert not (tmp_path / "x").exists()
    assert not (tmp_path / "new").exists()


def test_safe_extract_refuses_leading_parent_segment(launch, tmp_path):
    tar = tmp_path / "bad.tgz"
    with tarfile.open(tar, "w:gz") as tf:
        add_member(tf, "../x")
    with pytest.raises(launch.UpdateError):
        launch.safe_extract(tar, tmp_path / "new")


def test_safe_extract_refuses_absolute_path(launch, tmp_path):
    tar = tmp_path / "bad.tgz"
    with tarfile.open(tar, "w:gz") as tf:
        add_member(tf, "/etc/x")
    with pytest.raises(launch.UpdateError):
        launch.safe_extract(tar, tmp_path / "new")


def test_safe_extract_refuses_symlink(launch, tmp_path):
    tar = tmp_path / "bad.tgz"
    with tarfile.open(tar, "w:gz") as tf:
        add_member(tf, "top/src/tailored/__init__.py")
        info = tarfile.TarInfo("top/link")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tf.addfile(info)
    with pytest.raises(launch.UpdateError):
        launch.safe_extract(tar, tmp_path / "new")
    assert not (tmp_path / "new").exists()


def test_safe_extract_refuses_hard_link(launch, tmp_path):
    tar = tmp_path / "bad.tgz"
    with tarfile.open(tar, "w:gz") as tf:
        add_member(tf, "top/src/tailored/__init__.py")
        info = tarfile.TarInfo("top/hard")
        info.type = tarfile.LNKTYPE
        info.linkname = "top/src/tailored/__init__.py"
        tf.addfile(info)
    with pytest.raises(launch.UpdateError):
        launch.safe_extract(tar, tmp_path / "new")


def test_safe_extract_requires_the_package(launch, tmp_path):
    tar = tmp_path / "nopkg.tgz"
    with tarfile.open(tar, "w:gz") as tf:
        add_member(tf, "top/README.md")
    with pytest.raises(launch.UpdateError):
        launch.safe_extract(tar, tmp_path / "new")
    assert not (tmp_path / "new").exists()


def test_safe_extract_refuses_two_top_level_folders(launch, tmp_path):
    tar = tmp_path / "two.tgz"
    with tarfile.open(tar, "w:gz") as tf:
        add_member(tf, "a/src/tailored/__init__.py")
        add_member(tf, "b/other")
    with pytest.raises(launch.UpdateError):
        launch.safe_extract(tar, tmp_path / "new")


def test_safe_extract_refuses_a_file_that_is_not_an_archive(launch, tmp_path):
    junk = tmp_path / "junk.tgz"
    junk.write_bytes(b"this is not a tar file")
    with pytest.raises(launch.UpdateError):
        launch.safe_extract(junk, tmp_path / "new")


def test_safe_extract_keeps_script_executable(launch, tmp_path):
    tree = make_release_tree(tmp_path / "tree", "0.2.0")
    os.chmod(tree / "bootstrap" / "launch.py", 0o755)
    tar = make_tarball(tmp_path / "r.tgz", tree)
    out = launch.safe_extract(tar, tmp_path / "new")
    assert os.access(out / "bootstrap" / "launch.py", os.X_OK)


# ---------- installed_version, needs_pip ----------------------------------


def test_installed_version_reads_package(launch, tmp_path):
    make_release_tree(tmp_path / "cur", "0.3.4")
    assert launch.installed_version(tmp_path / "cur") == (0, 3, 4)


def test_installed_version_prefers_release_tag_file(launch, tmp_path):
    make_release_tree(tmp_path / "cur", "0.1.0")
    (tmp_path / "cur" / ".release-tag").write_text("v0.5.0\n")
    assert launch.installed_version(tmp_path / "cur") == (0, 5, 0)


def test_installed_version_missing_is_empty(launch, tmp_path):
    assert launch.installed_version(tmp_path / "nope") == ()


def test_needs_pip_when_requirements_change(launch, tmp_path):
    a = make_release_tree(tmp_path / "a", "1", requirements="pypdf\n")
    b = make_release_tree(tmp_path / "b", "2", requirements="pypdf\npython-docx\n")
    assert launch.needs_pip(b, a) is True


def test_needs_pip_false_when_same(launch, tmp_path):
    a = make_release_tree(tmp_path / "a", "1", requirements="pypdf\n")
    b = make_release_tree(tmp_path / "b", "2", requirements="pypdf\n")
    assert launch.needs_pip(b, a) is False


def test_needs_pip_true_without_previous(launch, tmp_path):
    b = make_release_tree(tmp_path / "b", "2")
    assert launch.needs_pip(b, tmp_path / "missing") is True


# ---------- apply_update --------------------------------------------------


def test_apply_update_swaps_and_keeps_previous(launch, tmp_path):
    runtime = tmp_path / "runtime"
    make_release_tree(runtime / "current", "0.1.0")
    make_release_tree(tmp_path / "incoming", "0.2.0")
    launch.apply_update(runtime, tmp_path / "incoming")
    assert launch.installed_version(runtime / "current") == (0, 2, 0)
    assert launch.installed_version(runtime / "previous") == (0, 1, 0)
    assert not (tmp_path / "incoming").exists()


def test_apply_update_replaces_older_previous(launch, tmp_path):
    runtime = tmp_path / "runtime"
    make_release_tree(runtime / "current", "0.2.0")
    make_release_tree(runtime / "previous", "0.1.0")
    make_release_tree(tmp_path / "incoming", "0.3.0")
    launch.apply_update(runtime, tmp_path / "incoming")
    assert launch.installed_version(runtime / "previous") == (0, 2, 0)


def test_apply_update_failure_restores_previous(launch, tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    make_release_tree(runtime / "current", "0.1.0")
    incoming = make_release_tree(tmp_path / "incoming", "0.2.0")
    real_move = launch.shutil.move

    def flaky_move(src, dst, *a, **k):
        if Path(src) == incoming:
            raise OSError("disk full")
        return real_move(src, dst, *a, **k)

    monkeypatch.setattr(launch.shutil, "move", flaky_move)
    with pytest.raises(launch.UpdateError):
        launch.apply_update(runtime, incoming)
    assert launch.installed_version(runtime / "current") == (0, 1, 0)
    assert not (runtime / "previous").exists()


def test_apply_update_without_current_installs_new(launch, tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    make_release_tree(tmp_path / "incoming", "0.2.0")
    launch.apply_update(runtime, tmp_path / "incoming")
    assert launch.installed_version(runtime / "current") == (0, 2, 0)


# ---------- update_if_newer (the whole update step) -----------------------


def publish(tmp_path: Path, monkeypatch, tag: str, version: str, requirements: str = "pypdf\n", broken=False):
    tree = make_release_tree(tmp_path / ("tree-" + tag), version, requirements, broken=broken)
    tar = make_tarball(tmp_path / ("rel-" + tag + ".tgz"), tree)
    rel = write_release_json(tmp_path / "rel.json", tag, tar.as_uri())
    monkeypatch.setenv("TAILORED_UPDATE_URL", rel.as_uri())


def test_newer_release_is_applied(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0")
    assert launch.update_if_newer(runtime, "o/r") is True
    assert launch.installed_version(runtime / "current") == (0, 2, 0)
    assert launch.installed_version(runtime / "previous") == (0, 1, 0)


def test_equal_release_is_not_applied(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path, version="0.2.0")
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0")
    assert launch.update_if_newer(runtime, "o/r") is False
    assert not (runtime / "previous").exists()


def test_older_release_is_not_applied(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path, version="0.3.0")
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0")
    assert launch.update_if_newer(runtime, "o/r") is False
    assert launch.installed_version(runtime / "current") == (0, 3, 0)


def test_unparsable_tag_is_not_applied(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    publish(tmp_path, monkeypatch, "nightly", "9.9.9")
    assert launch.update_if_newer(runtime, "o/r") is False
    assert launch.installed_version(runtime / "current") == (0, 1, 0)


def test_no_release_available_changes_nothing(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    monkeypatch.setenv("TAILORED_UPDATE_URL", "http://127.0.0.1:1/x")
    assert launch.update_if_newer(runtime, "o/r") is False
    assert launch.installed_version(runtime / "current") == (0, 1, 0)


def test_corrupt_download_keeps_current(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    bad = tmp_path / "bad.tgz"
    bad.write_bytes(b"garbage")
    rel = write_release_json(tmp_path / "rel.json", "v0.2.0", bad.as_uri())
    monkeypatch.setenv("TAILORED_UPDATE_URL", rel.as_uri())
    assert launch.update_if_newer(runtime, "o/r") is False
    assert launch.installed_version(runtime / "current") == (0, 1, 0)
    assert not (runtime / "incoming").exists()


def test_release_that_fails_to_import_is_rolled_back(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0", broken=True)
    assert launch.update_if_newer(runtime, "o/r") is False
    assert launch.installed_version(runtime / "current") == (0, 1, 0)


def test_rejected_release_is_not_downloaded_again(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0", broken=True)
    assert launch.update_if_newer(runtime, "o/r") is False
    urls = []
    real_fetch = launch.fetch
    monkeypatch.setattr(launch, "fetch", lambda url, *a, **k: urls.append(url) or real_fetch(url, *a, **k))
    assert launch.update_if_newer(runtime, "o/r") is False
    assert len(urls) == 1 and urls[0].endswith("rel.json")  # only the release info, no tarball
    # A later fixed release is still taken.
    publish(tmp_path, monkeypatch, "v0.2.1", "0.2.1")
    assert launch.update_if_newer(runtime, "o/r") is True


def test_pip_runs_only_when_requirements_changed(launch, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(launch, "run_pip", lambda runtime, req: calls.append(req) or True)
    runtime = make_runtime(tmp_path)
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0", requirements="pypdf\n")
    assert launch.update_if_newer(runtime, "o/r") is True
    assert calls == []

    publish(tmp_path, monkeypatch, "v0.3.0", "0.3.0", requirements="pypdf\npython-docx\n")
    assert launch.update_if_newer(runtime, "o/r") is True
    assert len(calls) == 1 and calls[0].name == "requirements.txt"


def test_pip_failure_rolls_back(launch, tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "run_pip", lambda runtime, req: False)
    runtime = make_runtime(tmp_path)
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0", requirements="pypdf\npython-docx\n")
    assert launch.update_if_newer(runtime, "o/r") is False
    assert launch.installed_version(runtime / "current") == (0, 1, 0)


def test_update_records_tag_so_it_is_not_reapplied(launch, tmp_path, monkeypatch):
    """__version__ may lag behind the tag; the recorded tag stops an update loop."""
    runtime = make_runtime(tmp_path)
    publish(tmp_path, monkeypatch, "v0.2.0", "0.1.0")
    assert launch.update_if_newer(runtime, "o/r") is True
    assert launch.update_if_newer(runtime, "o/r") is False


def test_update_refreshes_launcher_copy(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    (runtime / "launch.py").write_text("# old launcher\n")
    tree = make_release_tree(tmp_path / "tree", "0.2.0")
    (tree / "bootstrap" / "launch.py").write_text(LAUNCH_PATH.read_text())
    tar = make_tarball(tmp_path / "r.tgz", tree)
    rel = write_release_json(tmp_path / "rel.json", "v0.2.0", tar.as_uri())
    monkeypatch.setenv("TAILORED_UPDATE_URL", rel.as_uri())
    assert launch.update_if_newer(runtime, "o/r") is True
    assert (runtime / "launch.py").read_text() == LAUNCH_PATH.read_text()


def test_update_does_not_install_a_broken_launcher_copy(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    (runtime / "launch.py").write_text("# old launcher\n")
    tree = make_release_tree(tmp_path / "tree", "0.2.0")
    (tree / "bootstrap" / "launch.py").write_text("def broken(:\n")
    tar = make_tarball(tmp_path / "r.tgz", tree)
    rel = write_release_json(tmp_path / "rel.json", "v0.2.0", tar.as_uri())
    monkeypatch.setenv("TAILORED_UPDATE_URL", rel.as_uri())
    assert launch.update_if_newer(runtime, "o/r") is True
    assert (runtime / "launch.py").read_text() == "# old launcher\n"


# ---------- starting the app ----------------------------------------------


def test_build_launch_uses_venv_python_and_pythonpath(launch, tmp_path):
    runtime = make_runtime(tmp_path)
    python, argv, env = launch.build_launch(runtime, {"HOME": "/h"})
    assert python == str(runtime / "venv" / "bin" / "python")
    assert argv == [python, "-m", "tailored"]
    assert env["PYTHONPATH"] == str(runtime / "current" / "src")
    assert env["HOME"] == "/h"


def test_build_launch_puts_current_src_first_on_pythonpath(launch, tmp_path):
    runtime = make_runtime(tmp_path)
    _, _, env = launch.build_launch(runtime, {"PYTHONPATH": "/elsewhere"})
    assert env["PYTHONPATH"].split(os.pathsep) == [str(runtime / "current" / "src"), "/elsewhere"]


@pytest.mark.parametrize("environ", [{}, {"SYSTEM_VERSION_COMPAT": "1"}])
def test_build_launch_asks_macos_for_its_real_version(launch, tmp_path, environ):
    # Without it, some Python builds on macOS 11 report "10.16".
    _, _, env = launch.build_launch(make_runtime(tmp_path), environ)
    assert env["SYSTEM_VERSION_COMPAT"] == "0"


def test_import_ok_true_for_good_install(launch, tmp_path):
    runtime = make_runtime(tmp_path)
    assert launch.import_ok(runtime) is True


def test_import_ok_false_for_broken_install(launch, tmp_path):
    runtime = make_runtime(tmp_path)
    (runtime / "current" / "src" / "tailored" / "__init__.py").write_text("def broken(:\n")
    assert launch.import_ok(runtime) is False


def test_main_starts_current_when_update_disabled(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    monkeypatch.setenv("TAILORED_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TAILORED_NO_UPDATE", "1")
    monkeypatch.setattr(launch, "update_if_newer", lambda *a, **k: pytest.fail("update must be skipped"))
    seen = {}
    monkeypatch.setattr(launch.os, "execve", lambda path, argv, env: seen.update(path=path, argv=argv, env=env))
    launch.main()
    assert seen["path"] == str(runtime / "venv" / "bin" / "python")
    assert seen["argv"][1:] == ["-m", "tailored"]
    assert seen["env"]["PYTHONPATH"].startswith(str(runtime / "current" / "src"))


def test_main_reports_when_nothing_is_installed(launch, tmp_path, monkeypatch):
    monkeypatch.setenv("TAILORED_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TAILORED_NO_UPDATE", "1")
    shown = []
    monkeypatch.setattr(launch, "show_error", lambda msg: shown.append(msg))
    monkeypatch.setattr(launch.os, "execve", lambda *a: pytest.fail("must not start"))
    with pytest.raises(SystemExit) as e:
        launch.main()
    assert e.value.code != 0
    assert shown and "install" in shown[0].lower()


def test_update_error_never_stops_launch(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    monkeypatch.setenv("TAILORED_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TAILORED_NO_UPDATE", raising=False)

    def explode(*a, **k):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(launch, "update_if_newer", explode)
    seen = {}
    monkeypatch.setattr(launch.os, "execve", lambda path, argv, env: seen.update(path=path))
    launch.main()
    assert seen["path"] == str(runtime / "venv" / "bin" / "python")


# ---------- verify before swapping, lock, safe self-replace ---------------


def test_second_launcher_skips_update_while_lock_held(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0")
    with open(str(runtime / "update.lock"), "w") as other:
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        monkeypatch.setattr(launch, "latest_release", lambda *a, **k: pytest.fail("must not even check"))
        assert launch.update_if_newer(runtime, "o/r") is False
    assert launch.installed_version(runtime / "current") == (0, 1, 0)


def test_lock_is_released_after_an_update(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0")
    assert launch.update_if_newer(runtime, "o/r") is True
    with open(str(runtime / "update.lock"), "w") as other:
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)  # would raise if still held


def test_lock_is_released_when_the_update_raises(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0", requirements="pypdf\nx\n")

    def boom(*a, **k):
        raise RuntimeError("killed")

    monkeypatch.setattr(launch, "run_pip", boom)
    with pytest.raises(RuntimeError):
        launch.update_if_newer(runtime, "o/r")
    with open(str(runtime / "update.lock"), "w") as other:
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)


def test_checks_run_on_the_staged_folder_before_the_swap(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0", requirements="pypdf\nx\n")
    seen = {}

    def fake_pip(rt, req):
        seen["pip_req"] = Path(req)
        seen["version_during_pip"] = launch.installed_version(rt / "current")
        return True

    real_import_ok = launch.import_ok

    def spy_import_ok(rt, src=None):
        if "import_src" not in seen:
            seen["import_src"] = Path(src)
            seen["version_during_import"] = launch.installed_version(rt / "current")
        return real_import_ok(rt, src)

    monkeypatch.setattr(launch, "run_pip", fake_pip)
    monkeypatch.setattr(launch, "import_ok", spy_import_ok)
    assert launch.update_if_newer(runtime, "o/r") is True
    assert seen["version_during_pip"] == (0, 1, 0)
    assert seen["version_during_import"] == (0, 1, 0)
    assert "incoming" in seen["pip_req"].parts
    assert "incoming" in seen["import_src"].parts


def test_release_failing_import_is_never_swapped_and_venv_is_restored(launch, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(launch, "run_pip", lambda rt, req: calls.append(Path(req)) or True)
    runtime = make_runtime(tmp_path)
    (runtime / "current" / ".release-tag").write_text("v0.1.0\n")
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0", requirements="pypdf\nx\n", broken=True)
    assert launch.update_if_newer(runtime, "o/r") is False
    assert launch.installed_version(runtime / "current") == (0, 1, 0)
    assert (runtime / "current" / ".release-tag").read_text() == "v0.1.0\n"
    assert not (runtime / "previous").exists()
    assert len(calls) == 2
    assert "incoming" in calls[0].parts            # new libraries installed to test the release
    assert calls[1] == runtime / "current" / "requirements.txt"  # then the old ones put back


def test_no_venv_restore_when_pip_did_not_run(launch, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(launch, "run_pip", lambda rt, req: calls.append(Path(req)) or True)
    runtime = make_runtime(tmp_path)
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0", broken=True)
    assert launch.update_if_newer(runtime, "o/r") is False
    assert calls == []


def test_force_quit_during_pip_leaves_install_and_tag_intact(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    (runtime / "current" / ".release-tag").write_text("v0.1.0\n")
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0", requirements="pypdf\nx\n")

    def killed(rt, req):
        raise KeyboardInterrupt()

    monkeypatch.setattr(launch, "run_pip", killed)
    with pytest.raises(KeyboardInterrupt):
        launch.update_if_newer(runtime, "o/r")
    assert launch.installed_version(runtime / "current") == (0, 1, 0)
    assert (runtime / "current" / ".release-tag").read_text() == "v0.1.0\n"
    assert not (runtime / "previous").exists()
    assert not (runtime / "incoming").exists()


def test_installed_version_that_no_longer_imports_raises_after_failed_update(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0")
    monkeypatch.setattr(launch, "import_ok", lambda rt, src=None: False)
    with pytest.raises(launch.BrokenInstall):
        launch.update_if_newer(runtime, "o/r")


def test_main_shows_dialog_and_stops_when_install_is_broken(launch, tmp_path, monkeypatch):
    make_runtime(tmp_path)
    monkeypatch.setenv("TAILORED_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TAILORED_NO_UPDATE", raising=False)

    def broken(*a, **k):
        raise launch.BrokenInstall("x")

    monkeypatch.setattr(launch, "update_if_newer", broken)
    shown = []
    monkeypatch.setattr(launch, "show_error", lambda msg: shown.append(msg))
    monkeypatch.setattr(launch.os, "execve", lambda *a: pytest.fail("must not start"))
    with pytest.raises(SystemExit) as e:
        launch.main([])
    assert e.value.code != 0
    assert shown and "install" in shown[0].lower()


def test_notification_is_shown_before_download_and_can_be_silenced(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0")
    order = []
    monkeypatch.setattr(launch, "notify", lambda msg: order.append("notify"))
    real_fetch = launch.fetch
    monkeypatch.setattr(launch, "fetch", lambda url, *a, **k: order.append("fetch:" + url[-4:]) or real_fetch(url, *a, **k))
    assert launch.update_if_newer(runtime, "o/r") is True
    assert order.index("notify") < order.index("fetch:.tgz")


def test_notify_uses_osascript_unless_silenced(launch, monkeypatch):
    ran = []
    monkeypatch.setattr(launch.subprocess, "run", lambda args, **k: ran.append(args))
    launch.notify("Updating Tailored CV + CL...")
    assert ran == []  # TAILORED_NO_NOTIFY=1 from the autouse fixture
    monkeypatch.delenv("TAILORED_NO_NOTIFY")
    launch.notify("Updating Tailored CV + CL...")
    assert len(ran) == 1 and ran[0][0] == "osascript" and "Updating Tailored CV + CL..." in ran[0]


def test_notify_never_raises(launch, monkeypatch):
    monkeypatch.delenv("TAILORED_NO_NOTIFY")

    def boom(*a, **k):
        raise OSError("no osascript")

    monkeypatch.setattr(launch.subprocess, "run", boom)
    launch.notify("x")


def test_check_mode_exits_zero(launch, tmp_path):
    env = dict(os.environ, TAILORED_DATA_DIR=str(tmp_path))
    done = subprocess.run([sys.executable, str(LAUNCH_PATH), "--check"], env=env, capture_output=True, timeout=30)
    assert done.returncode == 0, done.stderr


def test_new_launcher_failing_check_is_not_installed(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    (runtime / "launch.py").write_text("# old launcher\n")
    tree = make_release_tree(tmp_path / "tree", "0.2.0")
    (tree / "bootstrap" / "launch.py").write_text("import module_that_does_not_exist_xyz\n")  # compiles, fails at import
    tar = make_tarball(tmp_path / "r.tgz", tree)
    rel = write_release_json(tmp_path / "rel.json", "v0.2.0", tar.as_uri())
    monkeypatch.setenv("TAILORED_UPDATE_URL", rel.as_uri())
    assert launch.update_if_newer(runtime, "o/r") is True  # the app update itself is fine
    assert (runtime / "launch.py").read_text() == "# old launcher\n"
    assert not (runtime / "launch.py.new").exists()
    assert not (runtime / "launch.py.previous").exists()


def test_old_launcher_is_kept_as_previous_after_self_replace(launch, tmp_path, monkeypatch):
    runtime = make_runtime(tmp_path)
    (runtime / "launch.py").write_text("# old launcher\n")
    tree = make_release_tree(tmp_path / "tree", "0.2.0")
    (tree / "bootstrap" / "launch.py").write_text(LAUNCH_PATH.read_text())
    tar = make_tarball(tmp_path / "r.tgz", tree)
    rel = write_release_json(tmp_path / "rel.json", "v0.2.0", tar.as_uri())
    monkeypatch.setenv("TAILORED_UPDATE_URL", rel.as_uri())
    assert launch.update_if_newer(runtime, "o/r") is True
    assert (runtime / "launch.py").read_text() == LAUNCH_PATH.read_text()
    assert (runtime / "launch.py.previous").read_text() == "# old launcher\n"


def test_import_check_rejects_broken_application_module(launch, tmp_path):
    runtime = make_runtime(tmp_path)
    (runtime / "current/src/tailored/app.py").write_text("raise RuntimeError('cannot import app')\n")
    assert not launch.import_ok(runtime)


def test_import_check_rejects_lookbehind_in_staged_ui(launch, tmp_path):
    runtime = make_runtime(tmp_path)
    ui = runtime / "current/src/tailored/ui/js"
    ui.mkdir(parents=True)
    (ui / "bad.js").write_text("const bad = /(?<=test) /;\n")
    assert not launch.import_ok(runtime)


def _watch(runtime):
    import json

    path = runtime / "update-watch.json"
    return json.loads(path.read_text()) if path.exists() else None


def _set_watch_state(runtime, state):
    import json

    data = _watch(runtime)
    data["state"] = state
    (runtime / "update-watch.json").write_text(json.dumps(data))


def _launch_twice(launch, tmp_path, monkeypatch, state, user_version_after=None):
    """An update is applied and the app is exec'd with a watch; the app leaves ``state`` (None:
    it cleared the watch); then the app is opened again."""
    runtime = make_runtime(tmp_path)
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0")
    monkeypatch.setenv("TAILORED_DATA_DIR", str(tmp_path))
    seen = []
    monkeypatch.setattr(launch.os, "execve", lambda prog, argv, env: seen.append(
        (launch.installed_version(runtime / "current"), env.get("TAILORED_UPDATE_WATCH"))))
    launch.main([])
    assert seen[0][0] == (0, 2, 0) and seen[0][1] == str(runtime / "update-watch.json")
    assert _watch(runtime)["tag"] == "v0.2.0" and _watch(runtime)["state"] == "pending"
    if state is None:
        (runtime / "update-watch.json").unlink()
    else:
        _set_watch_state(runtime, state)
    if user_version_after is not None:
        import sqlite3

        db = sqlite3.connect(str(tmp_path / "app.db"))
        db.execute("PRAGMA user_version = %d" % user_version_after)
        db.close()
    launch.main([])
    return runtime, seen


def test_a_force_quit_never_rolls_back(launch, tmp_path, monkeypatch):
    # SIGKILL: the app wrote nothing, the watch stays pending
    runtime, seen = _launch_twice(launch, tmp_path, monkeypatch, "pending")
    assert [v for v, _ in seen] == [(0, 2, 0), (0, 2, 0)]
    assert not launch._bad_release(runtime)
    assert seen[1][1] is not None, "still watched until the page starts"


def test_a_reported_start_failure_rolls_back_at_the_next_launch(launch, tmp_path, monkeypatch):
    runtime, seen = _launch_twice(launch, tmp_path, monkeypatch, "failed")
    assert [v for v, _ in seen] == [(0, 2, 0), (0, 1, 0)]
    assert launch._bad_release(runtime) == (0, 2, 0)
    assert _watch(runtime) is None and seen[1][1] is None
    assert launch.installed_version(runtime / "previous") == (0, 2, 0)


def test_a_started_release_is_kept(launch, tmp_path, monkeypatch):
    runtime, seen = _launch_twice(launch, tmp_path, monkeypatch, None)
    assert [v for v, _ in seen] == [(0, 2, 0), (0, 2, 0)]
    assert seen[1][1] is None and not launch._bad_release(runtime)


def test_no_rollback_onto_an_older_schema(launch, tmp_path, monkeypatch):
    runtime, seen = _launch_twice(launch, tmp_path, monkeypatch, "failed", user_version_after=99)
    assert [v for v, _ in seen] == [(0, 2, 0), (0, 2, 0)]
    assert not launch._bad_release(runtime) and _watch(runtime) is None


def test_a_watch_for_another_release_is_dropped(launch, tmp_path, monkeypatch):
    import json

    runtime = make_runtime(tmp_path)
    (runtime / "previous").mkdir()
    (runtime / "update-watch.json").write_text(json.dumps({"tag": "v9.9.9", "user_version": 0, "state": "failed"}))
    monkeypatch.setenv("TAILORED_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TAILORED_NO_UPDATE", "1")
    seen = []
    monkeypatch.setattr(launch.os, "execve", lambda prog, argv, env: seen.append(env.get("TAILORED_UPDATE_WATCH")))
    launch.main([])
    assert seen == [None] and _watch(runtime) is None
    assert launch.installed_version(runtime / "current") == (0, 1, 0)


@pytest.mark.parametrize("function", ["venv_is_stale", "installed_version", "parse_version", "latest_release"])
def test_refresh_rejects_launcher_that_breaks_during_preflight(launch, tmp_path, function):
    runtime = make_runtime(tmp_path)
    (runtime / "launch.py").write_text("# previous working launcher\n")
    text = LAUNCH_PATH.read_text()
    broken = f'def {function}(*args, **kwargs):\n    raise RuntimeError("broken preflight")\n\n'
    entry = 'if __name__ == "__main__":'
    (runtime / "current/bootstrap/launch.py").write_text(text.replace(entry, broken + entry))
    assert not launch.refresh_launcher(runtime)
    assert (runtime / "launch.py").read_text() == "# previous working launcher\n"


def test_check_uses_offline_release_metadata(launch, tmp_path, monkeypatch):
    make_runtime(tmp_path)
    monkeypatch.setenv("TAILORED_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TAILORED_UPDATE_URL", "https://example.com/never-request")
    monkeypatch.setattr(launch, "fetch", lambda *args: pytest.fail("self-check must stay offline"))
    seen = []
    real_latest = launch.latest_release

    def latest(*args, **kwargs):
        result = real_latest(*args, **kwargs)
        seen.append(result)
        return result

    monkeypatch.setattr(launch, "latest_release", latest)
    with pytest.raises(SystemExit) as exc:
        launch.main(["--check"])
    assert exc.value.code == 0
    assert seen and seen[0]["tag"].startswith("v")


def test_refresh_rejects_launcher_that_exits_without_running_checks(launch, tmp_path):
    runtime = make_runtime(tmp_path)
    (runtime / "current/bootstrap/launch.py").write_text("raise SystemExit(0)\n")
    assert not launch.refresh_launcher(runtime)


def test_db_user_version_reads_a_path_with_url_characters(launch, tmp_path):
    import sqlite3

    data = tmp_path / "odd #1 50% ?folder"
    runtime = data / "runtime"
    runtime.mkdir(parents=True)
    db = sqlite3.connect(str(data / "app.db"))
    db.execute("PRAGMA user_version = 7")
    db.close()
    assert launch.db_user_version(runtime) == 7
    assert sorted(p.name for p in data.iterdir()) == ["app.db", "runtime"], "nothing created beside it"


def test_a_watch_already_handled_by_another_launcher_is_not_rolled_back_twice(launch, tmp_path, monkeypatch):
    import contextlib
    import json

    runtime = make_runtime(tmp_path)
    publish(tmp_path, monkeypatch, "v0.2.0", "0.2.0")
    monkeypatch.setenv("TAILORED_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(launch.os, "execve", lambda *args: None)
    launch.main([])
    _set_watch_state(runtime, "failed")
    stale = _watch(runtime)
    real_lock, real_read = launch.update_lock, launch.read_watch

    @contextlib.contextmanager
    def lock_after_other(rt):
        # another launcher takes the lock first and rolls back while this one waits
        monkeypatch.setattr(launch, "update_lock", real_lock)
        monkeypatch.setattr(launch, "read_watch", real_read)
        assert launch.check_watch(rt) is True
        with real_lock(rt) as have:
            yield have

    monkeypatch.setattr(launch, "update_lock", lock_after_other)
    monkeypatch.setattr(launch, "read_watch", lambda rt: stale)
    assert launch.check_watch(runtime) is False
    assert launch.installed_version(runtime / "current") == (0, 1, 0)
    assert launch.installed_version(runtime / "previous") == (0, 2, 0)
    assert json.dumps(stale)  # the stale copy was what this launcher read first
