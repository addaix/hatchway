"""The second transport: a profile served as MCP tools, one tool per rule.

The SSH gate is the way in for an agent that can open SSH. An agent that speaks MCP but
cannot (a claude.ai custom connector, Claude Desktop, another machine's MCP client) gets
the same allowlist here: each rule of the profile becomes one tool whose parameters are
the rule's flags and names, and every call is turned back into the request words and
handed to a *runner*, which takes it through the gate. So the same ``decide()``, the same
log, the same gated classes, the same one-call-at-a-time lock, whichever way it arrived.

    >>> from hatchway.policy import Profile
    >>> p = Profile.from_dict({"rule": [{"match": ["crowsnest", "triage"],
    ...     "argv": ["crowsnest", "triage"], "flags": ["-q", "--quiet"]}]})
    >>> calls = []
    >>> tools = mk_tools(p, runner=lambda req: calls.append(req) or Result(0, "ok", ""))
    >>> [t.__name__ for t in tools]
    ['crowsnest_triage']
    >>> tools[0](quiet=True)
    'ok'
    >>> calls
    ['crowsnest triage --quiet']

The runner is the seam. :func:`local_runner` (the default) runs the gate on this machine;
:func:`ssh_runner` sends the request over SSH to a key whose forced command is the gate,
which is how a process running as its own account reaches a machine's tools without
holding any of their credentials. Building the server needs ``fastmcp``
(``pip install 'hatchway[mcp]'``); nothing else in hatchway imports it.
"""

from __future__ import annotations

import contextlib
import errno
import inspect
import keyword
import logging
import os
import re
import shlex
import subprocess
import time
import traceback
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextvars import ContextVar, copy_context
from dataclasses import dataclass
from typing import Annotated

from hatchway.config import DFLT_BUSY_WAIT, DFLT_TIMEOUT, Settings, load_profile, load_settings
from hatchway.gate import (
    CLASS_ENV,
    COMMAND_SAID_255,
    EXPECT_ENV,
    KILLED_WAIT_S,
    MODE_ENV,
    is_private,
    mark_request,
    printable,
)
from hatchway.policy import Profile, Rule, effective_mcp_mode, flag_names
from hatchway.policy import tool_name as policy_tool_name

#: how many characters of a command's output one tool call returns; the rest is paged
DFLT_MAX_CHARS = 6000
#: The words a tagged server's instructions offer for a client's tool search (:func:`tagged`).
DFLT_TAG_WORDS = ("session", "repo", "issue", "reminder", "pile", "handoff", "message")
TZ_ENV = "HATCHWAY_TZ"  # the reader's zone (IANA): UTC times in answers are shown in it
#: the classes served by default: reading only
DFLT_CLASSES = ("read",)
#: the gate's exit statuses a runner may see
REFUSED, BUSY = 126, 75
#: How long a client waits for the gate: a queued call's wait (``busy_wait``), the command's own
#: timeout, and a margin. The gate queues a concurrent call, so one retry is plenty.
GATE_MARGIN_S = 30
GATE_TIMEOUT_S = DFLT_BUSY_WAIT + DFLT_TIMEOUT + GATE_MARGIN_S


_log = logging.getLogger(__name__)
#: What the gate's log line learns about a call that came over MCP: set by
#: :func:`local_runner` (a request over SSH carries neither: its environment is sshd's).
VIA_ENV, CLIENT_ENV = "HATCHWAY_VIA", "HATCHWAY_CLIENT"
#: The client of the call being made, for the runner (the runner's signature is only the request).
_CLIENT: ContextVar[str] = ContextVar("hatchway_mcp_client", default="")
#: The ``match`` of the rule the call's tool was built from, for the runner to send with the
#: request: the deciding gate refuses one its own profile decides with another rule.
_EXPECT: ContextVar[tuple[str, ...]] = ContextVar("hatchway_mcp_expect", default=())
#: the class of that rule, which the far gate checks too (``""``: not checked)
_EXPECT_CLASS: ContextVar[str] = ContextVar("hatchway_mcp_expect_class", default="")
#: the MCP mode the tool serves that rule in, which the far gate checks too (``""``: not checked)
_EXPECT_MODE: ContextVar[str] = ContextVar("hatchway_mcp_expect_mode", default="")


def client_label() -> str:
    """Who the MCP client is, for the log: its authenticated OAuth client id when the
    server has one (``auth=``), else what it *claims* (its request's client id) and its user
    agent, as ``claimed:`` and ``ua:`` so a reader knows which is which. Unprintable
    characters are dropped here (the label travels in an environment variable).

    Best effort: outside a served request (or with a FastMCP that has no such context)
    it is ``""``. The label is data the client supplied, logged to tell a chat from an
    autonomous client when it identifies itself; the gate never decides by it.
    """
    parts = []
    try:
        from fastmcp.server.dependencies import (
            get_access_token,
            get_context,
            get_http_headers,
        )

        token = get_access_token()
        if token is not None and getattr(token, "client_id", None):
            parts.append(f"auth={token.client_id}")
        if claimed := getattr(get_context(), "client_id", None):
            parts.append(f"claimed={claimed}")
        if agent := get_http_headers().get("user-agent"):
            parts.append(f"ua={agent}")
    except Exception:  # noqa: BLE001 - no request context, or no fastmcp: nothing to say
        _log.debug("no MCP client context", exc_info=True)
    return printable(" ".join(parts))


def mcp_mode(rule: Rule, profile: Profile, *, default: str = "on") -> str:
    """How ``rule`` may be reached over MCP: ``on`` (a ``read`` rule always), ``confirm``,
    ``flag`` or ``off``; ``default`` (the machine's ``[mcp] default``) when its class says nothing.

    >>> from hatchway.policy import Profile
    >>> p = Profile.from_dict({"classes": {"w": {"mcp": "confirm"}},
    ...     "rule": [{"match": ["x"], "argv": ["x"], "class": "w"}]})
    >>> mcp_mode(p.rules[0], p)
    'confirm'
    """
    return effective_mcp_mode(rule, profile, default=default)


#: How much of each value, and of the whole question, a confirmer is shown.
CONFIRM_VALUE_CHARS, CONFIRM_QUESTION_CHARS = 60, 400


def confirm_question(rule: Rule, words: Sequence[str]) -> str:
    """What a person is asked to approve: the rule's class and the whole call, each word
    shell-quoted (so ``"a b"`` is one argument and a value cannot pose as the end of the
    question), printable only and cut to :data:`CONFIRM_VALUE_CHARS` with the cut said. The
    text bound for stdin is never shown, only its length. Raises ``ValueError`` when the
    call does not fit in :data:`CONFIRM_QUESTION_CHARS`: a call is never approved unseen.

    >>> from hatchway.policy import Profile
    >>> p = Profile.from_dict({"rule": [{"match": ["ol", "done"], "argv": ["ol"]}]})
    >>> confirm_question(p.rules[0], ["ol", "done", "--note", "a b" + chr(27), "x/1"])
    "Allow (class 'read'): ol done --note 'a b' x/1 ?"
    >>> confirm_question(p.rules[0], ["ol", "done", "x" * 70])[-16:]
    '...(+10 chars) ?'
    """
    # every spelling of the flag: the call is built with another than ``stdin`` may name
    hidden = {n for v in rule.value_flags if rule.stdin in v.names for n in v.names}
    shown, prev = [], ""
    for i, w in enumerate(words):
        if i < len(rule.match):
            shown.append(shlex.quote(w))
        elif prev in hidden:
            shown.append(f"<{len(w)} chars of text, not shown>")
        else:
            w = printable(w, limit=len(w))
            cut = shlex.quote(w[:CONFIRM_VALUE_CHARS])
            shown.append(
                cut
                + (
                    f"...(+{len(w) - CONFIRM_VALUE_CHARS} chars)"
                    if len(w) > CONFIRM_VALUE_CHARS
                    else ""
                )
            )
        prev = w
    question = f"Allow (class {rule.klass!r}): {' '.join(shown)} ?"
    if len(question) > CONFIRM_QUESTION_CHARS:
        raise ValueError(f"the call is too long to show a person ({len(question)} chars)")
    return question


Confirmer = Callable[[str], bool]


