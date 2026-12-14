"""Keep a reverse tunnel up, so a server can reach this machine's gate through loopback.

A machine with no inbound route (a laptop behind NAT, a server that is not on the tailnet)
opens ``ssh -N -R 127.0.0.1:PORT:127.0.0.1:22 SERVER`` and keeps it up; the server's MCP
transport (:mod:`hatchway.mcp`, ``ssh_runner``) then reaches this machine's sshd, and so
its gate, at ``127.0.0.1:PORT`` on the server. This module renders and installs that job as
a launchd agent (macOS) or a systemd user unit (Linux), the way ``hatchway schedule`` does
for the snapshot, and reports whether the far end is listening.

Anyone who can log in on the server can reach this machine's whole sshd through that port, so
the protection is the confined key (forced command, ``restrict``), not the port. The far end asks for loopback only; a server whose sshd says ``GatewayPorts yes`` binds every address anyway, which ``tunnel_status`` reports as ``exposed``. What can be done through
the tunnel is still only what the confined key's forced command allows, and the key line
should carry ``from="127.0.0.1,::1"`` (``hatchway authorize --from 127.0.0.1,::1``), since
that is where a connection through the tunnel appears to come from.

Every function that touches the system takes ``run`` (default ``subprocess.run``), ``home``
and ``platform``, so tests assert on the rendered text and the commands without loading a job.

>>> "-R 127.0.0.1:2222:127.0.0.1:22" in " ".join(tunnel_argv("host", 2222))
True
"""

from __future__ import annotations

import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from hatchway import jobs
from hatchway.jobs import load_user_job

__all__ = ["install_tunnel", "remove_tunnel", "tunnel_argv", "tunnel_status", "tunnel_units"]

LABEL_PREFIX = "io.github.hatchway.tunnel"
DFLT_LOCAL_PORT = 22
#: A server is a host name or ``user@host`` (or an ssh alias): never something ssh would read as an option.
_SERVER_RE = re.compile(
    r"(?:[A-Za-z0-9_][A-Za-z0-9._-]{0,63}@)?[A-Za-z0-9_][A-Za-z0-9._-]{0,254}"
)
SSH_OPTIONS = (
    "-N",
    "-o", "BatchMode=yes",
    "-o", "ExitOnForwardFailure=yes",
    "-o", "ServerAliveInterval=30",
    "-o", "ServerAliveCountMax=3",
    # never through a shared master connection: the forward must live and die with this job
    "-o", "ControlPath=none",
)  # fmt: skip
THROTTLE_S = 30


def _check(server: str, port: int, local_port: int) -> None:
    if not _SERVER_RE.fullmatch(server or ""):
        raise ValueError(
            f"{server!r} is not a server name or user@host (it may not start with '-')"
        )
    for what, value in (("port", port), ("local port", local_port)):
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 65535:
            raise ValueError(f"{what} {value!r} is not 1-65535")


def label(server: str, port: int) -> str:
    """The launchd label (and systemd unit stem) of the tunnel to ``server`` on ``port``.

    The slug folds every character but letters, digits and dots to ``-``, so ``me@host`` and
    ``me-host`` share a label: :func:`install_tunnel` and :func:`remove_tunnel` refuse a job
    file that names another server (:func:`installed_server`) rather than replace it.

    >>> label("me@host.example", 2222)
    'io.github.hatchway.tunnel-me-host.example-2222'
    """
    slug = re.sub(r"[^A-Za-z0-9.]+", "-", server).strip("-")
    return f"{LABEL_PREFIX}-{slug}-{port}"


def installed_server(path: str | Path) -> str | None:
    """The server the tunnel job file at ``path`` connects to, or ``None`` if it cannot be read.

    >>> import tempfile
    >>> with tempfile.TemporaryDirectory() as d:
    ...     [(f, t)] = tunnel_units("me@host", 2222, home=d, platform="linux").items()
    ...     _ = Path(f).parent.mkdir(parents=True)
    ...     _ = Path(f).write_text(t)
    ...     installed_server(f)
    'me@host'
    """
    path = Path(path)
    try:
        if path.suffix == ".plist":
            import plistlib

            args = plistlib.loads(path.read_bytes())["ProgramArguments"]
            server = args[-1] if isinstance(args, list) and args else None
            return server if isinstance(server, str) and server else None
        m = re.search(
            r"^Description=hatchway reverse tunnel to (\S+) \(", path.read_text(), re.MULTILINE
        )
        return m.group(1) if m else None
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None


def installed_ssh(path: str | Path, *, home: str | Path | None = None) -> str | None:
    """The ssh program the tunnel job file at ``path`` runs, or ``None``, and the caller uses its own.

    ``None`` unless this process may take a job file's word (:func:`_trusts_job_files`): never
    as root, since what a job file names would run as root (``sudo hatchway tunnel status``)
    and a user can make a file root owns say what they like (a symlink to
    ``/proc/PID/environ``), so no ownership check of the file makes it root's word; and never
    as one user reading another's home (``sudo -u other`` keeping ``HOME``). Otherwise see
    :func:`_job_ssh`.
    """
    return _job_ssh(path, home=home) if _trusts_job_files(home) else None


