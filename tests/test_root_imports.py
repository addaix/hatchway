"""What root's Python imports, beyond what this process has loaded (#167): the seven ways
round the check of #166 that its last review found, one test or more for each."""

import json
import os
import site
import subprocess
import sys
from importlib.machinery import BuiltinImporter, FrozenImporter, PathFinder
from pathlib import Path

import pytest

from hatchway import install, mcp


@pytest.fixture(autouse=True)
def as_root_here(monkeypatch, tmp_path):
    """This user stands in for root, and the folders above the test's own are taken as root's."""
    monkeypatch.setattr(install, "ROOT_OWNERS", frozenset({0, os.getuid()}))
    monkeypatch.setattr(install.jobs, "effective_uid", lambda: 0)


def _weak(folder):
    """A folder any user may write (what another user's would be)."""
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o777)
    return folder


def _found(tmp_path, *, path=(), **kw):
    """What the check finds with an interpreter and a venv of the test's that pass it."""
    folder = tmp_path / "rootpy"
    folder.mkdir(exist_ok=True)
    python = folder / "python"
    python.write_bytes(b"\x7fELF")
    python.chmod(0o755)
    kw = {"modules": [], "packages": [], "user_site": "", "standard": [], "finders": [], **kw}
    return install.foreign_python_code(
        executable=str(python),
        prefix=str(folder),
        path=None if path is None else [str(p) for p in path],
        **kw,
    )


def _site(tmp_path, **files):
    folder = tmp_path / "site-packages"
    folder.mkdir(exist_ok=True)
    for name, text in files.items():
        (folder / f"{name}.pth").write_text(text)
    return folder


# ------------------------------------------------------------------ 1. .pth files


def test_a_missing_folder_a_pth_file_names_in_another_users_folder_is_named(tmp_path):
    weak = _weak(tmp_path / "theirs")
    ran = tmp_path / "ran"
    packages = _site(
        tmp_path,
        stale=f"# {weak}/comment\n\nimport os; open({str(ran)!r}, 'w')\n{weak / 'gone'}\n",
        fine=f"{tmp_path / 'mine-not-there'}\n",
    )
    assert _found(tmp_path, path=[packages], standard=[packages]) == [
        f"{weak / 'gone'} on sys.path"
    ]
    assert not ran.exists()  # an import line is never run


def test_a_folder_a_pth_file_names_is_walked_in_full(tmp_path):
    checkout = tmp_path / "checkout"
    (checkout / "pkg").mkdir(parents=True)
    planted = checkout / "pkg" / "x.py"
    planted.write_text("")
    planted.chmod(0o666)
    packages = _site(tmp_path, editable="../checkout\n")
    assert _found(tmp_path, standard=[packages]) == [f"{planted} (in {checkout}, on sys.path)"]


def test_the_user_sites_pth_files_are_read_too(tmp_path):
    weak = _weak(tmp_path / "theirs")
    packages = _site(tmp_path, stale=f"{weak / 'gone'}\n")
    found = _found(tmp_path, user_site=str(packages))
    assert found == [f"{weak / 'gone'} on sys.path"]


def test_pth_lines_are_read_as_site_reads_them(monkeypatch, tmp_path):
    """Every folder ``site`` adds is one the check reads, whatever the line looks like."""
    for name in ("plain", "with space", "été", "trail", "tabbed", "imports"):
        (tmp_path / name).mkdir()
    packages = _site(tmp_path)
    (packages / "a.pth").write_bytes(
        b"\xef\xbb\xbf../plain\r\n../with space  \n#../no\n\n"
        + "../été\n../trail\t\n../imports\n../missing\n".encode()
    )
    (packages / "b.pth").write_text(f"{tmp_path}/plain/../tabbed\nimport os\n")
    monkeypatch.setattr(sys, "path", [])
    site.addsitedir(str(packages), set())
    added = {p for p in sys.path if p != str(packages)}
    added.add(str(tmp_path / "plain"))  # some Pythons take the byte-order mark for its name
    assert len(added) == 6
    read = {str(p) for p in install._pth_places([packages])}
    assert read == added | {str(tmp_path / "missing")}


# ------------------------------------------------------------------ 2. venvs that share a bin