def confirmation_refusal(
    rule: Rule,
    profile: Profile,
    words: Sequence[str],
    *,
    default: str = "on",
    confirmer: Confirmer | None = None,
) -> str | None:
    """Why a ``mcp = "confirm"`` call may not go ahead, or ``None`` (not a confirm class, or a
    person said yes). Fails closed: no confirmer wired, a ``False`` or any answer but ``True``,
    or a confirmer that raises, all refuse.

    >>> from hatchway.policy import Profile
    >>> p = Profile.from_dict({"classes": {"w": {"mcp": "confirm"}},
    ...     "rule": [{"match": ["x"], "argv": ["x"], "class": "w"}]})
    >>> confirmation_refusal(p.rules[0], p, ["x"], confirmer=lambda q: True)
    >>> confirmation_refusal(p.rules[0], p, ["x"])[:30]
    "class 'w' asks a person at eac"
    """
    if mcp_mode(rule, profile, default=default) != "confirm":
        return None
    asks = f"class {rule.klass!r} asks a person at each call over MCP"
    if confirmer is None:
        return f"{asks}, and this server has no way to ask (no confirmer is wired)"
    try:
        question = confirm_question(rule, words)
    except ValueError as e:
        return f"{asks}, and {e}"
    try:
        answer = confirmer(question)
    except Exception as e:  # noqa: BLE001 - a confirmer that fails is a "no"
        # where it failed, never its message: that may quote the question, so the call's values
        where = "".join(traceback.format_tb(e.__traceback__))
        _log.warning("MCP confirmer failed: %s\n%s", type(e).__name__, where)
        return f"{asks}, and asking failed"
    if inspect.isawaitable(answer):  # an async confirmer was wired: never a yes
        getattr(answer, "close", lambda: None)()
        return (
            f"{asks}, and the confirmer is async (it must be a plain function returning True)"
        )
    return None if answer is True else f"{asks}, and the answer was no"


def mcp_refusal(
    rule: Rule, profile: Profile, *, flags_present, default: str = "on"
) -> str | None:
    """Why ``rule`` may not be called over MCP now, or ``None`` when it may.

    A connector call can come from an autonomous client (a proactive agent app, a scheduled
    task) with nobody watching, so a class that is not ``read`` is reachable over MCP only
    as its ``[classes.NAME] mcp`` says (``default``, the machine's ``[mcp] default``, when it
    says nothing; ``on`` until an operator sets ``flag``): ``flag`` while the file
    ``allow-mcp-NAME`` exists in the config folder, ``on`` always, ``off`` never. This is
    on top of the gate's own ``requires_flag``, and it is read at each call, so removing
    the file switches the class off without restarting the server. A flag file is a
    standing switch an operator sets, not a confirmation of each call. ``flags_present``
    is a set of flag file names, read only under ``flag`` (a string raises ``TypeError``,
    :func:`~hatchway.policy.flag_names`).

    >>> from hatchway.policy import Profile
    >>> p = Profile.from_dict({"rule": [{"match": ["x"], "argv": ["x"], "class": "w"}], "classes": {"w": {}}})
    >>> mcp_refusal(p.rules[0], p, flags_present=frozenset())
    >>> mcp_refusal(p.rules[0], p, flags_present=frozenset(), default="flag")[:25]
    "class 'w' is not served o"
    >>> mcp_refusal(p.rules[0], p, flags_present=frozenset({"allow-mcp-w"}), default="flag")
    """
    mode = mcp_mode(rule, profile, default=default)
    flag = f"allow-mcp-{rule.klass}"
    if mode in ("on", "confirm") or (mode == "flag" and flag in flag_names(flags_present)):
        return None  # ``confirm`` is asked per call, by :func:`confirmation_refusal`
    how = (
        "its profile says never (mcp = off)"
        if mode == "off"
        else f"it is off until the flag file {flag!r} exists in the config folder"
    )
    return (
        f"class {rule.klass!r} is not served over MCP: a connector call may come from an "
        f"autonomous client, so {how}"
    )


@dataclass(frozen=True)
class Result:
    """What came back from the gate: its exit status, standard output and error."""

    status: int
    out: str
    err: str


Runner = Callable[[str], Result]


def _not_sent(e: Exception) -> Result:
    """The refusal for a request that could not be sent at all, with nothing of this machine."""
    long = getattr(e, "errno", None) == errno.E2BIG
    why = "it is too long" if long else type(e).__name__
    _log.warning("a request was not sent to the gate: %s", why)
    if long:
        why += (
            ". This is about length, not about how many requests were sent: send something "
            "shorter, or send it in parts, or put the long text in a document and send its link"
        )
    return Result(REFUSED, "", f"hatchway: refused: the request could not be sent: {why}\n")


#: How the gate's own "busy" starts (:func:`hatchway.gate.gate`): it ran nothing.
BUSY_LINE = "hatchway: busy:"


#: Seconds a gate that is told to end has for it: to stop its command and take it in
#: (at most twice :data:`hatchway.gate.KILLED_WAIT_S`), and a margin.
GATE_END_S = 2 * KILLED_WAIT_S + 2


def _call_gate(argv: Sequence[str], *, env, timeout: float) -> subprocess.CompletedProcess:
    """``subprocess.run`` for the gate. When the wait ends before the gate does, the gate is
    told to end (``SIGTERM``), which stops its command first, and is killed only if it stays.
    Where ``argv`` is an ``ssh``, only that ends: the far gate has its own time limit."""
    with subprocess.Popen(
        list(argv),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        env=env,
    ) as gate:
        try:
            out, err = gate.communicate(timeout=timeout)
        except BaseException:
            gate.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                gate.wait(timeout=GATE_END_S)
            gate.kill()  # nothing to a gate that has ended
            raise
    return subprocess.CompletedProcess(gate.args, gate.returncode, out, err)


def _run_gate(argv: Sequence[str], *, env=None, timeout: float, busy_retries: int) -> Result:
    for attempt in range(busy_retries + 1):
        try:
            p = _call_gate(argv, env=env, timeout=timeout)
        except subprocess.TimeoutExpired:
            return Result(124, "", f"no answer after {timeout:.0f}s")
        except (OSError, ValueError) as e:  # too long, a NUL, a character with no encoding
            return _not_sent(e)
        # a command's own exit 75 is not the gate's: it ran, so it is never sent again
        busy = p.returncode == BUSY and any(
            line.startswith(BUSY_LINE) for line in p.stderr.splitlines()
        )
        if not busy or attempt == busy_retries:
            return Result(p.returncode, p.stdout, p.stderr)
        time.sleep(0.5 * (attempt + 1))  # one call at a time per agent: wait our turn
    raise AssertionError("unreachable")


def local_runner(
    *,
    agent: str = "mcp",
    profile: str | None = None,
    timeout: float | None = None,
    busy_retries: int = 1,
) -> Runner:
    """Run each request through ``hatchway gate`` on this machine, as this user.

    A subprocess rather than a function call, so the gate's lock, log and timeout behave
    exactly as they do behind sshd.

    ``timeout`` left out: this machine's ``busy_wait`` plus its command ``timeout`` plus a
    margin, read at each call as the gate reads them. A call that takes longer is ended, and
    the command it started with it.
    """

    def wait() -> float:
        if timeout is not None:
            return timeout
        loaded = load_settings()
        return loaded.busy_wait + loaded.timeout + GATE_MARGIN_S

    from hatchway import jobs
    from hatchway.install import (
        CleanCheck,
        python_command,
        python_start_files,
        refuse_foreign_python,
    )

    started = python_start_files() if jobs.effective_uid() == 0 else None
    refuse_foreign_python()  # as root, the gate runs this interpreter as root (#162)
    clean = None if started is None else CleanCheck()

    def check() -> None:
        # the gate imports none of this server's modules, and reads its own .pth files
        refuse_foreign_python(modules=(), since=started, clean=clean)

    check()  # now too, so that the first call is as quick as the next
    argv = [*python_command(), "-m", "hatchway", "gate", "--agent", agent]
    if profile:
        argv += ["--profile", profile]

    def run(request: str) -> Result:
        try:  # again at each call: this server lives on, and what it imports can change
            check()
        except ValueError as e:  # RootRefusal
            return Result(126, "", f"hatchway: refused: {e}")
        env = {
            # never an inherited label or rule, and no SSH_*: a server started from an ssh
            # login must not make the gate take its call for one that came through sshd
            **{
                k: v
                for k, v in os.environ.items()
                if k not in (CLIENT_ENV, EXPECT_ENV, CLASS_ENV, MODE_ENV)
                and not k.startswith("SSH_")
            },
            "SSH_ORIGINAL_COMMAND": request,
            VIA_ENV: "mcp",
        }
        if client := _CLIENT.get():
            env[CLIENT_ENV] = client
        if expect := _EXPECT.get():
            env[EXPECT_ENV] = shlex.join(expect)
        if klass := _EXPECT_CLASS.get():
            env[CLASS_ENV] = klass
        if mode := _EXPECT_MODE.get():
            env[MODE_ENV] = mode
        try:
            limit = wait()
        except Exception as e:  # noqa: BLE001 - the gate would refuse it for the same reason
            _log.warning("local_runner: config.toml does not load (%s)", type(e).__name__)
            why = "this machine's config.toml does not load"
            return Result(REFUSED, "", f"hatchway: refused: {why}\n")
        return _run_gate(argv, env=env, timeout=limit, busy_retries=busy_retries)

    return run


