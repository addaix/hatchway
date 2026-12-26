"""The forced command: what sshd runs instead of whatever the agent asked for.

An ``authorized_keys`` line such as::

    command="/path/to/hatchway gate --agent muse",restrict,from="100.64.0.0/10" ssh-ed25519 AAAA...

makes every connection with that key run :func:`gate`. It reads the agent's request from
``$SSH_ORIGINAL_COMMAND``, decides it with :mod:`hatchway.policy`, logs the call, and
then either runs the allowed argv directly (never through a shell), prints a file, or
refuses with a reason on stderr and exit status 126.
"""

from __future__ import annotations

import contextlib
import fcntl
import io
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

from hatchway.config import (
    DFLT_CONFIG_DIR,
    DFLT_DATA_DIR,
    ProfileError,
    Settings,
    config_dir,
    data_dir,
    load_profile,
    load_settings,
)
from hatchway.policy import Decision, Profile, Rule, decide, describe
from hatchway.tree import TreeRefusal, list_dir, list_roots, read_text

REFUSED = 126
TIMED_OUT = 124
#: What ssh itself exits with, and what the gate answers when a command ends with that status:
#: 255 is then always ssh's own. It could not connect, *or* it lost an open connection, and
#: then the command may have run: only what ssh printed tells the two apart
#: (:func:`hatchway.mcp.unreachable`).
SSH_FAILED, COMMAND_SAID_255 = 255, 254
HELP_WORDS = ("help", "hatchway help")
BUSY = 75
# What the commands the gate runs may see of its environment. Nothing the connecting
# agent could set (sshd's AcceptEnv passes LANG and LC_* on many systems) beyond LANG.
ENV_KEEP = (
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "TMPDIR",
    "LANG",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
    "XDG_RUNTIME_DIR",
)


def _private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)  # also when an older install made it with the umask
    return path


def log_call(record: dict, *, settings: Settings) -> None:
    """Append one JSON line to ``calls.jsonl`` (mode 0600). Never the command's output.
    ASCII-escaped, so no character in a request can forge a line of its own. A record
    with no ``ts`` is dated now, so every writer's lines can be placed (#142)."""
    if "ts" not in record:
        record = {"ts": datetime.now(UTC).isoformat(timespec="seconds"), **record}
    path = _private_dir(settings.data_dir) / "calls.jsonl"
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "a", encoding="ascii") as f:
        f.write(json.dumps(record, ensure_ascii=True) + "\n")


def command_env(settings: Settings) -> dict[str, str]:
    """The environment for the commands the gate runs: an allowlist of the gate's own,
    with ``settings.path`` first on PATH."""
    env = {k: os.environ[k] for k in ENV_KEEP if k in os.environ}
    extra = [os.path.expanduser(p) for p in settings.path]
    env["PATH"] = os.pathsep.join(extra + [os.environ.get("PATH", "/usr/bin:/bin")])
    env["NO_COLOR"] = "1"
    return env


LOCK_POLL_S = 0.1


class ClientGone(Exception):
    """The caller hung up while its call was queued: the call is dropped, never run."""


def client_gone(*, fds: tuple[int, ...] = (1, 2)) -> bool:
    """Whether the other end of the call's output pipes has closed.

    sshd closes them when the client disconnects (or its timeout fires), and a pipe whose
    reader is gone polls ``POLLERR``. A closed or regular-file descriptor never counts, so
    a call run by hand or under test is never taken for a gone client.
    """
    import select

    for fd in fds:
        try:
            poller = select.poll()
            poller.register(fd, select.POLLOUT)
            events = poller.poll(0)
        except (OSError, ValueError):
            continue
        if any(e & (select.POLLERR | select.POLLHUP) for _, e in events):
            return True
    return False


