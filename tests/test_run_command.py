"""Running an allowed command always ends in an answer: at the gate, and for a snapshot."""

import json
import os
import signal
import subprocess
import sys
import threading
import time

import pytest

import hatchway.gate  # noqa: F401
from hatchway.config import Settings
from hatchway.policy import Decision, Profile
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
    """The command has exited, a child of it holds its output, and its group cannot be
    signalled (macOS says so of a group whose only member is dead and not yet taken in)."""
    sent = []

    def killpg(pid, sig):
        sent.append(sig)
        raise error

    monkeypatch.setattr(g.os, "killpg", killpg)
    monkeypatch.setattr(g, "KILLED_WAIT_S", 0.1)
    status, lines = _gate(tmp_path, "sh", "-c", "sleep 2 & exit 0", timeout=1)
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
        ["sh", "-c", r"echo out; printf 'why\351\n' >&2; exit 3"],
        ["sh", "-c", "echo fine; echo aside >&2"],
    )
    index = snapshot(profile=profile, settings=settings)
    assert json.loads((settings.out_dir / "index.json").read_text()) == index
    texts = [(settings.out_dir / f"c{i}.txt").read_text() for i in range(5)]
    assert [index["files"][f"c{i}.txt"]["status"] for i in range(5)] == [0, 127, 127, 3, 0]
    assert texts[0] == "caf\N{REPLACEMENT CHARACTER} ok\n"
    assert "cannot be run on this machine (PermissionError)" in texts[1]
    assert "'no-such-command-here' is not installed" in texts[2]
    assert texts[3:] == ["out\nwhy\N{REPLACEMENT CHARACTER}\n", "fine\n"]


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


def _send_once_running(p, pid_file, send):
    """``send()`` once the command of process ``p`` has written its pid; ``p``'s status, and
    whether the command is gone. Leaves neither behind."""
    pid = None
    try:
        until = time.monotonic() + 20
        while not pid_file.exists() and time.monotonic() < until:
            time.sleep(0.05)
        pid = int(pid_file.read_text())
        send()
        return p.wait(timeout=20), _ends(pid)
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        if pid is not None and not _ends(pid, within=0.1):
            os.kill(pid, signal.SIGKILL)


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
    status, gone = _send_once_running(p, pid_file, lambda: p.send_signal(signal.SIGINT))
    assert status != 0 and gone


def test_a_command_that_cannot_be_stopped_is_not_said_to_be(tmp_path, monkeypatch, capsys):
    def killpg(pid, sig):
        raise PermissionError

    monkeypatch.setattr(g.os, "killpg", killpg)
    monkeypatch.setattr(g, "KILLED_WAIT_S", 0.1)
    status, lines = _gate(tmp_path, "sleep", "2", timeout=1)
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
    status, gone = _send_once_running(p, pid_file, lambda: os.killpg(p.pid, signum))
    assert status == -signum and gone  # ended by it, as if nothing had caught it


def test_a_second_signal_does_not_cut_the_stopping_short(monkeypatch):
    s = sys.modules["hatchway.snapshot"]
    sent, stopped = [], []
    monkeypatch.setattr(s.os, "kill", lambda pid, signum: sent.append((pid, signum)))
    before = [(n, signal.signal(n, signal.SIG_DFL)) for n in (signal.SIGHUP, signal.SIGTERM)]
    try:
        with pytest.raises(s._Ended), s._ending_with_its_command():
            try:
                signal.raise_signal(signal.SIGHUP)
            except s._Ended:  # where run_command stops the command
                signal.raise_signal(signal.SIGTERM)
                stopped.append(True)
                raise
        assert signal.getsignal(signal.SIGTERM) is signal.SIG_DFL
    finally:
        for n, handler in before:
            signal.signal(n, handler)
    assert stopped == [True] and sent == [(os.getpid(), signal.SIGHUP)]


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


def test_a_command_given_no_text_reads_nothing_of_the_callers(tmp_path):
    code = (
        "from pathlib import Path; from hatchway.config import Settings\n"
        "from hatchway.gate import run_command; from hatchway.policy import Decision\n"
        "d = Decision(True, 'x', 'allowed', None, ('cat',))\n"
        "s = Settings(config_dir=Path('c'), data_dir=Path('d'), timeout=10)\n"
        "print(tuple(run_command(d, settings=s)))\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", code],
        input="typed by the caller",
        capture_output=True,
        text=True,
        check=True,
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
    )
    assert r.stdout == "(0, '', '')\n"