def ssh_runner(
    destination: str,
    *,
    identity: str | None = None,
    ssh: Sequence[str] = ("ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8"),
    timeout: float = GATE_TIMEOUT_S,
    busy_retries: int = 1,
    mark: bool = False,
) -> Runner:
    """Send each request over SSH to ``destination``, whose key's forced command is the gate.

    The request travels as the remote command, which sshd hands to the forced command as
    ``$SSH_ORIGINAL_COMMAND``; it is never run by a remote shell.

    ``mark=True`` leads the request with a marker word (:func:`hatchway.gate.mark_request`)
    carrying ``via`` and the sanitised ``client`` of the call, so the far gate logs them (as
    ``relayed_client``: over SSH a label is only claimed), and the ``match`` of the rule the
    tool was built from, so the far gate refuses a request its own profile would decide with
    another rule (a longer rule only the far profile has). The label is data, never a
    decision input; the rule can only refuse. Unmarked, the far gate checks none of this
    (the rule, its class, its MCP mode): over SSH they travel only in the marker. Off by
    default: a far gate older than the marker does not know the word and would refuse every
    request, so turn it on once the far side is updated (a gate with the marker but older
    than its rule part logs the rule as part of the label and does not check it).
    """
    base = list(ssh) + (["-i", identity, "-o", "IdentitiesOnly=yes"] if identity else [])

    def run(request: str) -> Result:
        if mark:
            request = mark_request(
                request,
                printable(_CLIENT.get()),
                expect=_EXPECT.get(),
                klass=_EXPECT_CLASS.get(),
                mode=_EXPECT_MODE.get(),
            )
        # `--` so neither the destination nor the request can be read as an ssh option
        return _run_gate(
            [*base, "--", destination, request], timeout=timeout, busy_retries=busy_retries
        )

    return run


def pinned_ssh(known_hosts: str, *, port: int | str | None = None) -> tuple[str, ...]:
    """The ``ssh`` command a server-side connector reaches a gate with: no prompt, the far
    host's key checked strictly against ``known_hosts`` (pinned by whoever provisioned the
    connector, never learned on first use), and a far end that accepts then stalls dropped
    in about ten seconds rather than at the request's timeout. ``port``: a tunnel's local end.

    >>> pinned_ssh("/k/known_hosts", port=2222)[-4:]
    ('-p', '2222', '-o', 'StrictHostKeyChecking=yes')
    """
    return (
        "ssh",
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=6",
        "-o",
        "ServerAliveInterval=5",
        "-o",
        "ServerAliveCountMax=2",
        "-o",
        f"UserKnownHostsFile={known_hosts}",
        *(("-p", str(port)) if port else ()),
        "-o",
        "StrictHostKeyChecking=yes",
    )


def pinned_ssh_runner(
    destination: str,
    *,
    identity: str,
    known_hosts: str,
    port: int | str | None = None,
    **kwargs,
) -> Runner:
    """:func:`ssh_runner` over :func:`pinned_ssh`: how a connector on a server reaches a
    machine's gate (directly, or through the reverse tunnel the machine keeps to the server,
    ``port`` being the tunnel's end) with a key confined there to ``hatchway gate``."""
    return ssh_runner(
        destination, identity=identity, ssh=pinned_ssh(known_hosts, port=port), **kwargs
    )


UNREACHABLE = 255  # what ssh exits with when it cannot connect


#: the attribute that marks a runner as more than one machine (see :func:`_composite`).
#: A third-party composite sets it to ``True`` on its runner; a wrapper that hides a
#: composite must copy it (``functools.wraps`` does), or the check does not see it.
#: One machine reached two ways (``with_fallback`` on one host) may set it to ``False``.
COMPOSITE_ATTR = "hatchway_composite"


def _composite(run: Runner) -> Runner:
    """``run`` tagged as a composite of machines, so :func:`first_to_accept` and
    :func:`probe_then_send` refuse it as a part: its status may hide a machine that was not
    checked, or send the probe's words and the request's words to different machines."""
    setattr(run, COMPOSITE_ATTR, True)
    return run


def routed_runner(default: Runner, routes: Mapping[str, Runner]) -> Runner:
    """Send a request to the runner of the longest leading words it matches in ``routes``.

    A key is one word or several separated by spaces; the longest key that the request's
    first words match wins, else ``default``. So one server can answer about sessions from
    every machine and about one store from one: ``routed_runner(server, {"crowsnest":
    fan_out(...), "crowsnest intent": server})``.

    >>> run = routed_runner(lambda r: "default", {"a": lambda r: "a", "a b": lambda r: "a b"})
    >>> run("a b c"), run("a c"), run("ab"), run("z")
    ('a b', 'a', 'default', 'default')
    """
    keyed = sorted(
        ((tuple(k.split()), v) for k, v in routes.items()), key=lambda kv: -len(kv[0])
    )

    def run(request: str) -> Result:
        words = request.split()
        for key, runner in keyed:
            if tuple(words[: len(key)]) == key:
                return runner(request)
        return default(request)

    return _composite(run)


#: What ssh says when a connection that was open is lost: the command may have run.
#: ("Connection to HOST port N timed out" is not one: that is a banner that never came.)
#: Looked for anywhere: a command's last line may have no end of its own.
IN_SESSION = re.compile(
    r"client_loop:|read from remote host|timeout, server |connection to \S+ closed"
)
#: What ssh says when it did not reach the far side at all.
NOT_REACHED = re.compile(
    r"ssh: connect\b|ssh: could not resolve |(?:kex|ssh)_exchange_identification"
    r"|connection (?:closed|reset) by |connection timed out during banner exchange"
    r"|connection to \S+ port \d+ timed out|banner exchange: connection to "
)
#: Said of a shared connection's socket: ssh then connects without it.
_CONTROL_SOCKET = re.compile(r"control socket connect\(.*")


def unreachable(result: Result) -> bool:
    """Whether ``result`` is ssh failing to connect, as opposed to the far side answering.

    Only then is it safe to ask someone else: the request never reached the gate, so it
    ran nowhere. A timeout is not that (the command may have run), and neither is a
    connection lost once it was open. One case cannot be told apart: a connection reset while
    ssh writes to it, which it reports in the words of a reset before the login. So a fallback
    is for reads; a request that changes something goes to one machine. A gate never answers 255 for its command
    (:data:`hatchway.gate.COMMAND_SAID_255`); one older than that may, and if its command's
    own ssh printed one of these lines, the request is taken for one that ran nowhere: update
    every gate before the server that asks them.
    """
    err = _CONTROL_SOCKET.sub("", result.err.lower())
    return (
        result.status == UNREACHABLE
        and not IN_SESSION.search(err)
        and bool(NOT_REACHED.search(err))
    )


def with_fallback(
    primary: Runner,
    fallback: Runner,
    *,
    note: str = "(the first machine did not answer; this is the fallback's view)\n",
    is_down: Callable[[Result], bool] = unreachable,
) -> Runner:
    """``primary``, unless it could not be reached; then ``fallback``, with ``note`` first."""

    def run(request: str) -> Result:
        result = primary(request)
        if not is_down(result):
            return result
        second = fallback(request)
        return Result(second.status, note + second.out, second.err)

    return _composite(run)


def tag_lines(name: str, text: str) -> str:
    """Every non-blank line of ``text`` prefixed with ``[name]``, so merged rows say whose they are.

    >>> print(tag_lines("tw", "busy  a\\n\\nidle  b"), end="")
    [tw] busy  a
    <BLANKLINE>
    [tw] idle  b
    """
    return "".join(
        f"[{name}] {line}\n" if line.strip() else "\n" for line in text.splitlines()
    )


def _why_not(result: Result, *, is_down: Callable[[Result], bool]) -> str:
    """One line saying why a part gave no answer, for the footer of a merged reply.

    The last line of what it said: ssh puts its warnings first and its verdict last.
    """
    lines = (result.err.strip() or result.out.strip()).splitlines()
    why = f": {lines[-1][-200:]}" if lines else ""
    if is_down(result):
        return f"did not answer{why}"
    if result.status == REFUSED:
        return f"refused{why}"
    if result.status == BUSY:
        return f"busy{why}"
    return f"failed, exit {result.status}{why}"


#: how long one machine of a :func:`fan_out` may take before it is named as not answering
DFLT_FAN_OUT_DEADLINE = 25.0
#: how long a merged answer is reused for the same request, so its pages hold still
DFLT_FAN_OUT_TTL = 30.0
#: the exit status of a part that missed its deadline (the far side may still be running)
LATE = 124


def _gather(
    runners: Mapping[str, Runner],
    request: str,
    *,
    deadline: float,
    enough: Callable[[Result], bool] | None = None,
) -> dict[str, Result]:
    """Every runner's answer to ``request``, asked at once, by name.

    A part still running after ``deadline`` seconds is :data:`LATE` (not waited for: it may
    still run on its machine); one that raised is a failure (exit 1). With ``enough``, the
    gathering stops at the first answer for which it holds, and the parts not yet in are left
    out. Each part runs in a copy of the caller's context: the runners read the call's client
    and expected rule from context variables, which a pool thread does not inherit.
    """
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

    def ask(name: str) -> Result:
        try:
            return runners[name](request)
        except Exception as e:  # noqa: BLE001 -- a broken part is a missing part, not a failed call
            return Result(1, "", f"{type(e).__name__}: {e}")

    pool = ThreadPoolExecutor(max_workers=max(len(runners), 1))
    futures = {pool.submit(copy_context().run, ask, n): n for n in runners}
    answers: dict[str, Result] = {}
    pending, end = set(futures), time.monotonic() + deadline
    try:
        while pending:
            done, pending = wait(
                pending, timeout=max(0.0, end - time.monotonic()), return_when=FIRST_COMPLETED
            )
            if not done:
                break
            for f in done:
                answers[futures[f]] = f.result()
                if enough is not None and enough(answers[futures[f]]):
                    return answers
    finally:
        pool.shutdown(wait=False, cancel_futures=True)  # a late part is not waited for
    for f in pending:
        answers[futures[f]] = Result(LATE, "", f"no answer within {deadline:g}s")
    return answers


