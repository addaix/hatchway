"""As root, an MCP server's check of root's Python stands while nothing it rested on has moved,
and whatever moves is judged at the next call: the real check, over folders of the test's own."""

import os
import stat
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
    (root / "venv.txt").write_text(f"home = {root}/bin\n")
    (root / "pyvenv.cfg").symlink_to(root / "venv.txt")
    path = [root / "app", root / "link", root / "gone" / "yet"]
    names = {"executable": str(python), "prefix": str(root), "standard": []}
    checks = []
    real, places = install.foreign_python_code, install._library_places

    def check(**given):
        checks.append(given)
        ours = [e for e in sys.path if e.startswith(str(tmp_path))]
        here = {**names, "path": [*map(str, path), *ours]}
        off = {"modules": (), "packages": (), "user_site": "", "finders": []}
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
    return SimpleNamespace(root=root, path=path, names=names, checks=checks, tmp=tmp_path)


def _weak(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o777)
    return folder


def test_a_clean_check_stands_while_nothing_has_moved(world):
    run = mcp.local_runner(timeout=5)
    (world.root / "beside.txt").write_text("a folder above may get and lose what it likes")
    assert [run("x").out for _ in range(5)] == ["ran"] * 5
    assert len(world.checks) == 2  # both as the server was built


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


def _interpreter_a_script(w):
    (w.root / "bin/python").write_text("#!/bin/sh\n")


def _venv_home_moved(w):
    (w.root / "venv.txt").write_text(f"home = {_weak(w.tmp / 'theirs')}\n")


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
        _interpreter_a_script, _venv_home_moved,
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
    assert [run("x").out for _ in range(3)] == ["ran"] * 3 and len(world.checks) == 3


def test_a_fault_put_right_passes_again(world):
    file = world.root / "app/pkg/deep/m.py"
    run = mcp.local_runner(timeout=5)
    file.chmod(0o666)
    assert run("x").status == 126
    file.chmod(0o644)
    assert run("x").out == run("x").out == "ran" and len(world.checks) == 4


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
    assert run("x").out == run("x").out == "ran" and len(world.checks) == 4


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


def _swap(monkeypatch, link, target):
    """Make ``link`` anew, with the inode number of the old one: ext4 often gives it again."""
    lstat, number = os.lstat, os.lstat(link).st_ino
    link.unlink()
    link.symlink_to(target)

    def same_number(path, **kw):
        st = lstat(path, **kw)
        if os.fspath(path) != str(link):
            return st
        return _With(st, st_ino=number)

    monkeypatch.setattr(os, "lstat", same_number)


class _With:
    """A ``stat`` result with some of its fields changed."""

    def __init__(self, st, **changed):
        self._st = st
        self.__dict__.update(changed)

    def __getattr__(self, name):
        return getattr(self._st, name)


@pytest.mark.parametrize("which", ["interpreter", "along the chain", "an empty folder"])
def test_a_link_made_anew_with_the_old_ones_number_is_seen(world, monkeypatch, which):
    root, theirs = world.root, _weak(world.tmp / "theirs")
    (theirs / "python").write_bytes(b"\x7fELF")
    (root / "bin/python3").symlink_to(root / "bin/python")
    (root / "bin/python3.1").symlink_to("python3")
    _weak(root / "none").chmod(0o755)
    (root / "empty").symlink_to(root / "none")
    world.path.append(root / "empty")
    world.names["executable"] = str(root / "bin/python3.1")
    run = mcp.local_runner(timeout=5)
    assert run("x").out == "ran" and len(world.checks) == 2
    link, target = {
        "interpreter": ("bin/python3.1", theirs / "python"),
        "along the chain": ("bin/python3", theirs / "python"),
        "an empty folder": ("empty", theirs),
    }[which]
    _swap(monkeypatch, root / link, target)
    assert run("x").status == run("x").status == 126


def test_a_start_file_edited_behind_a_link_is_refused_while_the_rest_stands(world):
    """No folder and no link moves: only what the ``.pth`` file says."""
    says = world.root / "elsewhere/says.txt"
    says.write_text("")
    (world.root / "app/x.pth").symlink_to(says)
    run = mcp.local_runner(timeout=5)
    assert run("x").out == "ran" and len(world.checks) == 2
    says.write_text(f"{world.root}/linked\n")
    out = run("x")
    assert out.status == 126 and "start it again" in out.err
    assert len(world.checks) == 2  # the record stood