def _waiting_place(agent: str, settings: Settings) -> int | None:
    """One of ``settings.busy_queue`` places to wait in, or ``None`` when all are taken.

    A place is a lock on ``.wait-<agent>-<n>``: the kernel frees it when the process ends,
    so a killed call never leaves one taken. It bounds how many ssh sessions (and gate
    processes) one agent's key can keep waiting.
    """
    for n in range(settings.busy_queue):
        fd = os.open(
            _private_dir(settings.data_dir) / f".wait-{agent}-{n}",
            os.O_RDWR | os.O_CREAT,
            0o600,
        )
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            os.close(fd)
    return None


def _one_at_a_time(
    agent: str,
    settings: Settings,
    *,
    wait: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], object] = time.sleep,
    gone: Callable[[], bool] | None = None,
) -> int | None:
    """The per-agent lock, queueing for up to ``wait`` seconds (default ``settings.busy_wait``).

    Calls that arrive together (a connector issues its tool calls in parallel) take turns
    instead of being refused. At most ``settings.busy_queue`` calls wait at once; the next
    is refused at once, as is any call when ``wait`` is 0. ``None`` when the lock is still
    held after the wait: the caller answers ``busy``. :class:`ClientGone` is raised when
    ``gone()`` says the caller hung up while waiting: it must not run once it is its turn (only a call that waited is checked; a client that hangs up behind a shared ssh ControlMaster connection, or before sshd notices, is not seen). The queue is by polling, so order
    is not strictly first come, first served.
    """
    wait = settings.busy_wait if wait is None else wait
    gone = gone or client_gone
    path = _private_dir(settings.data_dir) / f".lock-{agent}"
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)

    def take() -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False

    if take():
        return fd
    place = _waiting_place(agent, settings) if wait > 0 else None
    if place is None:
        os.close(fd)
        return None
    try:
        deadline = clock() + wait
        while clock() < deadline:
            sleep(LOCK_POLL_S)
            if gone():
                os.close(fd)
                raise ClientGone
            if take():
                return fd
    finally:
        os.close(place)
    os.close(fd)
    return None


def _list_dir(path: str) -> str:
    rows = []
    for p in sorted(Path(path).iterdir()):
        if p.is_file() and not p.name.startswith("."):
            mtime = datetime.fromtimestamp(p.stat().st_mtime, UTC)
            rows.append(f"{mtime:%Y-%m-%dT%H:%M:%SZ}  {p.stat().st_size:>8}  {p.name}")
    return "\n".join(rows) + ("\n" if rows else "(empty)\n")


class _Stopped(Exception):
    """Raised by the alarm while a request is being decided."""


def _stopped(signum, frame):
    raise _Stopped


def _run_tree(decision: Decision, *, settings: Settings, out: Callable[[str], object]) -> int:
    """List the roots, list a folder or read a file, as the tree rule's decision says.

    The path was checked when it was decided; opening it again here never follows a
    symlink, so a path changed in between is refused (exit ``REFUSED``), never served.
    """
    tree = settings.served_trees()[decision.rule.tree]

    def stop(signum, frame):
        raise TreeRefusal(f"stopped after {settings.timeout}s")

    timed = threading.current_thread() is threading.main_thread()
    if timed:  # a read that blocks (a network mount, a file still downloading) is stopped
        before = signal.signal(signal.SIGALRM, stop)
        signal.alarm(max(1, int(settings.timeout)))
    try:
        if decision.reason == "tree-roots":
            text = list_roots(tree)
        elif decision.reason == "tree-list":
            text = list_dir(decision.located, tree)
        else:
            text = read_text(decision.located, tree)
    except TreeRefusal as e:
        sys.stderr.write(f"hatchway: refused: {e}\n")
        return REFUSED
    finally:
        if timed:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, before)
    try:
        out(text)
    except BrokenPipeError:
        pass
    return 0


def _encoded(text: str) -> bytes:
    """The bytes a request's text came as: the environment's own encoding, undone."""
    try:
        return os.fsencode(text)
    except UnicodeEncodeError:  # not from the environment
        return text.encode("utf-8", errors="replace")


