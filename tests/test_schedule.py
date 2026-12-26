"""The snapshot schedule: handed to whenthen when it is there, launchd/systemd otherwise."""

import json
import os
import sys
from pathlib import Path

import pytest

from hatchway import install, jobs


@pytest.fixture(autouse=True)
def _a_plain_user(monkeypatch):
    """These tests run under a temporary HOME: as a plain user, whoever runs the suite."""
    monkeypatch.setattr(jobs, "effective_uid", lambda: 1000)


class FakeWhenthen:
    def __init__(self, fail_add=False):
        self.calls, self.fail_add = [], fail_add

    def __call__(self, *args):
        self.calls.append(args)
        if args[0] == "add":
            if self.fail_add and "--dry-run" not in args:
                return 1, "boom"
            return 0, {"echo": "hatchway-snapshot: runs x every 5m"}
        if args[0] == "show":
            return 0, {"state": "active", "when": "every 5m", "next": "soon", "last": "ok"}
        return 0, {}


def _setup(monkeypatch, tmp_path, *, whenthen=True, fail_add=False):
    fake = FakeWhenthen(fail_add)
    monkeypatch.setattr(install, "_whenthen", fake)
    monkeypatch.setattr(install, "whenthen_available", lambda **k: whenthen)
    stopped = []
    monkeypatch.setattr(install, "_stop_os_timer", lambda: stopped.append(1) or ["/old.plist"])
    monkeypatch.setattr(install, "_os_timer_present", lambda: False)
    return fake, stopped


def test_with_whenthen_registers_one_job_and_stops_the_old_timer(monkeypatch, tmp_path):
    fake, stopped = _setup(monkeypatch, tmp_path)
    res = install.install_schedule(every=300, quote="q", source="s")
    assert res["scheduler"] == "whenthen" and res["job"] == "hatchway-snapshot"
    adds = [c for c in fake.calls if c[0] == "add" and "--dry-run" not in c]
    assert len(adds) == 1
    assert adds[0][adds[0].index("--every") + 1] == "5m"
    assert stopped == [1]
    assert any(c[0] == "run" for c in fake.calls)


def test_without_whenthen_it_writes_the_units(monkeypatch, tmp_path):
    fake, _ = _setup(monkeypatch, tmp_path, whenthen=False)
    res = install.install_schedule(every=300, dry_run=True)
    assert res["dry_run"] and "scheduler" not in res and not fake.calls


def test_a_failed_add_puts_the_old_timer_back(monkeypatch, tmp_path):
    _fake, _ = _setup(monkeypatch, tmp_path, fail_add=True)
    restored = []
    real = install.install_schedule
    monkeypatch.setattr(
        install,
        "install_schedule",
        lambda **k: restored.append(k) if k.get("use_whenthen") is False else real(**k),
    )
    res = install.schedule_via_whenthen(every=300)
    assert res["restored"] and restored


