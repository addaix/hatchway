"""Putting a hatch on a machine: the ``authorized_keys`` line, the snapshot timer, the skills.

Every function here is idempotent, backs a file up before changing it (into
``<data>/backups/``), and has a ``dry_run`` that says what it would do.
"""

from __future__ import annotations

import codecs
import contextlib
import errno
import functools
import importlib.machinery
import importlib.util
import ipaddress
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from copy import copy
from datetime import datetime
from pathlib import Path
from typing import Any

from hatchway import jobs
from hatchway._bundled import claude_homes, install_bundled
from hatchway.config import RootRefusal, Settings, load_profile, load_settings
from hatchway.jobs import (
    launchd_plist,
    load_user_job,
    refuse_foreign_home,
    refuse_steerable_units,
    systemd_exec,
)

# Tailscale's address ranges (CGNAT IPv4 and its ULA IPv6): with `from=` set to these,
# the key is refused from anywhere but the tailnet, even if sshd is reachable otherwise.
TAILNET_FROM = "100.64.0.0/10,fd7a:115c:a1e0::/48"
#: What ``--from`` may say instead of an address list: the whole tailnet range, on purpose.
TAILNET_WORD = "tailnet"
_KEY_RE = re.compile(
    r"(ssh-ed25519|sk-ssh-ed25519@openssh\.com|ecdsa-sha2-nistp(256|384|521)"
    r"|sk-ecdsa-sha2-nistp256@openssh\.com|ssh-rsa) [A-Za-z0-9+/]+={0,3}( [\w.@+-]{0,80})?"
)
_AGENT_RE = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_FROM_RE = re.compile(r"[0-9a-fA-F.:/,*?!]{1,512}")
SKILLS_DIR = Path(__file__).parent / "data" / "skills"


def resolve_from(spec: str | None) -> str | None:
    """The ``from=`` value a ``--from`` argument means: ``tailnet`` is the whole Tailscale range, anything else is used as given.

    >>> resolve_from("tailnet") == TAILNET_FROM
    True
    >>> resolve_from("100.101.102.103")
    '100.101.102.103'
    """
    return TAILNET_FROM if spec == TAILNET_WORD else spec


def _unreadable_from(entry: str) -> bool:
    """A ``from=`` entry that is neither a ``*``/``?`` pattern nor an address or network
    Python reads (sshd reads more, and wider: ``0/0`` is 0.0.0.0/0).

    >>> [_unreadable_from(e) for e in ("100.1.2.3", "!10.0.0.0/8", "100.*", "0/0", "1.2.3")]
    [False, False, False, True, True]
    """
    entry = entry.strip().removeprefix("!")
    if "*" in entry or "?" in entry:
        return False
    try:
        ipaddress.ip_network(entry, strict=False)
    except ValueError:
        return True
    return False


def from_warning(from_: str | None) -> str:
    """Why a ``from=`` value is wider than one machine, or ``""`` when it is not.

    Each entry is read as an address or network: a prefix shorter than a single host, or a
    ``*``/``?`` wildcard, admits more than one machine. A ``!`` entry only narrows.

    >>> from_warning("100.101.102.103")
    ''
    >>> "whole" in from_warning(TAILNET_FROM)
    True
    >>> bool(from_warning("100.64.0.0/11")), bool(from_warning("100.*")), bool(from_warning("::/0"))
    (True, True, True)
    >>> "every IPv4" in from_warning("0/0")
    True
    """
    if not from_:
        return "no from= restriction: the key is accepted from any address"
    for raw in from_.split(","):
        entry = raw.strip()
        if entry.startswith("!"):
            continue
        if entry.lower() in {p.lower() for p in TAILNET_FROM.split(",")}:
            return (
                "from= is the whole tailnet range, so every node of the tailnet (shared-in "
                "devices included) may present the key; narrow it to the agent's own address "
                "(`--from <ip>`)"
            )
        if "*" in entry or "?" in entry:
            return f"from= has a wildcard ({entry!r}): it admits more than one machine"
        try:
            net = ipaddress.ip_network(entry, strict=False)
        except ValueError:
            # sshd reads short forms Python refuses: `0/0` is 0.0.0.0/0, every IPv4 address
            return (
                f"from= {entry!r} is not an address or network hatchway can read; sshd may "
                "read it as a wide one (`0/0` is every IPv4 address)"
            )
        if net.num_addresses > 1:
            return (
                f"from= {entry!r} admits {net.num_addresses} addresses, more than one machine"
            )
    return ""


def hatchway_bin(*, euid: Callable[[], int] | None = None) -> str:
    """The absolute path of this install's ``hatchway`` script, for the forced command.

    As root, the forced command, the schedule and the connector's service run it as root, so
    only a script no one else can change is given (#154, :func:`_roots_own_script`), by its
    resolved path, so a link re-pointed later changes nothing. Else a :class:`RootRefusal`.
    It must run this process's own venv's Python, whose imports are checked too
    (:func:`refuse_foreign_python`): another venv's imports cannot be told from its files
    without running it (#166 review), so a script run by another Python is passed over.
    """
    as_root = (euid or jobs.effective_uid)() == 0
    beside = Path(sys.executable).parent / "hatchway"
    found = shutil.which("hatchway")
    named = (str(beside) if beside.exists() else None, found)
    candidates = list(dict.fromkeys(p for p in named if p))
    if not candidates:
        raise FileNotFoundError("cannot find the hatchway script; is the package installed?")
    if not as_root:
        return str(beside) if beside.exists() else str(Path(found).resolve())
    for script in candidates:
        mine = _roots_own_script(Path(script))
        python = _script_python(mine) if mine else None
        if python and _same_venv(python, Path(sys.executable)):
            refuse_foreign_python(euid=lambda: 0)  # it imports what this process does
            return str(mine)
    raise RootRefusal(
        "as root, hatchway runs only a script no other user can change, run by this very "
        f"Python, and {', '.join(candidates)} can be changed (it, a folder or a link on its "
        "way, or its interpreter is another user's or writable by others, or found on PATH) "
        "or runs another Python: install hatchway where only root writes and run its own "
        "`hatchway install`, or run this as that user"
    )


#: a script whose first line names a shell runs what the shell is told: only pip's and
#: uv's own wrapper for a long or spaced interpreter path is read (its second line execs it)
_SHELLS = frozenset({"sh", "bash", "dash", "zsh", "ksh", "mksh", "csh", "tcsh", "fish"})
#: of them, the one pip and uv write their wrapper for (bash reads BASH_ENV)
_WRAPPER_SHELL = "sh"
#: the path in single quotes (uv: nothing in them is special to sh), in double quotes
#: (pip: refused when it holds what sh expands there, ``$``, a backquote or a backslash), or
#: bare (only characters sh reads as themselves, and bytes above ASCII: pip writes a long
#: path bare, and in UTF-8 none of them is special; see _SWALLOWS_ITS_END for a locale
#: where one is)
_EXEC_LINE = re.compile(
    rb"'''exec' ('[^']+'|\"[^\"$`\\]+\"|[\w./+@%:,=\x80-\xff-]+) \"\$0\" \"\$@\"\s*"
)


#: a path with a byte above ASCII in its last three: bash, as ``sh`` in a locale whose
#: characters take up to four bytes (GB18030: ``\x81``-``\xfe`` and a digit; EUC-TW:
#: ``\x8e`` and a byte above ``\xa0``), can read it as the start of a character that goes
#: on past the path: it swallows the quote or space that ends the path, so sh runs
#: something other than the path checked (#165). pip and uv paths end in ``/bin/python``.
#: (TCVN5712-1, which glibc does not list, can change bytes inside a quoted path; not
#: covered.)
_SWALLOWS_ITS_END = re.compile(rb"[\x80-\xff][\x00-\xff]{0,2}\Z")

#: a control byte anywhere in the path: bash keeps ``\x01`` and ``\x7f`` as its own escape
#: bytes, and drops ``\x01`` after the start of an unfinished multibyte character (GB18030
#: ``\x8e7\x01``, EUC-TW ``\x8e\xa1\x01``) mid-path: it runs another folder than the one
#: checked (#169 review). No installer writes one. Only where ``sh`` is bash (Fedora, RHEL,
#: Arch); Debian's dash ignores the locale. ``_EXEC_LINE`` already keeps them out of a bare
#: path, so this matters for the quoted forms.
_CONTROL_BYTE = re.compile(rb"[\x00-\x1f\x7f]")

#: the bytes of a script's start Linux reads for its ``#!`` line: 256 since Linux 5.1, 128
#: before (``BINPRM_BUF_SIZE``). A longer line fails to start (``ENOEXEC``) since 5.0, and a
#: shell then runs the file as a shell script; before 5.0 it is cut short, so another
#: interpreter than the one written runs. Either way the bound keeps the line whole. pip and uv write a line longer than 127 bytes as
#: their ``/bin/sh`` wrapper, so the older bound costs no install of theirs.
_KERNEL_SHEBANG_BYTES = 128


def _script_interpreter(first: bytes, second: bytes) -> list[Path] | None:
    r"""What a script's first two lines run it with, when it is named outright: the
    interpreter of ``#!/path/python``, or ``/bin/sh`` and the interpreter of pip's and uv's
    wrapper (``'''exec' /path/python "$0" "$@"``), each to be checked; ``None`` for ``env``
    (it searches whatever ``PATH`` sshd or systemd give the job when it runs), another
    shell or script, a relative path, or a line cut short.

    >>> _script_interpreter(b"#!/opt/v/bin/python\n", b"")
    [PosixPath('/opt/v/bin/python')]
    >>> _script_interpreter(b"#!/bin/sh\n", b"'''exec' \"/opt/a b/python\" \"$0\" \"$@\"\n")
    [PosixPath('/bin/sh'), PosixPath('/opt/a b/python')]
    >>> _script_interpreter(b"#!/bin/sh\n", b"'''exec' '/opt/a b/python' \"$0\" \"$@\"\n")  # uv's
    [PosixPath('/bin/sh'), PosixPath('/opt/a b/python')]
    >>> [_script_interpreter(b"#!/bin/sh\n", line) for line in (
    ...     b"'''exec' \"/opt/$HOME/python\" \"$0\" \"$@\"\n",   # sh expands $ in double quotes
    ...     b"'''exec' /opt/~x/python \"$0\" \"$@\"\n",
    ...     b"'''exec' '/opt/py\x00' \"$0\" \"$@\"\n")]
    [None, None, None]
    >>> _script_interpreter(b"#!/bin/sh\n", "'''exec' /opt/\xe9t\xe9/python \"$0\" \"$@\"\n".encode())  # pip's
    [PosixPath('/bin/sh'), PosixPath('/opt/été/python')]
    >>> _script_interpreter(b"#!/" + b"x" * 300 + b"/python\n", b"")  # past what Linux reads
    >>> _script_interpreter(b"#!/bin/sh\n", b"'''exec' /opt/py\xe90 \"$0\" \"$@\"\n")  # GB18030
    >>> [_script_interpreter(f, b"") for f in (b"#!/usr/bin/env python3\n", b"#!python\n", b"#!/bin/sh\n")]
    [None, None, None]
    """
    if not first.startswith(b"#!") or not first.endswith(b"\n") or b"\0" in first + second:
        return None
    if len(first) > _KERNEL_SHEBANG_BYTES:  # its end is not what the kernel reads
        return None
    # as the kernel reads it: the interpreter ends at a space or a tab (a CR stays in its name)
    words = re.split(rb"[ \t]+", first[2:-1].strip(b" \t"))
    if not words[0]:
        return None
    named = Path(os.fsdecode(words[0]))
    if not named.is_absolute() or named.name == "env":
        return None
    if named.name not in _SHELLS:
        return [named]
    if named.name != _WRAPPER_SHELL:
        return None
    m = _EXEC_LINE.fullmatch(second) if second.endswith(b"\n") else None
    if not m:
        return None
    raw = m[1][1:-1] if m[1][:1] in b"'\"" else m[1]
    if _SWALLOWS_ITS_END.search(raw) or _CONTROL_BYTE.search(raw):
        return None
    inner = Path(os.fsdecode(raw))
    return [named, inner] if inner.is_absolute() else None


