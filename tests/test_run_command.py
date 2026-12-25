"""Running an allowed command always ends in an answer: at the gate, and for a snapshot."""

import json
import os
import signal
import subprocess
import sys
import time

import pytest

import hatchway.gate  # noqa: F401
from hatchway.config import Settings
from hatchway.policy import Profile
from hatchway.snapshot import snapshot

g = sys.modules["hatchway.gate"]  # the package has a function of that name
NOT_UTF8 = r"printf 'caf\351 ok\n'"


def _settings(tmp_path, **kw):
    return Settings(config_dir=tmp_path / "cfg", data_dir=tmp_path / "data", **kw)


def _profile(*argvs, **extra):
    """One read rule per command line, ``c0``, ``c1``..., each with its snapshot."""
    rules = [{"match": [f"c{i}"], "argv": list(argv), **extra} for i, argv in enumerate(argvs)]
    shots = [{"request": f"c{i}", "file": f"c{i}.txt"} for i in range(len(argvs))]
    return Profile.from_dict({"rule": rules, "snapshot": shots})


def _gate(tmp_path, *argv, **kw):
    settings = _settings(tmp_path, **kw)
    status = g.gate("c0", profile=_profile(argv), settings=settings)
    lines = [json.loads(x) for x in (settings.data_dir / "calls.jsonl").open()]
    return status, lines


@pytest.mark.parametrize("error", [PermissionError, ProcessLookupError])
def test_a_command_that_left_a_child_behind_is_answered_and_logged(
    tmp_path, monkeypatch, capsys, error
):
    """The command has exited and a child in a session of its own holds its output: whether
    its group can still be signalled is the system's to say."""
    sent = []

    def killpg(pid, sig):
        sent.append(sig)
        raise error

    monkeypatch.setattr(g.os, "killpg", killpg)
    monkeypatch.setattr(g, "KILLED_WAIT_S", 0.1)
    status, lines = _gate(tmp_path, "sh", "-c", "setsid sleep 4 & exit 0", timeout=1)
    assert status == g.TIMED_OUT and sent == [signal.SIGKILL]
    assert capsys.readouterr().err == "hatchway: stopped after 1s\n"
    assert [(x["phase"], x.get("status")) for x in lines] == [("start", None), ("end", 124)]


def test_a_snapshot_keeps_going_past_a_command_that_fails(tmp_path):
    """Each command has its file and its status, whatever became of the one before."""
    not_a_program = tmp_path / "not-a-program"
    not_a_program.write_text("text")
    settings = _settings(tmp_path)
    profile = _profile(
        ["sh", "-c", NOT_UTF8],
        [str(not_a_program)],
        ["no-such-command-here"],
        ["sh", "-c", "echo out; echo why >&2; exit 3"],
        ["sh", "-c", "echo fine; echo aside >&2"],
    )
    index = snapshot(profile=profile, settings=settings)
    assert json.loads((settings.out_dir / "index.json").read_text()) == index
    texts = [(settings.out_dir / f"c{i}.txt").read_text() for i in range(5)]
    assert [index["files"][f"c{i}.txt"]["status"] for i in range(5)] == [0, 127, 127, 3, 0]
    assert texts[0] == "caf\N{REPLACEMENT CHARACTER} ok\n"
    assert "cannot be run on this machine (PermissionError)" in texts[1]
    assert "'no-such-command-here' is not installed" in texts[2]
    assert texts[3:] == ["out\nwhy\n", "fine\n"]


def _ends(pid, *, within=5.0):
    """Whether process ``pid`` is gone (or dead and not yet taken in) in time."""
    until = time.monotonic() + within
    while time.monotonic() < until:
        state = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False
        ).stdout.strip()
        if not state or state.startswith("Z"):
            return True
        time.sleep(0.05)
    return False


def test_a_snapshot_command_that_takes_too_long_is_stopped_with_its_children(tmp_path):
    pid_file = tmp_path / "pid"
    settings = _settings(tmp_path, timeout=1)
    script = f"sleep 30 & echo $! > '{pid_file}'; wait"
    began = time.monotonic()
    index = snapshot(
        profile=_profile(["sh", "-c", script], ["echo", "next"]), settings=settings
    )
    assert time.monotonic() - began < 15
    assert [f["status"] for f in index["files"].values()] == [124, 0]
    assert (settings.out_dir / "c0.txt").read_text() == "hatchway: stopped after 1s\n"
    assert _ends(int(pid_file.read_text()))