def test_status_reads_the_job(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    st = install.schedule_status()
    assert st["scheduler"] == "whenthen" and st["state"] == "active"


def test_the_vocabulary_entry_is_valid():
    d = json.loads(install.INTENT_FILE.read_text())
    assert d["key"] == "hatchway-snapshot" and "{python}" in d["command"]


def _as_root_in_another_home(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "effective_uid", lambda: 0)
    monkeypatch.setenv("HOME", str(tmp_path))
    ran = []
    monkeypatch.setattr(install.subprocess, "run", lambda *a, **k: ran.append(a) or None)
    return ran


def test_as_root_every_whenthen_call_is_refused_before_it_runs(monkeypatch, tmp_path):
    """Review of #128: `-m` runs a module from the working folder; the store is under HOME."""
    ran = _as_root_in_another_home(monkeypatch, tmp_path)
    for call in (install.whenthen_available, lambda: install._whenthen("show", "x")):
        with pytest.raises(ValueError, match="not root's home"):
            call()
    for every in (30, 300):  # under a minute too: whenthen's intent-add wrote first
        with pytest.raises(ValueError, match="not root's home"):
            install.install_schedule(every=every, use_whenthen=True, dry_run=True)
    assert ran == []


def test_as_root_schedule_status_reports_the_refusal_and_runs_nothing(monkeypatch, tmp_path):
    ran = _as_root_in_another_home(monkeypatch, tmp_path)
    monkeypatch.setattr(install, "_os_timer_present", lambda: False)
    status = install.schedule_status()
    assert status["scheduler"] is None and "not root's home" in status["refused"]
    assert ran == []


def test_as_root_a_whenthen_data_dir_is_refused(monkeypatch, tmp_path):
    import pwd

    monkeypatch.setattr(jobs, "effective_uid", lambda: 0)
    monkeypatch.setenv("HOME", pwd.getpwuid(0).pw_dir)
    monkeypatch.setenv("WHENTHEN_DATA_DIR", str(tmp_path))
    with pytest.raises(ValueError, match="WHENTHEN_DATA_DIR"):
        install.refuse_whenthen_as_root()


def test_every_python_m_hatchway_starts_runs_with_safe_path(monkeypatch):
    """`-P`: a module in the working folder never shadows whenthen or the gate."""
    seen = []
    monkeypatch.setattr(
        install.subprocess,
        "run",
        lambda argv, **k: (
            seen.append(argv) or install.subprocess.CompletedProcess(argv, 0, "{}", "")
        ),
    )
    install.whenthen_available()
    install._whenthen("show", "x")
    assert [a[1:4] for a in seen] == [["-P", "-m", "whenthen"]] * 2


# hatchway#133: as root under another user's environment


def test_as_root_whenthen_runs_with_roots_own_minimal_environment(monkeypatch):
    """Abuse: under `su` without `-`, the caller's PATH, XDG_* and PYTHONPATH would reach
    whenthen (its clock folder, and the PATH it saves into the job root runs)."""
    import pwd

    root_home = pwd.getpwuid(0).pw_dir
    monkeypatch.setattr(jobs, "effective_uid", lambda: 0)
    monkeypatch.setenv("HOME", root_home)
    monkeypatch.setenv("PATH", "/home/someone/bin:/usr/bin")
    monkeypatch.setenv("XDG_CONFIG_HOME", "/home/someone/.config")
    monkeypatch.setenv("PYTHONPATH", "/home/someone/lib")
    # the Python that runs the tests is not root's: whether it may run is another test's
    monkeypatch.setattr(install, "refuse_foreign_python", lambda **k: None)
    envs = []
    monkeypatch.setattr(
        install.subprocess,
        "run",
        lambda argv, **k: (
            envs.append(k.get("env")) or install.subprocess.CompletedProcess(argv, 0, "{}", "")
        ),
    )
    install.whenthen_available()
    install._whenthen("show", "x")
    for env in envs:
        assert env["HOME"] == root_home and "/home/someone" not in env["PATH"]
        assert not {k for k in env if k.startswith(("XDG_", "WHENTHEN_", "PYTHON"))} - {
            "XDG_RUNTIME_DIR"
        }
        assert env.get("XDG_RUNTIME_DIR", install.ROOT_RUNTIME_DIR) == install.ROOT_RUNTIME_DIR
        # each folder only root can change (#154: a CI runner's /usr/local/bin is not, and
        # as a plain user root's own ~/.local/bin cannot even be looked into)
        mine = str(Path(root_home) / ".local" / "bin")
        want = [f for f in (mine, *install.ROOT_PATH) if install.root_only_folder(f)]
        assert env["PATH"].split(":") == want


def test_as_a_plain_user_whenthen_keeps_the_callers_environment():
    assert install.whenthen_env() is None


def test_a_dry_run_writes_no_intent(monkeypatch, tmp_path):
    fake, _ = _setup(monkeypatch, tmp_path)
    res = install.schedule_via_whenthen(every=300, dry_run=True)
    assert res["dry_run"] and "intent" in res
    assert [c[0] for c in fake.calls] == ["intents"]  # read only: no intent-add, no add


def test_a_dry_run_with_the_intent_known_checks_the_job_and_writes_nothing(
    monkeypatch, tmp_path
):
    fake, _ = _setup(monkeypatch, tmp_path)
    real = fake.__call__

    def with_intent(*args):
        if args[0] == "intents":
            fake.calls.append(args)
            return 0, [{"key": install.WHENTHEN_INTENT}]
        return real(*args)

    monkeypatch.setattr(install, "_whenthen", with_intent)
    res = install.schedule_via_whenthen(every=300, dry_run=True)
    assert res["echo"] and [c[0] for c in fake.calls] == ["intents", "add"]
    assert "--dry-run" in fake.calls[1]


def test_as_root_in_another_home_setup_writes_and_runs_nothing(monkeypatch, tmp_path):
    """Abuse: `sudo` without `-H`; setup kept that user's config (its `path` first on
    PATH), wrote their authorized_keys and ran the profile's commands as root."""
    ran = _as_root_in_another_home(monkeypatch, tmp_path)
    touched = []
    monkeypatch.setattr(install, "write_config", lambda **k: touched.append("config"))
    with pytest.raises(ValueError, match="not root's home"):
        install.setup("ssh-ed25519 AAAA x", agent="muse")
    assert ran == [] and touched == [] and not list(tmp_path.iterdir())


@pytest.fixture
def whole_env():
    """root_environment clears os.environ: put every variable back after the test."""
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


def _as_root_with_root_home(monkeypatch, tmp_path):
    """Root, in root's home: a temporary one (never the real root's config, which a CI
    runner cannot read and a test must not)."""
    import pwd

    root_home = tmp_path / "root-home"
    root_home.mkdir(exist_ok=True)
    real = pwd.getpwuid

    def getpwuid(uid):
        if uid != 0:
            return real(uid)
        return type("pw", (), {"pw_dir": str(root_home), "pw_name": "root"})()

    monkeypatch.setattr(pwd, "getpwuid", getpwuid)
    monkeypatch.setattr(jobs, "effective_uid", lambda: 0)
    monkeypatch.setenv("HOME", str(root_home))
    for var in [v for v in os.environ if v.startswith("PYTHON")]:  # a test runner's own
        monkeypatch.delenv(var)
    # the files this test made stand for root's: they are its own user's
    monkeypatch.setattr(install, "ROOT_OWNERS", frozenset({0, os.geteuid()}))
    return str(root_home)


@pytest.mark.parametrize(
    "var",
    [
        "HATCHWAY_CONFIG_DIR",
        "HATCHWAY_DATA_DIR",
        "HATCHWAY_SOME_NEW_DIR",
        "WHENTHEN_DATA_DIR",
        "WHENTHEN_HOME",
        "PYTHONPATH",
        "PYTHONUSERBASE",
        "PYTHONHOME",
        # #146: any other interpreter variable that can bring code in
        "PYTHONPYCACHEPREFIX",
        "PYTHONWARNINGS",
        "PYTHONBREAKPOINT",
        "PYTHONSOMETHINGNEW",
    ],
)
def test_as_root_a_hatchway_or_whenthen_variable_is_refused(
    monkeypatch, tmp_path, whole_env, var
):
    _as_root_with_root_home(monkeypatch, tmp_path)
    monkeypatch.setenv(var, str(tmp_path))
    touched = []
    monkeypatch.setattr(install, "write_config", lambda **k: touched.append("config"))
    with pytest.raises(ValueError, match=var):
        install.setup("ssh-ed25519 AAAA x", agent="muse")
    assert touched == []


def test_as_root_a_home_that_links_to_roots_is_refused(monkeypatch, tmp_path, whole_env):
    """Abuse: a user's link to root's home passes a resolved check, and can be re-pointed
    after it; only root's home exactly as written is accepted."""
    root_home = _as_root_with_root_home(monkeypatch, tmp_path)
    link = tmp_path / "h"
    link.symlink_to(root_home)
    monkeypatch.setenv("HOME", str(link))
    with pytest.raises(ValueError, match="not root's home"):
        install.root_environment()


def test_as_root_under_su_the_callers_path_xdg_and_claude_dir_are_dropped(
    monkeypatch, tmp_path, whole_env
):
    """Abuse: `su` without `-` keeps root's HOME but the user's PATH (written into the
    config's `path`, first on every gate command's PATH), XDG_* (git's config, run by gh)
    and CLAUDE_CONFIG_DIR (where skills are linked)."""
    root_home = _as_root_with_root_home(monkeypatch, tmp_path)
    monkeypatch.setenv("PATH", f"{tmp_path}/user/bin:/usr/bin")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / ".claude"))
    seen = {}

    def write_config(**k):
        seen.update(os.environ)
        raise RuntimeError("stop here")

    monkeypatch.setattr(install, "write_config", write_config)
    with pytest.raises(RuntimeError, match="stop here"):
        install.setup("ssh-ed25519 AAAA x", agent="muse")
    assert seen["HOME"] == root_home and str(tmp_path / "user") not in seen["PATH"]
    assert {"XDG_CONFIG_HOME", "CLAUDE_CONFIG_DIR"}.isdisjoint(seen)
    assert seen["PATH"].split(os.pathsep)[0] == str(Path(sys.executable).parent)


def test_as_root_the_cli_refuses_another_users_home_before_anything(
    monkeypatch, tmp_path, whole_env, capsys
):
    from hatchway.__main__ import main

    monkeypatch.setattr(jobs, "effective_uid", lambda: 0)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert main(["snapshot"]) == 2
    assert "not root's home" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_as_root_the_cli_runs_in_roots_environment(monkeypatch, tmp_path, whole_env):
    from hatchway import __main__ as cli

    _as_root_with_root_home(monkeypatch, tmp_path)
    monkeypatch.setenv("PATH", f"{tmp_path}/user/bin:/usr/bin")
    seen = {}
    monkeypatch.setattr(cli, "_command", lambda *a: seen.update(os.environ) or 0)
    assert cli.main(["snapshot"]) == 0
    assert str(tmp_path / "user") not in seen["PATH"]