def _is_refusal(result: Result) -> bool:
    return result.status == REFUSED


#: exit statuses that already mean something on the way to a machine, never a command's own
#: "not here": ok, a part that raised or failed (1), a usage error (2, as argparse exits on
#: a machine running another version), busy, late or timed out, refused, a command that is
#: not installed (127, as the gate says), a command that ended as ssh does (254, the same),
#: unreachable. It must hold every status the gate
#: (``run_decision``) and the runners can produce on their own.
RESERVED_STATUSES = frozenset(
    {0, 1, 2, BUSY, LATE, REFUSED, 127, COMMAND_SAID_255, UNREACHABLE}
)


def _check_combinator_args(runners: Mapping[str, Runner], none_status: int) -> None:
    if not runners:
        raise ValueError("no runners: name at least one machine")
    for name, runner in runners.items():
        if getattr(runner, COMPOSITE_ATTR, False) is True:  # `is`: a Mock has every attribute
            raise ValueError(
                f"runner {name!r} is marked as several machines (a fan_out, with_fallback, "
                "routed_runner, first_to_accept or probe_then_send), not one machine: its status may hide a machine that was "
                "not checked, so give each machine its own runner"
            )
    if none_status in RESERVED_STATUSES:
        raise ValueError(
            f"none_status={none_status} also means something else on the way (ok, failed, "
            f"usage, busy, late, refused, not installed, ended by 255 or unreachable: "
            f"{sorted(RESERVED_STATUSES)}), so a machine "
            "that could not answer would read as 'not here': give the command's own status"
        )


def _unchecked_status(
    unchecked: Sequence[Result],
    *,
    none_status: int,
    is_down: Callable[[Result], bool],
    missing: bool = False,
) -> int:
    """The status of an answer some machines could not give: :data:`LATE` when one may still
    be running, :data:`UNREACHABLE` when every one was down, else the first one's own (1 when
    that is ``none_status`` without the command's words: never read as "not here")."""
    if missing or any(r.status == LATE for r in unchecked):
        return LATE
    if all(is_down(r) for r in unchecked):
        return UNREACHABLE
    return 1 if unchecked[0].status == none_status else unchecked[0].status


def _part_line(
    name: str,
    result: Result,
    *,
    is_down: Callable[[Result], bool],
    is_refusal: Callable[[Result], bool],
    none_status: int | None = None,
) -> str:
    """``[name] why``: the part's own last line, after what kind of answer it was."""
    lines = (result.err.strip() or result.out.strip()).splitlines()
    said = lines[-1][-200:] if lines else ""
    if none_status is not None and result.status == none_status:
        why = said or "not here"
    elif is_down(result):
        why = f"did not answer: {said}" if said else "did not answer"
    elif result.status == LATE:
        why = said or "did not answer in time"
    elif is_refusal(result):
        why = said if said.startswith("refused") else f"refused: {said}".rstrip(": ")
    else:
        why = f"failed, exit {result.status}: {said}".rstrip(": ")
    return f"[{name}] {why}\n"


def first_to_accept(
    runners: Mapping[str, Runner],
    *,
    none_status: int,
    is_none: Callable[[Result], bool] | None = None,
    is_down: Callable[[Result], bool] = unreachable,
    is_refusal: Callable[[Result], bool] = _is_refusal,
    deadline: float = DFLT_FAN_OUT_DEADLINE,
) -> Runner:
    """For reads only: ask every runner at once and answer with the first exit 0, as soon as
    it comes (a record only one machine holds: which one does not matter to the caller).

    When none accepts, one answer names each machine and why (its own last line: "not here"
    for ``none_status``, the command's exit status for "I do not have it"). Its status is
    ``none_status`` only when every machine said so; :data:`LATE` when a part may still be
    running (it outranks a refusal: the record may be on that machine); a refusal when any part
    refused; else :data:`UNREACHABLE` when every other part
    was down, or the first failing part's own status: never ``none_status``, since a machine
    that could not answer may be the one that has it. Each runner must be one machine: a
    :func:`fan_out`, :func:`with_fallback` or :func:`routed_runner` (whose status may hide a part
    that was down) is refused when this is built
    (a wrapper must keep the mark: :data:`COMPOSITE_ATTR`).
    ``none_status`` must be the command's own (:data:`RESERVED_STATUSES` are refused). Every
    machine runs the request, so never use it for one that changes something
    (:func:`probe_then_send`); a part past ``deadline`` is not waited for, but keeps running.

    >>> here = lambda r: Result(0, "found", "")
    >>> gone = lambda r: Result(3, "", "no job x on this machine")
    >>> first_to_accept({"a": gone, "b": here}, none_status=3)("job x").out
    'found'
    >>> r = first_to_accept({"a": gone, "b": gone}, none_status=3)("job x")
    >>> print(r.status, r.err, end="")
    3 No machine took it:
    [a] no job x on this machine
    [b] no job x on this machine
    """
    _check_combinator_args(runners, none_status)
    names = list(runners)

    def run(request: str) -> Result:
        answers = _gather(runners, request, deadline=deadline, enough=lambda r: r.status == 0)
        if winner := next((r for r in answers.values() if r.status == 0), None):
            return winner

        def is_not_here(r: Result) -> bool:
            return r.status == none_status and (is_none is None or is_none(r))

        lines = [
            _part_line(
                n,
                answers[n],
                is_down=is_down,
                is_refusal=is_refusal,
                none_status=none_status if is_not_here(answers[n]) else None,
            )
            for n in names
            if n in answers
        ]
        unchecked = [answers[n] for n in names if n in answers and not is_not_here(answers[n])]
        if any(r.status == LATE for r in answers.values()):
            status = (
                LATE  # may still be running: it outranks a refusal (the record may be there)
            )
        elif any(is_refusal(r) for r in answers.values()):
            status = REFUSED
        elif not unchecked and len(answers) == len(names):
            status = none_status
        else:  # one could not answer: "nowhere" would be a guess
            status = _unchecked_status(
                unchecked,
                none_status=none_status,
                is_down=is_down,
                missing=len(answers) < len(names),
            )
        return Result(status, "", "No machine took it:\n" + "".join(lines))

    return _composite(run)


def _mcp_checks(
    profile: Profile,
    *,
    flags_present: Callable[[], Iterable[str]] | None = None,
    default_mode: str | None = None,
) -> tuple[str, Callable[[Rule], str | None]]:
    """The machine's ``[mcp] default`` and the per-call check of a rule over MCP (:func:`mcp_refusal`).

    ``flags_present`` (``() -> flag file names``, called at each check) and ``default_mode``
    default to this machine's settings. One place for both the tools (:func:`mk_tools`) and the
    probe of :func:`probe_then_send`, so the two never check a rule differently.
    """
    if flags_present is None or default_mode is None:
        settings = load_settings()
        flags_present = flags_present or settings.flags_present
        default_mode = default_mode or settings.mcp_default

    def refuse(rule: Rule) -> str | None:
        # the flags are read only for a class served under ``flag``: a ``read`` or ``on``
        # tool never depends on them; read, they are a set (a string raises, never a
        # substring match that would serve a call the probe refuses, #150)
        if mcp_mode(rule, profile, default=default_mode) != "flag":
            return mcp_refusal(rule, profile, flags_present=(), default=default_mode)
        names = flag_names(flags_present())
        return mcp_refusal(rule, profile, flags_present=names, default=default_mode)

    return default_mode, refuse


def _probe_rule(
    profile: Profile, probe_match: tuple[str, ...], probe_class: str | None
) -> Rule:
    """The rule of ``profile`` that serves the probe; its class is the profile's to say, and
    ``probe_class``, when given, may only repeat it.

    >>> p = Profile.from_dict({"rule": [{"match": ["has"], "argv": ["true"]}]})
    >>> _probe_rule(p, ("has",), None).match
    ('has',)
    >>> _probe_rule(p, ("has",), "w")
    Traceback (most recent call last):
    ...
    ValueError: probe_class 'w': the profile files the probe in 'read'; leave probe_class out
    >>> _probe_rule(p, ("is",), "read")
    Traceback (most recent call last):
    ...
    ValueError: probe_match ['is'] is no rule of the profile
    """
    rule = profile.rule_for(probe_match)
    if rule is None or rule.match != probe_match:
        raise ValueError(f"probe_match {list(probe_match)!r} is no rule of the profile")
    if probe_class is not None and probe_class != rule.klass:
        raise ValueError(
            f"probe_class {probe_class!r}: the profile files the probe in {rule.klass!r}; "
            "leave probe_class out"
        )
    return rule