def _roots_own_file(path: Path) -> Path | None:
    """``path`` resolved, when only root can change it: every link met on the way sits in a
    folder only root changes (:func:`_links_only_root_changes`), and the file is root's
    alone in a folder :func:`only_root_writes` passes; else ``None``."""
    if not _links_only_root_changes(path):
        return None
    try:
        real = path.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):  # ValueError: a NUL in the name
        return None
    if only_root_writes(real.parent) is None or not _roots_alone(real, stat_of=os.stat):
        return None
    return real


def _roots_own_script(script: Path) -> Path | None:
    """``script`` resolved, when it and the interpreter it runs with
    (:func:`_script_interpreter`) are root's alone (:func:`_roots_own_file`), else ``None``.
    A script with no ``#!`` line is run by whatever shell starts it: it is refused."""
    real = _roots_own_file(script)
    if real is None:
        return None
    try:
        with open(real, "rb") as f:
            first, second = f.readline(4096), f.readline(4096)
    except OSError:
        return None
    interpreters = _script_interpreter(first, second)
    if interpreters is None:
        return None
    for interpreter in interpreters:  # the wrapper's shell too: it is what the kernel runs
        mine = _roots_own_file(interpreter)
        if mine is None or _is_a_script(mine):  # Linux runs a script's script: unchecked
            return None
    # the one that runs the script, by the file it is: env (or a shell) under another name
    # still searches PATH (or runs what it is told), as the name in the line would (#163)
    last = _roots_own_file(interpreters[-1])
    if last is None or last.name == "env" or last.name in _SHELLS:
        return None
    return real


#: how many of the things another user could change a refusal names (the rest are counted)
_NAMED_AT_MOST = 3


class _Seen:
    """What a check of root's Python rested on, noted just before each thing is judged, so a
    process that lives on can ask at every call whether any of it has moved (:meth:`same`)
    instead of checking all of it again (:class:`CleanCheck`).

    The check's answer follows from facts the file system keeps: who owns each file, folder
    and link, its mode and access list, where each link leads, what each folder holds and what
    is not there. So two kinds of notes hold all of it. A *step* is a path on the way to a
    place (each folder above it, each link and what it leads to, or that nothing is there):
    its identity, owner, mode, access list and, of a link, where it leads (a link made anew
    may get the old one's inode number); what else a folder above holds may change. A *whole*
    is a folder that was read, or what was in it: its change time (``ctime``) too, which any
    change of the owner, mode, access list, content or entries moves and which no program can
    set back. What cannot be looked at, for any reason but that it is not there, leaves the
    notes ``blind``: they never stand."""

    def __init__(self) -> None:
        self.began = time.time_ns()
        self.inputs = _python_inputs()
        self.steps: dict[str, tuple | None] = {}
        self.wholes: dict[str, tuple | None] = {}
        self.judged: set[str] = set()  # the steps where a sticky folder is not enough
        self.blind = False

    @staticmethod
    def _lstat(path: str) -> os.stat_result | None:
        """``None`` when nothing is there; any other failure is raised."""
        try:
            return os.lstat(path)
        except OSError as e:
            if e.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
                return None
            raise

    def _step(self, path: str) -> tuple | None:
        """``(facts, where a link leads, change time)``; the time is asked only by :meth:`keeps`."""
        if (st := self._lstat(path)) is None:
            return None
        target = os.readlink(path) if stat.S_ISLNK(st.st_mode) else None
        facts = st.st_dev, st.st_ino, st.st_mode, st.st_uid, has_acl(path)
        return facts, target, st.st_ctime_ns

    def _whole(self, path: str) -> tuple | None:
        if (st := self._lstat(path)) is None:
            return None
        return st.st_dev, st.st_ino, st.st_mode, st.st_uid, st.st_ctime_ns

    def way(self, place: str | os.PathLike[str]) -> None:
        """Note each step to ``place``, as written, and to what each link on the way names. The
        last one there is judged as a place, and so is a folder that holds it when it is a
        file, that holds a link, or that is left by ``..``; the others are only passed
        through."""
        here = ""
        try:
            for part in Path(place).parts:
                above, here = here, os.path.join(here, part)
                if part == "..":
                    self.judged.add(above)
                if here not in self.steps:
                    step = self.steps[here] = self._step(here)
                    if step is not None and step[1] is not None:
                        self.way(os.path.join(os.path.dirname(here), step[1]))
                if (step := self.steps[here]) is None or step[1] is not None:
                    self.judged.add(above)
                if step is None:
                    return  # nothing there: nothing below it either
            self.judged.add(here)
            if step is not None and not stat.S_ISDIR(step[0][2]):
                self.judged.add(
                    above
                )  # whoever can write a file's folder can replace the file
        except (OSError, ValueError):  # not ours to read, a name too long, a NUL in it
            self.blind = True

    def whole(self, path: str | os.PathLike[str]) -> None:
        """Note ``path`` itself (not what a link names) with its change time."""
        path = os.fspath(path)
        if path not in self.wholes:
            try:
                self.wholes[path] = self._whole(path)
            except (OSError, ValueError):
                self.blind = True

    def keeps(self) -> bool:
        """Whether the notes, once the check is done, are what it judged. A change right after
        a note shows only if the change time moved with it, and that is as fine as the file
        system's clock, so a whole as young as the check itself could hide one. A step noted
        open to others that was closed while it was judged and is open again shows by its
        change time alone; one that is harmless as noted (:meth:`_harmless`) may have moved,
        since the folders above are busy ones."""
        if self.blind or not self.wholes or not self.same():
            return False
        if any(
            w is not None and w[-1] >= self.began - _CTIME_GRAIN_NS
            for w in self.wholes.values()
        ):
            return False
        try:
            return all(
                was is None
                or self._harmless(was, judged=path in self.judged)
                or self._step(path) == was
                for path, was in self.steps.items()
            )
        except (OSError, ValueError):
            return False

    @staticmethod
    def _harmless(step: tuple, *, judged: bool) -> bool:
        """Whether a step, as noted, is a folder or file only root can change or, of a folder
        that is only passed through, one where no one else can move what is root's (sticky,
        as ``/tmp``); a link never is."""
        (_, _, mode, uid, acl), target, _ = step
        if target is not None or uid not in ROOT_OWNERS:
            return False
        if not (mode & 0o022 or acl):
            return True
        return not judged and stat.S_ISDIR(mode) and bool(mode & stat.S_ISVTX)

    def same(self) -> bool:
        """Whether everything noted is as it was, and Python would look in the same places."""
        if self.inputs != _python_inputs():
            return False
        lstat = os.lstat  # tens of thousands of these at each call: nothing is built for one
        try:
            for path, was in self.steps.items():
                now = self._step(path)
                if (now and now[:2]) != (was and was[:2]):
                    return False
            for path, was in self.wholes.items():
                if was is None:
                    if self._whole(path) is not None:
                        return False
                    continue
                st = lstat(path)
                if (
                    st.st_ctime_ns != was[4]
                    or st.st_ino != was[1]
                    or st.st_mode != was[2]
                    or st.st_uid != was[3]
                    or st.st_dev != was[0]
                ):
                    return False
        except (OSError, ValueError):  # gone, or not to be read any more
            return False
        return True


#: the coarsest change time of a file system Python may be kept on (HFS+: a second; FAT: two)
_CTIME_GRAIN_NS = 2_000_000_000


def _python_inputs() -> tuple:
    """What of this process decides where :func:`foreign_python_code` looks, given nothing."""
    try:
        here = os.getcwd()
    except OSError:  # removed: "" on ``sys.path`` leads nowhere
        here = None
    known = (sys.executable, sys.prefix, sys.base_prefix, _user_site(), _standard_folders())
    return (*sys.path, here, *known, ROOT_OWNERS)


class CleanCheck:
    """The last check of root's Python that found nothing, kept by a process that lives on and
    given to :func:`refuse_foreign_python` at each call: for the same question (``asked``), it
    stands exactly as long as nothing it rested on has moved (:class:`_Seen`). One that was
    refused, or that noted nothing, never stands."""

    def __init__(self) -> None:
        self._kept: tuple[object, _Seen] | None = None

    def stands(self, asked: object) -> bool:
        kept = self._kept  # one object, replaced whole: calls may run in several threads
        return kept is not None and kept[0] == asked and kept[1].same()

    def drop(self) -> None:
        self._kept = None

    def keep(self, asked: object, seen: _Seen) -> None:
        self._kept = (asked, seen) if seen.keeps() else None