def test_the_gate_and_check_keep_their_environment(monkeypatch, tmp_path, whole_env):
    """The gate's environment comes from sshd: never replaced, even as root."""
    from hatchway import __main__ as cli

    monkeypatch.setattr(jobs, "effective_uid", lambda: 0)
    monkeypatch.setenv("HOME", str(tmp_path))
    seen = {}
    monkeypatch.setattr(cli, "_command", lambda *a: seen.update(os.environ) or 0)
    assert cli.main(["check", "x"]) == 0 and seen["HOME"] == str(tmp_path)


def test_as_a_plain_user_the_environment_is_left_alone(monkeypatch, tmp_path, whole_env):
    monkeypatch.setattr(jobs, "effective_uid", lambda: 1000)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    install.root_environment()
    assert os.environ["CLAUDE_CONFIG_DIR"] == str(tmp_path)


def test_root_env_names_roots_runtime_folder_only_when_it_exists(monkeypatch, tmp_path):
    monkeypatch.setattr(install, "ROOT_RUNTIME_DIR", str(tmp_path))
    assert install.root_env()["XDG_RUNTIME_DIR"] == str(tmp_path)
    monkeypatch.setattr(install, "ROOT_RUNTIME_DIR", str(tmp_path / "missing"))
    assert "XDG_RUNTIME_DIR" not in install.root_env()


def test_a_dry_run_says_when_the_stored_intent_differs(monkeypatch, tmp_path):
    fake, _ = _setup(monkeypatch, tmp_path)
    real = fake.__call__

    def with_old_intent(*args):
        if args[0] == "intents":
            return 0, [{"key": install.WHENTHEN_INTENT, "command": ["old"]}]
        return real(*args)

    monkeypatch.setattr(install, "_whenthen", with_old_intent)
    res = install.schedule_via_whenthen(every=300, dry_run=True)
    assert "differs" in res["intent"]


def test_a_stored_intent_is_stale_in_more_than_its_command():
    """#146: another folder, parameters, phrases or description read as current before."""
    bundled = json.loads(install.INTENT_FILE.read_text())
    listed = {
        "key": bundled["key"],
        "command": "'{python}' -m hatchway snapshot",
        "phrases": bundled["phrases"],
        "description": bundled["description"],
        "params": {},
        "contributed_by": "hatchway",
    }
    assert not install._intent_differs(listed, bundled)
    for change in (
        {"params": {"days": "required"}},
        {"phrases": ["something else"]},
        {"description": "another"},
        {"cwd": "/somewhere"},
        {"command": "{python} -m hatchway other"},
    ):
        assert install._intent_differs({**listed, **change}, bundled), change


def test_as_root_whenthens_task_variables_pass_and_are_kept(monkeypatch, tmp_path, whole_env):
    """Round 2 of #133: whenthen runs every task with WHENTHEN_FIRE, _JOB and _OCCURRENCE
    set; refusing them refused root's scheduled snapshot on every run."""
    _as_root_with_root_home(monkeypatch, tmp_path)
    task = {
        "WHENTHEN_FIRE": "1",
        "WHENTHEN_JOB": "hatchway-snapshot",
        "WHENTHEN_OCCURRENCE": "x",
    }
    for k, v in task.items():
        monkeypatch.setenv(k, v)
    install.root_environment()
    assert {k: os.environ.get(k) for k in task} == task
    assert {k: v for k, v in install.whenthen_env().items() if k in task} == task


@pytest.mark.parametrize(
    "var", ["HATCHWAY_TZ", "HATCHWAY_OAUTH_CLIENT_ID", "HATCHWAY_OAUTH_CLIENT_SECRET"]
)
def test_as_root_a_variable_that_moves_no_folder_is_kept(
    monkeypatch, tmp_path, whole_env, var
):
    _as_root_with_root_home(monkeypatch, tmp_path)
    monkeypatch.setenv(var, "value")
    install.root_environment()
    assert os.environ[var] == "value"


def _agent_socket(folder):
    """A listening unix socket in ``folder``, which must be short: a socket's path is."""
    import socket

    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / "agent.1"
    sock = socket.socket(socket.AF_UNIX)
    sock.bind(str(path))
    return sock, path


@pytest.fixture
def short_tmp():
    """A folder with a short path (a unix socket's path is limited to about 100 bytes)."""
    import shutil
    import tempfile

    folder = Path(tempfile.mkdtemp(prefix="hw", dir="/tmp")).resolve()
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="unix sockets and modes")
def test_as_root_roots_own_ssh_agent_is_kept_and_anothers_is_dropped(
    monkeypatch, tmp_path, whole_env, short_tmp
):
    """#146: with `AddKeysToAgent`, root's ssh adds root's key to the agent it finds: only
    an agent whose socket and folder are root's, the folder no one else's to write."""
    _as_root_with_root_home(monkeypatch, tmp_path)
    sock, path = _agent_socket(short_tmp / "ssh-own")
    try:
        monkeypatch.setenv("SSH_AUTH_SOCK", str(path))
        install.root_environment()
        assert os.environ["SSH_AUTH_SOCK"] == str(path)
        # the same socket, owned by another user
        monkeypatch.setattr(install, "ROOT_OWNERS", frozenset({0}) - {os.geteuid()})
        monkeypatch.setenv("SSH_AUTH_SOCK", str(path))
        install.root_environment()
        assert "SSH_AUTH_SOCK" not in os.environ
        monkeypatch.setattr(install, "ROOT_OWNERS", frozenset({0, os.geteuid()}))
        # a folder others can write: the socket could be swapped
        path.parent.chmod(0o777)
        monkeypatch.setenv("SSH_AUTH_SOCK", str(path))
        install.root_environment()
        assert "SSH_AUTH_SOCK" not in os.environ
        # not a socket, or a link to one
        path.parent.chmod(0o700)
        link = path.parent / "link"
        link.symlink_to(path)
        for given in (str(short_tmp), str(link), "value", "ssh-own/agent.1"):
            monkeypatch.setenv("SSH_AUTH_SOCK", given)
            monkeypatch.chdir(short_tmp)  # a relative path: read against any folder
            install.root_environment()
            assert "SSH_AUTH_SOCK" not in os.environ
    finally:
        sock.close()


@pytest.mark.skipif(sys.platform == "win32", reason="unix sockets and links")
def test_as_root_an_agent_reached_through_a_link_is_kept_by_its_real_path(
    monkeypatch, tmp_path, whole_env, short_tmp
):
    """#146 review: a link on the way, in a folder another user can write, could be
    re-pointed at their own agent once checked; the real path is what is kept."""
    _as_root_with_root_home(monkeypatch, tmp_path)
    inner = short_tmp / "in"
    inner.mkdir(mode=0o755)
    sock, path = _agent_socket(inner / "ssh-x")
    shared = short_tmp / "sh"
    shared.mkdir()
    shared.chmod(0o777)
    (shared / "l").symlink_to(inner)
    try:
        monkeypatch.setenv("SSH_AUTH_SOCK", str(shared / "l" / "ssh-x" / "agent.1"))
        install.root_environment()
        assert os.environ["SSH_AUTH_SOCK"] == str(path)
        (shared / "l").unlink()  # re-pointed afterwards: the kept path does not move
        (shared / "l").symlink_to(shared)
        assert os.environ["SSH_AUTH_SOCK"] == str(path)
    finally:
        sock.close()


