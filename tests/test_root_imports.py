"""What root's Python imports, beyond what this process has loaded (#167): the seven ways
round the check of #166 that its last review found, one test or more for each."""

import os
import site
import sys
from importlib.machinery import BuiltinImporter, FrozenImporter, PathFinder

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
        executable=str(python), prefix=str(folder), path=[str(p) for p in path], **kw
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
    monkeypatch.setattr(sys, "meta_path", [finder, *sys.meta_path])
    assert _found(tmp_path, packages=["no_such_package_167"], finders=None) == [
        "what the import finder _x_editable_loader.MesonpyMetaFinder finds"
    ]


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