def _trusts_job_files(home: str | Path | None = None) -> bool:
    """Whether a job file's ssh may run in this process: one plain, non-root user in its own home.

    The real, effective and saved user ids must be one non-zero id (with a real or saved id
    of 0 a child can take root back), and the home the job files are read from must be that
    user's home in the password database (``sudo -u other`` keeps the invoker's ``HOME``, and
    the invoker would choose the ssh ``other`` runs). Where there is no saved id (macOS), the
    real and effective ids; where there are no user ids at all (Windows), True.
    """
    if not hasattr(os, "geteuid"):
        return True
    ids = os.getresuid() if hasattr(os, "getresuid") else (os.getuid(), os.geteuid())
    if 0 in ids or len(set(ids)) != 1:
        return False
    try:
        import pwd

        own = pwd.getpwuid(ids[0]).pw_dir
    except (ImportError, KeyError):  # a uid with no entry has no home to trust
        return False
    used = Path(home).expanduser() if home else Path.home()
    return os.path.realpath(used) == os.path.realpath(own)


def _job_ssh(path: str | Path, *, home: str | Path | None = None) -> str | None:
    """The ssh program the tunnel job file at ``path`` runs, or ``None`` if it cannot be read.

    The job runs the path written into it at install time, which may not be the ``ssh`` that
    is first on a later ``PATH``; a status check reads the configuration with this one. A
    plist's ``Program`` key wins over ``ProgramArguments``; a systemd unit's one
    ``ExecStart`` left in force counts (``ExecStart=`` alone resets the list; two in force is no ssh), in the unit or in a drop-in
    beside it (``NAME.service.d/*.conf``; drop-ins in systemd's other folders are not read),
    its first word read as systemd reads it (:func:`_systemd_words`), without its
    prefixes (``-@+!:``), ``%h`` being ``home``. Only an absolute path whose name is ``ssh``
    counts: anything else (an ``env`` or ``sh -c`` wrapper, ``ssh-keygen``, a value of the
    wrong type) is ``None``.

    >>> import tempfile
    >>> for platform in ("linux", "darwin"):
    ...     with tempfile.TemporaryDirectory() as d:
    ...         [(f, t)] = tunnel_units("me@host", 2222, home=d, platform=platform, ssh="/opt/my ssh/ssh").items()
    ...         _ = Path(f).parent.mkdir(parents=True)
    ...         _ = Path(f).write_text(t)
    ...         print(_job_ssh(f))
    /opt/my ssh/ssh
    /opt/my ssh/ssh
    """
    path = Path(path)
    try:
        if path.suffix == ".plist":
            import plistlib

            job = plistlib.loads(path.read_bytes())
            program = job.get("Program") or (job.get("ProgramArguments") or [None])[0]
        else:
            program = _exec_start_program(path, home=home)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None
    if not isinstance(program, str) or not program.startswith("/") or "\0" in program:
        return None
    return program if Path(program).name in ("ssh", "ssh.exe") else None


def _unit_texts(path: Path) -> list[str]:
    """The texts of a unit and of the drop-ins beside it, in systemd's order."""
    folder = path.parent / f"{path.name}.d"
    drop_ins = sorted(folder.glob("*.conf")) if folder.is_dir() else []
    return [p.read_text() for p in (path, *drop_ins)]


def _exec_start_program(path: Path, *, home: str | Path | None = None) -> str | None:
    r"""The program of the ExecStart that systemd keeps from a unit and its drop-ins.

    Read as systemd reads it (``config_parse_exec``): only ``[Service]`` counts; a comment
    line (``#`` or ``;``) is dropped before a line ending in ``\`` is joined to the next;
    ``ExecStart=`` alone empties the list; a lone ``;`` separates two commands; each word is
    unquoted and unescaped (an escape systemd does not know is kept as written), then its
    specifiers expanded (``%h`` is ``home``, ``%%`` is ``%``). A program path systemd
    refuses (a quote left open in its command, a backslash, a quote, a glob or a control
    character in it) fails the unit, unless its command's prefix has a ``-``, which drops
    that command and the rest of its line. ``None`` when the unit fails, or when other than
    one command is left in force (the tunnel's unit is a simple service, and systemd refuses
    one with two), so no ssh of it ever runs.

    >>> import tempfile
    >>> with tempfile.TemporaryDirectory() as d:
    ...     f = Path(d) / "t.service"
    ...     _ = f.write_text('[Service]\nExecStart=/usr/bin/ssh h\nExecStart=\nExecStart = "/opt/a\\x20b/ssh" \\q h\nExecStart=-/x\\q/ssh\n')
    ...     _exec_start_program(f)
    '/opt/a b/ssh'
    """
    commands: list[str] = []
    for text in _unit_texts(path):
        section = ""
        lines = [line for line in text.split("\n") if not line.lstrip().startswith(("#", ";"))]
        for line in re.sub(r"\\\n", " ", "\n".join(lines)).split("\n"):
            line = line.strip()
            if line.startswith("[") and line.endswith("]"):
                section = line[1:-1]
            elif section == "Service" and (m := re.fullmatch(r"ExecStart\s*=\s*(.*)", line)):
                if not m[1]:
                    commands = []  # `ExecStart=` alone empties the list
                    continue
                try:
                    kept = _exec_programs(m[1], home=home)
                except _UnitFails:
                    return None  # systemd fails the unit: nothing starts
                commands += kept
    return commands[0] if len(commands) == 1 else None  # more than one: no ssh starts