@pytest.mark.skipif(sys.platform == "win32", reason="modes")
def test_as_root_an_interpreter_folder_others_can_write_is_not_on_path(
    monkeypatch, tmp_path, whole_env
):
    """#146: the interpreter's folder leads root's PATH only when no one else can put a
    command there, nor in a folder above it."""
    _as_root_with_root_home(monkeypatch, tmp_path)
    shared = tmp_path / "shared"
    (shared / "bin").mkdir(parents=True)
    (shared / "bin").chmod(0o777)
    monkeypatch.setattr(install.sys, "executable", str(shared / "bin" / "python"))
    assert str(shared / "bin") not in install.root_env(with_python=True)["PATH"]
    (shared / "bin").chmod(0o755)
    shared.chmod(0o777)  # above it: the folder itself could be swapped
    assert str(shared / "bin") not in install.root_env(with_python=True)["PATH"]
    shared.chmod(0o755)
    first = install.root_env(with_python=True)["PATH"].split(os.pathsep)[0]
    assert first == str((shared / "bin").resolve())


def test_as_root_any_other_hatchway_variable_is_dropped_not_refused(
    monkeypatch, tmp_path, whole_env
):
    _as_root_with_root_home(monkeypatch, tmp_path)
    monkeypatch.setenv("HATCHWAY_EXPECT", "x")
    monkeypatch.setenv("PYTHONUNBUFFERED", "1")
    install.root_environment()
    assert "HATCHWAY_EXPECT" not in os.environ and "PYTHONUNBUFFERED" not in os.environ


def test_whenthen_env_never_carries_the_connectors_secret(monkeypatch):
    monkeypatch.setattr(jobs, "effective_uid", lambda: 0)
    monkeypatch.setenv("HATCHWAY_OAUTH_CLIENT_SECRET", "s")
    assert "HATCHWAY_OAUTH_CLIENT_SECRET" not in install.whenthen_env()


def test_a_dry_run_after_a_real_one_does_not_say_the_intent_differs(monkeypatch, tmp_path):
    """whenthen stores ``shlex.join(argv)``: the same command, quoted otherwise."""
    import shlex

    fake, _ = _setup(monkeypatch, tmp_path)
    real = fake.__call__
    bundled = json.loads(install.INTENT_FILE.read_text())["command"]

    def with_stored(*args):
        if args[0] == "intents":
            stored = shlex.join(shlex.split(bundled))
            return 0, [{"key": install.WHENTHEN_INTENT, "command": stored}]
        return real(*args)

    monkeypatch.setattr(install, "_whenthen", with_stored)
    res = install.schedule_via_whenthen(every=300, dry_run=True)
    assert "intent" not in res


# ------------------------------------------------------------------ #154: what root runs


def _owned_by_me(monkeypatch):
    """The files a test makes stand for root's: they are its own user's."""
    monkeypatch.setattr(install, "ROOT_OWNERS", frozenset({0, os.geteuid()}))


def _python(tmp_path):
    """A stand-in interpreter the shebang names (never run): CI's own may sit in folders
    a test cannot vouch for."""
    folder = tmp_path / "py"
    folder.mkdir(exist_ok=True)
    python = folder / "python"
    python.write_text("")
    python.chmod(0o755)
    return str(python)


def _script(folder, interpreter):
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "hatchway"
    script.write_text(f"#!{interpreter}\nprint('gate')\n")
    script.chmod(0o755)
    return script


def _hatchway_bin_as_root(monkeypatch, bin_dir):
    # these check the script; whether it runs this Python, and what that imports, have their
    # own tests (#162): here the stand-in interpreter is taken for this one
    monkeypatch.setattr(install, "_same_venv", lambda a, b: True)
    monkeypatch.setattr(install, "refuse_foreign_python", lambda **k: None)
    monkeypatch.setattr(install.sys, "executable", str(bin_dir / "python"))
    monkeypatch.setattr(install.shutil, "which", lambda name: None)
    return install.hatchway_bin(euid=lambda: 0)


def test_as_root_the_forced_command_is_a_script_only_root_can_change(monkeypatch, tmp_path):
    _owned_by_me(monkeypatch)
    bin_dir = tmp_path / "venv" / "bin"
    script = _script(bin_dir, _python(tmp_path))
    assert _hatchway_bin_as_root(monkeypatch, bin_dir) == str(script.resolve())


@pytest.mark.parametrize("weak", ["folder", "script", "interpreter", "relative-interpreter"])
def test_as_root_a_script_another_user_can_change_is_refused(monkeypatch, tmp_path, weak):
    """Abuse: the interpreter's folder is where the forced command points; for root's own
    keys, root would run a script another user can rewrite (#154 row 1)."""
    _owned_by_me(monkeypatch)
    bin_dir = tmp_path / "venv" / "bin"
    interpreter = _python(tmp_path)
    if weak == "interpreter":  # the script's own interpreter is in a folder others write
        other = tmp_path / "other"
        other.mkdir()
        (other / "python").symlink_to(_python(tmp_path))
        other.chmod(0o777)
        interpreter = str(other / "python")
    if weak == "relative-interpreter":
        interpreter = "python"
    script = _script(bin_dir, interpreter)
    if weak == "folder":
        bin_dir.chmod(0o777)
    if weak == "script":
        script.chmod(0o777)
    with pytest.raises(ValueError, match="no other user can change"):
        _hatchway_bin_as_root(monkeypatch, bin_dir)
    # as the user it is, the script is theirs to run
    monkeypatch.setattr(install.sys, "executable", str(bin_dir / "python"))
    assert install.hatchway_bin(euid=lambda: 1000) == str(script)


def test_as_root_a_weak_script_beside_the_interpreter_falls_back_to_roots_own(
    monkeypatch, tmp_path
):
    _owned_by_me(monkeypatch)
    weak = tmp_path / "venv" / "bin"
    _script(weak, _python(tmp_path))
    weak.chmod(0o777)
    good = _script(tmp_path / "root-bin", _python(tmp_path))
    monkeypatch.setattr(install, "_same_venv", lambda a, b: True)  # as _hatchway_bin_as_root
    monkeypatch.setattr(install, "refuse_foreign_python", lambda **k: None)
    monkeypatch.setattr(install.sys, "executable", str(weak / "python"))
    monkeypatch.setattr(install.shutil, "which", lambda name: str(good))
    assert install.hatchway_bin(euid=lambda: 0) == str(good.resolve())