FACTS = {"st_dev": -1, "st_ino": -1, "st_mode": stat.S_IFDIR | 0o711, "st_uid": 12345}


@pytest.mark.parametrize("kind", ["way", "whole"])
@pytest.mark.parametrize("fact", FACTS)
def test_each_fact_is_compared(tmp_path, monkeypatch, kind, fact):
    seen, lstat = install._Seen(), os.lstat
    getattr(seen, kind)(tmp_path)
    assert seen.same()

    def other(path, **kw):
        st = lstat(path, **kw)
        return _With(st, **{fact: FACTS[fact]}) if os.fspath(path) == str(tmp_path) else st

    monkeypatch.setattr(os, "lstat", other)
    assert not seen.same()


def test_where_python_would_look_is_compared(tmp_path, monkeypatch):
    for owner, name, value in (
        (sys, "path", [*sys.path, "/x"]),
        (sys, "executable", "/x"),
        (sys, "prefix", "/x"),
        (sys, "base_prefix", "/x"),
        (install, "_user_site", lambda: "/x"),
        (install, "_standard_folders", lambda: {Path("/x")}),
        (install, "ROOT_OWNERS", frozenset({0, 12345})),
    ):
        seen = install._Seen()
        with monkeypatch.context() as m:
            m.setattr(owner, name, value)
            assert not seen.same(), name
        assert seen.same()
    monkeypatch.chdir(tmp_path)
    assert not seen.same()


def _kept(seen):
    clean = install.CleanCheck()
    clean.keep("asked", seen)
    return clean.stands("asked")


def _noted(folder):
    seen = install._Seen()
    seen.way(folder)
    seen.whole(folder / "file")
    return seen


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(install, "ROOT_OWNERS", frozenset({0, os.getuid()}))
    monkeypatch.setattr(install, "_CTIME_GRAIN_NS", -(10**18))
    (tmp_path / "d").mkdir()
    (tmp_path / "d/file").write_text("")
    return tmp_path / "d"


def test_a_place_that_cannot_be_looked_at_never_stands(folder):
    assert _kept(_noted(folder))
    for place in (folder / ("x" * 300), "/a\0b"):  # a name too long, a NUL
        for note in ("way", "whole"):
            seen = _noted(folder)
            getattr(seen, note)(place)
            assert not _kept(seen)


@pytest.mark.parametrize("mode", [0o777, 0o1777])
@pytest.mark.parametrize(
    "to",
    ["{d}", "{d}/missing", "{d}/link/x", "{d}/sub/..", "{d}/file", "{above}/to-file"],
)
def test_a_folder_closed_only_while_it_was_judged_never_stands(folder, mode, to):
    """As the place itself, the folder of a missing one, of a link, of a file (which a link
    elsewhere may name), or one left by ``..``."""
    (folder.parent / "to-file").symlink_to("d/file")
    (folder / "sub").mkdir()
    (folder / "link").symlink_to("/")
    judged = folder / "sub" if to.endswith("..") else folder
    judged.chmod(mode)
    seen = install._Seen()
    seen.way(to.format(d=folder, above=folder.parent))
    seen.whole(folder / "file")
    judged.chmod(0o755)
    judged.chmod(mode)
    assert seen.same() and not _kept(seen)


@pytest.mark.parametrize(
    "what, judged, harmless",
    [
        ({}, True, True),
        ({"uid": 12345}, False, False),
        ({"acl": True}, False, False),
        ({"mode": stat.S_IFDIR | 0o775}, False, False),
        ({"mode": stat.S_IFDIR | 0o1777}, False, True),
        ({"mode": stat.S_IFDIR | 0o1777, "acl": True}, False, True),
        ({"mode": stat.S_IFDIR | 0o1777}, True, False),
        ({"mode": stat.S_IFREG | 0o1666}, False, False),
        ({"target": "x"}, False, False),
    ],
)
def test_what_may_have_moved_while_it_was_checked(what, judged, harmless):
    has = {"mode": stat.S_IFDIR | 0o755, "uid": 0, "acl": False, "target": None, **what}
    step = (1, 2, has["mode"], has["uid"], has["acl"]), has["target"], 3
    assert install._Seen._harmless(step, judged=judged) is harmless