class _OperatorFailed(Exception):
    """An operator's callable raised: :attr:`result` is the refusal to answer with."""

    def __init__(self, result: Result):
        super().__init__(result.err)
        self.result = result


def _guarded(what: str, fn: Callable | None) -> Callable | None:
    """``fn``, a check of the operator's, called through :func:`_operators_call` (its truth)."""
    return None if fn is None else lambda *args: _operators_call(what, fn, *args, test=True)


def _operators_call(what: str, fn: Callable, *args, test: bool = False):
    """``fn(*args)`` (its truth when ``test``), where ``fn`` is a probe or a check the operator
    may supply (hatchway's default ``is_down`` and ``is_refusal`` go through it too, under the
    same name): a raise is :class:`_OperatorFailed` carrying a refusal, never the raise itself.

    Where it failed goes to the server's log, never its message (it may quote a withheld
    argument), and nothing goes to the caller but the exception's type's name. The callable's
    own code may log what it likes, and its file and type names are its own.
    """
    try:
        got = fn(*args)
        return bool(got) if test else got
    except Exception as e:  # noqa: BLE001 - the operator's: a refusal, never a raise
        _log.warning(
            "probe_then_send: %s raised %s\n%s",
            what,
            type(e).__name__,
            "".join(traceback.format_tb(e.__traceback__)),
        )
        result = Result(
            REFUSED, "", f"hatchway: refused: {what} failed ({type(e).__name__})\n"
        )
        raise _OperatorFailed(result) from None


def probe_then_send(
    runners: Mapping[str, Runner],
    *,
    probe: Callable[[str], str],
    probe_match: Sequence[str],
    none_status: int,
    is_none: Callable[[Result], bool] | None = None,
    is_down: Callable[[Result], bool] = unreachable,
    is_refusal: Callable[[Result], bool] = _is_refusal,
    confirms: Callable[[str, Result], bool] | None = None,
    ambiguous_status: int = REFUSED,
    probe_deadline: float = DFLT_FAN_OUT_DEADLINE,
    send_deadline: float | None = None,
    probe_class: str | None = None,
    profile: Profile,
    classes: Iterable[str] | None = None,
    flags_present: Callable[[], Iterable[str]] | None = None,
    default_mode: str | None = None,
) -> Runner:
    """For a request exactly one machine may carry out (it changes something): ask every
    machine the read-only ``probe(request)`` at once (exit 0: "it is here"), then send the
    request to the one that said yes, and to no other.

    ``probe_match`` is the ``match`` of the rule of ``profile`` (the server's, as given to
    :func:`mk_tools`) that serves the probe, and ``profile`` says its class (``probe_class``
    may only repeat it). That class must be one the server offers (``classes``, as
    :func:`mk_tools` takes them: the profile's ``serve`` classes, else reading only), or this
    is refused when built. Pass the same ``classes`` as to :func:`mk_tools`: this checks the
    operator's own wiring, it cannot see what the server was given. At each call, before any
    machine is asked, the probe is checked as a tool's own call is: its words must be decided
    by that rule (not a longer one), and its class must be served over MCP (:func:`mcp_refusal`, with ``flags_present`` and
    ``default_mode`` as :func:`mk_tools` takes them); a class served by ``confirm`` or ``off``
    is refused when this is built. The probe then goes out expecting that rule, class and mode,
    so a gate that receives them (a local runner, or ``ssh_runner(mark=True)``; unmarked,
    nothing travels) refuses it when it would decide it otherwise; the request itself keeps
    the caller's expected rule. ``none_status`` is the probe command's own "not here"
    (:data:`RESERVED_STATUSES` are refused when this is built); ``is_none(answer)`` can ask
    for more than the status (say, the command's own words on stderr). Each runner must be
    one machine: a :func:`fan_out`, :func:`with_fallback` or :func:`routed_runner` part may hide
    a machine it could not reach, so it is refused when this is built
    (a wrapper must keep the mark: :data:`COMPOSITE_ATTR`). Build the probe from the same
    words the request names, or check the yes with ``confirms``.

    The probe and the checks (``confirms``, ``is_none``, ``is_down``, ``is_refusal``, and
    ``flags_present``) are the operator's: one that raises answers with a refusal naming only
    the exception's type, never its message, which goes to no log either.

    Sent only when exactly one machine said yes and every other one was checked (it said
    ``none_status``): a machine that could not be checked (down, late, refused, failed, or a
    yes ``confirms(request, answer)`` rejects) may be the one, so a single yes beside it is
    not enough. Otherwise nothing is sent and the answer names each machine and why:
    several yeses or a single yes beside an unchecked machine is ``ambiguous_status``
    (default a refusal: the caller must narrow the request, say by naming the machine
    through :func:`routed_runner`); no yes is ``none_status``, or a refusal when every
    machine refused. With no yes and a machine that could not be checked, the status says
    which way (:data:`LATE`, :data:`UNREACHABLE` or its own failure), never ``none_status``.
    The send waits for its runner, whose own timeout applies; a ``send_deadline`` answers
    :data:`LATE` after that many seconds instead, with a note that it may still run there
    (it is not stopped), so the caller does not repeat it blindly. The target may move between the probe and the send: the send then fails with
    the command's own error.

    >>> from hatchway.policy import Profile
    >>> has = Profile.from_dict({"rule": [{"match": ["has"], "argv": ["true"], "max_positional": 1}]})
    >>> sent = []
    >>> def machine(name, has):
    ...     def run(request):
    ...         if request.startswith("has "):
    ...             return Result(0 if has else 3, "", "" if has else "not here")
    ...         sent.append(name)
    ...         return Result(0, f"done on {name}", "")
    ...     return run
    >>> send = probe_then_send({"a": machine("a", False), "b": machine("b", True)},
    ...                        probe=lambda r: "has " + r.split(maxsplit=1)[1],
    ...                        probe_match=["has"], none_status=3, profile=has)
    >>> send("tell x").out, sent
    ('done on b', ['b'])
    >>> both = probe_then_send({"a": machine("a", True), "b": machine("b", True)},
    ...                        probe=lambda r: "has x", probe_match=["has"], none_status=3,
    ...                        profile=has)
    >>> r = both("tell x"); r.status, r.err.splitlines()[0], sent
    (126, 'Nothing was sent: more than one machine said yes:', ['b'])
    """
    _check_combinator_args(runners, none_status)
    if isinstance(probe_match, str) or not tuple(probe_match):
        raise ValueError("probe_match is the probe rule's match: a non-empty list of words")
    names, probe_rule = list(runners), tuple(probe_match)
    rule = _probe_rule(profile, probe_rule, probe_class)
    offered = _served_classes(profile, classes)
    if rule.klass not in offered:
        raise ValueError(
            f"the probe's class {rule.klass!r} is not one this server offers "
            f"({sorted(offered)}): pass classes= as to mk_tools"
        )
    if flags_present is not None:  # the operator's: guarded like the checks below
        operators_flags = flags_present

        def flags_present():
            return _operators_call(
                "the flags_present check", lambda: flag_names(operators_flags())
            )

    default_mode, refuse = _mcp_checks(
        profile, flags_present=flags_present, default_mode=default_mode
    )
    served_as = mcp_mode(rule, profile, default=default_mode)
    if served_as not in ("on", "flag"):
        raise ValueError(
            f"the probe's class {rule.klass!r} is served over MCP as {served_as!r}: a probe "
            "cannot be put to a person, and an 'off' class is never served"
        )

    # the operator's checks: a raise is a refusal, never a raise out of the tool
    confirms = _guarded("the confirms check", confirms)
    is_none = _guarded("the is_none check", is_none)
    is_down = _guarded("the is_down check", is_down)
    is_refusal = _guarded("the is_refusal check", is_refusal)

    def run(request: str) -> Result:
        try:
            return _run(request)
        except _OperatorFailed as failed:
            return failed.result

    def refused(what: str, why: str) -> Result:
        # no machine is asked, so no gate logs it: the kind goes to this server's log, and
        # nothing of the request
        _log.warning("a probe of %s was refused, before any gate: %s", list(rule.match), what)
        return Result(REFUSED, "", f"hatchway: refused: {why}\n")

    def _run(request: str) -> Result:
        # checked here as a tool's own call is (mk_tool), before any machine is asked: the
        # words must be the probe rule's (not a longer rule), and its class served over MCP;
        # a runner without a marker carries neither to the machine
        asked = _operators_call("the probe", probe, request)
        if not isinstance(asked, str):
            return refused(
                "it is no request", f"the probe gave {type(asked).__name__}, not a request"
            )
        try:
            words = shlex.split(asked)
        except ValueError:
            words = []
        if profile.rule_for(words) is not rule:
            return refused(
                "its words are another rule's",
                f"the probe {asked[:80]!r} is not {list(rule.match)}",
            )
        if why := refuse(rule):
            return refused("its class is not served over MCP", f"the probe: {why}")
        # _gather copies these into each probe part: the probe's own rule, class and mode,
        # not the request's
        token, klass = _EXPECT.set(probe_rule), _EXPECT_CLASS.set(rule.klass)
        mode = _EXPECT_MODE.set(served_as)
        try:
            answers = _gather(runners, asked, deadline=probe_deadline)
        finally:
            _EXPECT_MODE.reset(mode)
            _EXPECT_CLASS.reset(klass)
            _EXPECT.reset(token)
        yes = [
            n
            for n in names
            if answers[n].status == 0 and (confirms is None or confirms(request, answers[n]))
        ]
        checked = [
            n
            for n in names
            if answers[n].status == none_status
            and (is_none is None or is_none(answers[n]))
            and not is_down(answers[n])
            and not is_refusal(answers[n])
        ]
        others = [n for n in names if n not in yes and n not in checked]

        def lines(which: list[str]) -> str:
            return "".join(
                _part_line(
                    n,
                    answers[n],
                    is_down=is_down,
                    is_refusal=is_refusal,
                    none_status=none_status if n in checked else None,
                )
                if answers[n].status != 0
                else f"[{n}] said yes" + ("" if n in yes else ", for something else") + "\n"
                for n in which
            )

        if len(yes) == 1 and not others:
            (name,) = yes
            if send_deadline is None:  # the runner's own timeout: nothing left running
                try:
                    return runners[name](request)
                except Exception as e:  # noqa: BLE001 - an answer, never the raise itself
                    return Result(
                        1,
                        "",
                        f"[{name}] sending failed ({type(e).__name__}): it may have run "
                        "there; check before sending it again\n",
                    )
            result = _gather({name: runners[name]}, request, deadline=send_deadline)[name]
            if result.status == LATE:
                return Result(
                    LATE,
                    "",
                    f"[{name}] sent, and no answer within {send_deadline:g}s: it may still "
                    "run there; check before sending it again\n",
                )
            return result
        if len(yes) > 1:
            head = "Nothing was sent: more than one machine said yes:\n"
            return Result(ambiguous_status, "", head + lines(yes + others))
        if yes:
            head = (
                "Nothing was sent: one machine said yes, but another could not be checked:\n"
            )
            return Result(ambiguous_status, "", head + lines(yes + others))
        if not others:
            return Result(none_status, "", "No machine has it:\n" + lines(names))
        if all(is_refusal(answers[n]) for n in names):
            return Result(REFUSED, "", "Every machine refused:\n" + lines(names))
        head = "Nothing was sent: no machine said yes, and not every one could be checked:\n"
        status = _unchecked_status(
            [answers[n] for n in others], none_status=none_status, is_down=is_down
        )
        return Result(status, "", head + lines(names))

    return _composite(run)