def test_an_interrupted_wait_stops_the_command(tmp_path):
    """The command has its own process group, so Ctrl-C does not reach it by itself."""
    pid_file = tmp_path / "pid"
    code = (
        "import signal, sys; from pathlib import Path\n"
        "signal.signal(signal.SIGINT, signal.default_int_handler)\n"  # a shell's `&` ignores it
        "from hatchway.gate import run_command; from hatchway.config import Settings\n"
        "from hatchway.policy import Decision\n"
        "d = Decision(True, 'x', 'allowed', None, ('sh', '-c', sys.argv[1]))\n"
        "run_command(d, settings=Settings(config_dir=Path('c'), data_dir=Path('d')))\n"
    )
    script = f"echo $$ > '{pid_file}.new'; mv '{pid_file}.new' '{pid_file}'; exec sleep 30"
    p = subprocess.Popen(
        [sys.executable, "-c", code, script],
        stderr=subprocess.DEVNULL,
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
    )
    until = time.monotonic() + 20
    while not pid_file.exists() and time.monotonic() < until:
        time.sleep(0.05)
    p.send_signal(signal.SIGINT)
    assert p.wait(timeout=20) != 0
    assert _ends(int(pid_file.read_text()))


def test_a_command_that_cannot_be_stopped_is_not_said_to_be(tmp_path, monkeypatch, capsys):
    def killpg(pid, sig):
        raise PermissionError

    monkeypatch.setattr(g.os, "killpg", killpg)
    monkeypatch.setattr(g, "KILLED_WAIT_S", 0.1)
    status, lines = _gate(tmp_path, "sleep", "3", timeout=1)
    assert status == g.TIMED_OUT and lines[-1]["phase"] == "end"
    assert capsys.readouterr().err == "hatchway: it cannot be stopped; given up after 1s\n"


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGHUP])
def test_a_snapshot_that_is_ended_ends_its_command(tmp_path, signum):
    """As a scheduler's time limit or a closed terminal does: a signal to its whole group."""
    pid_file = tmp_path / "pid"
    (tmp_path / "cfg" / "profiles").mkdir(parents=True)
    script = f"echo $$ > {pid_file}.new; mv {pid_file}.new {pid_file}; exec sleep 30"
    (tmp_path / "cfg" / "profiles" / "p.toml").write_text(
        f'[[rule]]\nmatch = ["x"]\nargv = ["sh", "-c", "{script}"]\n'
        '[[snapshot]]\nrequest = "x"\nfile = "x.txt"\n'
    )
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "HATCHWAY_CONFIG_DIR": str(tmp_path / "cfg"),
        "HATCHWAY_DATA_DIR": str(tmp_path / "data"),
        "PYTHONPATH": os.pathsep.join(sys.path),
    }
    code = (
        "import sys; from hatchway.snapshot import snapshot\n"
        "import signal; signal.signal(signal.SIGHUP, signal.SIG_DFL)\n"  # CI may ignore it
        "snapshot(profile='p')\n"
    )
    p = subprocess.Popen([sys.executable, "-c", code], env=env, start_new_session=True)
    until = time.monotonic() + 20
    while not pid_file.exists() and time.monotonic() < until:
        time.sleep(0.05)
    os.killpg(p.pid, signum)
    assert p.wait(timeout=20) == -signum  # ended by it, as if nothing had caught it
    assert _ends(int(pid_file.read_text()))


def test_a_signal_the_process_ignores_or_handles_is_left_to_it():
    from hatchway.snapshot import _ending_with_its_command

    def mine(signum, frame):
        pass

    before = signal.signal(signal.SIGHUP, signal.SIG_IGN), signal.signal(signal.SIGTERM, mine)
    try:
        with _ending_with_its_command():
            assert signal.getsignal(signal.SIGHUP) is signal.SIG_IGN
            assert signal.getsignal(signal.SIGTERM) is mine
        assert signal.getsignal(signal.SIGTERM) is mine
    finally:
        signal.signal(signal.SIGHUP, before[0])
        signal.signal(signal.SIGTERM, before[1])