class _Verdicts:
    """Whether only root can change a place, each asked once per check (a check reads the
    same folders for hundreds of modules). What it looks at is noted in ``seen``, if given,
    before it is judged."""

    def __init__(self, seen: _Seen | None = None) -> None:
        self._seen = seen
        self._folders: dict[Path, bool] = {}
        self._walked: set[tuple[int, int]] = (
            set()
        )  # folders walked in full (links make cycles)

    def look(self, place: Path) -> Path:
        """``place``, with the way to it noted."""
        if self._seen is not None:
            self._seen.way(place)
        return place

    def folder(self, place: Path) -> bool:
        if place not in self._folders:
            self._folders[place] = root_only_folder(self.look(place))
        return self._folders[place]

    def place(self, place: Path) -> bool:
        """Whether only root can change what ``place`` names, there or not yet (a folder or
        file not there yet may be made later: only root may be able to make it)."""
        self.look(place)
        if os.path.isdir(place) or not os.path.lexists(place):
            return self.folder(place)  # a missing one: its nearest folder that is there
        if os.path.islink(place):  # judged by the link, then by what it names
            if os.path.exists(place):
                return _roots_own_file(place) is not None
            return _links_only_root_changes(place) and self.folder(
                Path(os.path.realpath(place))
            )
        return self.folder(place.parent) and _roots_alone(place)

    def below(
        self, folder: Path, *, deep: bool, only: Callable[[os.DirEntry], bool] | None = None
    ) -> list[Path]:
        """What in ``folder`` is not root's alone: its entries, or with ``deep`` every file and
        folder below it (``__pycache__`` too: a ``.pyc`` is what runs). A link to a folder is
        followed, and what it names is walked in full, ``deep`` or not: what an installer
        wrote is in the folder itself, not behind a link. A folder is walked in full once per
        check, so what is wrong in it is named once. ``only`` picks among its own entries."""
        found: list[Path] = []
        if deep and only is None:
            try:
                it = os.stat(folder)
            except OSError:
                return [folder]
            if (it.st_dev, it.st_ino) in self._walked:
                return []
            self._walked.add((it.st_dev, it.st_ino))
        if self._seen is not None:
            self._seen.whole(os.path.realpath(folder))
        try:
            entries = list(os.scandir(folder))
            for entry in entries if self._seen is not None else ():
                if entry.is_symlink():  # ``only`` asks what it names, picked or not
                    self.look(Path(entry.path))
            entries = [e for e in entries if only is None or only(e)]
        except OSError:
            return [folder]
        for entry in entries:
            here = Path(entry.path)
            if self._seen is not None:
                self._seen.whole(entry.path)
            if (
                entry.is_symlink()
            ):  # a link's own mode means nothing: its owner, then its target
                try:
                    theirs = os.lstat(here).st_uid not in ROOT_OWNERS
                except OSError:
                    theirs = True
                to_a_folder = os.path.isdir(here)
                if theirs or not (self.folder(here) if to_a_folder else self.place(here)):
                    found.append(here)
                elif to_a_folder:
                    found += self.below(here, deep=True)
            elif not _roots_alone(here):
                found.append(here)
            elif deep and entry.is_dir(follow_symlinks=False):
                found += self.below(here, deep=True)
        return found


def _importable(entry: os.DirEntry) -> bool:
    """Whether an entry of a ``sys.path`` folder is one Python would read from there: a module,
    a package (or namespace) folder, a distribution's metadata (its entry points are) or a
    ``.pth`` file. A checkout's ``.git`` or ``.venv`` and a ``bin``'s other programs are not.

    >>> from types import SimpleNamespace as E
    >>> [_importable(E(name=n, is_file=lambda: "." in n)) for n in ("x.py", "pkg", "x.pth")]
    [True, True, True]
    >>> [_importable(E(name=n, is_file=lambda: False)) for n in (".git", "p-1.dist-info")]
    [False, True]
    """
    read = (*importlib.machinery.all_suffixes(), ".dist-info", "egg-info", *_START_SUFFIXES)
    return entry.name.lower().endswith(read) or (
        entry.name.isidentifier()
        and not entry.is_file()  # a dangling link may be a folder later
    )


def _standard_folders() -> set[Path]:
    """The folders of this interpreter's own library and site-packages, where an installer
    writes as root: checked one level deep. Any other ``sys.path`` entry (a checkout an
    editable install or a ``.pth`` line adds) is checked all the way down."""
    import site
    import sysconfig

    names = ("stdlib", "platstdlib", "purelib", "platlib")
    folders = {sysconfig.get_paths().get(n) for n in names}
    try:
        folders |= set(site.getsitepackages())
    except AttributeError:  # an old virtualenv's site module
        pass
    folders.add(os.path.join(sysconfig.get_paths().get("platstdlib") or "", "lib-dynload"))
    return {Path(f).resolve() for f in folders if f}


def _editable_targets(modules: Iterable[object]) -> list[str]:
    """Where editable installs send imports without putting a folder on ``sys.path``: the
    ``MAPPING`` and ``NAMESPACES`` of each setuptools finder (``__editable__..._finder``),
    and the redirections of the ``editables`` package (hatchling, pdm)."""
    found: list[str] = []
    for m in modules:
        name = getattr(m, "__name__", "") or ""
        if name.startswith("__editable__") and name.endswith("_finder"):
            for value in (getattr(m, "MAPPING", None) or {}).values():
                found += [value] if isinstance(value, str) else []
            for value in (getattr(m, "NAMESPACES", None) or {}).values():
                found += (
                    [v for v in value if isinstance(v, str)] if isinstance(value, list) else []
                )
        if name == "editables.redirector":
            finder = getattr(m, "RedirectingFinder", None)
            for value in (getattr(finder, "_redirections", None) or {}).values():
                found += [value] if isinstance(value, str) else []
    return found


def _target_places(target: str) -> list[Path]:
    """What an editable install's ``target`` may run: a package is its whole folder, also when
    its ``__init__.py`` is what is named, and a single module is often named without its
    suffix, so each file it may be is looked for."""
    place = Path(target)
    if place.stem == "__init__":
        return [place.parent]
    files = [place.with_name(place.name + x) for x in importlib.machinery.all_suffixes()]
    files = [f for f in (place, *files) if os.path.lexists(f)] or [place]
    cached = [importlib.util.cache_from_source(f) for f in files if f.suffix == ".py"]
    return [*files, *map(Path, cached)]


#: the import finders whose targets hatchway knows, by module and class: Python's own, which
#: read ``sys.path``; setuptools' (:func:`_editable_targets` reads its editable maps, the
#: namespace ones among them); hatchling's and pdm's ``editables``; and those that find
#: nothing of their own: they rename or patch modules found on ``sys.path`` (distutils, six,
#: setuptools' vendored ones, virtualenv, wrapt, pytest), or find only distributions'
#: metadata (importlib_metadata), or rename a package's own modules (key_value, which
#: fastmcp loads)
_KNOWN_FINDERS = re.compile(
    r"_frozen_importlib(_external)?\.\w+"
    r"|__editable__\w+_finder\._Editable(Namespace)?Finder"
    r"|editables\.redirector\.RedirectingFinder"
    r"|_distutils_hack\.DistutilsMetaFinder"
    r"|([\w.]+\.)?six\._SixMetaPathImporter"
    r"|([\w.]+\.)?importlib_metadata\.MetadataPathFinder"
    r"|(setuptools|pkg_resources)\.extern\.VendorImporter"
    r"|wrapt\.importer\.ImportHookFinder"
    r"|key_value\._DeprecatedModuleFinder"
    r"|_virtualenv\._Finder"
    r"|_pytest\.assertion\.rewrite\.AssertionRewritingHook"
)


#: The import finders there were when hatchway was first imported: those a ``.pth`` file
#: installs, which any Python of this interpreter starts with, are among them. One added later
#: is the work of a module this process imported, which is checked as such: many packages add
#: one to rename their own modules, and none decides what another Python imports.
_FINDERS_AT_START = tuple(sys.meta_path)


def _unknown_finders(finders: Iterable[object]) -> list[str]:
    """The import finders (``sys.meta_path``) hatchway does not know the targets of. An
    editable install of meson-python, scikit-build-core or maturin adds one that imports
    from (and may build in) a checkout named nowhere else (#167)."""
    names = []
    for finder in finders:
        kind = finder if isinstance(finder, type) else type(finder)
        name = f"{kind.__module__}.{kind.__qualname__}"
        if not _KNOWN_FINDERS.fullmatch(name):
            names.append(name)
    return names


def _site_folders(user_site: str) -> list[Path]:
    """The folders whose ``.pth`` files Python reads as it starts, there or not: this
    interpreter's site-packages, and ``user_site`` (on or off here: a child may have it)."""
    import site
    import sysconfig

    folders = [sysconfig.get_paths().get(n) for n in ("purelib", "platlib")]
    try:
        folders += site.getsitepackages()
    except AttributeError:  # an old virtualenv's site module
        pass
    folders.append(user_site)
    return [Path(f) for f in dict.fromkeys(folders) if f]


#: what the ``site`` module reads in a site folder (``.start``: Python 3.15)
_START_SUFFIXES = (".pth", ".start")
_PTH_CODE = ("import ", "import\t")  # how a line that ``site`` runs starts
#: the modules an ``import`` line of a ``.pth`` file names, anywhere in it (it is a line of code)
_PTH_IMPORT = re.compile(
    r"""\b(?:import|from)[ \t]+([\w., \t]+)|(?:__import__|import_module)\)?\(\s*['"]([\w.]+)['"]"""
)


def _start_files(folder: Path) -> list[Path]:
    """The ``.pth`` files of ``folder`` (and ``.start`` ones), in the order they are read."""
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(_START_SUFFIXES))
    except OSError:
        return []
    return [folder / n for n in names]


def _pth_lines(file: Path) -> list[str]:
    """The lines of a ``.pth`` file that mean something, a path's bytes kept as they are."""
    try:
        raw = file.read_bytes()
    except OSError:  # one that cannot be read adds nothing (its folder is checked)
        return []
    lines = os.fsdecode(raw.removeprefix(codecs.BOM_UTF8)).splitlines()
    return [n for line in lines if (n := line.rstrip()) and not n.startswith("#")]


def _pth_places(folders: Iterable[Path]) -> list[Path]:
    """What the ``.pth`` files of site ``folders`` put on ``sys.path``, there or not: ``site``
    leaves out a folder that is missing as Python starts, and it may be made later (#167). No
    ``import`` line is run."""
    return [
        Path(os.path.abspath(folder / line))
        for folder in folders
        for file in _start_files(folder)
        if file.suffix == ".pth"
        for line in _pth_lines(file)
        if not line.startswith(_PTH_CODE) and "\0" not in line
    ]


def _venv_configs(executable: str, prefix: str) -> list[Path]:
    """The ``pyvenv.cfg`` files Python may read, the one beside ``executable`` first."""
    folders = dict.fromkeys((os.path.dirname(executable), prefix))
    return [Path(f) / "pyvenv.cfg" for f in folders]


def _home_of(config: Path) -> Path | None:
    """The ``home`` a ``pyvenv.cfg`` names: the folder of the Python its venv was made from."""
    try:
        lines = os.fsdecode(config.read_bytes()).splitlines()
    except OSError:
        return None
    named = (line.partition("=") for line in lines)
    home = next((v.strip() for k, eq, v in named if eq and k.strip().lower() == "home"), "")
    return Path(home) if home else None


def _library_places(start: Path) -> list[Path]:
    """Where Python looks for its own library when it is started from folder ``start``: a zip,
    then ``pythonX.Y``, in the ``lib`` of that folder and of every folder above. The zip is
    looked for all the way up first, and one found there moves the library to that folder, so
    each counts, there or not: whoever makes one gives root its ``os`` module."""
    import sysconfig

    version = Path(sysconfig.get_paths()["stdlib"]).name  # python3.12, python3.13t
    names = (version, version.replace(".", "") + ".zip")
    return [
        above / lib / name
        for above in (start, *start.parents)
        for lib in ("lib", "lib64")
        for name in names
    ]