def test_words_no_command_can_be_given_are_an_answer_too(tmp_path):
    decision = Decision(True, "x", "allowed", None, ("echo", "a\0b"))
    ran = g.run_command(decision, settings=_settings(tmp_path))
    said = "hatchway: 'echo' cannot be run on this machine (ValueError)\n"
    assert ran == (127, "", said)


def test_an_agent_that_hung_up_leaves_the_status_and_the_end_line(tmp_path, monkeypatch):
    class Closed:
        def write(self, text):
            raise BrokenPipeError

    monkeypatch.setattr(g.sys, "stdout", Closed())
    status, lines = _gate(tmp_path, "sh", "-c", "echo out; exit 3")
    assert status == 3 and lines[-1]["phase"] == "end" and lines[-1]["status"] == 3


def _slow_profile(tmp_path, monkeypatch, *, script):
    """A profile whose one rule runs ``script``, for a gate started from this process."""
    (tmp_path / "cfg" / "profiles").mkdir(parents=True)
    (tmp_path / "cfg" / "profiles" / "p.toml").write_text(
        f'[[rule]]\nmatch = ["x"]\nargv = ["sh", "-c", {json.dumps(script)}]\n'
    )
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(sys.path))
    monkeypatch.delenv("SSH_CONNECTION", raising=False)


def _logged(tmp_path):
    lines = (tmp_path / "data" / "calls.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines]


def test_a_call_the_connector_gives_up_on_ends_its_command(tmp_path, monkeypatch):
    """The gate, its command and what that command started all end."""
    from hatchway.mcp import local_runner

    pid_file = tmp_path / "pid"
    script = f"sleep 60 & echo $$ $! > {pid_file}; wait"
    _slow_profile(tmp_path, monkeypatch, script=script)
    began = time.monotonic()
    said = local_runner(profile="p", timeout=5)("x")
    took = time.monotonic() - began
    pids = [int(pid) for pid in pid_file.read_text().split()]
    ended = [_ends(pid) for pid in pids]
    for pid, gone in zip(pids, ended, strict=True):
        if not gone:
            os.kill(pid, signal.SIGKILL)
    assert ended == [True, True] and took < 20
    assert (said.status, said.out, said.err) == (124, "", "no answer after 5s")
    assert [r["phase"] for r in _logged(tmp_path)] == ["start", "end"]
    assert _logged(tmp_path)[-1]["status"] == -signal.SIGTERM


def test_a_gate_that_will_not_end_is_killed(monkeypatch):
    from hatchway import mcp

    monkeypatch.setattr(mcp, "GATE_END_S", 0.2)
    deaf = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
    began = time.monotonic()
    said = mcp._run_gate([sys.executable, "-c", deaf], timeout=2, busy_retries=0)
    assert time.monotonic() - began < 20
    assert said.status == 124 and said.err == "no answer after 2s"


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGHUP])
def test_a_gate_that_is_ended_ends_its_command(tmp_path, monkeypatch, signum):
    pid_file = tmp_path / "pid"
    script = f"echo $$ > {pid_file}.new; mv {pid_file}.new {pid_file}; exec sleep 30"
    _slow_profile(tmp_path, monkeypatch, script=script)
    code = (
        "import signal; signal.signal(signal.SIGHUP, signal.SIG_DFL)\n"  # CI may ignore it
        "from hatchway.gate import gate; gate('x', profile='p')\n"
    )
    p = subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
    status, gone = _send_once_running(p, pid_file, lambda: os.kill(p.pid, signum))
    assert status == -signum and gone  # ended by it, as if nothing had caught it
    assert _logged(tmp_path)[-1]["status"] == -signum