def utf8_output() -> None:
    """Write UTF-8 whatever the locale (a caller may choose it, through sshd's ``AcceptEnv``):
    a character it lacks would fail the answer of a command that has run."""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")


def _decoded(raw: bytes) -> str:
    """A command's output as text, whatever its bytes: it has run, so nothing here may fail."""
    text = raw.decode("utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


#: Seconds a killed command's pipes are waited for: a child of it in a session of its own is
#: not killed with it, and may hold them open for as long as it likes.
KILLED_WAIT_S = 2


class _Ended(BaseException):
    """A signal (``signum``) that ends this process came while a command was running."""

    def __init__(self, signum: int = 0):
        super().__init__(signum)
        self.signum = signum


@dataclass
class _Ending:
    """What :func:`_ending_with_its_command` knows: the signal that came, and whether one is
    only noted for now."""

    signum: int | None = None
    held: bool = False


#: That of the block the main thread is in, if any.
_ending: _Ending | None = None


def _hold_signals(held: bool = True) -> None:
    """From here a signal that ends this process is only noted: the command is just starting,
    so nothing could stop it yet, or the log is being written. ``False`` lets it act again, and
    raises for one that was noted."""
    if _ending is None or threading.current_thread() is not threading.main_thread():
        return
    _ending.held = held
    if not held and _ending.signum is not None:
        raise _Ended(_ending.signum)


@contextlib.contextmanager
def _ending_with_its_command(*, held: bool = False):
    """While this lasts, a signal that ends this process ends the command it runs first.
    With ``held`` it is only noted until :func:`_hold_signals` lets it act, inside the block.

    A command has a process group of its own (:func:`run_command`), so one sent to this
    process's group, by a scheduler's time limit or a closed terminal, does not reach it. A
    signal this process ignores (``nohup``) or handles itself is left as it is.
    """
    global _ending
    if threading.current_thread() is not threading.main_thread():  # signals are its alone
        yield
        return

    now = _Ending(held=True)  # until this block is entered

    def end(signum, _frame):
        if now.signum is None:  # a second one must not cut short the stopping of the command
            now.signum = signum
            if not now.held:
                raise _Ended(signum)

    ours = [
        n
        for n in (signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)
        if signal.getsignal(n) is signal.SIG_DFL
    ]
    before, _ending = _ending, now
    try:
        for n in ours:
            signal.signal(n, end)
        if not held:
            _hold_signals(False)
        yield
        now.held = True  # it is over: one that comes now is acted on below
    except _Ended:  # the command is stopped by now
        pass
    finally:
        now.held = True
        _ending = before
        for n in ours:
            signal.signal(n, signal.SIG_DFL)
    if now.signum is not None:  # as if it had not been caught: whoever sent it sees it so
        os.kill(os.getpid(), now.signum)
        raise _Ended(now.signum)


def _stop_command(proc: subprocess.Popen) -> None:
    """Kill the command and its process group, and take it in, closing its pipes when
    something else still holds them."""
    # the group may be gone, or (macOS) hold only the command, dead and not yet taken in
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)
    try:
        proc.communicate(timeout=KILLED_WAIT_S)
    except (subprocess.TimeoutExpired, AttributeError, KeyError):
        # (the last two: the wait for it was cut short as it began, and cannot be taken up)
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:  # what was still to be written to it has nowhere to go
                    pass
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=KILLED_WAIT_S)


class Ran(NamedTuple):
    """How a command ended: its status and what it wrote."""

    status: int
    out: str
    err: str