def _mapped_libpythons(maps: str, built: Iterable[Path] = ()) -> list[Path]:
    """The shared libraries of this version of Python in the text of ``/proc/self/maps``: each
    by the name it has there, links followed, and each of ``built`` that is one of the files
    mapped, whatever the name it leads to, or whose file was given a longer name since.

    >>> ours = f"/opt/a b/libpython3.{sys.version_info[1]}.so.1.0"
    >>> lines = [ours, f"{ours} (deleted)", "/opt/x/libpython_clang.so", "[heap]"]
    >>> _mapped_libpythons(chr(10).join(f"7f0-7f1 r-xp 0 08:01 42   {at}" for at in lines)) == [Path(ours)]
    True
    """
    ours = re.compile(rf"libpython3(?:\.{sys.version_info[1]}[a-z]*)?\.so[\d.]*")
    lines = [line for line in maps.split("\n") if "/" in line]
    files = {line[line.find("/") :].removesuffix(" (deleted)"): None for line in lines}
    names = [os.path.basename(f) for f in files]
    found = [Path(f) for f in files if ours.fullmatch(os.path.basename(f))]
    found += [
        b
        for b in built
        if os.path.realpath(b) in files or any(n.startswith(b.name) for n in names)
    ]
    return list(dict.fromkeys(found))


@functools.cache  # what a process has loaded stays
def _shared_libraries() -> tuple[Path, ...]:
    """The shared ``libpython`` of this process: what the kernel says is mapped (Linux) or,
    where that cannot be read, the one this Python was built to have. None when the
    interpreter holds it itself. From its folder too Python may look for its own library: a
    framework build does, and others from 3.14. It is checked whatever the version."""
    built = _built_libpythons()
    try:
        maps = os.fsdecode(Path("/proc/self/maps").read_bytes())
    except OSError:  # not Linux
        return tuple(built)
    return tuple(_mapped_libpythons(maps, built))


def _built_libpythons() -> list[Path]:
    """Where this Python was built to have a shared library, if one is there."""
    import sysconfig

    name = sysconfig.get_config_var("INSTSONAME") or ""
    if not name or name.endswith(".a"):  # a static library is part of the interpreter
        return []
    built = [sysconfig.get_config_var(v) for v in ("LIBDIR", "PYTHONFRAMEWORKPREFIX")]
    files = [Path(f, name) for f in built if f and os.path.isabs(f)]
    return [f for f in dict.fromkeys(files) if f.exists()]


def _user_site() -> str:
    """The user site a Python of this interpreter may read, on or off in this process (``""``
    in a venv that leaves the system's packages out: it never reads one)."""
    import site

    if sys.prefix != sys.base_prefix and sys.base_prefix not in site.PREFIXES:
        return ""
    return site.getusersitepackages()


def python_start_files(folders: Iterable[Path] | None = None) -> dict[str, bytes | None]:
    """What decides, besides ``sys.path`` itself, where a new Python of this interpreter
    imports from: its venv's ``pyvenv.cfg``, each ``.pth`` file of its site folders, and each
    module such a file imports from that folder (an editable install's finder holds the map to
    its checkout), with their bytes (``None``: not there). A process that lives on compares
    it with what it was when it was checked (:func:`refuse_foreign_python`, ``since``)."""
    if folders is None:
        folders = _site_folders(_user_site())
    files = _venv_configs(sys.executable, sys.prefix)
    for folder in folders:
        for file in _start_files(folder):
            files.append(file)
            for line in _pth_lines(file):
                if not line.startswith(_PTH_CODE):
                    continue
                for named in _PTH_IMPORT.finditer(line):
                    for module in re.findall(r"[\w.]*\w", named[1] or named[2]):
                        stem = folder.joinpath(*module.split("."))
                        files += [stem.with_name(stem.name + ".py"), stem / "__init__.py"]
    found: dict[str, bytes | None] = {}
    for file in files:
        try:
            found[str(file)] = file.read_bytes()
        except OSError:
            found[str(file)] = None
    return found


def foreign_python_code(
    *,
    executable: str | None = None,
    prefix: str | None = None,
    path: Iterable[str] | None = None,
    modules: Iterable[object] | None = None,
    packages: Iterable[str] = ("hatchway",),
    user_site: str | None = None,
    standard: Iterable[str | os.PathLike[str]] | None = None,
    finders: Iterable[object] | None = None,
    seen: _Seen | None = None,
) -> list[str]:
    """What another user could change of the Python this process is, and so of what root
    runs when it runs ``sys.executable`` (#162):

    - the interpreter (a script is refused, as :func:`_roots_own_script` refuses one) and its
      venv's ``pyvenv.cfg``, its ``home``, and every place Python looks for its own library
      in, from ``home`` and from the interpreter (:func:`_library_places`);
    - for this process's own interpreter, its shared library, and the same places from there
      (:func:`_shared_libraries`);
    - every entry of ``sys.path`` and every site-packages folder, there or not yet (only root
      may be able to make one): the interpreter's own library and site-packages folders one level deep (an installer
      writes their files as root), of any other entry (a checkout a ``.pth`` line
      adds) and of what a link there names, all that can be imported from it
      (:func:`_importable`), every file and folder below;
    - every folder a ``.pth`` file names, there or not: ``site`` leaves a missing one off
      ``sys.path``, and whoever can make it runs code in the next Python (#167);
    - the user site (``~/.local/lib/pythonX.Y/site-packages``), there or not, on or off here,
      except in a venv that never reads one (:func:`_user_site`);
    - every module already imported: its file, and its ``.pyc`` or the ``__pycache__`` it
      would go in;
    - every place an editable install sends imports (:func:`_editable_targets`), and where
      ``packages`` are imported from, every file and folder below;
    - an import finder there from the start whose targets it cannot read
      (:func:`_unknown_finders`): named, and ``packages`` are then not looked up, since asking
      such a finder can run its code.

    Not covered: below an entry of the interpreter's own library and site-packages (the
    standard library's sub-packages, a dependency's own files), for a module neither imported
    yet nor in ``packages``: they are taken to be root's, as an installer run as root writes
    its own copies (one told to link them from a cache, as uv's ``--link-mode hardlink``
    does, needs a cache only root can write); and a
    missing folder that an ``import`` line of a ``.pth`` file would add; and, in a process
    started without the user site, what an ``import`` line there would add to a script's own
    Python (one hatchway starts is started without it too). Each argument left
    out is this process's own; ``user_site=""`` leaves the user site out, ``modules=()`` the
    imported modules. ``seen`` is given to note what the answer rests on (:class:`_Seen`).

    >>> foreign_python_code(executable="relative/python", prefix="none", path=[], modules=[],
    ...                     packages=[], user_site="", standard=[], finders=[])
    ['the interpreter relative/python']
    """
    verdicts = _Verdicts(seen)
    found: list[str] = []
    interpreter = executable or sys.executable
    if os.path.isabs(interpreter):
        verdicts.look(Path(interpreter))
    mine = _roots_own_file(Path(interpreter)) if os.path.isabs(interpreter) else None
    if mine is not None and seen is not None:
        seen.whole(mine)  # its first bytes are read
    if mine is None or _is_a_script(mine):
        found.append(f"the interpreter {interpreter}")
    starts = [] if mine is None else [mine.parent]
    for cfg in _venv_configs(interpreter, prefix or sys.prefix):
        if os.path.lexists(verdicts.look(cfg)) and not verdicts.place(cfg):
            found.append(str(cfg))
        if seen is not None:
            seen.whole(cfg)  # its ``home`` is read, through a link too
            seen.whole(os.path.realpath(cfg))
        if (home := _home_of(cfg)) is not None:
            starts.append(home)
    shared = _shared_libraries() if executable is None else ()
    found += [
        f"{file} (the shared library of this Python)"
        for file in shared
        if not verdicts.place(file)
    ]
    for start in dict.fromkeys([*starts, *(file.parent for file in shared)]):
        if not start.is_absolute() or not verdicts.place(start):
            what = "the home" if start in starts else "the folder of the shared library"
            found.append(f"{start} ({what} of this Python)")
            continue
        found += [
            f"{place} (where Python looks for its library)"
            for place in _library_places(start)
            if not verdicts.place(place)
        ]
    usual = _standard_folders() if standard is None else {Path(s) for s in standard}
    entries = [Path(e or os.getcwd()) for e in (sys.path if path is None else path)]
    if user_site is None:
        user_site = _user_site()
    users = [Path(user_site)] if user_site else []
    sites = _site_folders(user_site) if standard is None else [*usual, *users]
    if seen is not None:
        for file in (f for folder in sites for f in _start_files(folder)):
            verdicts.look(file)
            seen.whole(file)  # its lines are read, through a link too
            seen.whole(os.path.realpath(file))
    for where in dict.fromkeys([*entries, *sites, *users, *_pth_places(sites)]):
        where = where if where.is_absolute() else Path.cwd() / where
        if not verdicts.place(where):
            found.append(f"{where} on sys.path")
        elif os.path.isdir(where):
            shallow = where.resolve() in usual
            theirs = verdicts.below(
                where, deep=not shallow, only=None if shallow else _importable
            )
            found += [f"{p} (in {where}, on sys.path)" for p in theirs]
    imported = list(sys.modules.values()) if modules is None else list(modules)
    for m in imported:
        for place in (getattr(m, "__file__", None), getattr(m, "__cached__", None)):
            if (
                isinstance(place, str)
                and os.path.isabs(place)
                and not verdicts.place(Path(place))
            ):
                found.append(f"{place} (imported)")
    places = [
        p for t in _editable_targets(imported) if os.path.isabs(t) for p in _target_places(t)
    ]
    unknown = _unknown_finders(_FINDERS_AT_START if finders is None else finders)
    found += [f"what the import finder {name} finds" for name in unknown]
    for name in () if unknown else packages:
        try:
            spec = importlib.util.find_spec(name)
        except (ImportError, ValueError):
            spec = None
        if spec is not None:
            places += [
                Path(p)
                for p in [*(spec.submodule_search_locations or ()), spec.origin]
                if p and os.path.isabs(p)
            ]
    for place in dict.fromkeys(places):
        if not verdicts.place(place):
            found.append(f"{place} (imported from it)")
        elif os.path.isdir(place):
            found += [f"{p} (imported from {place})" for p in verdicts.below(place, deep=True)]
    return list(dict.fromkeys(found))


@contextlib.contextmanager
def _refusing_when_files_move() -> Iterator[None]:
    """A :class:`RootRefusal` in place of the error of a look at files that goes wrong: one
    went away between two looks at it, or cannot be looked at."""
    try:
        yield
    except (RootRefusal, NotImplementedError, RecursionError):  # not about files
        raise
    except (OSError, RuntimeError, ValueError) as e:  # RuntimeError: links in a circle
        raise RootRefusal(
            "as root, hatchway runs only Python no other user can change, and files changed "
            "while they were looked at, or could not be looked at "
            f"({type(e).__name__}: {e}): try again; if it says so again, start it from a folder that is there, and look at the path it names"
        ) from e


