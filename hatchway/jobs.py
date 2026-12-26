"""Write a per-user launchd agent or systemd user unit and load it: the one place that does.

``hatchway.tunnel`` (an ssh tunnel that must stay up), ``hatchway.install`` (the snapshot
timer) and ``hatchway.connector`` (the server claude.ai reaches) each say what their unit files
hold; writing a command into one (:func:`launchd_plist`, :func:`systemd_exec`) and loading it
(:func:`load_user_job`) is the same job. Everything that touches
the system goes through the keyword arguments ``platform``, ``run``, ``which`` and ``uid``,
so a test asserts on the commands and the files without a real ``launchctl`` or ``systemctl``.

>>> calls = []
>>> run = lambda cmd, **kw: calls.append(cmd[:3])
>>> import tempfile, pathlib
>>> d = tempfile.mkdtemp()
>>> load_user_job("job", {f"{d}/job.service": "x"}, unit="job.service", platform="linux",
...               run=run, which=lambda n: "/bin/" + n)
'systemd --user job.service'
>>> calls
[['systemctl', '--user', 'daemon-reload'], ['systemctl', '--user', 'enable']]
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

__all__ = [
    "effective_uid",
    "launchd_plist",
    "load_user_job",
    "refuse_foreign_home",
    "refuse_steerable_path",
    "refuse_steerable_units",
    "systemd_exec",
]


def _xml(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _plist_value(value: bool | int | str) -> str:
    if isinstance(value, bool):
        return f"<{str(value).lower()}/>"
    if isinstance(value, int):
        return f"<integer>{value}</integer>"
    return f"<string>{_xml(value)}</string>"


def launchd_plist(label: str, argv: Sequence[str], **keys: bool | int | str) -> str:
    """The launchd agent ``label`` that runs ``argv`` (no shell), with ``keys`` as launchd names them.

    >>> print(launchd_plist("a.b", ["/bin/x", "R&D"], RunAtLoad=True, StartInterval=5))
    <?xml version="1.0" encoding="UTF-8"?>
    <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
    <plist version="1.0"><dict>
      <key>Label</key><string>a.b</string>
      <key>ProgramArguments</key><array><string>/bin/x</string><string>R&amp;D</string></array>
      <key>RunAtLoad</key><true/>
      <key>StartInterval</key><integer>5</integer>
    </dict></plist>
    <BLANKLINE>
    """
    args = "".join(_plist_value(str(a)) for a in argv)
    rows = "".join(f"  <key>{k}</key>{_plist_value(v)}\n" for k, v in keys.items())
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key>{_plist_value(label)}
  <key>ProgramArguments</key><array>{args}</array>
{rows}</dict></plist>
"""


def quote_systemd(arg: str) -> str:
    """One ExecStart word: ``%`` and ``$`` are expanded by systemd even inside quotes, so they are doubled.
    An empty word, or a ``;`` (which would begin another command), is one only in quotes.

    >>> quote_systemd('/a b/%h$X"')
    '"/a b/%%h$$X\\\\""'
    >>> quote_systemd("-N"), quote_systemd(""), quote_systemd(";")
    ('-N', '""', '";"')
    """
    arg = arg.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    return f'"{arg}"' if arg in ("", ";") or re.search(r"[\s\"'\\]", arg) else arg


def systemd_exec(argv: Sequence[str]) -> str:
    """The value of ``ExecStart`` that runs ``argv`` as it is.

    In the program's own path systemd substitutes no ``$``, so there it stays single.

    >>> systemd_exec(["/opt/a$b/x", "--name", "50% of $HOME"])
    '/opt/a$b/x --name "50%% of $$HOME"'
    """
    program, *args = map(quote_systemd, argv)
    return " ".join([program.replace("$$", "$"), *args])


def load_user_job(
    name: str,
    units: Mapping[str, str],
    *,
    unit: str = "",
    restart: bool = False,
    platform: str | None = None,
    run: Callable = subprocess.run,
    which: Callable = shutil.which,
    uid: Callable[[], int] = os.getuid,
    euid: Callable[[], int] | None = None,
) -> str | None:
    """Write ``units`` (path -> text, each replaced atomically, mode 0600) and load the job; say
    how, or ``None`` when nothing here can.

    On macOS the first path is the launchd plist: any old job of that label is booted out, then
    the plist is bootstrapped into ``gui/<uid>``. Elsewhere, with ``systemctl`` on the path, the
    user manager reloads and ``unit`` (the service or timer to start, default ``<name>.service``)
    is enabled; ``restart=True`` restarts it instead of ``enable --now``, for a unit that may
    already be running with the old text. Returns ``launchd gui/<uid>/<name>`` or
    ``systemd --user <unit>``; ``None`` (files written, nothing loaded) without launchd or systemd.

    As root (``euid()``, default :func:`effective_uid`, is 0), a unit is written only where no other user can steer the write
    (:func:`refuse_steerable_path`): ``sudo`` without ``-H`` keeps the invoker's ``HOME``, and a
    link they plant there would make root overwrite its target. A unit that cannot be written
    is a :class:`~hatchway.config.UnitNotWritten`, and nothing is loaded.
    """
    from hatchway.config import UnitNotWritten
    from hatchway.snapshot import write_atomic

    refuse_steerable_units(units, euid=euid)
    for path, text in units.items():
        # replaced whole: launchd or systemd reading the file mid-write never sees half a job
        # through a link to its target, as a plain write would, rather than over the link
        try:
            write_atomic(Path(path).resolve(), text)
        except (OSError, RuntimeError) as e:  # RuntimeError: a link loop, before 3.13
            why = getattr(e, "strerror", None) or f"{type(e).__name__}: {e}"
            raise UnitNotWritten(f"{path} cannot be written: {why}") from e
    if (platform or sys.platform) == "darwin":
        domain = f"gui/{uid()}"
        run(["launchctl", "bootout", f"{domain}/{name}"], capture_output=True, check=False)
        run(["launchctl", "bootstrap", domain, next(iter(units))], check=True)
        return f"launchd {domain}/{name}"
    if not which("systemctl"):
        return None
    unit = unit or f"{name}.service"
    run(["systemctl", "--user", "daemon-reload"], check=True)
    if restart:  # `enable --now` would leave a running unit on its old text
        run(["systemctl", "--user", "enable", unit], check=True)
        run(["systemctl", "--user", "restart", unit], check=True)
    else:
        run(["systemctl", "--user", "enable", "--now", unit], check=True)
    return f"systemd --user {unit}"