def test_what_can_no_longer_be_looked_at_never_stands(folder, monkeypatch):
    seen, lstat = _noted(folder), os.lstat

    def refused(path, **kw):
        if os.fspath(path) == broken:
            raise PermissionError(path)
        return lstat(path, **kw)

    monkeypatch.setattr(os, "lstat", refused)
    for broken in (str(folder), str(folder / "file")):
        assert not seen.same() and not _kept(seen)
    broken = ""
    assert _kept(seen)


def test_a_loop_of_links_is_a_place_where_nothing_is(folder):
    (folder / "loop").symlink_to("loop")
    seen = _noted(folder / "loop/x")
    assert _kept(seen)
    (folder / "loop").unlink()
    (folder / "loop").mkdir()
    assert not seen.same()


@pytest.mark.parametrize("links", [1, 2])
def test_a_start_file_that_says_another_thing_while_it_is_checked_never_stands(
    world, monkeypatch, links
):
    """Behind a link, so that no folder of ``sys.path`` moves: harmless as it is read, and what
    it said before (and says after) by the time the check is done. Of two links, the one
    between leads elsewhere meanwhile."""
    root = world.root
    says, none, between = (root / "elsewhere" / n for n in ("says.txt", "none.txt", "between"))
    says.write_text(f"{_weak(world.tmp / 'theirs')}\n")
    none.write_text("")
    between.symlink_to(says)
    (root / "app/x.pth").symlink_to(says if links == 1 else between)
    since, places = install.python_start_files(), install._pth_places

    def lead(to):
        between.unlink()
        between.symlink_to(to)

    def other_meanwhile(folders):
        before = says.read_text()
        says.write_text("") if links == 1 else lead(none)
        try:
            return places(folders)
        finally:
            says.write_text(before) if links == 1 else lead(says)

    world.names["standard"] = [str(root / "app")]
    clean, ask = install.CleanCheck(), {"modules": (), "since": since}
    if links == 1:
        monkeypatch.setattr(install, "_CTIME_GRAIN_NS", 0)  # younger than the check: it moved
    with monkeypatch.context() as m:
        m.setattr(install, "_pth_places", other_meanwhile)
        install.refuse_foreign_python(clean=clean, **ask)
    with pytest.raises(install.RootRefusal, match="theirs"):
        install.refuse_foreign_python(clean=clean, **ask)


def test_a_link_led_elsewhere_only_while_it_was_judged_never_stands(folder, tmp_path):
    link = tmp_path / "link"
    link.symlink_to("d")
    seen = _noted(link)
    os.link(link, tmp_path / "other", follow_symlinks=False)  # its change time moves
    assert seen.same() and not _kept(seen)


def test_a_busy_folder_above_does_not_keep_a_check_from_standing(folder, tmp_path):
    seen = _noted(folder)
    (tmp_path / "new").write_text("")
    assert _kept(seen)


def test_a_check_stands_for_its_own_question_only(world):
    clean, since = install.CleanCheck(), install.python_start_files()
    for given in ({}, {"path": ["/x"]}, {"packages": ("other",)}, {"path": ["/x", "/y"]}):
        before = len(world.checks)
        for _ in range(2):
            install.refuse_foreign_python(since=since, clean=clean, modules=(), **given)
        assert len(world.checks) == before + 1
    grown = {"/x"}
    install.refuse_foreign_python(since=since, clean=clean, modules=(), path=grown)
    before = len(world.checks)
    grown.add("/y")
    install.refuse_foreign_python(since=since, clean=clean, modules=(), path=grown)
    assert len(world.checks) == before + 1
    for missing in ({"modules": ()}, {"since": since}, {"since": since, "modules": [os]}):
        with pytest.raises(TypeError, match="clean needs"):
            install.refuse_foreign_python(clean=clean, **missing)