def refuse_foreign_python(
    *,
    euid: Callable[[], int] | None = None,
    packages: Iterable[str] = ("hatchway",),
    found: Callable[..., list[str]] | None = None,
    since: Mapping[str, bytes | None] | None = None,
    clean: CleanCheck | None = None,
    **given: Any,
) -> None:
    """As root, a :class:`RootRefusal` when another user could change the Python that root
    runs (:func:`foreign_python_code`, given ``given``); nothing as anyone else.

    A process that lives on gives ``since``, the :func:`python_start_files` of its first
    check: its own ``sys.path`` and finders are those it started with, and a Python it starts
    after an install reads the new ones, so a change there is refused (#167). It gives
    ``clean`` too: a check that found nothing is not done again for the same question while
    nothing it rested on has moved, and any change, by whoever, brings the full check back.
    ``clean`` needs ``since``, where what the start files say is compared, and ``modules=()``:
    the modules a living process has imported, and what they hold, change in its memory, where
    no note is taken."""
    if clean is not None and (since is None or given.get("modules") not in ((), [])):
        raise TypeError("clean needs since, and modules=()")
    if (euid or jobs.effective_uid)() != 0:
        return
    with _refusing_when_files_move():
        if since is not None and (now := python_start_files()) != since:
            changed = sorted(k for k in {*now, *since} if now.get(k) != since.get(k))
            raise RootRefusal(
                f"what Python loads as it starts has changed since this process did "
                f"({', '.join(changed[:_NAMED_AT_MOST])}): start it again, so it is checked"
            )
        packages = tuple(packages)
        asked = (
            found,
            packages,
            {k: copy(v) if isinstance(v, (list, set)) else v for k, v in given.items()},
        )
        if clean is not None:
            if clean.stands(asked):
                return
            clean.drop()
            given["seen"] = _Seen()
        theirs = (found or foreign_python_code)(packages=packages, **given)
        if not theirs:
            if clean is not None:
                clean.keep(asked, given["seen"])
            return
        more = len(theirs) - _NAMED_AT_MOST
        named = "; ".join(theirs[:_NAMED_AT_MOST]) + (f"; and {more} more" if more > 0 else "")
        raise RootRefusal(
            "as root, hatchway runs only Python no other user can change, and another user can "
            f"change {named}: install hatchway (and what it imports) where only root writes, "
            "or run this as that user"
        )


def _venv_of(python: Path) -> Path | None:
    """The folder of the venv Python runs in when started as ``python``, resolved, or ``None``
    when it is no venv's. A ``pyvenv.cfg`` beside it or one above makes it one, and the venv is
    the folder above ``bin`` either way, by the path as written (Python does not resolve a
    link to ``bin`` first)."""
    above = python.parent.parent
    if any(os.path.lexists(f / "pyvenv.cfg") for f in (python.parent, above)):
        return above.resolve(strict=True)
    return None


def _same_venv(a: Path, b: Path) -> bool:
    """Whether interpreters ``a`` and ``b``, started by these paths, are one venv's: the same
    ``pyvenv.cfg`` (:func:`_venv_of`; two venvs may share one ``bin`` through a link, #167),
    the same folder, resolved, and links to the same file. A venv's ``bin/python`` links to
    the base interpreter, so the file alone would make every venv on that base look like
    this one."""
    try:
        return (
            _venv_of(a) == _venv_of(b)
            and a.parent.resolve(strict=True) == b.parent.resolve(strict=True)
            and a.resolve(strict=True) == b.resolve(strict=True)
        )
    except (OSError, RuntimeError, ValueError):
        return False


def _script_python(script: Path) -> Path | None:
    """The interpreter ``script`` (one :func:`_roots_own_script` passed) runs, as named."""
    try:
        with open(script, "rb") as f:
            interpreters = _script_interpreter(f.readline(4096), f.readline(4096))
    except OSError:
        return None
    return interpreters[-1] if interpreters else None


def _is_a_script(path: Path) -> bool:
    """Whether ``path`` starts with ``#!`` (an unreadable one counts as one: refused)."""
    try:
        with open(path, "rb") as f:
            return f.read(2) == b"#!"
    except OSError:
        return True


def _links_only_root_changes(path: str | os.PathLike[str], *, hops: int = 40) -> bool:
    """Whether every link met resolving ``path``, one step at a time (a link's target read
    with ``os.readlink``, and the links in it followed in turn), sits in a folder
    :func:`only_root_writes` passes: whoever can write that folder could re-point it. A
    folder left by ``..`` must pass too (its owner could make it a link later, and ``..``
    would then lead into their folders). A path that is not absolute, with more than
    ``hops`` links, or that cannot be read on the way, is refused.
    """
    p = Path(path)
    if not p.is_absolute():
        return False
    here, rest = Path(p.anchor), list(p.parts[1:])
    while rest:
        name = rest.pop(0)
        if name in ("", "."):
            continue
        if name == "..":
            if only_root_writes(here) is None:
                return False
            here = here.parent
            continue
        step = here / name
        try:
            target = Path(os.readlink(step)) if step.is_symlink() else None
        except OSError:  # a folder this user cannot read (root squashed on NFS, say)
            return False
        if target is not None:
            hops -= 1
            if hops < 0 or only_root_writes(here) is None:
                return False
            if target.is_absolute():
                here = Path(target.anchor)
            rest = list(target.parts[1 if target.is_absolute() else 0 :]) + rest
            continue
        here = step
    return True


def backup(path: Path, *, settings: Settings) -> Path | None:
    if not path.exists():
        return None
    dest = (
        settings.data_dir
        / "backups"
        / f"{path.name}.{datetime.now().astimezone():%Y%m%d-%H%M%S-%f}"
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, dest)
    return dest


def key_line(
    public_key: str,
    *,
    agent: str,
    profile: str | None = None,
    from_: str | None = TAILNET_FROM,
    binary: str | None = None,
) -> str:
    """The ``authorized_keys`` line that confines ``public_key`` to the gate.

    >>> key_line("ssh-ed25519 AAAAC3Nz hatch", agent="muse", binary="/b/hatchway")
    'command="/b/hatchway gate --agent muse",restrict,from="100.64.0.0/10,fd7a:115c:a1e0::/48" ssh-ed25519 AAAAC3Nz hatch'
    """
    public_key = public_key.strip()
    if not _KEY_RE.fullmatch(public_key):
        raise ValueError("not a single OpenSSH public key (type, base64, optional comment)")
    if not _AGENT_RE.fullmatch(agent):
        raise ValueError("agent must be a short lowercase name, e.g. 'muse'")
    binary = binary or hatchway_bin()
    if any(c in binary for c in '"\\ \n'):
        raise ValueError(f"the hatchway path {binary!r} cannot go in a forced command")
    cmd = f"{binary} gate --agent {agent}"
    if profile:
        if not re.fullmatch(r"[\w.-]+", profile):
            raise ValueError("profile must be a bare name")
        cmd += f" --profile {profile}"
    opts = [f'command="{cmd}"', "restrict"]
    if from_:
        if not _FROM_RE.fullmatch(from_) or any(map(_unreadable_from, from_.split(","))):
            raise ValueError(
                "from must be addresses, CIDRs or */? patterns separated by commas "
                "(a short form such as 0/0 is refused: sshd reads it as every address)"
            )
        opts.append(f'from="{from_}"')
    return f"{','.join(opts)} {public_key}"


def _blob(line: str) -> str | None:
    m = re.search(r"(?:^|\s)(?:ssh-|ecdsa-|sk-)\S+ ([A-Za-z0-9+/]+={0,3})", line)
    return m.group(1) if m else None


def authorize(
    public_key: str,
    *,
    agent: str,
    profile: str | None = None,
    from_: str | None = TAILNET_FROM,
    authorized_keys: str | Path = "~/.ssh/authorized_keys",
    replace: bool = False,
    dry_run: bool = False,
    settings: Settings | None = None,
) -> dict:
    """Add (or confirm) the gate's line for ``public_key``, keeping every other line.

    Returns ``{"action": "added" | "ok" | "replaced" | "conflict", ...}``, plus
    ``"warnings"`` when ``from_`` admits more than one machine (see :func:`from_warning`).
    A line for the same key with different options is a ``conflict`` unless ``replace``.
    The command line asks for ``--from`` (an address, or ``tailnet``) or ``--anywhere``
    rather than defaulting; this function keeps the tailnet range as its default.
    """
    settings = settings or load_settings()
    path = Path(authorized_keys).expanduser()
    line = key_line(public_key, agent=agent, profile=profile, from_=from_)
    warned = {"warnings": [w]} if (w := from_warning(from_)) else {}
    blob = _blob(line)
    lines = path.read_text().splitlines() if path.exists() else []
    same = [i for i, ln in enumerate(lines) if _blob(ln) == blob]
    if same and all(lines[i].strip() == line for i in same):
        return {"action": "ok", "path": str(path), "line": line, **warned}
    if same and not replace:
        return {
            "action": "conflict",
            "path": str(path),
            "line": line,
            "existing": [lines[i] for i in same],
            **warned,
        }
    action = "replaced" if same else "added"
    kept = [ln for i, ln in enumerate(lines) if i not in same]
    result = {"action": action, "path": str(path), "line": line, **warned}
    if dry_run:
        return {**result, "dry_run": True}
    result["backup"] = str(backup(path, settings=settings) or "")
    _write_private(path, "\n".join(kept + [line]) + "\n")
    return result


def _write_private(path: Path, text: str) -> None:
    """Replace ``path`` atomically with a 0600 file. A symlinked ``authorized_keys``
    (a dotfiles setup) is written through, at the file it points to."""
    target = path.resolve() if path.is_symlink() else path
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")  # 0600, O_EXCL
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, target)


def check_keys(authorized_keys: str | Path = "~/.ssh/authorized_keys") -> list[dict]:
    """The gate's lines in ``authorized_keys`` whose ``from=`` admits more than one machine.

    Each finding is ``{"line": <1-based number>, "agent": ..., "warning": ...}``; nothing is
    changed. Lines that are not the gate's are ignored.
    """
    path = Path(authorized_keys).expanduser()
    found = []
    for number, text in enumerate(path.read_text().splitlines() if path.exists() else [], 1):
        if text.lstrip().startswith("#"):
            continue
        agent = re.search(r'command="[^"]*hatchway gate --agent ([a-z][a-z0-9_-]{0,31})', text)
        if not agent:
            continue
        pattern = re.search(r'(?:^|,)from="([^"]*)"', text, re.IGNORECASE)
        warning = from_warning(pattern.group(1) if pattern else None)
        if warning:
            found.append({"line": number, "agent": agent.group(1), "warning": warning})
    return found