class _UnitFails(Exception):
    """An ExecStart value that makes systemd fail the whole unit."""


def _exec_programs(value: str, *, home: str | Path | None = None) -> list[str]:
    r"""The program of each command of one ExecStart value that systemd keeps.

    A command systemd cannot take ends the value: the commands before it are kept, it and
    the rest dropped when its prefix has a ``-`` (or a quote is left open in its first
    word), else :class:`_UnitFails`.

    >>> _exec_programs(r"/a/ssh h ; -/b\q/ssh ; /c"), _exec_programs(r"/a/ssh h ; '/b c")
    (['/a/ssh'], ['/a/ssh'])
    """
    try:
        words, cut = _systemd_words(value), False
    except _BadWord as bad:  # a quote left open: the command it is in never completes
        words, cut = bad.words, True
    commands: list[list[str]] = [[]]
    for word in words:
        if word is None:
            commands.append([])
        else:
            commands[-1].append(word)
    last = commands.pop() if cut else None
    kept: list[str] = []
    for command in filter(None, commands):
        prefix = _prefix(command[0])
        program = _expand_specifiers(command[0][len(prefix) :], home=home)
        if not _path_is_safe(program):
            if "-" in prefix:
                return kept
            raise _UnitFails(program)
        kept.append(program)
    if last is not None and last and "-" not in _prefix(last[0]):
        raise _UnitFails(value)  # a quote left open after a command's first word
    return kept  # (one left open in a first word: systemd ignores the rest)


def _prefix(word: str) -> str:
    """The run of ExecStart prefixes (``-@+!:``) a command's first word starts with."""
    return re.match(r"[-@+!:]*", word)[0]


def _path_is_safe(program: str) -> bool:
    r"""Whether systemd takes ``program`` as a command's path (``string_is_safe``).

    >>> [_path_is_safe(p) for p in ("/a b/ssh", "/a\\b", "/[x]/ssh", "/a\tb", "")]
    [True, False, False, False, False]
    """
    return bool(program) and not re.search(r"[\x00-\x1f\x7f\\\"'*?\[\]\ud800-\udfff]", program)


def _expand_specifiers(value: str, *, home: str | Path | None = None) -> str:
    """One unescaped word with ``%h`` (``home``) and ``%%`` expanded, any other specifier left as written.

    >>> _expand_specifiers("%h/bin/ssh %% %x", home="/u")
    '/u/bin/ssh % %x'
    """
    specifiers = {"%": "%", "h": str(Path(home).expanduser() if home else Path.home())}
    return re.sub(r"%(.)", lambda m: specifiers.get(m[1], m[0]), value)


#: systemd's one-letter C escapes (``\s`` is a space).
_C_ESCAPES = {
    "a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v",
    "s": " ", "\\": "\\", '"': '"', "'": "'",
}  # fmt: skip
#: A numeric C escape: ``\xNN`` and ``\NNN`` (octal) are bytes, ``\uNNNN``/``\UNNNNNNNN`` characters.
_C_NUMERIC = re.compile(
    r"x([0-9A-Fa-f]{2})|([0-3][0-7]{2})|u([0-9A-Fa-f]{4})|U([0-9A-Fa-f]{8})"
)


def _c_escape(line: str, at: int) -> tuple[bytes, int] | None:
    """The bytes of the C escape starting at ``line[at]`` (after its backslash) and where it ends; ``None`` if systemd does not know it."""
    if m := _C_NUMERIC.match(line, at):
        hexa, octal, u4, u8 = m.groups()
        if hexa or octal:
            byte = int(hexa, 16) if hexa else int(octal, 8)
            return (bytes([byte]), m.end()) if byte else None  # a NUL is refused
        try:
            char = chr(int(u4 or u8, 16))
            return (char.encode(), m.end()) if char != "\0" else None
        except (ValueError, UnicodeEncodeError):
            return None
    if line[at] in _C_ESCAPES:
        return _C_ESCAPES[line[at]].encode(), at + 1
    return None


