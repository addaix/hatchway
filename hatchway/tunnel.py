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
import stat
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from xml.parsers.expat import ExpatError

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

            args = plistlib.loads(_read_job_file(path))["ProgramArguments"]
            server = args[-1] if isinstance(args, list) and args else None
            return server if isinstance(server, str) and server else None
        m = re.search(
            r"^Description=hatchway reverse tunnel to (\S+) \(",
            _read_job_file(path).decode(),
            re.MULTILINE,
        )
        return m.group(1) if m else None
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, ExpatError):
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
    of 0 a child can take root back), and so must the group ids, with group 0 not among the
    supplementary groups either (group 0 owns files a child could change), and the home the job files are read from must be that
    user's home in the password database (``sudo -u other`` keeps the invoker's ``HOME``, and
    the invoker would choose the ssh ``other`` runs). Where there is no saved id (macOS), the
    real and effective ids; where there are no user ids at all (Windows), True.
    """
    if not hasattr(os, "geteuid"):
        return True
    ids = os.getresuid() if hasattr(os, "getresuid") else (os.getuid(), os.geteuid())
    gids = os.getresgid() if hasattr(os, "getresgid") else (os.getgid(), os.getegid())
    groups = os.getgroups() if hasattr(os, "getgroups") else []
    if 0 in ids or len(set(ids)) != 1 or 0 in gids or len(set(gids)) != 1 or 0 in groups:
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
    plist's ``Program`` key wins over ``ProgramArguments``; a systemd unit counts only as
    hatchway wrote it (:func:`_unit_ssh`). Only an absolute path whose name is ``ssh``
    counts: anything else (an ``env`` or ``sh -c`` wrapper, ``ssh-keygen``, a value of the
    wrong type) is ``None``. Only a regular file is read (:func:`_read_job_file`).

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

            job = plistlib.loads(_read_job_file(path))
            program = job.get("Program") or (job.get("ProgramArguments") or [None])[0]
        else:
            program = _unit_ssh(path, home=home)
    except (
        OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, ExpatError
    ):  # fmt: skip
        return None
    if not isinstance(program, str) or not program.startswith("/") or "\0" in program:
        return None
    return program if Path(program).name in ("ssh", "ssh.exe") else None


#: the folders systemd reads user units and their drop-ins from (``systemd.unit(5)``, "User
#: Unit Search Path", plus the control, transient and generator folders): ``$XDG_*`` from
#: the environment when absolute, else their defaults; ``$XDG_CONFIG_DIRS`` adds its own
USER_UNIT_DIRS = (
    "$XDG_CONFIG_HOME/systemd/user.control",
    "$XDG_RUNTIME_DIR/systemd/user.control",
    "$XDG_RUNTIME_DIR/systemd/transient",
    "$XDG_RUNTIME_DIR/systemd/generator.early",
    "$XDG_CONFIG_HOME/systemd/user",
    "/etc/xdg/systemd/user",
    "/etc/systemd/user",
    "$XDG_RUNTIME_DIR/systemd/user",
    "/run/systemd/user",
    "$XDG_RUNTIME_DIR/systemd/generator",
    "$XDG_DATA_HOME/systemd/user",
    "/usr/local/share/systemd/user",
    "/usr/share/systemd/user",
    "/usr/local/lib/systemd/user",
    "/usr/lib/systemd/user",
    "/lib/systemd/user",
    "$XDG_RUNTIME_DIR/systemd/generator.late",
)


def _unit_dirs(*, home: str | Path | None = None) -> list[Path]:
    """:data:`USER_UNIT_DIRS` with ``$XDG_*`` resolved, and each ``$XDG_CONFIG_DIRS`` and
    ``$XDG_DATA_DIRS`` folder. Every ``XDG_*`` is read from this process, not from the user
    manager's environment (``systemctl --user show-environment``), which may differ."""
    home = Path(home).expanduser() if home else Path.home()

    def xdg(var, default):
        value = os.environ.get(var, "")
        return value if os.path.isabs(value) else str(default)

    values = {
        "$XDG_CONFIG_HOME": xdg("XDG_CONFIG_HOME", home / ".config"),
        "$XDG_DATA_HOME": xdg("XDG_DATA_HOME", home / ".local" / "share"),
        "$XDG_RUNTIME_DIR": xdg("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"),
    }
    dirs = []
    for d in USER_UNIT_DIRS:
        for var, value in values.items():
            d = d.replace(var, value)
        dirs.append(Path(d))
    for var in ("XDG_CONFIG_DIRS", "XDG_DATA_DIRS"):
        for d in os.environ.get(var, "").split(":"):
            if os.path.isabs(d):
                dirs.append(Path(d) / "systemd" / "user")
    return dirs