def revoke(
    agent: str,
    *,
    authorized_keys: str | Path = "~/.ssh/authorized_keys",
    dry_run: bool = False,
    settings: Settings | None = None,
) -> dict:
    """Remove every line whose forced command is the gate for ``agent``."""
    settings = settings or load_settings()
    path = Path(authorized_keys).expanduser()
    lines = path.read_text().splitlines() if path.exists() else []
    marker = re.compile(rf'command="[^"]*hatchway gate --agent {re.escape(agent)}(\s|")')
    drop = [ln for ln in lines if marker.search(ln)]
    if not drop or dry_run:
        return {"removed": len(drop), "dry_run": dry_run, "path": str(path)}
    b = backup(path, settings=settings)
    _write_private(path, "\n".join(ln for ln in lines if ln not in drop) + "\n")
    return {"removed": len(drop), "backup": str(b), "path": str(path)}


# --- the snapshot timer -------------------------------------------------------------

LAUNCHD_LABEL = "io.github.hatchway.snapshot"


def schedule_units(
    *,
    every: int = 300,
    binary: str | None = None,
    platform: str | None = None,
    home: str | Path | None = None,
) -> dict[str, str]:
    """The files that run ``hatchway snapshot`` every ``every`` seconds, for this OS (``platform``) under ``home``."""
    binary = binary or hatchway_bin()
    log = load_settings().data_dir / "snapshot.log"
    home = Path(home).expanduser() if home else Path.home()
    if (platform or sys.platform) == "darwin":
        plist = launchd_plist(
            LAUNCHD_LABEL,
            [binary, "snapshot"],
            StartInterval=every,
            RunAtLoad=True,
            StandardOutPath=str(log),
            StandardErrorPath=str(log),
        )
        return {str(home / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"): plist}
    unit_dir = home / ".config" / "systemd" / "user"
    service = f"""[Unit]
Description=hatchway snapshot (what an outside agent may read without waiting)

[Service]
Type=oneshot
ExecStart={systemd_exec([binary, "snapshot"])}
"""
    timer = f"""[Unit]
Description=Run the hatchway snapshot every {every}s

[Timer]
OnBootSec=60
OnUnitActiveSec={every}

[Install]
WantedBy=timers.target
"""
    return {
        str(unit_dir / "hatchway-snapshot.service"): service,
        str(unit_dir / "hatchway-snapshot.timer"): timer,
    }


WHENTHEN_JOB = "hatchway-snapshot"
#: the key of the intent the job runs (data/intents/hatchway-snapshot.json)
WHENTHEN_INTENT = "hatchway-snapshot"
INTENT_FILE = Path(__file__).parent / "data" / "intents" / "hatchway-snapshot.json"


def refuse_whenthen_as_root() -> None:
    """As root, a ``ValueError`` (a refusal) unless whenthen's store would be root's own.

    whenthen keeps its jobs under ``$WHENTHEN_DATA_DIR``, else ``~/.local/share/whenthen``: in
    a store another user can write, they could change the command root runs. So as root,
    ``HOME`` must be root's home and ``WHENTHEN_DATA_DIR`` unset (``su`` without ``-``,
    ``sudo -E`` and ``env_keep`` carry it). Every whenthen call hatchway makes checks this.
    """
    refuse_foreign_home()
    if jobs.effective_uid() == 0 and os.environ.get("WHENTHEN_DATA_DIR"):
        raise ValueError(
            "WHENTHEN_DATA_DIR is set: as root, whenthen runs only on root's own store "
            "(unset it, or run this as that user)"
        )


#: the folders on ``PATH`` for whenthen run as root, after root's own ``~/.local/bin``, each
#: kept only when no user other than root can write it (:func:`root_only_folder`; Homebrew's
#: ``/usr/local/bin`` on an Intel Mac is its admin user's), so the job whenthen saves never
#: runs a planted command
ROOT_PATH = ("/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin")
#: the interpreter's variables that move no folder and import nothing: as root every other
#: ``PYTHON*`` one is refused (``PYTHONPYCACHEPREFIX`` serves a planted ``.pyc``,
#: ``PYTHONWARNINGS`` and ``PYTHONBREAKPOINT`` import a module they name)
ROOT_HARMLESS_PYTHON = (
    "PYTHONUNBUFFERED", "PYTHONIOENCODING", "PYTHONDONTWRITEBYTECODE", "PYTHONUTF8",
    "PYTHONHASHSEED", "PYTHONSAFEPATH", "PYTHONNOUSERSITE",
    # #154: output, limits and diagnostics only: tracebacks' colour, the GIL of a
    # free-threaded build, the CPU count reported, a crash's traceback to stderr, smaller
    # code objects, the digits int() converts, a warning for open() without an encoding,
    # the C locale's coercion, the plain REPL
    "PYTHON_COLORS", "PYTHON_GIL", "PYTHON_CPU_COUNT", "PYTHONFAULTHANDLER",
    "PYTHONNODEBUGRANGES", "PYTHONINTMAXSTRDIGITS", "PYTHONWARNDEFAULTENCODING",
    "PYTHONCOERCECLOCALE", "PYTHON_BASIC_REPL",
)  # fmt: skip
# still refused: PYTHONOPTIMIZE (drops every assert), PYTHONINSPECT (a root prompt when the
# script ends), PYTHONPERFSUPPORT and PYTHON_PERF_JIT_SUPPORT (write perf maps into /tmp),
# PYTHON_KEYRING_BACKEND (keyring imports the backend it names), PYTHONSTARTUP and
# PYTHON_HISTORY (a file to run or write)
#: as root, a variable that moves a folder hatchway or whenthen reads or writes, or that
#: shapes this interpreter (its import path, what it imports), is refused
ROOT_REFUSED = re.compile(
    r"(HATCHWAY|WHENTHEN)_\w*(DIR|HOME|PATH|FILE)"
    rf"|(?!(?:{'|'.join(ROOT_HARMLESS_PYTHON)})$)PYTHON\w+"
    # #154: a macOS framework build takes its program name, so sys.executable (which the
    # forced command and the schedule run), from it; recent ones also unset it once read,
    # so this catches it only where it is left, as PYTHONHOME: the defence is still an
    # environment reset before Python starts, and hatchway_bin's check of what it runs
    r"|__PYVENV_LAUNCHER__"
)
#: as root, these are kept when the rest of the caller's environment is dropped: they move
#: no folder (whenthen's task variables, the reader's time zone, the connector's OAuth app,
#: the ssh agent's socket when it is root's own (:func:`root_env`), the terminal, a proxy:
#: TLS is still checked against root's CAs)
ROOT_KEPT = (
    "WHENTHEN_FIRE", "WHENTHEN_JOB", "WHENTHEN_OCCURRENCE",
    "HATCHWAY_TZ", "HATCHWAY_OAUTH_CLIENT_ID", "HATCHWAY_OAUTH_CLIENT_SECRET",
    "SSH_AUTH_SOCK", "TERM",
    "http_proxy", "https_proxy", "no_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
)  # fmt: skip
#: root's own runtime folder (systemd-logind's, root's alone)
ROOT_RUNTIME_DIR = "/run/user/0"
#: the owners whose files root may trust: root alone (a test stands in for root with its own)
ROOT_OWNERS = frozenset({0})


def _roots_alone(path: Path, *, stat_of: Callable = os.lstat) -> bool:
    """Whether ``path`` belongs to root and no one else can write it."""
    try:
        st = stat_of(path)
    except OSError:
        return False
    return (
        st.st_uid in ROOT_OWNERS
        and not st.st_mode & 0o022
        and not has_acl(path, follow=stat_of is os.stat)
    )


#: macOS's ``ACL_TYPE_EXTENDED`` (``<sys/acl.h>``): the only ACL type it has
_DARWIN_ACL_EXTENDED = 0x00000100


@functools.lru_cache(maxsize=1)
def _darwin_libc() -> Any:
    import ctypes
    import ctypes.util

    return ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)


def _darwin_acl(path: str | os.PathLike[str], *, follow: bool) -> bool:
    """Whether ``path`` has an ACL on macOS (``chmod +a``): a write it grants is not in the
    mode bits. One that cannot be read counts as one."""
    import ctypes

    libc = _darwin_libc()
    get = libc.acl_get_file if follow else libc.acl_get_link_np
    get.restype, get.argtypes = ctypes.c_void_p, [ctypes.c_char_p, ctypes.c_int]
    acl = get(os.fsencode(path), _DARWIN_ACL_EXTENDED)
    if not acl:
        return ctypes.get_errno() != errno.ENOENT  # ENOENT: none on it
    libc.acl_free(ctypes.c_void_p(acl))
    return True


def has_acl(path: str | os.PathLike[str], *, follow: bool = False) -> bool:
    """Whether ``path`` carries an access list that may let another user write it beyond
    its mode bits (#162). On macOS, any ACL counts. On Linux a POSIX ACL's grants show in
    the group bits through its mask, which the mode check reads, so there is nothing more."""
    return sys.platform == "darwin" and _darwin_acl(path, follow=follow)


def only_root_writes(folder: str | os.PathLike[str]) -> Path | None:
    """``folder`` resolved, when only root can change what is in it, else ``None``: it and
    every folder above it belong to root, and none is writable by others (a folder above
    may be, when it is sticky, as ``/tmp``: no one else can move what root put there)."""
    try:
        real = Path(folder).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):  # ValueError: a NUL in the name
        return None
    if not _roots_alone(real, stat_of=os.stat):
        return None
    for above in real.parents:
        try:
            st = os.stat(above)
        except OSError:
            return None
        if st.st_uid not in ROOT_OWNERS or (
            st.st_mode & 0o022 and not st.st_mode & stat.S_ISVTX
        ):
            return None
        if has_acl(above, follow=True) and not st.st_mode & stat.S_ISVTX:
            return None
    return real


def root_only_folder(folder: str | os.PathLike[str]) -> bool:
    """Whether only root can change what ``folder``, as written, names: every link met on
    the way sits in a folder only root changes (:func:`_links_only_root_changes`), and when
    it is there :func:`only_root_writes` passes for it; when it is not (a dangling link is
    refused), only root can make it (its nearest folder that is there passes). A folder kept
    on root's ``PATH``.
    """
    p = Path(folder)
    if not p.is_absolute() or not _links_only_root_changes(p):
        return False
    if not os.path.lexists(p):
        return root_only_folder(next(q for q in p.parents if os.path.lexists(q)))
    return only_root_writes(p) is not None


def roots_own_agent(sock: str) -> str | None:
    """The path of the ssh agent at ``sock``, resolved, when it is root's own, else ``None``:
    an absolute path whose folder only root can change (:func:`only_root_writes`, every
    folder above it and the links on the way resolved), and the socket in it root's (not a
    link): a root-owned socket, which this takes for root's agent. Root's ssh adds root's
    key to the agent it finds (``AddKeysToAgent``): never to another user's. The resolved
    path is what is kept, so a link on the way that is re-pointed later changes nothing
    (a resolved path too long for a socket, about 104 bytes, makes the agent unusable)."""
    path = Path(sock)
    if not path.is_absolute():  # read against whatever folder ssh runs in
        return None
    folder = only_root_writes(path.parent)
    if folder is None:
        return None
    real = folder / path.name
    try:
        st = os.lstat(real)
    except OSError:
        return None
    return str(real) if stat.S_ISSOCK(st.st_mode) and st.st_uid in ROOT_OWNERS else None