class _BadWord(ValueError):
    """An ExecStart value systemd cannot split: ``words`` are those before the bad one."""

    def __init__(self, why: str, *, words: list[str | None]):
        super().__init__(why)
        self.words = words


def _systemd_words(line: str) -> list[str | None]:
    r"""The words of an ExecStart value, each unquoted and C-unescaped as systemd reads it.

    A lone unquoted ``;`` (a command separator) is ``None``. An escape systemd does not
    know (``\q``, a NUL, a trailing backslash) is kept as written, as its relaxed retry does;
    bytes that are not UTF-8 come back as surrogates. A quote left open is a
    :class:`_BadWord` (a ``ValueError``), the one word systemd cannot split.

    >>> _systemd_words(r'"/a b/ssh" -N'), _systemd_words(r"/a\x20b\\c/ssh -N")
    (['/a b/ssh', '-N'], ['/a b\\c/ssh', '-N'])
    >>> _systemd_words(r"'/o p/s\040t' x ; /b"), _systemd_words(r"/\xc3\xa9\sb \; \q\x00\\")
    (['/o p/s t', 'x', None, '/b'], ['/é b', ';', '\\q\\x00\\'])
    """
    words: list[str | None] = []
    word, quote, started, plain, i = bytearray(), None, False, True, 0

    def end() -> None:
        text = word.decode(errors="surrogateescape")
        words.append(None if plain and text == ";" else text)
        word.clear()

    while i < len(line):
        c = line[i]
        if c == "\\":
            if i + 1 == len(line):
                word += b"\\"  # kept as written
                started, plain = True, False
                i += 1
                continue
            if not started and line[i + 1] == ";" and line[i + 2 : i + 3] in ("", " ", "\t"):
                word += b";"  # the word `\;` is a literal `;`, not a separator
                started, plain = True, False
                i += 2
                continue
            started, plain = True, False
            if escaped := _c_escape(line, i + 1):
                word += escaped[0]
                i = escaped[1]
                continue
            word += b"\\"  # an escape systemd does not know: kept as written
            i += 1
            continue
        if quote:
            if c == quote:
                quote = None
            else:
                word += c.encode()
        elif c in "\"'":
            quote, started, plain = c, True, False
        elif c in " \t":
            if started:
                end()
                started, plain = False, True
        else:
            word += c.encode()
            started = True
        i += 1
    if quote:
        raise _BadWord("a quote left open", words=words)
    if started:
        end()
    return words


def _refuse_other_server(units: Mapping[str, str], server: str) -> None:
    for path in units:
        if Path(path).exists() and (other := installed_server(path)) != server:
            raise ValueError(
                f"the job {Path(path).name} is the tunnel to {other!r}, not {server!r} "
                "(their names fold to one label); remove that one first or use another port"
            )


#: ssh_config keys that would add a forward of their own to the tunnel's connection.
FORWARD_KEYS = ("localforward", "remoteforward", "dynamicforward")
#: ssh_config keys whose value, unless the one given, changes what the tunnel's connection opens
#: (``clearallforwardings yes`` drops the tunnel's own ``-R`` too; ``tunnel`` opens a tun device)
#: (``forkafterauthentication yes`` takes the connection out of the job's control)
EXPECTED_SETTINGS = {
    "clearallforwardings": "no",
    "tunnel": "false",
    "forkafterauthentication": "no",
}