#: a gate whose process is sent SIGTERM by ``{when}``, in a process of its own
_SIGNALLED = """
import os, signal, sys
from pathlib import Path
import hatchway.gate
g = sys.modules["hatchway.gate"]

def signalled():
    os.kill(os.getpid(), signal.SIGTERM)

{when}
g.gate(sys.argv[1], profile="p")
"""
_AS_IT_STARTS = """
class Popen(g.subprocess.Popen):
    def __init__(self, *args, **kw):
        try:
            super().__init__(*args, **kw)
            Path("pid").write_text(str(self.pid))
        finally:
            signalled()

g.subprocess.Popen = Popen
"""
_AS_ITS_TIME_ENDS = (
    _AS_IT_STARTS.replace(
        "        finally:\n            signalled()", "        finally:\n            pass"
    )
    + """
stop = g._stop_command
def signalled_first(proc):
    signalled()
    stop(proc)
g._stop_command = signalled_first
"""
)
_AS_IT_READS = """
g.run_decision = lambda *a, **kw: signalled() or 0  # a file, a folder: no command
"""
_AS_IT_IS_LOGGED = """
log_call = g.log_call
def slowly(record, **kw):
    if record.get("phase") == "end":
        signalled()
    log_call(record, **kw)
g.log_call = slowly
"""


@pytest.mark.parametrize(
    "when, argv, ended",
    [
        (_AS_IT_STARTS, ["sleep", "30"], -signal.SIGTERM),
        (_AS_IT_STARTS, ["no-such-command-here"], 127),
        (_AS_ITS_TIME_ENDS, ["sleep", "30"], -signal.SIGTERM),
        (_AS_IT_READS, ["true"], -signal.SIGTERM),
        (_AS_IT_IS_LOGGED, ["true"], 0),
    ],
    ids=[
        "as it starts",
        "as it cannot start",
        "as its time ends",
        "as it reads",
        "as it is logged",
    ],
)
def test_a_signal_in_an_awkward_moment_leaves_no_command_and_one_end_line(
    tmp_path, monkeypatch, when, argv, ended
):
    _slow_profile(tmp_path, monkeypatch, script="")
    (tmp_path / "cfg" / "profiles" / "p.toml").write_text(
        f'[[rule]]\nmatch = ["x"]\nargv = {json.dumps(argv)}\n'
    )
    (tmp_path / "cfg" / "config.toml").write_text("timeout = 1\n")
    code = _SIGNALLED.format(when=when)
    p = subprocess.run(
        [sys.executable, "-c", code, "x"],
        cwd=tmp_path,
        capture_output=True,
        timeout=25,
        check=False,
    )
    pid_file = tmp_path / "pid"
    gone = True
    if pid_file.exists() and not (gone := _ends(pid := int(pid_file.read_text()))):
        os.kill(pid, signal.SIGKILL)
    assert gone and p.returncode == -signal.SIGTERM, p.stderr.decode()
    assert [r["phase"] for r in _logged(tmp_path)] == ["start", "end"]
    assert _logged(tmp_path)[-1]["status"] == ended


def test_a_signal_as_the_block_is_left_is_acted_on_when_all_is_put_back(monkeypatch):
    sent, set_back = [], []
    monkeypatch.setattr(g.os, "kill", lambda pid, signum: sent.append(signum))
    before = [(n, signal.signal(n, signal.SIG_DFL)) for n in (signal.SIGHUP, signal.SIGTERM)]
    real = signal.signal

    def handler(signum, action):
        if action is signal.SIG_DFL and not set_back:
            set_back.append(signum)
            signal.raise_signal(signal.SIGHUP)
        return real(signum, action)

    try:
        with pytest.raises(g._Ended), g._ending_with_its_command():
            monkeypatch.setattr(g.signal, "signal", handler)
        assert set_back and sent == [signal.SIGHUP] and g._ending is None
        assert [signal.getsignal(n) for n, _ in before] == [signal.SIG_DFL] * 2
    finally:
        for n, was in before:
            real(n, was)


def test_a_command_run_beside_the_main_thread_holds_no_signal_of_it():
    with g._ending_with_its_command():
        other = threading.Thread(target=g._hold_signals)
        other.start()
        other.join()
        assert g._ending is not None and not g._ending.held


def test_a_wait_cut_short_as_it_began_still_stops_the_command():
    pipes = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
    proc = subprocess.Popen(["sleep", "30"], start_new_session=True, **pipes)
    proc._communication_started = True  # what `communicate` leaves behind when cut there
    g._stop_command(proc)
    assert proc.returncode == -signal.SIGKILL
    assert proc.stdin.closed and proc.stdout.closed and proc.stderr.closed