def _root_home() -> str:
    import pwd

    return pwd.getpwuid(0).pw_dir


def root_env(*, with_python: bool = False, keep: Iterable[str] = ()) -> dict[str, str]:
    """Root's own minimal environment: root's ``HOME`` (from the password database), a
    ``PATH`` of root's ``~/.local/bin`` and :data:`ROOT_PATH` (with ``with_python``, the
    folder of this interpreter first, so its own scripts are found, when only root can
    write it: :func:`only_root_writes`), root's runtime folder when there is one, a fixed
    locale, and each variable named in ``keep`` that is set (``SSH_AUTH_SOCK`` only when
    it is root's own agent)."""
    home = _root_home()
    folders = [
        f for f in (str(Path(home) / ".local" / "bin"), *ROOT_PATH) if root_only_folder(f)
    ]
    if with_python and (mine := only_root_writes(Path(sys.executable).parent)):
        folders.insert(0, str(mine))
    env = {
        "HOME": home,
        "PATH": os.pathsep.join(folders),
        "USER": "root",
        "LOGNAME": "root",
        "LANG": "C.UTF-8",
    }
    if Path(ROOT_RUNTIME_DIR).is_dir():  # `systemctl --user` finds root's bus there
        env["XDG_RUNTIME_DIR"] = ROOT_RUNTIME_DIR
    kept = {k: os.environ[k] for k in keep if k in os.environ}
    if "SSH_AUTH_SOCK" in kept:
        agent = roots_own_agent(kept.pop("SSH_AUTH_SOCK"))
        if agent:
            kept["SSH_AUTH_SOCK"] = agent
    return {**kept, **env}


def whenthen_env(*, euid: Callable[[], int] | None = None) -> dict[str, str] | None:
    """The environment whenthen runs in: the caller's (``None``), but as root :func:`root_env`.

    whenthen saves the ``PATH`` it runs with into the job, and reads ``XDG_*`` for its
    systemd clock folder: as root, neither may be another user's.
    """
    if (euid or jobs.effective_uid)() != 0:
        return None
    # its own task variables: whenthen refuses a run that schedules more runs
    return root_env(keep=[k for k in ROOT_KEPT if k.startswith("WHENTHEN_")])


def refuse_foreign_environment(*, euid: Callable[[], int] | None = None) -> None:
    """As root, a ``ValueError`` (a refusal) when the environment may be another user's.

    ``HOME`` must be root's home exactly as written (``sudo`` without ``-H`` keeps the
    invoker's; a link to root's home could be re-pointed after this check), and no variable
    :data:`ROOT_REFUSED` matches may be set (a ``HATCHWAY_*`` or ``WHENTHEN_*`` folder, or
    a ``PYTHON*`` variable but :data:`ROOT_HARMLESS_PYTHON`). Other variables (``PATH``,
    ``XDG_*``, ``CLAUDE_CONFIG_DIR``, which ``su`` without ``-`` keeps) are not refused
    here: :func:`root_environment` drops them.

    What this cannot do: by the time it runs, the interpreter has already started with
    ``PYTHONPATH``, ``PYTHONHOME`` and the like, and imported the standard library through
    them. The refusal stops what would follow, not what already ran. The defence is an
    environment reset before Python starts: ``sudo`` (whose ``env_reset`` drops them,
    without ``-E`` or an ``env_keep`` for them) or ``su -``.
    """
    if (euid or jobs.effective_uid)() != 0:
        return
    if os.environ.get("HOME") != _root_home():
        raise ValueError(
            f"HOME is {os.environ.get('HOME')!r}, not root's home: as root, hatchway runs "
            "only in root's own environment (use `sudo -H` or `su -`, or run it as that user)"
        )
    if found := sorted(k for k in os.environ if ROOT_REFUSED.fullmatch(k)):
        raise ValueError(
            f"{', '.join(found)} set: as root, hatchway runs only on root's own folders and "
            "code (unset it, or run this as that user)"
        )


def root_environment(*, euid: Callable[[], int] | None = None) -> None:
    """As root, refuse another user's environment (:func:`refuse_foreign_environment`), then
    make this process's environment root's own (:func:`root_env`): every later reader of
    ``PATH``, ``XDG_*`` or ``CLAUDE_CONFIG_DIR`` (the config's tool folders, the commands the
    snapshot runs, ``systemctl``, the Claude homes skills are linked into) sees root's.

    Called by the CLI before any command that writes or runs something, and by
    :func:`setup`; a library caller of the others runs it first itself. A plain user's
    environment is left alone.
    """
    if (euid or jobs.effective_uid)() != 0:
        return
    refuse_foreign_environment(euid=lambda: 0)
    clean = root_env(with_python=True, keep=ROOT_KEPT)
    os.environ.clear()
    os.environ.update(clean)


def python_command(*, euid: Callable[[], int] | None = None) -> list[str]:
    """How hatchway starts another Python of this interpreter: ``-P`` (never the current
    folder on ``sys.path``), and as root also ``-E``, and ``-s`` when this process has no user
    site: the check of what root's Python imports (:func:`foreign_python_code`) cannot see a
    ``PYTHONPATH`` this process ignored (``-I``), nor what an editable install in a user site
    it did not read would import, and a child would use both (#167)."""
    import site

    flags = ["-P"]
    if (euid or jobs.effective_uid)() == 0:
        flags = ["-E", *flags, *([] if site.ENABLE_USER_SITE else ["-s"])]
    return [sys.executable, *flags]


#: What a run of whenthen imports that is walked in full before root runs it: this package,
#: whenthen, and the command-line package it is built on.
_WHENTHEN_IMPORTS = ("hatchway", "whenthen", "cw")