def test_a_folder_only_root_can_change_as_written(monkeypatch, tmp_path):
    _owned_by_me(monkeypatch)
    mine = tmp_path / "mine"
    mine.mkdir()
    open_ = tmp_path / "open"
    open_.mkdir()
    open_.chmod(0o777)
    link_in_open = open_ / "link"
    link_in_open.symlink_to(mine)
    assert install.root_only_folder(mine)
    assert install.root_only_folder(mine / "not-yet" / "bin")  # only root can make it
    assert not install.root_only_folder(open_)
    assert not install.root_only_folder(open_ / "not-yet")  # anyone can make it
    assert not install.root_only_folder(link_in_open)  # the link can be re-pointed
    assert not install.root_only_folder("relative/bin")
    dangling = mine / "dangling"
    dangling.symlink_to(open_ / "later")
    assert not install.root_only_folder(dangling)


def test_as_root_path_keeps_only_folders_root_alone_can_write(monkeypatch, tmp_path):
    """#154 row 2: /usr/local/bin is Homebrew's admin user's on an Intel Mac."""
    _owned_by_me(monkeypatch)
    root_home = _as_root_with_root_home(monkeypatch, tmp_path)
    good, weak = tmp_path / "sbin", tmp_path / "brew-bin"
    good.mkdir()
    weak.mkdir()
    weak.chmod(0o777)
    monkeypatch.setattr(install, "ROOT_PATH", (str(weak), str(good)))
    assert install.root_env()["PATH"].split(os.pathsep) == [
        str(Path(root_home) / ".local" / "bin"),
        str(good),
    ]


@pytest.mark.parametrize(
    "var, refused",
    [
        ("__PYVENV_LAUNCHER__", True),  # #154 row 3: a framework build's sys.executable
        ("PYTHONOPTIMIZE", True),
        ("PYTHONINSPECT", True),
        ("PYTHONPERFSUPPORT", True),
        ("PYTHON_KEYRING_BACKEND", True),
        ("PYTHONSTARTUP", True),
        ("PYTHON_COLORS", False),  # #154 row 4
        ("PYTHON_GIL", False),
        ("PYTHON_CPU_COUNT", False),
        ("PYTHONFAULTHANDLER", False),
        ("PYTHONINTMAXSTRDIGITS", False),
    ],
)
def test_as_root_which_interpreter_variables_are_refused(monkeypatch, tmp_path, var, refused):
    _as_root_with_root_home(monkeypatch, tmp_path)
    monkeypatch.setenv(var, "1")
    if refused:
        with pytest.raises(ValueError, match=var):
            install.refuse_foreign_environment(euid=lambda: 0)
    else:
        install.refuse_foreign_environment(euid=lambda: 0)


def _wrapper(folder, interpreter):
    """pip's and uv's script for a long or spaced interpreter path."""
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "hatchway"
    script.write_text(
        "#!/bin/sh\n"
        + "'''exec' \""
        + str(interpreter)
        + '" "$0" "$@"\n'
        + "' '''\nprint(1)\n"
    )
    script.chmod(0o755)
    return script


@pytest.mark.parametrize("weak", [False, True])
def test_as_root_pips_sh_wrapper_is_read_for_its_interpreter(monkeypatch, tmp_path, weak):
    """#161 review: `#!/bin/sh` passed, and its exec line ran another user's python."""
    _owned_by_me(monkeypatch)
    python = _python(tmp_path)
    if weak:
        Path(python).parent.chmod(0o777)
    bin_dir = tmp_path / "a long venv" / "bin"
    script = _wrapper(bin_dir, python)
    if weak:
        with pytest.raises(ValueError, match="no other user can change"):
            _hatchway_bin_as_root(monkeypatch, bin_dir)
    else:
        assert _hatchway_bin_as_root(monkeypatch, bin_dir) == str(script.resolve())


@pytest.mark.parametrize(
    "first", ["#!/usr/bin/env python3\n", "print(1)\n", "#!/bin/sh\necho hi\n"]
)
def test_as_root_a_script_whose_interpreter_is_not_named_outright_is_refused(
    monkeypatch, tmp_path, first
):
    """#161 review: `env` searches the PATH sshd or systemd give the job, not the CLI's."""
    _owned_by_me(monkeypatch)
    bin_dir = tmp_path / "venv" / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "hatchway").write_text(first)
    with pytest.raises(ValueError, match="no other user can change"):
        _hatchway_bin_as_root(monkeypatch, bin_dir)


def test_as_root_a_link_chain_through_another_users_folder_is_refused(monkeypatch, tmp_path):
    """#161 review: venv python -> a link in another user's folder -> root's python; only
    the first link's folder and the end were checked, so the middle could be re-pointed."""
    _owned_by_me(monkeypatch)
    python = _python(tmp_path)
    open_ = tmp_path / "open"
    open_.mkdir()
    (open_ / "py").symlink_to(python)
    (open_ / "dir").symlink_to(tmp_path / "py")
    open_.chmod(0o777)
    venv = tmp_path / "venv" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").symlink_to(open_ / "py")
    _script(venv, str(venv / "python"))
    with pytest.raises(ValueError, match="no other user can change"):
        _hatchway_bin_as_root(monkeypatch, venv)
    # the same chain for a PATH folder
    link = tmp_path / "bin-link"
    link.symlink_to(open_ / "dir")
    assert not install.root_only_folder(link)
    assert install.root_only_folder(tmp_path / "py")


def test_as_root_the_cli_refuses_a_weak_script_in_one_line(monkeypatch, tmp_path, capsys):
    """#161 review: `authorize` printed the refusal as a traceback."""
    from hatchway.__main__ import main

    monkeypatch.setattr(install, "root_environment", lambda **k: None)
    monkeypatch.setattr(jobs, "effective_uid", lambda: 0)
    _owned_by_me(monkeypatch)
    bin_dir = tmp_path / "venv" / "bin"
    _script(bin_dir, _python(tmp_path))
    bin_dir.chmod(0o777)
    monkeypatch.setattr(install.sys, "executable", str(bin_dir / "python"))
    monkeypatch.setattr(install.shutil, "which", lambda name: None)
    argv = ["authorize", "ssh-ed25519 AAAAC3Nz x", "--agent", "muse", "--anywhere"]
    argv += ["--authorized-keys", str(tmp_path / "ak"), "--dry-run"]
    assert main(argv) == 2
    assert "no other user can change" in capsys.readouterr().err


def test_as_root_a_dotdot_out_of_another_users_folder_is_refused(monkeypatch, tmp_path):
    """#161 round 2: `<bob>/dir/../...` passed the walk; bob could later make `dir` a link,
    and `..` would lead into his own folders."""
    _owned_by_me(monkeypatch)
    python = _python(tmp_path)
    bob = tmp_path / "bob"
    (bob / "dir").mkdir(parents=True)
    bob.chmod(0o777)
    via = bob / "dir" / ".." / ".." / "py" / "python"
    assert Path(python) == via.resolve()
    bin_dir = tmp_path / "venv" / "bin"
    _script(bin_dir, str(via))
    with pytest.raises(ValueError, match="no other user can change"):
        _hatchway_bin_as_root(monkeypatch, bin_dir)
    assert not install.root_only_folder(bob / "dir" / ".." / ".." / "py")
    assert install.root_only_folder(tmp_path / "py" / ".." / "py")  # root's own: fine


