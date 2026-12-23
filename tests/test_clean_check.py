"""As root, an MCP server's check of root's Python stands while nothing it rested on has moved,
and whatever moves is judged at the next call: the real check, over folders of the test's own."""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hatchway import install, mcp


@pytest.fixture
def world(monkeypatch, tmp_path):
    """The MCP runner as root (this user stands in for it) over ``path``, the folders of
    ``sys.path``: a checkout, one reached through a link, one not there yet. ``checks`` counts
    the full checks; the tree is taken as settled (its age is a test of its own)."""
    root = tmp_path / "root"
    for package in ("app/pkg/deep", "linked/other", "bin", "elsewhere"):
        (root / package).mkdir(parents=True)
    for module in ("app/pkg/__init__.py", "app/pkg/deep/m.py", "linked/other/__init__.py"):
        (root / module).write_text("x = 1\n")
    (root / "link").symlink_to(root / "linked")
    (root / "plain").write_text("a file\n")
    (root / "app" / "later").symlink_to(root / "plain")  # no module: until it names a folder
    python = root / "bin" / "python"
    python.write_bytes(b"\x7fELF")
    python.chmod(0o755)
    path = [root / "app", root / "link", root / "gone" / "yet"]
    checks = []
    real, places = install.foreign_python_code, install._library_places

    def check(**given):
        checks.append(given)
        ours = [e for e in sys.path if e.startswith(str(tmp_path))]
        here = {
            "executable": str(python),
            "prefix": str(root),
            "path": [*map(str, path), *ours],
        }
        off = {"modules": (), "packages": (), "user_site": "", "standard": [], "finders": []}
        return real(**{**given, **here, **off})

    monkeypatch.setattr(install, "ROOT_OWNERS", frozenset({0, os.getuid()}))
    monkeypatch.setattr(install.jobs, "effective_uid", lambda: 0)
    monkeypatch.setattr(install, "foreign_python_code", check)
    monkeypatch.setattr(install, "_site_folders", lambda user_site: [root / "app"])
    monkeypatch.setattr(
        install,
        "_library_places",  # those above the test's own folder are not the test's
        lambda start: [p for p in places(start) if p.is_relative_to(root)],
    )
    monkeypatch.setattr(install, "_CTIME_GRAIN_NS", -(10**18))
    monkeypatch.setattr(mcp, "_run_gate", lambda argv, **kw: mcp.Result(0, "ran", ""))
    return SimpleNamespace(root=root, path=path, checks=checks, tmp=tmp_path)


def _weak(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o777)
    return folder


def test_a_clean_check_stands_while_nothing_has_moved(world):
    run = mcp.local_runner(timeout=5)
    (world.root / "beside.txt").write_text("a folder above may get and lose what it likes")
    assert [run("x").out for _ in range(5)] == ["ran"] * 5
    assert len(world.checks) == 1  # as the server was built


def _file_mode(w):
    (w.root / "app/pkg/deep/m.py").chmod(0o666)


def _folder_mode(w):
    (w.root / "app/pkg/deep").chmod(0o777)


def _parent_mode(w):
    w.root.chmod(0o777)


def _link_target_mode(w):
    (w.root / "linked/other/__init__.py").chmod(0o666)


def _link_re_pointed(w):
    (w.root / "link").unlink()
    (w.root / "link").symlink_to(_weak(w.tmp / "theirs"))


def _new_weak_file(w):
    new = w.root / "app/pkg/new.py"
    new.write_text("")
    new.chmod(0o666)


def _new_weak_file_at_the_top(w):
    new = w.root / "app/new.py"
    new.write_text("")
    new.chmod(0o666)


def _file_replaced(w):
    new = w.tmp / "m.py"
    new.write_text("x = 1\n")
    new.chmod(0o666)
    new.replace(w.root / "app/pkg/deep/m.py")


def _missing_folder_made(w):
    _weak(w.root / "gone" / "yet")


def _missing_folders_parent_made(w):
    _weak(w.root / "gone")


def _link_that_was_no_module_names_a_folder(w):
    (w.root / "plain").unlink()
    _weak(w.root / "plain")


def _new_entry(w):
    sys.path.append(str(_weak(w.tmp / "added")))


def _library_made(w):
    _weak(w.root / "lib")


@pytest.mark.parametrize(
    "change",
    [
        _file_mode, _folder_mode, _parent_mode, _link_target_mode, _link_re_pointed,
        _new_weak_file, _new_weak_file_at_the_top, _file_replaced, _missing_folder_made,
        _missing_folders_parent_made, _link_that_was_no_module_names_a_folder, _new_entry, _library_made,
    ],
)  # fmt: skip
def test_what_another_user_could_change_is_refused_at_the_next_call(
    world, monkeypatch, change
):
    monkeypatch.setattr(sys, "path", list(sys.path))
    run = mcp.local_runner(timeout=5)
    assert run("x").out == "ran"
    change(world)
    assert run("x").status == run("x").status == 126


def test_a_change_only_root_could_make_is_checked_once_and_passes(world):
    """An edit in place that puts the file's time back still moves its change time."""
    file = world.root / "app/pkg/deep/m.py"
    run = mcp.local_runner(timeout=5)
    was = file.stat()
    with open(file, "r+", encoding="utf-8") as f:
        f.write("y")
    os.utime(file, ns=(was.st_atime_ns, was.st_mtime_ns))
    assert [run("x").out for _ in range(3)] == ["ran"] * 3 and len(world.checks) == 2


def test_a_fault_put_right_passes_again(world):
    file = world.root / "app/pkg/deep/m.py"
    run = mcp.local_runner(timeout=5)
    file.chmod(0o666)
    assert run("x").status == 126
    file.chmod(0o644)
    assert run("x").out == run("x").out == "ran" and len(world.checks) == 3


@pytest.mark.skipif(sys.platform != "darwin", reason="the access lists of macOS")
@pytest.mark.parametrize("where", ["app/pkg/deep/m.py", "app/pkg", "app", "."])
def test_an_access_list_added_after_the_start_is_refused(world, where):
    run = mcp.local_runner(timeout=5)
    assert run("x").out == "ran"
    grant = "everyone allow write,add_file,delete_child"
    subprocess.run(["/bin/chmod", "+a", grant, str(world.root / where)], check=True)
    assert run("x").status == 126


def test_a_check_as_young_as_the_files_it_read_never_stands(world, monkeypatch):
    """A second change within one tick of the file system's clock would not show."""
    monkeypatch.setattr(install, "_CTIME_GRAIN_NS", 3600 * 10**9)
    run = mcp.local_runner(timeout=5)
    assert run("x").out == run("x").out == "ran" and len(world.checks) == 3


def test_a_folder_that_is_gone_or_a_loop_of_links_ends(tmp_path):
    (tmp_path / "loop").symlink_to(tmp_path / "loop" / "x")
    (tmp_path / "up").symlink_to("../" + tmp_path.name + "/up/..")
    seen = install._Seen()
    for name in ("loop", "loop/x", "up", "up/x", "none/x"):
        seen.way(tmp_path / name)
    seen.whole(tmp_path / "none")
    assert seen.same()
    (tmp_path / "none").mkdir()
    assert not seen.same()