def fan_out(
    runners: Mapping[str, Runner],
    *,
    label: Callable[[str, str], str] = tag_lines,
    is_down: Callable[[Result], bool] = unreachable,
    deadline: float = DFLT_FAN_OUT_DEADLINE,
    ttl: float = DFLT_FAN_OUT_TTL,
    clock: Callable[[], float] = time.monotonic,
) -> Runner:
    """Ask every runner at once and merge their answers, each part labelled with its name.

    Where :func:`with_fallback` asks a second machine only when the first is down,
    ``fan_out`` asks all of them, for questions every machine answers about itself (its
    own sessions). The parts come back in the order of ``runners``, each through
    ``label`` (default :func:`tag_lines`). A part that could not be reached, was refused,
    was busy, failed, or took longer than ``deadline`` seconds does not fail the call: it
    is named on a line of its own at the end, so the reader knows whose answer is missing
    rather than reading a partial list as whole. A part that answered nothing is named too.

    The call fails only when no part answered: then the status is a refusal if any part
    refused, else the first part's that reached its machine, and the error names every part.

    The merged answer is reused for ``ttl`` seconds for the same request, so a long answer
    read page by page (``offset``) does not shift under the reader. ``ttl=0`` turns it off.
    Only use ``fan_out`` for reads: a request that changes something must go to one runner.

    >>> up = lambda r: Result(0, "busy  a\\n", "")
    >>> down = lambda r: Result(UNREACHABLE, "", "ssh: connect to host x: Operation timed out")
    >>> print(fan_out({"mac": down, "tw": up})("crowsnest roster").out, end="")
    [tw] busy  a
    [mac] (did not answer: ssh: connect to host x: Operation timed out)
    """
    names = list(runners)
    # keyed on what the call expects as well as its words: a cached answer must not stand in
    # for a call another tool makes with another rule, class or mode (the gate checks each)
    cache: dict[tuple, tuple[float, Result]] = {}

    def gather(request: str) -> list[Result]:
        answers = _gather(runners, request, deadline=deadline)
        return [answers[n] for n in names]

    def merge(results: list[Result]) -> Result:
        parts, missing = [], []
        for name, result in zip(names, results):
            if result.status != 0:
                missing.append(f"[{name}] ({_why_not(result, is_down=is_down)})\n")
            elif result.out.strip():
                parts.append(label(name, result.out))
            else:
                missing.append(f"[{name}] (nothing)\n")
        if any(r.status == 0 for r in results):
            return Result(0, "".join(parts + missing), "")
        statuses = [r.status for r in results if not is_down(r)] or [r.status for r in results]
        status = REFUSED if REFUSED in statuses else (statuses[0] if statuses else 1)
        return Result(status, "", "".join(missing))

    def run(request: str) -> Result:
        now = clock()
        key = (request, _EXPECT.get(), _EXPECT_CLASS.get(), _EXPECT_MODE.get())
        hit = cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
        result = merge(gather(request))
        if ttl > 0:
            for k in [k for k, (t, _) in cache.items() if now - t >= ttl]:
                cache.pop(k, None)
            cache[key] = (now, result)
        return result

    return _composite(run)


def _param_name(flag: str) -> str:
    name = re.sub(r"[^0-9A-Za-z_]", "_", flag.lstrip("-"))
    return name + "_" if keyword.iskeyword(name) or not name.isidentifier() else name


def tool_name(rule: Rule) -> str:
    """The MCP name of a rule: its ``tool`` key, else its words joined by underscores."""
    return policy_tool_name(rule.tool, rule.match)


def _bool_flags(rule: Rule) -> list[str]:
    """One parameter per flag, preferring the long spelling when there is one.

    A profile lists ``-q`` and ``--quiet`` separately and cannot say they are the same
    flag, so a short flag is offered only when the rule has no long flag at all.
    """
    long = sorted(f for f in rule.flags if f.startswith("--"))
    return long or sorted(rule.flags)


def _page(text: str, *, offset: int, max_chars: int) -> str:
    total = len(text)
    chunk = text[offset : offset + max_chars]
    rest = total - offset - len(chunk)
    if offset or rest > 0:
        end = offset + len(chunk)
        more = f"; call again with offset={end} for more]" if rest > 0 else "]"
        chunk += f"\n[characters {offset}-{end} of {total}{more}"
    return chunk


def _answer(result: Result, *, offset: int, max_chars: int) -> str:
    if result.status == REFUSED:
        # the gate's own line says "hatchway: refused: ...": one "refused:" is enough
        said = result.err.strip().removeprefix("hatchway: refused:").strip()
        return f"refused: {said or 'not allowed'}"
    if result.status != 0:
        detail = (result.err.strip() or result.out.strip())[-800:]
        return f"failed (exit {result.status}): {detail}"
    return _page(result.out or "(nothing)", offset=offset, max_chars=max_chars)


def _described(tp, text: str):
    """``tp`` carrying ``text`` as its parameter description, where pydantic can see it."""
    try:
        from pydantic import Field
    except ImportError:  # no MCP stack installed: the description is cosmetic
        return tp
    return Annotated[tp, Field(description=text)]