def effective_uid() -> int:
    """This process's effective user id (-1 where there is none, as on Windows)."""
    return os.geteuid() if hasattr(os, "geteuid") else -1


def refuse_foreign_home(
    home: str | Path | None = None, *, euid: Callable[[], int] | None = None
) -> None:
    """As root, a ``ValueError`` (a refusal) unless ``home`` (default ``HOME``) is root's own home.

    For what runs as root from a user's ``HOME`` rather than writing one file there: whenthen
    keeps its store under it, so a user who owns it could change the command root runs
    (``sudo`` without ``-H`` keeps the invoker's ``HOME``).
    """
    if (euid or effective_uid)() != 0:
        return
    import pwd

    used = os.path.realpath(Path(home).expanduser() if home else Path.home())
    if used != os.path.realpath(pwd.getpwuid(0).pw_dir):
        raise ValueError(
            f"{used} is not root's home: as root, this runs only in root's own HOME "
            "(use `sudo -H`, or run it as that user)"
        )


def refuse_steerable_units(paths, *, euid: Callable[[], int] | None = None) -> None:
    """As root (``euid()``, default :func:`effective_uid`, is 0), :func:`refuse_steerable_path` each of ``paths``.

    The one check every root write or removal of a job file goes through: the tunnel's
    install (before its dry run) and removal, the snapshot timer's install, and
    :func:`load_user_job` itself.
    """
    if (euid or effective_uid)() == 0:
        for path in paths:
            refuse_steerable_path(path)


def refuse_steerable_path(path: str | Path) -> None:
    """A ``ValueError`` (a refusal) when a user other than root could change where a write to ``path`` lands.

    Every folder from ``/`` down to ``path``, as written and as its links resolve, and
    ``path`` itself when it exists, must be root's. A folder that exists may be writable by
    others only with the sticky bit (which keeps them from renaming what root made there);
    but the folder in which a missing part would be made must not be writable by others at
    all, sticky or not, or another user could make that part first (a link, between this
    check and the write).

    It trusts what ``lstat`` reports: an access control list (macOS ``chmod +a``) that lets
    another user write a folder, or a FUSE mount with ``allow_other`` that reports uid 0, is
    not seen. Run as root only on a home whose folders carry neither.
    """
    path = Path(path).expanduser().absolute()
    try:
        resolved = path.resolve()
    except (RuntimeError, OSError) as e:  # a link loop (RuntimeError before 3.13)
        raise ValueError(
            f"{path} cannot be resolved ({type(e).__name__}: a link loop?): as root, a job "
            "file is written only through folders that resolve (use `sudo -H`, or run this "
            "as that user)"
        ) from None
    for chain in (path, resolved):
        parts = (*reversed(chain.parents), chain)
        for above, part in zip((None, *parts), parts):
            try:
                st = part.lstat()
            except FileNotFoundError:
                # the folder it would be made in (a link: where it leads, which the
                # resolved chain checks in full)
                try:
                    mode = above.stat().st_mode if above is not None else 0
                except OSError:  # a link that leads nowhere: no place to make it in
                    raise ValueError(
                        f"{above} is a link that leads nowhere: as root, a job file is written "
                        "only through folders that exist (use `sudo -H`, or run this as that user)"
                    ) from None
                if mode & 0o022:
                    raise ValueError(
                        f"{part} does not exist yet and {above} is writable by others: as root, "
                        "a job file is written only where no other user can make that part "
                        "first (use `sudo -H`, or run this as that user)"
                    ) from None
                break  # made by root, when the write makes it
            except OSError as e:  # a link loop (ELOOP), a part that is not a folder...
                raise ValueError(
                    f"{part} cannot be read ({e.strerror or type(e).__name__}): as root, a job "
                    "file is written only through folders that resolve (use `sudo -H`, or run "
                    "this as that user)"
                ) from None
            loose = stat.S_ISDIR(st.st_mode) and st.st_mode & 0o022 and not st.st_mode & 0o1000
            if st.st_uid != 0 or loose:
                why = f"owned by uid {st.st_uid}" if st.st_uid != 0 else "writable by others"
                raise ValueError(
                    f"{part} is {why}: as root, a job file is written only where no other user "
                    "can redirect the write (use `sudo -H`, or run this as that user)"
                )