def config_forwards(
    server: str, *, ssh: str = "ssh", run: Callable = subprocess.run
) -> list[str]:
    """What the user's ssh configuration for ``server`` (``ssh -G``) adds to or clears from the
    tunnel's connection, one line each: its own forwards, ``ClearAllForwardings yes``, ``Tunnel``.

    The job cannot switch these off without also clearing its own ``-R``, so they are found here
    and refused instead. ``ssh`` is the binary the job runs, since another one may read another
    system configuration; it reads the configuration with the job's own options. A configuration
    ``ssh -G`` cannot read is refused (``ValueError``): what it would add is unknown.
    """
    argv = [ssh, "-G", *SSH_OPTIONS, server]
    try:
        p = run(
            argv, capture_output=True, text=True, errors="replace", check=False, timeout=20
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError(
            f"cannot read the ssh configuration for {server!r}: {error}"
        ) from None
    if p.returncode != 0:
        said = (p.stderr or "").strip().splitlines()[-1:] if isinstance(p.stderr, str) else []
        raise ValueError(
            f"cannot read the ssh configuration for {server!r} "
            f"(`ssh -G` exit {p.returncode}{': ' + said[0] if said else ''}; "
            "an ssh before OpenSSH 6.8 or Dropbear has no `-G`, and so cannot be checked)"
        )
    out = p.stdout if isinstance(p.stdout, str) else ""
    found = []
    for line in out.splitlines():
        key, _, value = line.strip().partition(" ")
        key = key.lower()
        if key in FORWARD_KEYS or (
            key in EXPECTED_SETTINGS and value.strip().lower() != EXPECTED_SETTINGS[key]
        ):
            found.append(line.strip())
    return found


def _refuse_config_forwards(server: str, *, ssh: str, run: Callable) -> None:
    if forwards := config_forwards(server, ssh=ssh, run=run):
        raise ValueError(
            f"the ssh configuration for {server!r} changes what the tunnel opens "
            f"({'; '.join(forwards)}): its own forwards would be opened too and kept open, "
            "and cleared forwards would clear the tunnel's: use a host entry without them "
            "(another alias, or user@host)"
        )


def tunnel_argv(
    server: str, port: int, *, local_port: int = DFLT_LOCAL_PORT, ssh: str = "/usr/bin/ssh"
) -> list[str]:
    """The ssh command that holds the tunnel: loopback on both ends."""
    _check(server, port, local_port)
    return [ssh, *SSH_OPTIONS, "-R", f"127.0.0.1:{port}:127.0.0.1:{local_port}", server]


def _xml(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def tunnel_units(
    server: str,
    port: int,
    *,
    local_port: int = DFLT_LOCAL_PORT,
    ssh: str = "/usr/bin/ssh",
    home: str | Path | None = None,
    platform: str | None = None,
) -> dict[str, str]:
    """``{path: text}`` of the launchd plist (macOS) or the systemd user unit (elsewhere)."""
    argv = tunnel_argv(server, port, local_port=local_port, ssh=ssh)
    home = Path(home).expanduser() if home else Path.home()
    name = label(server, port)
    if (platform or sys.platform) == "darwin":
        args = "".join(f"<string>{_xml(a)}</string>" for a in argv)
        plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>{name}</string>
  <key>ProgramArguments</key><array>{args}</array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>{THROTTLE_S}</integer>
</dict></plist>
"""
        return {str(home / "Library" / "LaunchAgents" / f"{name}.plist"): plist}
    exec_start = " ".join(_quote_systemd(a) for a in argv)
    unit = f"""[Unit]
Description=hatchway reverse tunnel to {server} (far end 127.0.0.1:{port})

[Service]
ExecStart={exec_start}
Restart=always
RestartSec={THROTTLE_S}

[Install]
WantedBy=default.target
"""
    return {str(home / ".config" / "systemd" / "user" / f"{name}.service"): unit}


def _quote_systemd(arg: str) -> str:
    """One ExecStart word: ``%`` and ``$`` are expanded by systemd even inside quotes, so they are doubled.

    >>> _quote_systemd('/a b/%h$X"')
    '"/a b/%%h$$X\\\\""'
    >>> _quote_systemd("-N")
    '-N'
    """
    arg = arg.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    return f'"{arg}"' if re.search(r"[\s\"'\\]", arg) else arg


def _platform(platform: str | None) -> str:
    plat = platform or sys.platform
    if plat != "darwin" and not plat.startswith("linux"):
        raise ValueError(
            f"no launchd or systemd on {plat!r}: run the ssh command (see --dry-run) from a supervisor"
        )
    return plat


def _uid() -> int:
    return os.getuid()


def _cancel_old_master(
    server: str, port: int, local_port: int, *, ssh: str, run: Callable
) -> None:
    """Ask a shared master connection (``ControlMaster auto``) to drop this tunnel's forward.

    A job installed before ``ControlPath=none`` may have left a master holding the server's
    port, which makes the new job fail ``ExitOnForwardFailure`` every restart. Nothing to
    cancel is the usual case, so the result is ignored.
    """
    forward = f"127.0.0.1:{port}:127.0.0.1:{local_port}"
    try:
        run(
            [ssh, "-O", "cancel", "-R", forward, server],
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def _installed_forward(
    paths, port: int, *, home: str | Path | None = None
) -> tuple[str | None, int | None]:
    """The ssh and the local port the tunnel job files at ``paths`` were installed with.

    A cancel must name the whole forward and reach the master through the same ssh (another
    ssh reads another system ``ssh_config``, so another ControlPath). Either is ``None`` when
    no file says, or when the ssh written there no longer exists (a garbage-collected store
    path): the caller then falls back to its own.
    """
    if not _trusts_job_files(home):  # as root: not even read (a planted FIFO would hang it)
        return None, None
    found = next(filter(None, (installed_ssh(p, home=home) for p in paths)), None)
    try:
        ssh = found if found and os.access(found, os.X_OK) else None
    except (ValueError, OSError):  # a name the system cannot even look up
        ssh = None
    local_port = None
    for path in paths:
        try:
            m = re.search(rf"127\.0\.0\.1:{port}:127\.0\.0\.1:(\d+)", Path(path).read_text())
            if m and 1 <= int(m.group(1)) <= 65535:
                local_port = int(m.group(1))
        except (OSError, ValueError):  # UnicodeDecodeError is a ValueError
            pass
    return ssh, local_port


def install_tunnel(
    server: str,
    port: int,
    *,
    local_port: int = DFLT_LOCAL_PORT,
    dry_run: bool = False,
    home: str | Path | None = None,
    platform: str | None = None,
    run: Callable = subprocess.run,
    ssh: str | None = None,
    which: Callable = shutil.which,
) -> dict:
    """Write the job and load it. ``dry_run`` returns the files and their text and touches nothing."""
    plat = _platform(platform)
    ssh = ssh or which("ssh") or "/usr/bin/ssh"
    units = tunnel_units(
        server, port, local_port=local_port, home=home, platform=plat, ssh=ssh
    )
    # read-only checks first, so a dry run says what the install would refuse
    jobs.refuse_steerable_units(units)  # as root; load_user_job checks again
    _refuse_other_server(units, server)
    _refuse_config_forwards(server, ssh=ssh, run=run)
    if dry_run:
        return {"dry_run": True, "files": units}
    # a reinstall over another ssh or local port must free the old job's forward, not the new
    old_ssh, old_local = _installed_forward(
        [u for u in units if Path(u).exists()], port, home=home
    )
    name = label(server, port)
    loaded = load_user_job(
        name, units, unit=f"{name}.service", restart=True, platform=plat, run=run, which=which
    )
    # after the load, so a failed install leaves the old job's forward alone; the new job
    # (own connection, restarted after 30 s) takes the port the master gives up. Nothing was
    # loaded without launchd or systemd: a tunnel run by hand keeps its forward.
    if loaded is not None:
        for forward in dict.fromkeys(
            [(ssh, local_port), (old_ssh or ssh, old_local or local_port)]
        ):
            _cancel_old_master(server, port, forward[1], ssh=forward[0], run=run)
    if loaded is None:
        loaded = "no launchd or systemd: run the ssh command yourself or from a supervisor"
    elif loaded.startswith("systemd"):
        loaded += (
            " (runs while you are logged in; `loginctl enable-linger` keeps it after logout)"
        )
    return {"files": list(units), "loaded": loaded}


def remove_tunnel(
    server: str,
    port: int,
    *,
    dry_run: bool = False,
    home: str | Path | None = None,
    platform: str | None = None,
    run: Callable = subprocess.run,
    local_port: int = DFLT_LOCAL_PORT,
    ssh: str | None = None,
    which: Callable = shutil.which,
) -> dict:
    """Stop and delete the job that listens on ``port`` (and free a shared master's forward)."""
    plat = _platform(platform)
    units = tunnel_units(server, port, home=home, platform=plat)
    present = [p for p in units if Path(p).exists()]
    jobs.refuse_steerable_units(present)  # as root, before reading them: a planted link or
    _refuse_other_server(units, server)  # FIFO would steer the unlink or hang the read
    if dry_run:
        return {"dry_run": True, "would_remove": present}
    # a cancel names the whole forward and must reach the master through the job's own ssh,
    # both read before the unit files go; it is best effort, so a unit that cannot be read or
    # holds a bad port never blocks the removal
    old_ssh, old_local = _installed_forward(present, port, home=home)
    local_port = old_local or local_port
    _check(server, port, local_port)
    ssh = ssh or old_ssh
    name = label(server, port)
    if plat == "darwin":
        run(["launchctl", "bootout", f"gui/{_uid()}/{name}"], capture_output=True, check=False)
    else:
        run(
            ["systemctl", "--user", "disable", "--now", f"{name}.service"],
            capture_output=True,
            check=False,
        )
    for path in present:
        Path(path).unlink()
    if plat != "darwin" and present:
        run(["systemctl", "--user", "daemon-reload"], capture_output=True, check=False)
    _cancel_old_master(
        server, port, local_port, ssh=ssh or which("ssh") or "/usr/bin/ssh", run=run
    )
    return {"removed": present}


def tunnel_status(
    server: str,
    port: int,
    *,
    home: str | Path | None = None,
    platform: str | None = None,
    run: Callable = subprocess.run,
    timeout: int = 20,
    ssh: str | None = None,
    which: Callable = shutil.which,
) -> dict:
    """Whether the job is installed here and whether the far end is listening on ``server`` (``None``: unknown).

    One ssh login (batch mode) asks the server both questions, so a name that resolves to
    several machines cannot answer them from two: ``nc -z 127.0.0.1 PORT`` (the tunnel being up
    and something accepting on its loopback port are one fact), then its listening sockets
    (``ss``, else ``netstat``), which say where the port is bound: ``exposed`` is True beyond
    loopback, ``None`` when they could not be read (unknown, never safe). Without ``nc`` there
    the sockets also say whether it listens; with neither, ``listening`` is ``None``.

    The ssh configuration is read again (the job reads ``~/.ssh/config`` on each restart, so a
    forward added since the install shows up only now): ``config_forwards`` lists what it adds,
    and ``config_error`` says why it could not be read. It is read here, in this shell's
    environment: a ``Match exec`` that tests differently under launchd or systemd is not seen.

    Only the far probe's own output between its marks counts: ``listening`` is the line just
    before the last begin mark, and the socket listing is what lies between the begin and the
    end mark, and the marks carry a token made for this probe, so nothing printed before the
    command ran (a login banner, even one ending in the listening line) can forge them (#118).
    """
    _check(server, port, DFLT_LOCAL_PORT)
    plat = _platform(platform)
    installed = [
        p for p in tunnel_units(server, port, home=home, platform=plat) if Path(p).exists()
    ]
    # the job runs the ssh written into its unit, so both questions are asked with that one
    # (another ssh reads another system ssh_config, so the alias may name another host); an
    # ssh that is gone since the install (a collected store path) falls back to this PATH's
    ssh = (
        ssh
        or _installed_forward(installed, port, home=home)[0]
        or which("ssh")
        or "/usr/bin/ssh"
    )
    token = new_probe_token()
    said = _far_probe(
        server, port, ssh=ssh, run=run, timeout=timeout, token=token
    ).splitlines()
    listening_mark, begin_mark, end_mark = probe_marks(token)
    sockets, listed, nc_said = "", False, False
    begins = [i for i, line in enumerate(said) if line.strip() == begin_mark]
    if begins:  # a banner comes before the begin mark: read only what follows the last one
        begin = begins[-1]
        nc_said = begin > 0 and said[begin - 1].strip() == listening_mark
        after = [line.strip() for line in said[begin + 1 :]]
        listed = end_mark in after
        if listed:
            sockets = "\n".join(said[begin + 1 : begin + 1 + after.index(end_mark)])
    bound = far_binds(sockets, port)
    if nc_said:
        listening = True
    else:  # no `nc` there, or it said no: the socket list answers, when there is one
        listening = bool(bound) if listed else None
    config_forwards_found, config_error = [], None
    try:
        config_forwards_found = config_forwards(server, ssh=ssh, run=run)
    except ValueError as error:
        config_error = str(error)
    return {
        "installed": bool(installed),
        "files": installed,
        "config_forwards": config_forwards_found,
        "config_error": config_error,
        "listening": listening,
        # True: the far sshd bound the port beyond loopback (`GatewayPorts yes` overrides the
        # 127.0.0.1 the tunnel asks for), so anyone who reaches the server reaches this sshd
        "exposed": (None if not bound else not all(is_loopback(a) for a in bound)),
        "bound": bound,
        "server": server,
        "port": port,
    }


def is_loopback(address: str) -> bool:
    """Whether a listening socket's local address is one only its own host can reach.

    >>> [is_loopback(a) for a in ("127.0.0.1", "127.0.0.2", "[::1]", "127.0.0.1%lo", "localhost")]
    [True, True, True, True, True]
    >>> [is_loopback(a) for a in ("[::ffff:127.0.0.1]", "*", "0.0.0.0", "[::]", "10.0.0.5")]
    [True, False, False, False, False]
    """
    import ipaddress

    a = address.strip("[]").split("%", 1)[0]
    if a == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(a)
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    return (mapped or ip).is_loopback


#: The server's listening sockets: ``ss`` on Linux, ``netstat`` elsewhere (run by its login shell).
FAR_SOCKETS_COMMAND = "{ ss -ltn 2>/dev/null || netstat -an 2>/dev/null; }"
#: The line the far probe prints when ``nc`` reached the port.
LISTENING_MARK = "hatchway:listening"
#: The line the far probe prints after a socket listing that succeeded: without it, whatever
#: else came out (a login banner) is not a listing.
SOCKETS_MARK = "hatchway:sockets"
#: The line the far probe prints before the socket listing: only what follows the last one is read
#: (a banner comes before it, so a banner cannot pose as the listing).
SOCKETS_BEGIN = "hatchway:sockets-begin"


#: Bytes of randomness in a probe's token (hex-encoded, so twice as many characters).
PROBE_TOKEN_BYTES = 8


def probe_marks(token: str = "") -> tuple[str, str, str]:
    """The three marks of one probe: ``(listening, sockets begin, sockets end)``.

    With a ``token`` each mark ends in ``:token``, so nothing printed before the command ran (a
    login banner) can forge one: it cannot know the token.

    >>> probe_marks()
    ('hatchway:listening', 'hatchway:sockets-begin', 'hatchway:sockets')
    >>> probe_marks("ab12")[0]
    'hatchway:listening:ab12'
    """
    return tuple(
        f"{m}:{token}" if token else m for m in (LISTENING_MARK, SOCKETS_BEGIN, SOCKETS_MARK)
    )


def new_probe_token() -> str:
    """A fresh random token for one probe (letters and digits only: it is typed into a shell)."""
    return secrets.token_hex(PROBE_TOKEN_BYTES)


def far_probe_command(port: int, *, token: str = "") -> str:
    """The one command :func:`tunnel_status` runs on the server.

    Its text is ``sh -c '...'``, so that any login shell (csh and tcsh read ``2>/dev/null``
    differently) hands the script to a POSIX shell. ``token`` goes into each mark (see
    :func:`probe_marks`); it must be letters and digits.

    >>> far_probe_command(2222).startswith("sh -c ")
    True
    >>> "hatchway:sockets:ab12" in far_probe_command(2222, token="ab12")
    True
    """
    if token and not re.fullmatch(r"[0-9A-Za-z]+", token):
        raise ValueError("a probe token is letters and digits")
    listening, begin, end = probe_marks(token)
    script = (
        f"nc -z 127.0.0.1 {int(port)} && echo {listening}; "
        f"echo {begin}; {FAR_SOCKETS_COMMAND} && echo {end}"
    )
    return f"sh -c {shlex.quote(script)}"


def _far_probe(
    server: str, port: int, *, ssh: str = "ssh", run: Callable, timeout: int, token: str = ""
) -> str:
    """What the server says to :func:`far_probe_command`, asked with ``ssh`` (``""``: it could not ask)."""
    # no forwards of its own (a RemoteForward in the config would open the very port it asks
    # about) and no shared master (ControlPersist would leave one behind)
    argv = [
        ssh,
        "-o",
        "BatchMode=yes",
        "-o",
        f"ConnectTimeout={timeout}",
        "-o",
        "ClearAllForwardings=yes",
        "-o",
        "ControlPath=none",
        server,
    ]
    try:
        p = run(
            [*argv, far_probe_command(port, token=token)],
            capture_output=True,
            text=True,
            errors="replace",  # a banner in another encoding is not a reason to fail
            timeout=timeout + 10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    # the exit status is the socket listing's; ssh's own failure (255) prints nothing to stdout
    return p.stdout if isinstance(p.stdout, str) else ""


def far_binds(sockets: str, port: int) -> list[str]:
    r"""The local addresses ``port`` listens on, from ``ss -ltn`` or ``netstat -an`` output.

    >>> far_binds("LISTEN 0 128 127.0.0.1:2222 0.0.0.0:*\nLISTEN 0 128 [::1]:2222 [::]:*", 2222)
    ['127.0.0.1', '[::1]']
    >>> far_binds("tcp4 0 0 *.2222 *.* LISTEN\ntcp4 0 0 127.0.0.1.22222 *.* LISTEN", 2222)
    ['*']
    >>> far_binds("tcp 0 0 10.0.0.5:2222 10.0.0.9:5000 ESTABLISHED", 2222)
    []
    >>> far_binds("unix 2 [ ACC ] STREAM LISTENING 123 /run/x.2222", 2222)
    []
    >>> far_binds("      *.2222               *.*                0      0 128000      0 LISTEN", 2222)
    ['*']
    >>> far_binds("      127.0.0.1.2222       *.*                0      0 128000      0 LISTEN", 2222)
    ['127.0.0.1']
    >>> far_binds("      10.0.0.5.2222   10.0.0.9.5000   64000      0 128000      0 ESTABLISHED", 2222)
    []
    >>> far_binds("SCTP:\n  *.2222   0.0.0.0   0 0 102400 0 LISTEN\nTCP: IPv6\n  ::1.2222  ::.*  0 0 128000 0 LISTEN lo0", 2222)
    ['::1']
    """
    found = []
    section = ""  # Solaris `netstat -an` groups its rows under "TCP: IPv4", "SCTP:", ...
    for line in sockets.splitlines():
        words = line.split()
        if header := re.fullmatch(r"([A-Z][A-Z0-9]*)(?:: IPv[46])?:?", line.strip()):
            section = header.group(1)
            continue
        # tcp listeners only: `ss -ltn` rows start with LISTEN, `netstat -an` rows with tcp*;
        # a unix socket's path may end in ".PORT" too
        if not words or "LISTEN" not in line.upper():
            continue
        # Solaris and illumos `netstat -an` rows have no protocol word and end with the state,
        # or with the interface after it in the IPv6 section:
        # "      *.2222    *.*    0      0 128000      0 LISTEN"
        state = [w.upper() for w in words[-2:]]
        solaris = (
            section in ("", "TCP")
            and (state[-1] == "LISTEN" or (section == "TCP" and state[0] == "LISTEN"))
            and bool(re.search(r"[.:]\d+$", words[0]))
        )
        if not (words[0].upper() == "LISTEN" or words[0].lower().startswith("tcp") or solaris):
            continue
        for word in line.split():
            if m := re.fullmatch(rf"(.+)[.:]{port}", word):
                found.append(m.group(1))
                break  # the first address on the line is the local one
    return found