def mk_tool(
    rule: Rule,
    *,
    runner: Runner,
    max_chars: int = DFLT_MAX_CHARS,
    tz: str | None = None,
    refuse: Callable[[Rule], str | None] | None = None,
    confirm: Callable[[Rule, Sequence[str]], str | None] | None = None,
    rule_for: Callable[[Sequence[str]], Rule | None] | None = None,
    mode: str = "",
) -> Callable:
    """One callable for ``rule``, with a real signature, so any MCP host can type it.

    ``tz`` (an IANA name): UTC-marked times in its answers are shown in that zone, named
    (:func:`hatchway.clock.localize`), so a reader does not compare UTC with their clock.

    ``refuse(rule)`` is asked at every call: a reason (the tool answers ``refused: ...``,
    nothing runs) or ``None``. :func:`mk_tools` fills it with :func:`mcp_refusal`.

    ``confirm(rule, words)`` is asked at every call once the request words are built, and
    answers like ``refuse`` (:func:`mk_tools` fills it with :func:`confirmation_refusal`).

    ``rule_for(words)`` is the rule the gate will pick for the request (:func:`mk_tools`
    fills it with the profile's ``rule_for``): a call it decides with another rule is
    refused, since the tool's positional values could otherwise spell a longer rule (a read
    tool's ``["close", "5"]`` running ``gh issue close``) whose class is not served here.
    The deciding gate checks the same with its own profile: the call carries ``rule.match``
    to the runner (``_EXPECT``), which hands it to the gate.

    ``mode`` (the MCP mode this tool serves the rule in, :func:`mcp_mode` on this machine;
    :func:`mk_tools` fills it) travels the same way and the gate refuses a request its own
    profile and ``[mcp] default`` would reach in another mode. ``""``: not sent.
    """
    flags = {_param_name(f): f for f in _bool_flags(rule)}
    value_flags = {}
    for vf in rule.value_flags:
        spelled = next((n for n in vf.names if n.startswith("--")), vf.names[0])
        value_flags[_param_name(spelled)] = spelled
    many = rule.max_positional > 1
    has_args = rule.max_positional > 0
    arg_doc = rule.arg or ("names" if many else "a name")
    params = []
    positional = rule.param or ("args" if many else "name")
    if has_args:
        required = rule.min_positional > 0
        if many:
            ann = _described(list[str], arg_doc)
            default = inspect.Parameter.empty if required else []
        else:
            ann = _described(str, arg_doc)
            default = inspect.Parameter.empty if required else ""
        params.append(inspect.Parameter(positional, _KW, default=default, annotation=ann))
    for pname in flags:
        params.append(inspect.Parameter(pname, _KW, default=False, annotation=bool))
    for pname, spelled in value_flags.items():
        vf = rule.value_flag(spelled)
        if vf is not None and vf.required:
            params.append(inspect.Parameter(pname, _KW, annotation=str))
        else:
            params.append(inspect.Parameter(pname, _KW, default=None, annotation=str | None))
    pages = rule.klass == "read"  # paging re-runs the command: never for one that writes
    if pages:
        params.append(
            inspect.Parameter(
                "offset",
                _KW,
                default=0,
                annotation=_described(int, "where to resume a long answer (it says when)"),
            )
        )

    def refused(what: str, why: str) -> str:
        """The refusal, and a line of it in the server's log: the gate, which logs every call
        it gets, never sees this one. The line names no value of the call (``why`` may)."""
        client = printable(client_label()) or "a client that says nothing of itself"
        _log.warning("refused %s to %s, before the gate: %s", tool_name(rule), client, what)
        return f"refused: {why}"

    def tool(**kw) -> str:
        if refuse is not None and (why := refuse(rule)):
            return refused("its class is not served over MCP", why)
        words = list(rule.match)
        words += [flag for p, flag in flags.items() if kw.get(p)]
        for p, flag in value_flags.items():
            if kw.get(p) not in (None, ""):
                words += [flag, str(kw[p])]
        names = kw.get(positional)
        if names:
            words += list(names) if many else [names]
        if rule_for is not None and rule_for(words) is not rule:
            return refused(
                "its values make another command",
                "these values make the request another command than this tool's; "
                "use that command's own tool",
            )
        if confirm is not None and (why := confirm(rule, words)):
            return refused("it was not confirmed", why)
        token, expected = _CLIENT.set(client_label()), _EXPECT.set(rule.match)
        klass, served = _EXPECT_CLASS.set(rule.klass), _EXPECT_MODE.set(mode)
        try:
            result = runner(shlex.join(words))
        finally:
            _EXPECT_MODE.reset(served)
            _EXPECT_CLASS.reset(klass)
            _EXPECT.reset(expected)
            _CLIENT.reset(token)
        if rule.reply and result.status == 0:
            result = Result(0, rule.reply.format(out=result.out.strip()), result.err)
        if tz:
            from hatchway.clock import localize

            result = Result(result.status, localize(result.out, tz), localize(result.err, tz))
        offset = max(0, int(kw.get("offset") or 0)) if pages else 0
        return _answer(result, offset=offset, max_chars=max_chars)

    tool.__name__ = tool_name(rule)
    tool.__doc__ = rule.help or " ".join(rule.match)
    tool.__signature__ = inspect.Signature(params, return_annotation=str)
    tool.__annotations__ = {p.name: p.annotation for p in params} | {"return": str}
    return tool


_KW = inspect.Parameter.KEYWORD_ONLY


def _served_classes(profile: Profile, classes: Iterable[str] | None) -> set[str]:
    """The classes offered: ``classes``, else those the profile says it serves (``serve``), else reading only.

    >>> _served_classes(Profile.from_dict({"rule": []}), "read")
    Traceback (most recent call last):
    ...
    TypeError: classes is a list of class names, not a string
    """
    if isinstance(classes, str):  # a string would be read as its letters
        raise TypeError("classes is a list of class names, not a string")
    return set(classes if classes is not None else profile.serve or DFLT_CLASSES)


def _served(profile: Profile, classes: Iterable[str] | None) -> list[Rule]:
    """The rules offered: those of :func:`_served_classes`."""
    classes = _served_classes(profile, classes)
    return [r for r in profile.rules if r.klass in classes]


def mk_tools(
    profile: Profile,
    *,
    runner: Runner,
    classes: Iterable[str] | None = None,
    max_chars: int = DFLT_MAX_CHARS,
    tz: str | None = None,
    flags_present: Callable[[], Iterable[str]] | None = None,
    default_mode: str | None = None,
    confirmer: Confirmer | None = None,
) -> list[Callable]:
    """The tools for every rule of ``profile`` in one of ``classes``, in profile order.

    ``classes`` left out: the profile's own ``serve`` classes, else reading only.

    A class left out is not offered at all; one offered is still decided by the gate,
    so a gated class whose flag is absent answers "refused" rather than running.

    A class that is not ``read`` is also refused here when its profile table says
    ``mcp = "flag"`` (or the machine's ``[mcp] default`` does) and no file ``allow-mcp-NAME``
    exists (:func:`mcp_refusal`). ``flags_present`` (``() -> set of flag file names``, called
    per call) and ``default_mode`` default to this machine's settings. :func:`mk_tool` alone
    is the unguarded primitive: build tools with this function.

    A class whose mode is ``confirm`` asks ``confirmer(question) -> bool`` at each call (the
    seam for MCP elicitation or any out-of-band approval); with none wired, or when it says
    anything but ``True`` or raises, the call is refused (:func:`confirmation_refusal`).
    """
    default_mode, refuse = _mcp_checks(
        profile, flags_present=flags_present, default_mode=default_mode
    )

    def confirm(rule: Rule, words: Sequence[str]) -> str | None:
        return confirmation_refusal(
            rule, profile, words, default=default_mode, confirmer=confirmer
        )

    tools = [
        mk_tool(
            r,
            runner=runner,
            max_chars=max_chars,
            tz=tz,
            refuse=refuse,
            confirm=confirm,
            rule_for=profile.rule_for,
            mode=mcp_mode(r, profile, default=default_mode),
        )
        for r in _served(profile, classes)
    ]
    names = [t.__name__ for t in tools]
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        raise ValueError(f"profile {profile.name!r}: two rules make the tool(s) {dupes}")
    return tools


def mk_server(
    profile: str | Profile | None = None,
    *,
    runner: Runner | None = None,
    settings: Settings | None = None,
    classes: Iterable[str] | None = None,
    max_chars: int = DFLT_MAX_CHARS,
    name: str | None = None,
    instructions: str | None = None,
    tag: str | None = None,
    tag_words: Iterable[str] = DFLT_TAG_WORDS,
    timezone: str | None = None,
    confirmer: Confirmer | None = None,
    **server_kwargs,
):
    """A ``FastMCP`` server over ``profile``'s rules.

    ``runner`` defaults to :func:`local_runner` with the same profile. ``server_kwargs``
    go to ``FastMCP`` (``auth=``, ``middleware=``): authentication belongs to whoever
    serves this over a network, not to hatchway.

    ``timezone`` (else ``$HATCHWAY_TZ``): the reader's zone, an IANA name; every UTC-marked
    time in an answer is shown in it, with the zone named (:mod:`hatchway.clock`).

    ``confirmer``: asked at each call of a class whose mode is ``confirm`` (see
    :func:`mk_tools`); left out, such a class refuses every call.

    ``tag`` is the name the client knows this connector by. When given, every tool's
    description starts with it and the instructions say to search for it
    (:func:`tagged`): a client that holds many tools offers some only through a tool
    search, which then finds all of these by one word. ``tag_words`` are the example words
    the instructions offer for that search; give your own when the default ones name tools
    this server does not have.
    """
    from fastmcp import FastMCP

    settings = settings or load_settings()
    if isinstance(profile, Profile):
        if runner is None:
            # the gate loads profiles by name: tools built from an object it cannot load
            # would be decided against a different profile
            raise ValueError(
                "a Profile object needs an explicit runner; pass its name instead"
            )
    else:
        profile = profile or settings.profile
        runner = runner or local_runner(profile=profile)
        profile = load_profile(profile, settings=settings)
    instructions = instructions if instructions is not None else profile.instructions
    timezone = timezone if timezone is not None else os.environ.get(TZ_ENV, "")
    if timezone:
        from hatchway.clock import zone

        zone(timezone)  # an unknown name fails at start, not on the first answer
    classes = classes if classes is None else tuple(classes)  # read twice
    tools = mk_tools(
        profile,
        runner=runner,
        classes=classes,
        max_chars=max_chars,
        tz=timezone or None,
        flags_present=settings.flags_present,
        default_mode=settings.mcp_default,
        confirmer=confirmer,
    )
    if tag:
        instructions, tools = tagged(tag, instructions, tools, words=tag_words)
    _keep_arguments_out_of_the_log(tools)
    _warn_of_logs_at_debug(_served(profile, classes))
    server = FastMCP(
        name or f"hatchway-{profile.name or 'profile'}",
        instructions=instructions,
        **server_kwargs,
    )
    for tool in tools:
        server.tool(tool, annotations=annotations_of(tool, profile))
    return server