def _drop_in_dirs(path: Path, *, home: str | Path | None = None) -> list[Path]:
    """Every folder whose ``*.conf`` systemd could read as a drop-in of the unit at ``path``:
    ``NAME.service.d``, each dash-prefix one (``io.github.hatchway.tunnel-.service.d``) and
    the type-level ``service.d``, in the unit's own folder and in each of :func:`_unit_dirs`.

    >>> [d.name for d in _drop_in_dirs(Path("/u/a-b-c.service"))][:4]
    ['a-b-c.service.d', 'a-.service.d', 'a-b-.service.d', 'service.d']
    """
    parts = path.stem.split("-")
    names = [
        f"{path.name}.d",
        *(f"{'-'.join(parts[:i])}-{path.suffix}.d" for i in range(1, len(parts))),
        f"{path.suffix.lstrip('.')}.d",
    ]
    return [root / name for root in [path.parent, *_unit_dirs(home=home)] for name in names]
    # a folder counts when it exists (a dangling link too); the type-level `service.d`,
    # which a distribution may ship for every service, only when it may change the ssh


#: the keys a type-level ``service.d`` may set and still leave the program a unit runs, and
#: the file it is, as they are: time limits, restarts, how it is stopped, resource limits
_INERT_DROP_IN_KEY = re.compile(
    r"(Timeout\w*|Restart\w*|StartLimit\w*|Kill\w*|SendSIG\w*|FinalKillSignal|"
    r"WatchdogSec|OOMPolicy|OOMScoreAdjust|Nice|CPU\w*|Memory\w*|IO\w*|Tasks\w*|"
    r"Description|Documentation)"
)


def _may_set_exec_start(folder: Path) -> bool:
    """Whether the drop-in folder ``folder`` may change what the unit runs: it exists and
    one of its ``*.conf`` sets anything but :data:`_INERT_DROP_IN_KEY` (``ExecStart``, and
    what swaps the file under an absolute path or what it loads: ``BindPaths``,
    ``RootDirectory``, ``Environment``, ...), or cannot be read to tell (not a folder, a
    file that is not a regular one or is too large, a NUL byte or a line continued with a
    backslash, which systemd reads otherwise than line by line). Used for the type-level
    ``service.d``: one a distribution ships to set a timeout leaves the unit's ssh in force.
    """
    if not os.path.lexists(folder):
        return False
    try:
        confs = [f for f in os.listdir(folder) if f.endswith(".conf")]
    except OSError:  # not a folder, or not readable: fail closed
        return True
    for name in confs:
        try:
            text = _read_job_file(folder / name).decode().removeprefix("\ufeff")
        except (OSError, ValueError):
            return True
        if "\0" in text:  # systemd ends a line there too
            return True
        for line in text.splitlines():
            line = line.strip()
            if not line or line[0] in "#;" or (line[0] == "[" and line[-1] == "]"):
                continue
            key = line.partition("=")[0].strip()
            if line.endswith("\\") or not _INERT_DROP_IN_KEY.fullmatch(key):
                return True
    return False