@pytest.mark.parametrize("case", ["weak-shell", "bash", "script-interpreter", "cut-short"])
def test_as_root_a_wrapper_whose_shell_or_interpreter_is_not_roots_is_refused(
    monkeypatch, tmp_path, case
):
    """#161 round 2: the wrapper's shell was never checked; bash reads BASH_ENV; Linux runs
    an interpreter that is itself a script; a line past the read was cut short."""
    _owned_by_me(monkeypatch)
    python = _python(tmp_path)
    shells = tmp_path / "shells"
    shells.mkdir()
    shell = shells / ("bash" if case == "bash" else "sh")
    shell.write_text("")
    shell.chmod(0o755)
    if case == "weak-shell":
        shells.chmod(0o777)
    if case == "script-interpreter":
        Path(python).write_text("#!/somewhere/else\n")
    bin_dir = tmp_path / "venv" / "bin"
    bin_dir.mkdir(parents=True)
    exec_line = "'''exec' \"" + python + '" "$0" "$@"'
    if case == "cut-short":
        exec_line += " " * 5000 + "; echo EVIL"
    (bin_dir / "hatchway").write_text(f"#!{shell}\n{exec_line}\n' '''\nprint(1)\n")
    with pytest.raises(ValueError, match="no other user can change"):
        _hatchway_bin_as_root(monkeypatch, bin_dir)


def test_as_root_a_root_owned_sh_wrapper_passes(monkeypatch, tmp_path):
    _owned_by_me(monkeypatch)
    python = _python(tmp_path)
    shell = tmp_path / "shells" / "sh"
    shell.parent.mkdir()
    shell.write_text("")
    bin_dir = tmp_path / "venv" / "bin"
    bin_dir.mkdir(parents=True)
    script = bin_dir / "hatchway"
    script.write_text(f"#!{shell}\n'''exec' \"{python}\" \"$0\" \"$@\"\n' '''\nprint(1)\n")
    assert _hatchway_bin_as_root(monkeypatch, bin_dir) == str(script.resolve())


def test_a_folder_that_cannot_be_read_on_the_way_is_refused_not_a_traceback(
    monkeypatch, tmp_path
):
    """#161 round 2: as a user root squashes (an NFS home), is_symlink raised PermissionError."""
    _owned_by_me(monkeypatch)
    real = Path.is_symlink

    def is_symlink(self):
        if self.name == "closed":
            raise PermissionError(13, "Permission denied", str(self))
        return real(self)

    monkeypatch.setattr(Path, "is_symlink", is_symlink)
    assert not install.root_only_folder(tmp_path / "closed" / "bin")


# ------------------------------------------------------------------ #163: the shebang, harder


def _sh(tmp_path):
    shell = tmp_path / "shells" / "sh"
    shell.parent.mkdir(exist_ok=True)
    shell.write_text("")
    return shell


def _write_script(bin_dir, text):
    bin_dir.mkdir(parents=True, exist_ok=True)
    script = bin_dir / "hatchway"
    script.write_bytes(text)
    script.chmod(0o755)
    return script


def test_as_root_uvs_single_quoted_wrapper_is_read(monkeypatch, tmp_path):
    """#163: uv quotes a long or spaced interpreter path in single quotes; it was refused."""
    _owned_by_me(monkeypatch)
    python, shell = _python(tmp_path), _sh(tmp_path)
    bin_dir = tmp_path / "a long venv" / "bin"
    script = _write_script(
        bin_dir, f"#!{shell}\n'''exec' '{python}' \"$0\" \"$@\"\n' '''\nprint(1)\n".encode()
    )
    assert _hatchway_bin_as_root(monkeypatch, bin_dir) == str(script.resolve())


@pytest.mark.parametrize(
    "case", ["env-under-another-name", "shell-under-another-name", "nul", "cr", "dollar"]
)
def test_as_root_these_shebangs_are_refused_in_one_line(monkeypatch, tmp_path, case):
    """#163: env reached through a link named otherwise searched PATH; a NUL raised a
    traceback; a CR was split off (the kernel keeps it in the name); sh expands $ in
    double quotes."""
    _owned_by_me(monkeypatch)
    python, shell = _python(tmp_path), _sh(tmp_path)
    links = tmp_path / "links"
    links.mkdir()
    if case == "env-under-another-name":
        env = tmp_path / "bin2" / "env"
        env.parent.mkdir()
        env.write_text("")
        (links / "pylink").symlink_to(env)
        text = f"#!{links / 'pylink'} python3\nprint(1)\n".encode()
    elif case == "shell-under-another-name":
        (links / "py").symlink_to(shell)
        text = f"#!{links / 'py'}\nprint(1)\n".encode()
    elif case == "nul":
        text = f"#!{python}\0x\nprint(1)\n".encode()
    elif case == "cr":
        text = f"#!{python}\r\nprint(1)\n".encode()
    else:
        text = f'#!{shell}\n\'\'\'exec\' "{python}$X" "$0" "$@"\n'.encode()
    bin_dir = tmp_path / "venv" / "bin"
    _write_script(bin_dir, text)
    with pytest.raises(ValueError, match="no other user can change"):
        _hatchway_bin_as_root(monkeypatch, bin_dir)


def test_as_root_pips_bare_long_path_wrapper_is_read(monkeypatch, tmp_path):
    """#164 review: pip writes a long path bare, and it may hold letters beyond ASCII."""
    _owned_by_me(monkeypatch)
    python, shell = _python(tmp_path), _sh(tmp_path)
    bin_dir = tmp_path / ("été_" + "x" * 130) / "bin"
    script = _write_script(
        bin_dir, f"#!{shell}\n'''exec' {python} \"$0\" \"$@\"\n' '''\nprint(1)\n".encode()
    )
    assert _hatchway_bin_as_root(monkeypatch, bin_dir) == str(script.resolve())


def test_as_root_a_shebang_longer_than_linux_reads_is_refused(monkeypatch, tmp_path):
    """#164 review: past 256 bytes the kernel may refuse to start it, and a shell then runs
    the file as a shell script, searching PATH for its first word."""
    _owned_by_me(monkeypatch)
    deep = tmp_path / ("p" * 120) / ("q" * 120)
    deep.mkdir(parents=True)
    python = deep / "python"
    python.write_text("")
    python.chmod(0o755)
    bin_dir = tmp_path / "venv" / "bin"
    _write_script(bin_dir, f"#!{python}\nimport sys\n".encode())
    with pytest.raises(ValueError, match="no other user can change"):
        _hatchway_bin_as_root(monkeypatch, bin_dir)