def whenthen_available(*, python: str | None = None) -> bool:
    """True when ``python -m whenthen --help`` works under the interpreter this package runs in.

    whenthen is the scheduler the fleet hands its schedules to; it is never a hard dependency.
    As root, a refusal first (:func:`refuse_whenthen_as_root`).
    """
    refuse_whenthen_as_root()
    if python is None:  # another interpreter is the caller's to vouch for
        refuse_foreign_python(packages=_WHENTHEN_IMPORTS)
    try:
        r = subprocess.run(
            [python or sys.executable, *python_command()[1:], "-m", "whenthen", "--help"],
            capture_output=True,
            env=whenthen_env(),
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def _whenthen(*args: str) -> tuple[int, dict | list | str]:
    refuse_whenthen_as_root()
    refuse_foreign_python(packages=_WHENTHEN_IMPORTS)
    r = subprocess.run(
        [*python_command(), "-m", "whenthen", *args],
        capture_output=True,
        env=whenthen_env(),
        text=True,
        check=False,
    )
    out = r.stdout.strip() or r.stderr.strip()
    try:
        return r.returncode, json.loads(out)
    except ValueError:
        return r.returncode, out


def _no_answer(code: int, answer: dict | list | str) -> dict | list | str:
    """What went wrong in a call of :func:`_whenthen` that is answered with an object;
    ``""`` when nothing did.

    >>> _no_answer(0, {"echo": "x"}), _no_answer(1, "no such job")
    ('', 'no such job')
    >>> _no_answer(0, "Traceback")
    "whenthen answered with something else than a JSON object: 'Traceback'"
    """
    if code != 0:
        return answer or f"whenthen ended with status {code}"
    if isinstance(answer, dict):
        return ""
    return f"whenthen answered with something else than a JSON object: {answer!r:.200}"


def _every_flag(every: int) -> str:
    return f"{every // 60}m" if every % 60 == 0 else f"{every}s"


def _stop_os_timer() -> list[str]:
    """Boot out and remove this package's own launchd agent or systemd timer, if present."""
    stopped = []
    if sys.platform == "darwin":
        plist = Path(f"~/Library/LaunchAgents/{LAUNCHD_LABEL}.plist").expanduser()
        jobs.refuse_steerable_units([plist])  # as root: as for the systemd units
        subprocess.run(
            ["launchctl", "bootout", f"gui/{os.getuid()}/{LAUNCHD_LABEL}"],
            capture_output=True,
            check=False,
        )
        if plist.exists():
            plist.unlink()
            stopped.append(str(plist))
    elif shutil.which("systemctl"):
        unit_dir = Path("~/.config/systemd/user").expanduser()
        names = ("hatchway-snapshot.timer", "hatchway-snapshot.service")
        # as root: never unlink through a HOME another user can steer
        jobs.refuse_steerable_units([unit_dir / n for n in names])
        subprocess.run(
            ["systemctl", "--user", "disable", "--now", "hatchway-snapshot.timer"],
            capture_output=True,
            check=False,
        )
        for name in names:
            if (unit_dir / name).exists():
                (unit_dir / name).unlink()
                stopped.append(str(unit_dir / name))
    return stopped


def _os_timer_present() -> bool:
    if sys.platform == "darwin":
        return Path(f"~/Library/LaunchAgents/{LAUNCHD_LABEL}.plist").expanduser().exists()
    return Path("~/.config/systemd/user/hatchway-snapshot.timer").expanduser().exists()


def _argv(command) -> list | None:
    """A command as words: whenthen stores ``shlex.join(argv)``, the bundled file a plain line.

    >>> _argv("'{python}' -m x") == _argv("{python} -m x") == _argv(["{python}", "-m", "x"])
    True
    """
    try:
        return shlex.split(command) if isinstance(command, str) else command
    except ValueError:  # a quote left open: as written, never equal to a good one
        return [command]


def _intent_differs(listed: dict, bundled: dict) -> bool:
    """Whether the intent whenthen lists differs from the bundled file, in what its listing
    shows: the command (as words), and each of the phrases, the description, the
    parameters' names and the folder it runs in, each where the listing carries it
    (whenthen lists ``cwd`` since addaix/whenthen#141; an older whenthen lists none, and
    then another folder is not seen).

    >>> same = {"command": "{python} -m x", "phrases": ["a"], "description": "d"}
    >>> _intent_differs({**same, "command": "'{python}' -m x", "params": {}}, same)
    False
    >>> _intent_differs({**same, "params": {"n": "required"}}, same)
    True
    >>> _intent_differs({**same, "cwd": None}, same), _intent_differs({**same, "cwd": "/x"}, same)
    (False, True)
    """
    command = bundled.get("command") or bundled.get("argv")
    fields = re.findall(r"\{(\w+)\??\}", " ".join(_argv(command) or []))
    takes = {n for n in fields if n != "python"} | set(bundled.get("params") or {})
    expected = {
        "phrases": [w.strip() for w in bundled.get("phrases") or [] if w.strip()],
        "description": (bundled.get("description") or "").strip(),
        "params": takes,
        "cwd": bundled.get("cwd"),
    }
    seen = {
        "phrases": lambda v: list(v or []),
        "description": lambda v: (v or "").strip(),
        "params": lambda v: set(v or {}),
        "cwd": lambda v: v,
    }
    return _argv(listed.get("command")) != _argv(command) or any(
        seen[k](listed[k]) != expected[k] for k in expected if k in listed
    )


def _stored_intent(key: str) -> dict | None:
    """The intent ``key`` as whenthen's vocabulary holds it, or ``None`` (reading only)."""
    code, listed = _whenthen("intents")
    if code != 0 or not isinstance(listed, list):
        return None
    return next((i for i in listed if isinstance(i, dict) and i.get("key") == key), None)


def schedule_via_whenthen(
    *,
    every: int = 300,
    source: str = "hatchway schedule",
    quote: str = "",
    dry_run: bool = False,
    run_once: bool = True,
) -> dict:
    """Register the snapshot as a whenthen job; take over from this package's own OS timer.

    Order: dry run, stop the old timer, add the job, run it once. If the add fails the old
    timer is put back. Returns ``{"scheduler": "whenthen", "job": ..., "echo": ...}``.
    A dry run writes nothing: when whenthen does not know the snapshot's intent yet, it says
    the real run adds it first, and stops there (the job's own dry run needs the intent).
    """
    stored = _stored_intent(WHENTHEN_INTENT) if dry_run else None
    if dry_run and stored is None:
        return {
            "scheduler": "whenthen",
            "dry_run": True,
            "intent": f"{WHENTHEN_INTENT!r} is added from {INTENT_FILE} on a real run",
        }
    stale = dry_run and _intent_differs(stored, json.loads(INTENT_FILE.read_text()))
    if not dry_run:
        _whenthen("intent-add", "--from", str(INTENT_FILE), "--replace")
    add = [
        "add",
        WHENTHEN_JOB,
        "--intent",
        WHENTHEN_INTENT,
        "--every",
        _every_flag(every),
        "--timeout",
        "10m",
        "--source",
        source,
        "--quote",
        quote or "run the hatchway snapshot on a schedule",
        "--replace",
    ]
    code, dry = _whenthen(*add, "--dry-run")
    if error := _no_answer(code, dry):
        return {"scheduler": "whenthen", "error": error}
    if dry_run:
        out = {"scheduler": "whenthen", "dry_run": True, "echo": dry.get("echo")}
        if stale:
            out["intent"] = (
                f"the stored {WHENTHEN_INTENT!r} differs from {INTENT_FILE}: a real run "
                "replaces it first, so the job may differ from this echo"
            )
        return out
    removed = _stop_os_timer()
    code, added = _whenthen(*add)
    if error := _no_answer(code, added):
        if code == 0 and not _no_answer(*_whenthen("show", WHENTHEN_JOB)):
            # the job is there all the same: the old timer beside it would run it twice
            return {"scheduler": "whenthen", "error": error, "restored": False}
        if removed:
            install_schedule(every=every, use_whenthen=False)
        return {"scheduler": "launchd/systemd", "error": error, "restored": bool(removed)}
    result = {
        "scheduler": "whenthen",
        "job": WHENTHEN_JOB,
        "echo": added.get("echo"),
        "removed": removed,
    }
    if run_once:
        _, ran = _whenthen("run", WHENTHEN_JOB)
        result["first_run"] = ran
    return result


def schedule_status() -> dict:
    """Who schedules the snapshot, and its state: the whenthen job when there is one."""
    try:
        available = whenthen_available()
    except ValueError as refusal:  # as root, in another user's HOME or store
        return {"scheduler": None, "refused": str(refusal), "installed": _os_timer_present()}
    if available:
        code, job = _whenthen("show", WHENTHEN_JOB)
        if code == 0 and isinstance(job, dict):
            return {
                "scheduler": "whenthen",
                "job": WHENTHEN_JOB,
                "state": job.get("state"),
                "when": job.get("when"),
                "next": job.get("next"),
                "last": job.get("last"),
            }
    present = _os_timer_present()
    return {"scheduler": "launchd/systemd" if present else None, "installed": present}


def install_schedule(
    *,
    every: int = 300,
    dry_run: bool = False,
    use_whenthen: bool | None = None,
    source: str = "hatchway schedule",
    quote: str = "",
    home: str | Path | None = None,
    platform: str | None = None,
    run: Callable = subprocess.run,
    which: Callable = shutil.which,
) -> dict:
    """Run the snapshot every ``every`` seconds.

    Through whenthen when it is there (``use_whenthen=None`` decides; an interval under a
    minute cannot be a whenthen job), else with launchd (macOS) or a systemd user timer.
    ``home``, ``platform``, ``run`` and ``which`` are the seams a test replaces (see
    :func:`hatchway.jobs.load_user_job`).
    """
    if use_whenthen is not False:
        refuse_foreign_home(home)  # as root: before whenthen runs at all (it checks again)
    if use_whenthen is None:
        use_whenthen = every >= 60 and whenthen_available()
    if use_whenthen:
        return schedule_via_whenthen(every=every, source=source, quote=quote, dry_run=dry_run)
    units = schedule_units(every=every, platform=platform, home=home)
    refuse_steerable_units(units)  # as root: before the dry run, so it says so too
    if dry_run:
        return {"dry_run": True, "files": list(units)}
    loaded = load_user_job(
        LAUNCHD_LABEL if (platform or sys.platform) == "darwin" else "hatchway-snapshot",
        units,
        unit="hatchway-snapshot.timer",
        platform=platform,
        run=run,
        which=which,
    )
    if loaded is None:
        cron = f"*/{max(every // 60, 1)} * * * * {hatchway_bin()} snapshot"
        return {
            "files": list(units),
            "loaded": f"no launchd or systemd: add to cron: {cron}",
            "error": "nothing on this machine runs it yet",
        }
    return {"files": list(units), "loaded": loaded}


# --- skills -------------------------------------------------------------------------


def install_skills(
    *, homes: list[str | Path] | None = None, force: bool = False, dry_run: bool = False
) -> list[dict]:
    """Link the bundled skills (and agents, if any) into each Claude home. Idempotent;
    something else already at a name is reported as ``conflict`` and left alone.
    Rows are those of :func:`hatchway._bundled.install_bundled`."""
    homes = homes or [os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")]
    return install_bundled(SKILLS_DIR.parent, homes=homes, force=force, dry_run=dry_run)


DFLT_TOOLS = ("crowsnest", "ol", "claude", "gh")


def _is_utf8(name: str) -> bool:
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _toml(text: str) -> str:
    """``text`` as a TOML basic string: a JSON one, but for the one character JSON leaves bare.

    >>> print(_toml("/opt/o'brien/a" + chr(34) + "b"))
    "/opt/o'brien/a\\"b"
    """
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


def write_config(
    *,
    tools: tuple[str, ...] = DFLT_TOOLS,
    profile: str = "claude-fleet",
    settings: Settings | None = None,
) -> dict:
    """Write ``config.toml`` with ``path`` set to where ``tools`` live, unless one exists.
    One that cannot be written is a :class:`~hatchway.config.UnitNotWritten`, and none is left."""
    from hatchway.config import UnitNotWritten
    from hatchway.snapshot import write_atomic

    settings = settings or load_settings()
    path = settings.config_dir / "config.toml"
    if path.exists():
        return {"action": "ok", "path": str(path)}
    dirs = list(dict.fromkeys(str(Path(w).parent) for t in tools if (w := shutil.which(t))))
    missing = [t for t in tools if not shutil.which(t)]
    body = (
        f"profile = {_toml(profile)}\n"
        f"# sshd hands a forced command a minimal PATH: where {', '.join(tools)} live\n"
        f"path = [{', '.join(map(_toml, dirs))}]\n"
        f"timeout = 120\n"
    )
    try:
        write_atomic(path, body)
    except UnicodeEncodeError:
        odd = ", ".join(ascii(d) for d in dirs if not _is_utf8(d))
        raise UnitNotWritten(
            f"{path} cannot be written: TOML is UTF-8, and this folder's name is not: {odd}"
        ) from None
    except OSError as e:
        raise UnitNotWritten(
            f"{path} cannot be written: {e.strerror or type(e).__name__}"
        ) from e
    return {"action": "written", "path": str(path), "path_dirs": dirs, "missing": missing}


def self_test(*, settings: Settings | None = None) -> dict:
    """Run the gate as sshd would (empty environment) on one allowed and one forbidden
    request. ``ok`` is false if the forbidden one was allowed or the allowed one refused."""
    binary = hatchway_bin()
    env = {"HOME": str(Path.home()), "PATH": "/usr/bin:/bin"}
    if settings is not None:
        env |= {
            "HATCHWAY_CONFIG_DIR": str(settings.config_dir),
            "HATCHWAY_DATA_DIR": str(settings.data_dir),
        }

    def run(request):
        p = subprocess.run(
            [binary, "gate", "--agent", "selftest"],
            capture_output=True,
            text=True,
            env={**env, "SSH_ORIGINAL_COMMAND": request},
            timeout=180,
            check=False,
        )
        return {
            "request": request,
            "status": p.returncode,
            "first_line": (p.stdout or p.stderr).strip().splitlines()[:1],
        }

    allowed, forbidden = run("help"), run("cat ~/.ssh/authorized_keys")
    return {
        "ok": allowed["status"] == 0 and forbidden["status"] == 126,
        "allowed": allowed,
        "forbidden": forbidden,
    }


def setup(
    public_key: str,
    *,
    agent: str,
    every: int | None = 300,
    skills: bool = True,
    from_: str | None = TAILNET_FROM,
    settings: Settings | None = None,
) -> dict:
    """Everything a machine needs, in order, stopping before the key if the gate fails:
    config, self-test, authorize, snapshot and its timer, skills. Idempotent."""
    from hatchway.snapshot import snapshot

    root_environment()  # as root: refused, or root's own, before anything is written or run
    settings = settings or load_settings()
    report = {"config": write_config(settings=settings)}
    settings = load_settings()
    report["self_test"] = self_test()
    report["profile_warnings"] = list(
        load_profile(settings.profile, settings=settings, check=True).warnings
    )
    if not report["self_test"]["ok"]:
        report["stopped"] = "the gate self-test failed: no key was installed"
        return report
    report["authorize"] = authorize(public_key, agent=agent, from_=from_, settings=settings)
    if every:
        index = snapshot(settings=settings)
        report["snapshot"] = {k: v.get("status") for k, v in index["files"].items()}
        try:
            report["schedule"] = install_schedule(every=every)
        except (OSError, ValueError, subprocess.CalledProcessError) as e:
            report["schedule"] = {
                "error": str(e),
                "cron": f"*/{max(every // 60, 1)} * * * * {hatchway_bin()} snapshot",
            }
    if skills:
        report["skills"] = install_skills(homes=claude_homes())
    return report