#: The logger FastMCP writes a refused call on.
_CALLS_LOG = "fastmcp.server.server"
#: The same line before FastMCP 3.3, whose traceback has the mistakes.
_INVALID_IN_A_TRACEBACK = re.compile(
    r"Error validating tool (['\"]?)(?P<tool>.*)\1$", re.DOTALL
)
#: How the MCP library's lines about a message it cannot read start, by logger (``None``: the
#: root logger, on which only the lines of :data:`_LIBRARY_ON_ROOT` are its own).
_UNREAD_MESSAGE = {
    None: re.compile(
        r"Failed to validate (?:request|notification)|Message that failed validation|Response ID"
    ),
    "mcp.server.lowlevel.server": re.compile(
        r"Received exception from stream|Tool(?= .* not listed)", re.DOTALL
    ),
    "mcp.server.sse": re.compile("Failed to parse message"),
    "mcp.server.stdio": re.compile("Rejected malformed request"),
}
_LIBRARY_ON_ROOT = "mcp/shared/session.py"
#: The loggers that write arguments, or answers, at DEBUG.
_LOGS_ALL_AT_DEBUG = (
    "fastmcp.server.server",
    "fastmcp.server.mixins.mcp_operations",
    "mcp.server.sse",
    "mcp.server.streamable_http",
    "sse_starlette.sse",
)


class _ArgumentsOutOfTheLog(logging.Filter):
    """Keeps the lines FastMCP and the MCP library log about a call they refuse to what a fix needs.

    That is the tool, the argument and the kind of mistake, or that a message could not be
    read. An argument is named only when a tool built here has it (``arguments``: its names,
    by tool). A line that is not one of the library's own passes as it is.

    >>> bad = [{"type": "missing_argument", "loc": ("text",), "msg": "...", "input": "a word"},
    ...        {"type": "unexpected_keyword_argument", "loc": ("a word",), "input": 1}]
    >>> record = logging.LogRecord(_CALLS_LOG, 30, "", 0, "Invalid arguments for tool %r: %s", ("f", bad), None)
    >>> _ArgumentsOutOfTheLog({"f": {"text"}}).filter(record), record.getMessage()
    (True, "Invalid arguments for tool 'f': text (missing_argument), name withheld (unexpected_keyword_argument)")
    >>> record = logging.LogRecord("root", 30, _LIBRARY_ON_ROOT, 0, "Failed to validate request: a word", (), None)
    >>> _ArgumentsOutOfTheLog().filter(record), record.getMessage()
    (True, 'Failed to validate request: detail withheld')
    """

    def __init__(self, arguments: Mapping[str, set[str]] | None = None) -> None:
        super().__init__()
        self.arguments = dict(arguments or {})

    def _place(self, tool: str, loc: Sequence) -> str:
        """Where in the arguments of ``tool`` a mistake is, without the names it does not have."""
        if not loc or loc[0] not in self.arguments.get(tool, ()):
            return "name withheld"
        inside = (str(at) if isinstance(at, int) else "..." for at in loc[1:])
        return ".".join([str(loc[0]), *inside])

    def _mistakes(self, tool: str, detail: object) -> str:
        """The mistakes FastMCP found, each with its place when it says it (not from version 4
        on); nothing else of ``detail``, which may be the error that has them."""
        try:
            if callable(errors := getattr(detail, "errors", None)):
                detail = errors()
            if isinstance(detail, Mapping):
                found = [str(kind) for kind in detail["error_types"]]
            else:
                found = [
                    f"{self._place(tool, e.get('loc', ()))} ({e.get('type', 'invalid')})"
                    for e in detail
                ]
        except Exception:  # noqa: BLE001 - another shape, in another version
            found = []
        return ", ".join(found) or "detail withheld"

    def filter(self, record: logging.LogRecord) -> bool:
        if not isinstance(record.msg, str):
            return True
        if record.name == _CALLS_LOG:
            if record.msg.startswith("Invalid arguments"):
                args = record.args if isinstance(record.args, tuple) else ()
                tool, detail = (*args, "", None)[:2] if args else ("", None)
                said = self._mistakes(tool, detail)
                record.msg = "Invalid arguments for tool %r: %s"
                record.args = (tool, said)
            elif unread := _INVALID_IN_A_TRACEBACK.match(record.msg):
                tool = unread["tool"]
                detail = record.exc_info[1] if isinstance(record.exc_info, tuple) else None
                record.msg = "Invalid arguments for tool %r: %s"
                record.args = (tool, self._mistakes(tool, detail))
                record.exc_info = record.exc_text = None  # its text quotes the values
            return True
        on_root = record.name == logging.getLogger().name
        source = str(record.pathname).replace("\\", "/")
        if on_root and not source.endswith(_LIBRARY_ON_ROOT):
            return True
        lines = _UNREAD_MESSAGE.get(None if on_root else record.name)
        if lines and (unread := lines.match(record.msg)):
            record.msg, record.args = f"{unread.group()}: detail withheld", ()
            record.exc_info = record.exc_text = None  # its text quotes the message
        return True


def _keep_arguments_out_of_the_log(tools: Iterable[Callable] = ()) -> None:
    """Put the filter on the loggers that write such lines, once for the process, and tell it the arguments of ``tools``."""
    for name in (_CALLS_LOG, *_UNREAD_MESSAGE):
        logger = logging.getLogger(name)
        found = [f for f in logger.filters if isinstance(f, _ArgumentsOutOfTheLog)]
        if not found:
            found = [_ArgumentsOutOfTheLog()]
            logger.addFilter(found[0])
        for tool in tools if name == _CALLS_LOG else ():
            names = set(inspect.signature(tool).parameters)
            found[0].arguments[tool.__name__] = (
                found[0].arguments.get(tool.__name__, set()) | names
            )


def _warn_of_logs_at_debug(rules: Iterable[Rule]) -> None:
    """Say so when a logger that writes arguments or answers at DEBUG is at that level, and one of ``rules`` keeps its own out of the log (:func:`hatchway.gate.is_private`)."""
    loud = [n for n in _LOGS_ALL_AT_DEBUG if logging.getLogger(n).isEnabledFor(logging.DEBUG)]
    private = sorted(tool_name(rule) for rule in rules if is_private(rule))
    if loud and private:
        _log.warning(
            "at DEBUG, %s log arguments or answers, those of %s included, which this "
            "profile keeps out of the log: set them to INFO",
            ", ".join(loud),
            ", ".join(private),
        )


def tagged(
    tag: str,
    instructions: str,
    tools: Iterable[Callable],
    *,
    words: Iterable[str] = DFLT_TAG_WORDS,
) -> tuple[str, list[Callable]]:
    """``instructions`` and ``tools`` marked with the connector's name ``tag``.

    Each tool's description starts with ``"<tag>: "``, and the instructions end with how
    to find a tool the client has not loaded: search its tools for ``tag`` and a word.
    ``words`` are the words offered. Name what this server has: a word it lacks sends the
    client's search to some other connector's tools.

    >>> def f(): "Read one file."
    >>> text, (g,) = tagged("Fleet", "Tools.", [f])
    >>> g.__doc__
    'Fleet: Read one file.'
    >>> text.endswith("(session, repo, issue, reminder, pile, handoff, message).")
    True
    >>> tagged("Voice", "", [], words=["style", "note"])[0].endswith("(style, note).")
    True
    """
    tag = " ".join(str(tag).split())
    if not tag:
        raise ValueError("a tag is the connector's name, not blank")
    for tool in tools:
        tool.__doc__ = f"{tag}: {tool.__doc__ or ''}".rstrip()
    hint = (
        f"If a {tag} tool you need is not in your tool list, search your tools for "
        f"'{tag}' and a word for what you need ({', '.join(words)})."
    )
    return (f"{instructions.rstrip()}\n{hint}" if instructions else hint), list(tools)


def annotations_of(tool: Callable, profile: Profile) -> dict:
    """The MCP annotations a client sees for ``tool``: ``readOnlyHint`` for a rule of
    class ``read``, and for any other class ``destructiveHint`` from that class's
    ``destructive`` key (default true, as MCP assumes for a tool that is not read-only).

    A client such as claude.ai asks its person before calling a destructive-looking tool,
    so a class that only adds (a note, a reminder, an issue held by a publication check)
    says ``destructive = false``, and the person is asked only for what deserves it.
    """
    rule = next(r for r in profile.rules if tool_name(r) == tool.__name__)
    if rule.klass == "read":
        return {"readOnlyHint": True}
    destructive = profile.classes.get(rule.klass, {}).get("destructive", True)
    return {"readOnlyHint": False, "destructiveHint": bool(destructive)}