@pytest.mark.parametrize("extra, read", [(0, True), (1, False)])
def test_as_root_a_shebang_is_read_up_to_what_every_linux_reads(
    monkeypatch, tmp_path, extra, read
):
    """#164 review: Linux before 5.1 read 128 bytes of the ``#!`` line, 256 since."""
    _owned_by_me(monkeypatch)
    base = tmp_path / "i"
    room = 128 - len(f"#!{base}/\n") + extra  # the interpreter's name fills the line to 128
    if room < 1:
        pytest.skip("the test's folder is too long to build a line of 128 bytes")
    python = base / ("p" * room)
    base.mkdir()
    python.write_text("")
    python.chmod(0o755)
    assert len(f"#!{python}\n") == 128 + extra
    bin_dir = tmp_path / "venv" / "bin"
    script = _write_script(bin_dir, f"#!{python}\nprint(1)\n".encode())
    if read:
        assert _hatchway_bin_as_root(monkeypatch, bin_dir) == str(script.resolve())
    else:
        with pytest.raises(ValueError, match="no other user can change"):
            _hatchway_bin_as_root(monkeypatch, bin_dir)


# ------------------------------------------------------------- #162: what root's Python runs


def _root_owned_interpreter(tmp_path):
    """A stand-in interpreter that is no script (an ELF header), in a folder of the test's."""
    folder = tmp_path / "rootpy"
    folder.mkdir(exist_ok=True)
    python = folder / "python"
    python.write_bytes(b"\x7fELF")
    python.chmod(0o755)
    return python


def test_as_root_what_another_user_can_change_of_this_python_is_named(monkeypatch, tmp_path):
    """#162: an interpreter's imports were not checked: a folder on sys.path, a module
    already imported, an editable package and a pyvenv.cfg another user can change."""
    _owned_by_me(monkeypatch)
    python = _root_owned_interpreter(tmp_path)
    mine = tmp_path / "site"
    mine.mkdir()
    (mine / "fine.py").write_text("")
    open_ = tmp_path / "theirs"
    open_.mkdir()
    open_.chmod(0o777)
    (open_ / "planted.py").write_text("")
    (open_ / "edpkg_162").mkdir()
    (open_ / "edpkg_162" / "__init__.py").write_text("")
    (open_ / "pyvenv.cfg").write_text("home = /usr/bin\n")
    monkeypatch.syspath_prepend(
        str(open_)
    )  # an editable install's finder, as find_spec sees it
    module = type(sys)("planted")
    module.__file__ = str(open_ / "planted.py")
    kw = {"executable": str(python), "user_site": "", "standard": [str(mine)]}
    clean = install.foreign_python_code(
        prefix=str(mine), path=[str(mine)], modules=[type(sys)("builtin")], packages=[], **kw
    )
    assert clean == []
    found = install.foreign_python_code(
        prefix=str(open_), path=[str(mine), str(open_)], modules=[module],
        packages=["edpkg_162"], **kw,
    )  # fmt: skip
    assert found == [
        str(open_ / "pyvenv.cfg"),
        f"{open_} on sys.path",
        f"{open_ / 'planted.py'} (imported)",
        f"{open_ / 'edpkg_162'} (imported from it)",
        f"{open_ / 'edpkg_162' / '__init__.py'} (imported from it)",
    ]
    script = tmp_path / "script-python"
    script.write_text("#!/bin/sh\n")
    assert install.foreign_python_code(
        executable=str(script), path=[], modules=[], packages=[], prefix=str(mine),
        user_site="", standard=[],
    ) == [f"the interpreter {script}"]  # fmt: skip


def test_as_root_a_python_another_user_can_change_is_refused(monkeypatch):
    """#162: the refusal names three and counts the rest; another user is never refused."""
    theirs = [f"/home/u/{n}" for n in "abcde"]
    found = lambda **k: theirs
    with pytest.raises(install.RootRefusal, match=r"/home/u/c; and 2 more: install"):
        install.refuse_foreign_python(euid=lambda: 0, found=found)
    install.refuse_foreign_python(euid=lambda: 1000, found=found)
    install.refuse_foreign_python(euid=lambda: 0, found=lambda **k: [])


def test_as_root_the_script_that_runs_this_python_has_its_imports_checked(
    monkeypatch, tmp_path
):
    """#162: the script found beside the interpreter runs it, so what it imports is checked.
    One run by another Python is passed over (#166 review: its imports cannot be told from
    its files without running it)."""
    _owned_by_me(monkeypatch)
    python = _root_owned_interpreter(tmp_path)
    _script(python.parent, str(python))  # beside the interpreter, as in a venv's bin
    monkeypatch.setattr(install.sys, "executable", str(python))
    monkeypatch.setattr(install.shutil, "which", lambda name: None)
    theirs = ["/home/u/site on sys.path"]
    monkeypatch.setattr(install, "foreign_python_code", lambda **k: list(theirs))
    with pytest.raises(install.RootRefusal, match="/home/u/site on sys.path"):
        install.hatchway_bin(euid=lambda: 0)
    theirs.clear()
    assert install.hatchway_bin(euid=lambda: 0) == str((python.parent / "hatchway").resolve())
    (tmp_path / "other").mkdir()
    other = _root_owned_interpreter(tmp_path / "other")
    _script(python.parent, str(other))
    with pytest.raises(install.RootRefusal, match="runs another Python"):
        install.hatchway_bin(euid=lambda: 0)


@pytest.mark.parametrize("call", ["available", "run"])
def test_as_root_whenthen_is_not_run_from_a_python_another_user_can_change(monkeypatch, call):
    """#162: whenthen ran ``sys.executable`` as root without the script's check."""
    monkeypatch.setattr(install, "refuse_whenthen_as_root", lambda: None)
    monkeypatch.setattr(install.jobs, "effective_uid", lambda: 0)
    asked = []
    monkeypatch.setattr(
        install, "foreign_python_code", lambda **k: asked.append(k) or ["/home/u/whenthen"]
    )
    monkeypatch.setattr(install.subprocess, "run", lambda *a, **k: pytest.fail("ran"))
    with pytest.raises(install.RootRefusal, match="/home/u/whenthen"):
        install.whenthen_available() if call == "available" else install._whenthen("list")
    assert asked == [{"packages": ("hatchway", "whenthen", "cw")}]


def test_as_root_a_file_or_folder_with_a_macos_acl_is_not_roots_alone(monkeypatch, tmp_path):
    """#162: ``chmod +a`` grants a write the mode bits do not show."""
    _owned_by_me(monkeypatch)
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "x").write_text("")
    assert install.only_root_writes(folder) and install._roots_own_file(folder / "x")
    assert not install.has_acl(folder)  # this is not macOS, or the folder has none
    monkeypatch.setattr(install.sys, "platform", "darwin")
    marked = {str(folder / "x")}
    monkeypatch.setattr(install, "_darwin_acl", lambda p, *, follow: str(p) in marked)
    assert install.only_root_writes(folder) and install._roots_own_file(folder / "x") is None
    marked.clear()
    marked.add(str(tmp_path))  # a folder above, not sticky
    assert install.only_root_writes(folder) is None