def _shadowed(path: Path, *, home: str | Path | None = None) -> bool:
    """Whether a unit of the same name exists in another unit folder (one may win over it)."""
    own = os.path.realpath(path)
    return any(
        os.path.lexists(d / path.name) and os.path.realpath(d / path.name) != own
        for d in _unit_dirs(home=home)
    )


#: a job file hatchway writes is under a kilobyte; anything this large is not one
JOB_FILE_MAX_BYTES = 64 * 1024


def _read_job_file(path: Path) -> bytes:
    """The bytes of the regular file at ``path``; an ``OSError`` for anything else.

    Opened without blocking and checked before it is read: a FIFO planted where a job file
    should be would otherwise hang the reader (a device or a folder is refused the same way).
    """
    flags = os.O_RDONLY
    for name in ("O_NONBLOCK", "O_NOCTTY", "O_CLOEXEC"):
        flags |= getattr(os, name, 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{path} is not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as f:
            data = f.read(JOB_FILE_MAX_BYTES + 1)
        if len(data) > JOB_FILE_MAX_BYTES:
            raise OSError(
                f"{path} is over {JOB_FILE_MAX_BYTES} bytes: not a job file hatchway wrote"
            )
        return data
    finally:
        os.close(fd)


def _unquote_first_word(exec_start: str) -> str:
    r"""The first word of an ``ExecStart`` value as :func:`_quote_systemd` writes one, unquoted.

    Only the inverse of hatchway's own writer, not systemd's reader: the caller compares the
    unit hatchway would write for it with the one on disk, so a word it misreads only fails
    that comparison.

    >>> _unquote_first_word(r'"/a b/%%h$$X\"" -N'), _unquote_first_word("/usr/bin/ssh -N")
    ('/a b/%h$X"', '/usr/bin/ssh')
    """
    if m := re.match(r'"((?:[^"\\]|\\.)*)"', exec_start):
        word = re.sub(r"\\(.)", r"\1", m[1])
    else:
        word = exec_start.split(" ", 1)[0]
    return word.replace("%%", "%").replace("$$", "$")


def _unit_ssh(path: Path, *, home: str | Path | None = None) -> str | None:
    """The ssh of the systemd unit at ``path`` when hatchway wrote it as it stands, else ``None``.

    Not systemd's reader (which has more cases than any copy of it keeps up with: escapes,
    specifiers, prefixes, drop-ins in nine folders): the unit counts only when its text is,
    byte for byte, what :func:`tunnel_units` writes for the server, ports and ssh it names,
    and no folder holds a drop-in systemd would read beside it (:func:`_drop_in_dirs`). A
    unit edited by hand, or overridden, is ``None``: the caller then uses its own ssh.
    """
    if _shadowed(path, home=home) or any(
        _may_set_exec_start(d) if d.name == "service.d" else os.path.lexists(d)
        for d in _drop_in_dirs(path, home=home)
    ):
        return None
    text = _read_job_file(path).decode()
    desc = re.search(
        r"^Description=hatchway reverse tunnel to (\S+) \(far end 127\.0\.0\.1:(\d+)\)$",
        text,
        re.MULTILINE,
    )
    exec_start = re.search(r"^ExecStart=(.*)$", text, re.MULTILINE)
    if not (desc and exec_start):
        return None
    ssh = _unquote_first_word(exec_start[1])
    local = re.search(rf"127\.0\.0\.1:{desc[2]}:127\.0\.0\.1:(\d+) ", exec_start[1])
    try:
        ((_, written),) = tunnel_units(
            desc[1],
            int(desc[2]),
            local_port=int(local[1]) if local else DFLT_LOCAL_PORT,
            ssh=ssh,
            platform="linux",
        ).items()
    except ValueError:  # a server or port tunnel_units refuses: not one it wrote
        return None
    return ssh if text == written else None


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
    """``{path: text}`` of the launchd plist (macOS) or the systemd user unit (elsewhere).

    The ssh must be an absolute, normalized path (no ``..``, ``.`` or ``//``), with no
    control character or byte that is not UTF-8. For systemd, which reads the path itself,
    also no ``$``, backslash, quote or glob character; launchd runs ``ProgramArguments``
    with no shell, so on macOS those are written as they are.
    """
    darwin = (platform or sys.platform) == "darwin"
    if (
        not isinstance(ssh, str)
        or not os.path.isabs(ssh)
        or os.path.normpath(ssh) != ssh
        or "//" in ssh  # normpath keeps a leading `//`
    ):
        raise ValueError(
            f"ssh {ssh!r} is not an absolute, normalized path (no `..`, `.` or `//`): "
            + (
                "launchd would run another file than the one named"
                if darwin
                else "systemd would refuse the unit, or read a leading `-` as a prefix"
            )
        )
    if m := (_UNSAFE_PATH if darwin else _SYSTEMD_UNSAFE_PATH).search(ssh):
        raise ValueError(
            f"ssh {ssh!r} has {m[0]!r} in its path: "
            + (
                "no control character or byte that is not UTF-8"
                if darwin
                else "systemd would run another program or refuse the unit (no `$`, "
                "backslash, quote, glob character, control character or a byte that is "
                "not UTF-8)"
            )
        )
    argv = tunnel_argv(server, port, local_port=local_port, ssh=ssh)
    home = Path(home).expanduser() if home else Path.home()
    name = label(server, port)
    if darwin:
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


#: what systemd does not take as written in an ExecStart program path: ``$`` is not
#: substituted there (``$$`` stays two), and a backslash, quote, glob character or control
#: character makes it refuse the unit (``string_is_safe``, ``path_is_valid``)
_SYSTEMD_UNSAFE_PATH = re.compile(r"[$\\\"'*?\[\]\x00-\x1f\x7f\ud800-\udfff\ufffe\uffff]")
#: what no job file takes in a program path: a control character, a byte that is not UTF-8
_UNSAFE_PATH = re.compile(r"[\x00-\x1f\x7f\ud800-\udfff\ufffe\uffff]")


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
            text = _read_job_file(Path(path)).decode()
            m = re.search(rf"127\.0\.0\.1:{port}:127\.0\.0\.1:(\d+)", text)
            if m and 1 <= int(m.group(1)) <= 65535:
                local_port = int(m.group(1))
        except (OSError, ValueError):  # UnicodeDecodeError is a ValueError
            pass
    return ssh, local_port


def _ssh_on_path(which: Callable = shutil.which) -> str:
    """The ssh on ``PATH`` when ``PATH`` gives an absolute one, else ``/usr/bin/ssh``: a
    relative folder on ``PATH`` (``.``) names a file that depends on where the job starts.
    The path is normalized; a folder with a ``..`` in it is resolved, links and all (the
    kernel reads ``..`` after a link), any other keeps its links as written (a link to
    ssh in a Nix profile stays a link).

    >>> _ssh_on_path(lambda name: "bin/ssh"), _ssh_on_path(lambda name: "/opt/bin/ssh")
    ('/usr/bin/ssh', '/opt/bin/ssh')
    """
    found = which("ssh")
    if not found or not os.path.isabs(found):
        return "/usr/bin/ssh"
    folder, name = os.path.split(found)
    if ".." in folder.split("/"):  # `..` after a link is not the parent of its text
        folder = os.path.realpath(folder)
    found = os.path.normpath(os.path.join(folder, name))  # a `/usr/./bin` folder on PATH
    return "/" + found.lstrip("/")  # normpath keeps a leading `//`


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
    ssh = ssh or _ssh_on_path(which)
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
    _cancel_old_master(server, port, local_port, ssh=ssh or _ssh_on_path(which), run=run)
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
    ssh = ssh or _installed_forward(installed, port, home=home)[0] or _ssh_on_path(which)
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