def test_two_venvs_that_share_a_bin_folder_are_not_one(monkeypatch, tmp_path):
    base = tmp_path / "python3"
    base.write_bytes(b"\x7fELF")
    x, y = tmp_path / "x", tmp_path / "y"
    (y / "bin").mkdir(parents=True)
    (y / "bin" / "python").symlink_to(base)
    x.mkdir()
    (x / "bin").symlink_to(y / "bin")
    for venv in (x, y):
        (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
    assert not install._same_venv(x / "bin" / "python", y / "bin" / "python")
    assert install._same_venv(y / "bin" / "python", y / "bin" / "python")
    link = tmp_path / "link"
    link.symlink_to(y)  # one venv by another path
    assert install._same_venv(link / "bin" / "python", y / "bin" / "python")
    (y / "bin" / "pyvenv.cfg").write_text("home = /usr/bin\n")  # one both read first
    assert not install._same_venv(x / "bin" / "python", y / "bin" / "python")
    (x / "pyvenv.cfg").rename(tmp_path / "x.cfg")
    (y / "pyvenv.cfg").rename(tmp_path / "y.cfg")  # that one alone
    assert not install._same_venv(x / "bin" / "python", y / "bin" / "python")
    (y / "bin" / "pyvenv.cfg").unlink()
    (tmp_path / "x.cfg").rename(x / "pyvenv.cfg")
    (tmp_path / "y.cfg").rename(y / "pyvenv.cfg")
    (y / "pyvenv.cfg").unlink()  # one of the two is no venv
    assert not install._same_venv(x / "bin" / "python", y / "bin" / "python")


# ------------------------------------------------------------------ 3. links to folders


@pytest.mark.parametrize("standard", [False, True])
def test_what_a_linked_folder_holds_is_checked(tmp_path, standard):
    """In a checkout and in site-packages alike: the target passes, a file in it does not."""
    top, target = tmp_path / "top", tmp_path / "target"
    top.mkdir()
    (target / "sub").mkdir(parents=True)
    (target / "sub" / "back").symlink_to(top)  # a cycle ends
    planted = target / "sub" / "x.py"
    planted.write_text("")
    planted.chmod(0o666)
    (top / "pkg").symlink_to(target)
    found = _found(tmp_path, path=[top], standard=[top] if standard else [])
    assert found == [f"{top / 'pkg' / 'sub' / 'x.py'} (in {top}, on sys.path)"]


# ------------------------------------------------------------------ 4. unknown finders


class _Asked:
    def find_spec(self, *args, **kw):
        pytest.fail("the finder was asked, which can run its code")


def test_an_import_finder_that_is_not_known_is_named_and_never_asked(monkeypatch, tmp_path):
    MesonpyMetaFinder = type(
        "MesonpyMetaFinder", (_Asked,), {"__module__": "_x_editable_loader"}
    )
    finder = MesonpyMetaFinder()
    monkeypatch.setattr(install, "_FINDERS_AT_START", (finder, *sys.meta_path[-3:]))
    assert _found(tmp_path, packages=["no_such_package_167"], finders=None) == [
        "what the import finder _x_editable_loader.MesonpyMetaFinder finds"
    ]


def test_a_finder_added_after_the_start_is_not_named(monkeypatch, tmp_path):
    """fastmcp's server loads a package that adds one to rename its own modules: named, it
    would stop every call of an MCP server that runs as root."""
    late = type("AliasFinder", (), {"__module__": "x", "find_spec": lambda *a, **k: None})()
    monkeypatch.setattr(sys, "meta_path", [late, *sys.meta_path])
    assert not any("AliasFinder" in f for f in _found(tmp_path, finders=None))


def test_the_finders_whose_targets_are_known_are_not_named():
    def finder(module, name):
        return type(name, (), {"__module__": module, "__qualname__": name})

    known = [
        BuiltinImporter,
        FrozenImporter,
        PathFinder,
        finder("__editable___hatchway_0_0_1_finder", "_EditableFinder"),
        finder("__editable___hatchway_0_0_1_finder", "_EditableNamespaceFinder"),
        finder("editables.redirector", "RedirectingFinder"),
        finder("_distutils_hack", "DistutilsMetaFinder")(),
        finder("pip._vendor.six", "_SixMetaPathImporter")(),
        finder("importlib_metadata", "MetadataPathFinder")(),
        finder("key_value", "_DeprecatedModuleFinder")(),
    ]
    assert install._unknown_finders(known) == []
    lookalike = finder("x_six", "_SixMetaPathImporter")
    assert install._unknown_finders([lookalike]) == ["x_six._SixMetaPathImporter"]


# ------------------------------------------------------------------ 5. a server that lives on


@pytest.fixture
def server(monkeypatch, tmp_path):
    """The MCP runner as root, over a site-packages folder of the test's, and what ran."""
    packages = _site(tmp_path)
    monkeypatch.setattr(install, "_site_folders", lambda user_site: [packages])
    monkeypatch.setattr(install, "foreign_python_code", lambda **k: [])
    ran = []
    monkeypatch.setattr(
        mcp, "_run_gate", lambda argv, **kw: ran.append(argv) or mcp.Result(0, "ran", "")
    )
    return packages, ran


def test_a_new_pth_file_after_the_server_started_is_refused(server):
    packages, ran = server
    run = mcp.local_runner(timeout=5)
    assert run("x").out == "ran"
    (packages / "theirs.pth").write_text("/home/u/checkout\n")
    refused = run("x")
    assert refused.status == 126 and "theirs.pth" in refused.err and len(ran) == 1
    (packages / "theirs.pth").unlink()
    assert run("x").out == "ran"


def test_an_editable_finder_re_pointed_after_the_server_started_is_refused(server):
    """The ``.pth`` line is the same; the map in the module it imports is not."""
    packages, ran = server
    (packages / "e.pth").write_text(
        "import __editable___p_finder; __editable___p_finder.install()\n"
    )
    finder = packages / "__editable___p_finder.py"
    finder.write_text("MAPPING = {'p': '/srv/p'}\n")
    run = mcp.local_runner(timeout=5)
    assert run("x").out == "ran"
    finder.write_text("MAPPING = {'p': '/home/u/p'}\n")
    refused = run("x")
    assert (
        refused.status == 126 and "__editable___p_finder.py" in refused.err and len(ran) == 1
    )


def test_a_slow_clean_check_stands_for_a_while_and_a_start_file_never_waits(
    server, monkeypatch
):
    packages, ran = server
    clock, theirs, checks = [100.0], [], []
    monkeypatch.setattr(mcp.time, "monotonic", lambda: clock[0])

    def check(**kw):
        checks.append(kw)
        clock[0] += 5  # seconds
        return list(theirs)

    monkeypatch.setattr(install, "foreign_python_code", check)
    run = mcp.local_runner(timeout=5)
    assert run("x").out == run("x").out == "ran" and len(checks) == 2  # building, first call
    (packages / "new.pth").write_text("/home/u/checkout\n")
    assert run("x").status == 126
    (packages / "new.pth").unlink()
    theirs.append("/home/u/site")
    clock[0] += 50
    assert run("x").status == run("x").status == 126  # a refusal never stands: asked again
    assert len(checks) == 4 and len(ran) == 2


def test_every_module_an_import_line_names_and_each_pyvenv_cfg_is_a_start_file(
    monkeypatch, tmp_path
):
    packages = _site(
        tmp_path,
        a="import sys; import late.finder\nimport os; from other import x\n",
        b="import os; __import__('third').go()\nimportant\n",
    )
    monkeypatch.setattr(sys, "executable", str(tmp_path / "bin" / "python"))
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    files = install.python_start_files([packages])
    for wanted in ("late/finder.py", "other.py", "third.py", "a.pth", "b.pth"):
        assert str(packages / wanted) in files
    assert str(packages / "ant.py") not in files
    assert {str(tmp_path / "pyvenv.cfg"), str(tmp_path / "bin" / "pyvenv.cfg")} <= set(files)


# ------------------------------------------------------------------ the home of a venv


def _config(tmp_path, home):
    (tmp_path / "rootpy").mkdir(exist_ok=True)
    (tmp_path / "rootpy" / "pyvenv.cfg").write_text(f"x = 1\nHome = {home}\nhome = /no\n")


def test_a_home_in_another_users_folder_is_named_there_or_not(tmp_path):
    """Python looks for its own library from there up, and takes what it finds."""
    weak = _weak(tmp_path / "theirs")
    _config(tmp_path, weak / "py" / "bin")
    found = _found(tmp_path)
    assert any(f.startswith(f"{weak / 'py' / 'bin'} (from the home of ") for f in found)
    assert any(f.startswith(f"{weak / 'py' / 'lib'}") for f in found)
    _config(tmp_path, "relative/bin")
    assert any(f.startswith("relative/bin (from the home of ") for f in _found(tmp_path))


def test_a_home_whose_library_is_found_is_looked_at_no_further_up(tmp_path):
    outer = _weak(tmp_path / "sticky")
    outer.chmod(0o1777)  # like /tmp: anyone may add to it, nobody may swap what is there
    base = outer / "base"
    library = base / "lib" / f"python{sys.version_info[0]}.{sys.version_info[1]}"
    (library / "lib-dynload").mkdir(parents=True)
    (base / "bin").mkdir()
    _config(tmp_path, base / "bin")
    assert _found(tmp_path)  # no os.py yet: the search goes on into the folder above
    (library / "os.py").write_text("")
    assert _found(tmp_path) == []


# ------------------------------------------------------------------ what an editable maps to


def _finder(**maps):
    module = type(sys)("__editable___p_finder")
    vars(module).update(maps)
    return module


@pytest.mark.parametrize("maps", ["MAPPING", "NAMESPACES"])
def test_a_single_module_mapped_without_its_suffix_is_checked(tmp_path, maps):
    planted = tmp_path / "src" / "onemod.py"
    planted.parent.mkdir()
    planted.write_text("")
    target = str(tmp_path / "src" / "onemod")
    module = _finder(**{maps: {"onemod": [target] if maps == "NAMESPACES" else target}})
    assert _found(tmp_path, modules=[module]) == []
    planted.chmod(0o666)
    assert _found(tmp_path, modules=[module]) == [f"{planted} (imported from it)"]


def test_a_package_an_editables_redirection_names_is_walked(tmp_path):
    package = tmp_path / "src" / "pkg"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    redirector = type(sys)("editables.redirector")
    redirector.RedirectingFinder = type(
        "RedirectingFinder", (), {"_redirections": {"pkg": str(package / "__init__.py")}}
    )
    assert _found(tmp_path, modules=[redirector]) == []
    _weak(package / "sub")
    assert _found(tmp_path, modules=[redirector]) == [
        f"{package / 'sub'} (imported from {package})"
    ]


# ------------------------------------------------------------------ what is no way in


def test_a_dangling_link_only_root_can_fill_is_not_named(tmp_path):
    checkout, weak = tmp_path / "checkout", _weak(tmp_path / "theirs")
    checkout.mkdir()
    (checkout / "notes").symlink_to(tmp_path / "gone")
    assert _found(tmp_path, path=[checkout]) == []
    (checkout / "open").symlink_to(weak / "gone")
    assert _found(tmp_path, path=[checkout]) == [
        f"{checkout / 'open'} (in {checkout}, on sys.path)"
    ]


def test_what_cannot_be_imported_from_a_folder_is_not_named(tmp_path):
    """A checkout's ``.git`` and ``.venv`` (uv's lock there is 0666), and the other programs of
    the ``bin`` that a script's own folder is, stop nothing; whatever Python reads does."""
    top = tmp_path / "bin"
    _weak(top / ".git" / "objects")
    for name in ("other-tool", "README.md"):
        (top / name).write_text("")
        (top / name).chmod(0o666)
    assert _found(tmp_path, path=[top]) == []
    read = ["x.py", "x.pyc", "x.pth"]
    for name in read:
        (top / name).write_text("")
        (top / name).chmod(0o666)
    for name in ("email", "p-1.dist-info", "p.egg-info"):
        _weak(top / name)
        read.append(name)
    assert sorted(_found(tmp_path, path=[top])) == sorted(
        f"{top / name} (in {top}, on sys.path)" for name in read
    )


# ------------------------------------------------------------------ the check as it is called

IN_A_VENV = """
import json, os, sys
from hatchway import install
install.ROOT_OWNERS = frozenset({0, os.getuid()})
print(json.dumps(install.foreign_python_code(packages=[])))
"""


def test_a_real_venv_is_read_with_nothing_given(tmp_path):
    """No argument stands in for the interpreter's own folders: what the gate runs."""
    venv = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    python = venv / "bin" / "python"
    repo = str(Path(install.__file__).parents[1])
    folder = next((venv / "lib").glob("python*")) / "site-packages"

    def found():
        env = {**os.environ, "PYTHONPATH": repo, "HOME": str(tmp_path)}
        run = subprocess.run(
            [str(python), "-c", IN_A_VENV], env=env, capture_output=True, text=True, check=True
        )
        return {f for f in json.loads(run.stdout) if str(tmp_path) in f}

    clean = found()
    weak = _weak(tmp_path / "theirs")
    checkout = tmp_path / "checkout"
    _weak(checkout / "pkg" / "deep")
    (folder / "x.pth").write_text(f"{weak / 'gone'}\n{checkout}\n")
    assert found() - clean == {
        f"{weak / 'gone'} on sys.path",
        f"{checkout / 'pkg' / 'deep'} (in {checkout}, on sys.path)",
    }
    (folder / "x.pth").unlink()
    folder.rename(tmp_path / "aside")
    folder.parent.chmod(0o777)  # who makes site-packages first runs code in root's Python
    assert f"{folder} on sys.path" in found()


# ------------------------------------------------------------------ 6. PYTHONPATH in a child


def test_as_root_another_python_is_started_without_the_python_variables(monkeypatch, server):
    _, ran = server
    mcp.local_runner(timeout=5)("x")
    assert ran[0][:5] == [sys.executable, "-E", "-P", "-m", "hatchway"]
    seen = []
    monkeypatch.setattr(install, "refuse_whenthen_as_root", lambda: None)
    monkeypatch.setattr(install, "whenthen_env", dict)
    done = install.subprocess.CompletedProcess([], 0, "{}", "")
    monkeypatch.setattr(install.subprocess, "run", lambda argv, **k: seen.append(argv) or done)
    install.whenthen_available()
    install._whenthen("list")
    assert [a[1:5] for a in seen] == [["-E", "-P", "-m", "whenthen"]] * 2
    assert install.python_command(euid=lambda: 1000) == [sys.executable, "-P"]