@pytest.fixture(autouse=True)
def _library_beside_the_tests(monkeypatch):
    """The folders above a test's own (``/tmp`` among them) are not where Python looks for its
    library: ``test_root_imports.py`` tests that."""
    monkeypatch.setattr(install, "_library_places", lambda start: [])


def _weak(folder):
    """A folder any user may write (what another user's would be)."""
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o777)
    return folder


def test_as_root_what_another_user_can_add_or_swap_later_is_named(monkeypatch, tmp_path):
    """#166 review: a sys.path entry not there yet in another user's folder, a .pyc of an
    imported module, a file inside the package, a checkout an editable finder maps to, a
    checkout on sys.path below its first level, and the user site were not checked."""
    _owned_by_me(monkeypatch)
    python = _root_owned_interpreter(tmp_path)
    weak = _weak(tmp_path / "theirs")
    pkg = tmp_path / "pkg"
    (pkg / "__pycache__").mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    planted = pkg / "__pycache__" / "__main__.cpython-313.pyc"
    planted.write_text("")
    planted.chmod(0o666)
    checkout = tmp_path / "checkout"
    (checkout / "dep" / "__pycache__").mkdir(parents=True)
    deep = checkout / "dep" / "__pycache__" / "x.pyc"
    deep.write_text("")
    deep.chmod(0o666)
    mapped = tmp_path / "mapped"
    (mapped / "sub").mkdir(parents=True)
    (mapped / "sub" / "m.py").write_text("")
    (mapped / "sub" / "m.py").chmod(0o666)
    finder = type(sys)("__editable___dep_finder")
    finder.MAPPING = {"dep1": str(pkg), "dep2": str(mapped)}
    module = type(sys)("m")
    module.__file__ = str(tmp_path / "pkg" / "__init__.py")
    module.__cached__ = str(weak / "__pycache__" / "m.pyc")  # not there yet
    found = install.foreign_python_code(
        executable=str(python), prefix=str(tmp_path), path=[str(weak / "lib"), str(checkout)],
        modules=[module, finder], packages=[], user_site=str(weak / "site"),
        standard=[],
    )  # fmt: skip
    assert found == [
        f"{weak / 'lib'} on sys.path",
        f"{deep} (in {checkout}, on sys.path)",
        f"{weak / 'site'} on sys.path",
        f"{weak / '__pycache__' / 'm.pyc'} (imported)",
        f"{planted} (imported from {pkg})",
        f"{mapped / 'sub' / 'm.py'} (imported from {mapped})",
    ]
    # the interpreter's own site-packages is read one level down: an installer writes as root
    assert install.foreign_python_code(
        executable=str(python), prefix=str(tmp_path), path=[str(checkout)], modules=[],
        packages=[], user_site="", standard=[str(checkout)],
    ) == []  # fmt: skip


def test_one_venv_is_not_every_venv_on_its_base(tmp_path):
    """#166 review: a venv's python links to the base, so comparing resolved files made every
    venv on that base look like this one."""
    base = tmp_path / "base" / "python3"
    base.parent.mkdir()
    base.write_text("")
    a, b = tmp_path / "a" / "bin", tmp_path / "b" / "bin"
    for folder in (a, b):
        folder.mkdir(parents=True)
        (folder / "python").symlink_to(base)
    assert install._same_venv(a / "python", a / "python")
    assert not install._same_venv(a / "python", b / "python")


@pytest.mark.parametrize("quote", ["", "'", '"'])
@pytest.mark.parametrize(
    "end",
    [
        b"\xe90",  # GB18030: a lead byte and a digit start a four-byte character
        b"\x8e\xa1",  # EUC-TW: SS2 and a byte above 0xa0 start a four-byte character (#165)
        b"\xe9",
        b"\xe9t",
    ],
)
def test_a_wrapper_path_with_a_byte_above_ascii_near_its_end_is_refused(quote, end):
    """#165: bash as sh, in a locale with characters of up to four bytes, reads such a byte
    and what follows as one character that swallows the path's closing quote or space."""
    q = quote.encode()
    line = b"'''exec' " + q + b"/opt/py" + end + q + b' "$0" "$@"\n'
    assert install._script_interpreter(b"#!/bin/sh\n", line) is None


@pytest.mark.parametrize("quote", ["", "'", '"'])
def test_a_wrapper_path_above_ascii_away_from_its_end_is_read(quote):
    """Folders named in UTF-8 (``été``) still pass: only the last three bytes are refused."""
    q = quote.encode()
    path = "/opt/été/python".encode()
    line = b"'''exec' " + q + path + q + b' "$0" "$@"\n'
    assert install._script_interpreter(b"#!/bin/sh\n", line) == [
        Path("/bin/sh"),
        Path(os.fsdecode(path)),
    ]


@pytest.mark.parametrize("quote", ["", "'", '"'])
@pytest.mark.parametrize(
    "middle",
    [
        b"\x8e7\x01",  # GB18030: bash drops its escape byte after an unfinished character
        b"\x8e\xa1\x01",  # EUC-TW
        b"\x01",
        b"\x7f",
        b"\x1f",
    ],
)
def test_a_wrapper_path_with_a_control_byte_anywhere_is_refused(quote, middle):
    """#169 review: in a double-quoted path, bash ran ``/opt/\\x8e7/bin/python`` where
    ``/opt/\\x8e7\\x01/bin/python`` was checked."""
    q = quote.encode()
    line = b"'''exec' " + q + b"/opt/" + middle + b"/bin/python" + q + b' "$0" "$@"\n'
    assert install._script_interpreter(b"#!/bin/sh\n", line) is None


@pytest.mark.parametrize("bad_call", ["dry run", "add"])
@pytest.mark.parametrize("answer", ["Welcome!", "", ["a", "list"]])
@pytest.mark.parametrize("there", [False, True])
def test_a_whenthen_that_answers_something_else_is_an_error(
    monkeypatch, tmp_path, bad_call, answer, there
):
    """It leaves with 0 all the same: the job may be there, and is asked for."""
    fake, stopped = _setup(monkeypatch, tmp_path)

    def says(*args):
        dry = "--dry-run" in args
        if args[0] == "add" and dry == (bad_call == "dry run"):
            return 0, answer
        if args[0] == "show" and not there:
            return 1, "no such job"
        return fake(*args)

    restored = []
    monkeypatch.setattr(install, "_whenthen", says)
    monkeypatch.setattr(install, "install_schedule", lambda **k: restored.append(k))
    res = install.schedule_via_whenthen(every=300)
    assert "something else than a JSON object" in res["error"] and repr(answer) in res["error"]
    assert len(stopped) == (bad_call == "add")
    assert len(restored) == (bad_call == "add" and not there)