def run_command(decision: Decision, *, settings: Settings) -> Ran:
    """Run an allowed decision's command, with no shell, and wait for it at most
    ``settings.timeout`` seconds.

    It always answers: a command that is not here, cannot be run or was stopped has a status
    of the gate's own and one line in ``err``, and its output is text whatever its bytes. An
    exception that ends the wait (Ctrl-C) stops the command first, then goes on.
    """
    command = decision.argv[0]
    _hold_signals()  # until `proc` is there to be stopped; for good when it does not start
    try:
        # Its own process group, so a timeout stops the grandchildren (gh, claude) too.
        proc = subprocess.Popen(
            list(decision.argv),
            env=command_env(settings),
            stdin=subprocess.DEVNULL if decision.stdin is None else subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except FileNotFoundError:
        return Ran(127, "", f"hatchway: {command!r} is not installed on this machine\n")
    except (OSError, ValueError) as e:
        why = type(e).__name__
        return Ran(127, "", f"hatchway: {command!r} cannot be run on this machine ({why})\n")
    try:
        _hold_signals(False)
        given = None if decision.stdin is None else _encoded(decision.stdin)
        try:
            raw_out, raw_err = proc.communicate(input=given, timeout=settings.timeout)
        except subprocess.TimeoutExpired:  # inside the other: a signal may come just now
            _stop_command(proc)
            said = "stopped" if proc.poll() is not None else "it cannot be stopped; given up"
            return Ran(TIMED_OUT, "", f"hatchway: {said} after {settings.timeout}s\n")
    except BaseException:  # Ctrl-C reaches this process only: the command has its own group
        _stop_command(proc)
        raise
    return Ran(proc.returncode, _decoded(raw_out), _decoded(raw_err))


def run_decision(
    decision: Decision,
    *,
    settings: Settings,
    out: Callable[[str], object] | None = None,
) -> int:
    """Carry out an allowed decision; return the exit status."""
    out = out or sys.stdout.write
    if decision.reason in ("list", "file"):
        try:
            if decision.reason == "list":
                text = _list_dir(decision.path)
            else:
                text = Path(decision.path).read_text(encoding="utf-8", errors="replace")
        except OSError as e:  # never its message: it names a path of this machine
            why = (
                "there is nothing here yet"
                if isinstance(e, FileNotFoundError)
                else f"it cannot be read ({type(e).__name__})"
            )
            sys.stderr.write(f"hatchway: {why}\n")
            return 1
        out(text)
        return 0
    if decision.reason.startswith("tree-"):
        return _run_tree(decision, settings=settings, out=out)
    ran = run_command(decision, settings=settings)
    try:
        out(ran.out)
        if ran.err:
            sys.stderr.write(ran.err)
    except BrokenPipeError:
        pass  # the agent hung up; the command already ran and is logged
    return ran.status


def _answered(status: int) -> int:
    """The status the gate leaves with for a command that ended with ``status``: never ssh's.

    >>> _answered(3), _answered(255), _answered(-1)  # -1: ended by SIGHUP, which leaves as 255
    (3, 254, 254)
    """
    return COMMAND_SAID_255 if status & 0xFF == SSH_FAILED else status


def printable(text: str, *, limit: int = 160) -> str:
    """``text`` cut to ``limit`` characters, with anything unprintable dropped: a client's
    own words in a log line, which must not forge another line or hide in it.

    >>> printable("id=a" + chr(10) + "ua=b" + chr(27) + "[2J")
    'id=aua=b[2J'
    """
    return "".join(c for c in text if c.isprintable())[:limit]


#: The first word of a request an MCP server sent over SSH with :func:`mark_request`.
MARK_PREFIX = "HATCHWAY-MARK:"
#: A longer marker word is not one (it is left in the request, which is then refused).
MARK_MAX_CHARS = 1024


#: An environment variable :func:`hatchway.mcp.local_runner` sets to the rule's ``match``
#: (shell-quoted words) its tool expects the request to reach (see :func:`decide`'s ``expect``).
EXPECT_ENV = "HATCHWAY_EXPECT"
#: The same for the rule's ``class`` (see :func:`decide`'s ``expect_class``).
CLASS_ENV = "HATCHWAY_CLASS"
#: The same for the MCP mode the tool serves the rule in (see :func:`decide`'s ``expect_mode``).
MODE_ENV = "HATCHWAY_MODE"


class Mark(NamedTuple):
    """What a marker word carried, and the request without it (:func:`parse_mark`)."""

    request: str
    via: str = ""
    client: str = ""
    expect: tuple[str, ...] = ()
    klass: str = ""
    mode: str = ""


def mark_request(
    request: str,
    client: str = "",
    *,
    expect: Sequence[str] = (),
    klass: str = "",
    mode: str = "",
) -> str:
    """``request`` led by a marker word saying it came over MCP, from which ``client``, and
    for the rule whose ``match`` is ``expect``, for the far gate (:func:`parse_mark`): a request
    over SSH carries no environment.

    The word has no shell metacharacter (each part is percent-encoded, so ``:`` only
    separates them). ``via`` and ``client`` are log data, never a decision input; ``expect``
    and ``klass`` (the class of that rule) can only refuse (:func:`hatchway.policy.decide`).
    A gate that predates ``expect`` reads it as part of the client label and logs it; one
    that predates ``klass`` or ``mode`` (the MCP mode the tool serves the rule in) refuses a word
    that carries it, so send it only to an updated gate.

    >>> mark_request("ol", "auth=a b")
    'HATCHWAY-MARK:mcp:auth%3Da%20b ol'
    >>> split_mark(mark_request("ol", "auth=a b"))
    ('ol', 'mcp', 'auth=a b')
    >>> mark_request("gh issue view 5", "x", expect=["gh", "issue", "view"])
    'HATCHWAY-MARK:mcp:x:expect=gh%20issue%20view gh issue view 5'
    >>> parse_mark(_).expect
    ('gh', 'issue', 'view')
    >>> mark_request("gh issue view 5", "x", klass="read")
    'HATCHWAY-MARK:mcp:x:class=read gh issue view 5'
    >>> parse_mark(_).klass
    'read'
    >>> mark_request("gh issue close 5", "x", klass="w", mode="confirm")
    'HATCHWAY-MARK:mcp:x:class=w:mode=confirm gh issue close 5'
    >>> parse_mark(_).mode
    'confirm'
    """
    import shlex
    from urllib.parse import quote

    tail = f":expect={quote(shlex.join(expect), safe='')}" if expect else ""
    tail += f":class={quote(klass, safe='')}" if klass else ""
    tail += f":mode={quote(mode, safe='')}" if mode else ""

    def word(label: str) -> str:
        return f"{MARK_PREFIX}mcp:{quote(label, safe='')}{tail}"

    while (
        len(word(client)) > MARK_MAX_CHARS and client
    ):  # shorten the label, never expect or class
        client = client[:-1]
    return f"{word(client)} {request}"  # still too long: refused by the far gate, never run


def parse_mark(request: str) -> Mark:
    """The marker word taken off the front of ``request``, if any.

    >>> parse_mark("crowsnest --brief")
    Mark(request='crowsnest --brief', via='', client='', expect=(), klass='', mode='')
    >>> parse_mark("HATCHWAY-MARK:bogus ol").request  # not a marker this gate knows: left to be refused
    'HATCHWAY-MARK:bogus ol'
    >>> parse_mark("HATCHWAY-MARK:mcp:x:expect=%22 ol").request  # an unreadable expect: left too
    'HATCHWAY-MARK:mcp:x:expect=%22 ol'
    """
    import shlex
    from urllib.parse import unquote

    word, _, rest = request.partition(" ")
    if not (word.startswith(MARK_PREFIX + "mcp:") and rest and len(word) <= MARK_MAX_CHARS):
        return Mark(request)
    label, *parts = word[len(MARK_PREFIX) + 4 :].split(":")
    expect: tuple[str, ...] = ()
    klass = mode = ""
    for part in parts:  # each a key=value; a key this gate does not know: not its marker
        key, _, value = part.partition("=")
        if key == "expect" and not expect:
            try:
                expect = tuple(shlex.split(unquote(value)))
            except ValueError:
                expect = ()
            if not expect:
                return Mark(request)
        elif key == "class" and not klass and unquote(value).strip():
            klass = unquote(value)
        elif key == "mode" and not mode and unquote(value).strip():
            mode = unquote(value)
        else:
            return Mark(request)
    return Mark(rest.lstrip(), "mcp", printable(unquote(label)), expect, klass, mode)


def split_mark(request: str) -> tuple[str, str, str]:
    """``(request, via, client)`` of :func:`parse_mark`.

    >>> split_mark("crowsnest --brief")
    ('crowsnest --brief', '', '')
    """
    return parse_mark(request)[:3]


def _unreadable_mark(request: str) -> Decision | None:
    """A refusal that says why, for a marker word this gate could not read (else ``None``).

    >>> _unreadable_mark("HATCHWAY-MARK:mcp:x:other=1 ol").reason[:38]
    'a marker word this gate cannot read (o'
    >>> _unreadable_mark("ol") is None
    True
    """
    if not request.startswith(MARK_PREFIX):
        return None
    return Decision(
        False,
        request[:200],
        f"a marker word this gate cannot read (over {MARK_MAX_CHARS} characters, not "
        "followed by a space, or a part this release does not know or cannot read): update "
        "this gate or fix the client, or turn the marker off",
    )


def _expect_from_env() -> tuple[str, ...]:
    """The rule :func:`hatchway.mcp.local_runner` says its tool expects (``$HATCHWAY_EXPECT``).

    Read only off sshd (:func:`gate` skips it when ``SSH_CONNECTION`` is set: a server's
    ``AcceptEnv`` or a key's ``environment=`` could pass it), and it can only refuse.
    Unreadable: ``()``, as if absent.
    """
    import shlex

    try:
        return tuple(shlex.split(os.environ.get(EXPECT_ENV, "")))
    except ValueError:
        return ()


def _class_from_env() -> str:
    """The class :func:`hatchway.mcp.local_runner` says its tool expects (``$HATCHWAY_CLASS``);
    read under the same rules as :func:`_expect_from_env`."""
    return os.environ.get(CLASS_ENV, "").strip()


def _mode_from_env() -> str:
    """The MCP mode :func:`hatchway.mcp.local_runner` says its tool serves the rule in
    (``$HATCHWAY_MODE``); read under the same rules as :func:`_expect_from_env`."""
    return os.environ.get(MODE_ENV, "").strip()


def is_private(rule: Rule) -> bool:
    """Whether what a rule is given stays out of every log: it withholds it (``withhold``), or takes a body of text (``stdin``)."""
    return rule.withhold or bool(rule.stdin)


def _private_rule(profile: Profile, request: str, decision: Decision) -> Rule | None:
    """The rule that keeps this request's arguments out of the log (:func:`is_private`): the rule that decided it, else (a
    refusal before any rule was found: too long, a stray quote, a marker word this gate cannot
    read) any such rule whose words the request starts with."""

    if decision.rule is not None:
        return decision.rule if is_private(decision.rule) else None
    words = [_QUOTING.sub("", w) for w in request.split()]
    if words and words[0].startswith(MARK_PREFIX):
        words = words[1:]
    return next(
        (
            r
            for r in profile.rules
            if is_private(r) and tuple(words[: len(r.match)]) == r.match
        ),
        None,
    )


#: what a shell takes off a word: a request that cannot be parsed is still told by its words
_QUOTING = re.compile(r"[\"'\\]")

#: How much of a request the log keeps; what is cut is said (:func:`clipped`).
REQUEST_LOG_CHARS = 500


def clipped(text: str, limit: int) -> str:
    """``text`` cut to ``limit`` characters, saying by how much.

    >>> clipped("abcdef", 4), clipped("abcd", 4)
    ('abcd...(+2 chars)', 'abcd')
    """
    return text if len(text) <= limit else f"{text[:limit]}...(+{len(text) - limit} chars)"


def settings_or_refusal() -> tuple[Settings, str]:
    """This machine's settings, and why its ``config.toml`` cannot be read (``""``: it can);
    then the settings are the defaults, only to say where the config and the log are
    (``data_dir`` is ``None`` where there is no home to keep one in)."""
    try:
        return load_settings(), ""
    except Exception as e:  # noqa: BLE001 - whatever is wrong in it, one line and a log line
        why = f"{type(e).__name__}: {e}"
    try:
        config = config_dir()
    except ValueError:  # nothing is read or written there: only named, as it was given
        config = Path(os.environ.get("HATCHWAY_CONFIG_DIR", DFLT_CONFIG_DIR))
    try:
        data = data_dir()
    except ValueError:  # the refusal still leaves its line
        try:
            data = Path(DFLT_DATA_DIR).expanduser()
        except RuntimeError:
            data = None
    return Settings(config_dir=config, data_dir=data), why


def gate(
    request: str | None = None,
    *,
    agent: str = "agent",
    profile: str | Profile | None = None,
    settings: Settings | None = None,
) -> int:
    """Decide and run one request. ``request`` defaults to ``$SSH_ORIGINAL_COMMAND``."""
    unread = ""
    if settings is None:
        settings, unread = settings_or_refusal()
    if request is None:
        request = os.environ.get("SSH_ORIGINAL_COMMAND", "")
    mark = parse_mark(request)
    request = mark.request
    # Behind sshd the environment is the connection's (AcceptEnv, a key's environment=), so
    # what local_runner puts there is only believed off sshd; over SSH the marker carries it.
    local = "SSH_CONNECTION" not in os.environ
    expect = mark.expect or (_expect_from_env() if local else ())
    expect_class = mark.klass or (_class_from_env() if local else "")
    expect_mode = mark.mode or (_mode_from_env() if local else "")
    started = time.time()
    record = {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "agent": agent,
        "from": (os.environ.get("SSH_CLIENT") or "local").split(" ")[0],
        "request": clipped(request, REQUEST_LOG_CHARS),
    }
    if local and os.environ.get("HATCHWAY_VIA") == "mcp":  # set by hatchway.mcp.local_runner
        record["via"] = "mcp"
        if client := printable(os.environ.get("HATCHWAY_CLIENT", "")):
            record["client"] = client
    elif mark.via:  # sent by hatchway.mcp.ssh_runner(mark=True): data, never a decision input
        record["via"] = mark.via
        if mark.client:
            # what the far caller *claims* (anyone holding the key can write `auth=...`), so
            # never under `client`, which only this machine's own MCP server fills
            record["relayed_client"] = mark.client
    if expect:
        record["expect"] = printable(" ".join(expect), limit=200)
    if expect_class:
        record["expect_class"] = printable(expect_class, limit=80)
    if expect_mode:
        record["expect_mode"] = printable(expect_mode, limit=80)

    def not_set_up(said: str, reason: str) -> int:
        """Refuse because this machine's own files do not load: the agent gets one line and no
        path of this machine; the log keeps the reason, and of the request only its length,
        since the rule that would say its words are private is not there to ask."""
        sys.stderr.write(f"hatchway: refused: {said}\n")
        if settings.data_dir is None:  # no home, so no log: refused all the same
            return REFUSED
        log_call(
            {
                **record,
                "request": f"[withheld: {len(request)} chars, no profile to decide it]",
                "decision": "refused",
                "reason": reason[:500],
                "status": REFUSED,
            },
            settings=settings,
        )
        return REFUSED

    if unread:
        return not_set_up("this machine's config.toml does not load", unread)
    if not isinstance(profile, Profile):
        try:
            profile = load_profile(profile or settings.profile, settings=settings)
        except ProfileError as e:
            return not_set_up(
                "this machine's profile does not load (its owner can run "
                "`hatchway check-profile`)",
                str(e),
            )
    if request.strip() in HELP_WORDS:
        sys.stdout.write("\n".join(describe(profile)) + "\n")
        log_call({**record, "decision": "help", "status": 0}, settings=settings)
        return 0
    timed = threading.current_thread() is threading.main_thread()
    if timed:  # deciding a tree path resolves it on disk, which a hung mount could stall
        before = signal.signal(signal.SIGALRM, _stopped)
        signal.alarm(max(1, int(settings.timeout)))
    try:
        decision = _unreadable_mark(request) or decide(
            request,
            profile,
            flags_present=settings.flags_present(),
            dispatch_roots=settings.dispatch_roots,
            roots=settings.all_roots(),
            trees=settings.served_trees(),
            expect=expect,
            expect_class=expect_class,
            expect_mode=expect_mode,
            mcp_default=settings.mcp_default,
        )
    except _Stopped:
        decision = Decision(
            False, request, f"stopped after {settings.timeout}s while deciding"
        )
    finally:
        if timed:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, before)
    private = _private_rule(profile, request, decision)
    withheld = private if private is not None and private.withhold else None
    if private is not None:
        # the arguments are personal data (search words, who a conversation is with), or one of
        # them is the agent's content (a text for stdin), allowed or refused: the log keeps the
        # rule's words and how long the request was
        what = "text" if private.stdin else "arguments"
        record["request"] = (
            " ".join(private.match) + f" [{what} withheld: {len(request)} chars]"
        )
    if not decision.allowed:
        sys.stderr.write(
            f"hatchway: refused: {decision.reason}. Send 'help' for what is allowed.\n"
        )
        reason = decision.reason
        if withheld is not None or (private is not None and decision.quotes):
            # a refusal quotes the argument it refused, in whatever spelling (repr, shlex,
            # cut short) the reason chose: no substitution can be trusted to catch every
            # one, so the log keeps only that it was refused
            reason = "an argument the rule does not admit [reason withheld]"
        log_call(
            {**record, "decision": "refused", "reason": reason, "status": REFUSED},
            settings=settings,
        )
        return REFUSED
    if decision.stdin is not None:  # a body of text is the agent's content, not a request
        # (what it was sent to is in ``argv``, which the text never is)
        record["request"] = (
            " ".join(decision.rule.match) + f" [stdin: {len(decision.stdin)} chars]"
        )
    allowed = {
        **record,
        "decision": "allowed",
        "class": decision.klass,
        "argv": (
            [*withheld.argv, "[withheld]"]
            if withheld is not None
            else list(decision.argv) or [decision.path]
        ),
    }
    queued_at = time.monotonic()
    try:
        lock = _one_at_a_time(agent, settings)
    except ClientGone:  # nobody to answer: log it, run nothing
        log_call(
            {**allowed, "decision": "dropped", "reason": "client gone", "status": BUSY},
            settings=settings,
        )
        return BUSY
    waited = round(time.monotonic() - queued_at, 2)
    if waited >= LOCK_POLL_S:
        allowed["waited"] = waited
    if lock is None:
        sys.stderr.write(
            f"hatchway: busy: waited {waited:g}s for the call ahead; retry later\n"
        )
        log_call({**allowed, "decision": "busy", "status": BUSY}, settings=settings)
        return BUSY
    try:
        # Logged before it runs: a call whose connection drops still leaves its line.
        log_call({**allowed, "phase": "start"}, settings=settings)

        def log_end(status: int) -> None:
            seconds = round(time.time() - started, 2)
            log_call(
                {**allowed, "phase": "end", "status": status, "seconds": seconds},
                settings=settings,
            )

        with _ending_with_its_command(held=True):
            try:
                _hold_signals(False)
                status = run_decision(decision, settings=settings)
                _hold_signals()  # the line below is written whole, and once
            except _Ended as e:
                log_end(-e.signum)
                raise
            log_end(status)
    finally:
        os.close(lock)
    return _answered(status)  # the log keeps the command's own
