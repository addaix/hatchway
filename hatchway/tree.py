"""Read-only access to allowlisted folder trees: the ``tree`` rule kind.

A ``tree`` rule lets an agent list a folder or read a text file anywhere under the folders a
machine's ``config.toml`` names, and nowhere else::

    [trees.files]
    roots = { PP = "~/projects" }          # name -> folder; nothing is served without one
    deny = ["~/projects/clients", "*recordings*"]   # required: [] is a decision too
    max_bytes = 524288                     # a read is cut there, and says so
    max_entries = 500                      # a listing is cut there, and says so

The rule names the tree and the action (``list`` or ``read``); the folders, the deny list and
the caps are the machine's, in one place (its config), never the profile's.

What keeps a request inside, in order:

1. **The words.** A path is absolute, ``~/...``, or starts with a root's name (``PP/...``,
   also ``$PP/...``); a ``..`` part or an empty part (``a//b``) is refused outright.
2. **The canonical path.** The path is resolved (every symlink followed) and both the path as
   asked and the path it resolves to must lie under a root. A symlink inside a root that leads
   out of every root is refused, whatever it is called.
3. **The deny list**, checked on the path as asked and on the path it resolves to: a built-in
   floor that a config cannot remove (any hidden part such as ``.env``, ``.git``, ``.ssh``; key,
   certificate, credential, token, cookie and secret files), plus the config's own entries.
   Names are compared by a caseless key (Unicode case folding and normalisation), the way a
   case-insensitive file system (APFS, NTFS) compares them, so ``Clients`` or ``ſecret`` (long
   s) cannot slip past ``clients`` or ``*secret*``.
4. **The open.** The resolved path is opened one part at a time from ``/`` with
   ``O_NOFOLLOW``, so a part swapped for a symlink after the check is refused rather than
   followed. Where the system says which path an open file has (``F_GETPATH`` on macOS,
   ``/proc/self/fd`` on Linux), that on-disk spelling is checked again. Only a regular file on
   the root's own device is read: never a FIFO, a device, a mount, a file with other names (a
   hard link, which could be a secret under an innocent name), a binary, or a text holding a
   private key or a token.

Nothing here writes, runs or creates anything. The gate logs every request, as for any rule.

>>> import tempfile, os
>>> d = Path(tempfile.mkdtemp()).resolve()
>>> _ = (d / "notes.md").write_text("hello")
>>> _ = (d / ".env").write_text("SECRET=1")
>>> t = Tree.from_mapping({"roots": {"PP": str(d)}, "deny": []})
>>> read_text(locate("PP/notes.md", t), t)
'hello'
>>> locate("PP/.env", t)
'hidden files and folders are never served'
>>> locate("/etc/passwd", t)
'outside the allowed folders (a listing with no path names them)'
"""

from __future__ import annotations

import fnmatch
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

DFLT_TREE = "files"
DFLT_MAX_BYTES = 512 * 1024
DFLT_MAX_ENTRIES = 500
MAX_MAX_BYTES = 8 * 1024 * 1024
MAX_MAX_ENTRIES = 10_000
#: Bytes looked at for a NUL byte, the sign of a binary file.
BINARY_PROBE = 8192
#: What a tree path may look like as a word: printable, no control characters, bounded.
DFLT_TREE_PATTERN = r"[^\x00-\x1f\x7f]{1,1024}"
#: The floor: names (matched by caseless key, on every part of a path) that are never served,
#: whatever the config says. Hidden parts (``.env``, ``.git``, ``.ssh``) are refused separately.
DENY_FLOOR = (
    # keys and certificates
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.p8",
    "*.der",
    "*.asc",
    "*.jks",
    "*.keystore",
    "*.kdbx",
    "*.gpg",
    "*.ppk",
    "*.ovpn",
    "*.agekey",
    "key.txt",
    "keys.txt",
    "*.keychain*",
    "*.mobileprovision",
    "authkey_*",
    "wallet.dat",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    "authorized_keys",
    "known_hosts",
    # secrets, credentials, tokens
    "*secret*",
    "*credential*",
    "*password*",
    "*passwd*",
    "*apikey*",
    "*api_key*",
    "*api-key*",
    "*token*.json",
    "*tokens*",
    "*.token",
    "token",
    "token.txt",
    "*_token",
    "*-token",
    "*.env",
    "env.local",
    "*.netrc",
    "*.pypirc",
    "*.npmrc",
    "*htpasswd*",
    "rclone.conf",
    "service-account*.json",
    "firebase-adminsdk*",
    "kubeconfig*",
    "*.kubeconfig",
    "*.tfstate*",
    "*.tfvars",
    # session state: a cookie jar or a saved browser login is the account itself
    "*cookie*",
    "*.har",
    "auth.json",
    "*storage*state*",
)
#: Text that marks a private key or a live token: a file holding one is never served, whatever
#: its name (a copy, a rename, a hard link the name checks cannot see).
SECRET_MARKERS = re.compile(
    rb"-{5}BEGIN [A-Z0-9 ]*PRIVATE KEY-{5}|BEGIN PGP PRIVATE KEY|AGE-SECRET-KEY-1"
    rb'|"private_key"\s*:|aws_secret_access_key\s*=|"refresh_token"\s*:|client-key-data:'
    rb"|\bghp_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}|\bsk-ant-[A-Za-z0-9_-]{20,}"
    rb"|\bAKIA[0-9A-Z]{16}\b|\bxox[abpr]-[A-Za-z0-9-]{10,}"
    rb"|\bgh[ousr]_[A-Za-z0-9]{30,}|\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}|\bhf_[A-Za-z0-9]{30,}"
    rb"|\bnpm_[A-Za-z0-9]{30,}|\bpypi-AgE[A-Za-z0-9_-]{20,}|\bglpat-[A-Za-z0-9_-]{20,}"
    rb"|\bAIza[0-9A-Za-z_-]{35}|\b[sr]k_live_[A-Za-z0-9]{20,}|PuTTY-User-Key-File"
    rb"|\boauth_token:\s*\S{20,}"
)
OUTSIDE = "outside the allowed folders (a listing with no path names them)"
HIDDEN = "hidden files and folders are never served"
DENIED = "this file or folder is never served (secrets, keys and private folders)"
UNREADABLE = "this path cannot be resolved"
_F_GETPATH = 50  # macOS fcntl: the path of an open file, as the file system spells it


def key(name: str) -> str:
    """A name as a case-insensitive file system compares it: folded and normalised.

    >>> key("Client_ſecret.JSON") == key("client_secret.json")
    True
    >>> key("STRASSE") == key("straße")
    True
    """
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", name).casefold())


def _keyed(path: Path) -> tuple[str, ...]:
    return tuple(key(p) for p in path.parts)


def _under_k(path: Path, base: Path) -> bool:
    """``path`` is ``base`` or below it, compared by caseless key."""
    kp, kb = _keyed(path), _keyed(base)
    return kp[: len(kb)] == kb


def _glob(name: str, pattern: str) -> bool:
    return fnmatch.fnmatchcase(key(name), key(pattern))


def _expand(p: str) -> Path:
    return Path(os.path.expanduser(p))


@dataclass(frozen=True)
class Root:
    """One allowed folder: its name, the folder as configured and where it resolves."""

    name: str
    given: Path
    real: Path


@dataclass(frozen=True)
class Tree:
    """One configured tree: its roots, the deny entries added to the floor, and the caps."""

    roots: tuple[Root, ...]
    deny: tuple[str, ...] = ()
    max_bytes: int = DFLT_MAX_BYTES
    max_entries: int = DFLT_MAX_ENTRIES

    @classmethod
    def from_mapping(cls, d: Mapping, *, name: str = DFLT_TREE) -> Tree:
        """Read ``[trees.NAME]``; anything malformed raises, so the gate fails closed.

        ``deny`` must be stated, even as ``[]``: private folders are left out by a decision,
        never served by an omission.

        >>> Tree.from_mapping({"roots": {}})
        Traceback (most recent call last):
        ...
        ValueError: [trees.files] roots must name at least one folder: {NAME = "path"}
        """
        where = f"[trees.{_shown(name)}]"
        unknown = set(d) - {"roots", "deny", "max_bytes", "max_entries"}
        if unknown:
            raise ValueError(f"{where}: unknown keys {sorted(unknown)}")
        roots = d.get("roots")
        if not isinstance(roots, Mapping) or not roots:
            raise ValueError(f'{where} roots must name at least one folder: {{NAME = "path"}}')
        made = []
        for rname, path in roots.items():
            if not isinstance(path, str) or not path.strip():
                raise ValueError(f"{where} roots.{_shown(rname)} must be a path")
            if not rname or "/" in rname or rname.startswith(("$", "~", ".")):
                raise ValueError(f"{where}: root name {rname!r} must be a plain word")
            given = _expand(path)
            if not given.is_absolute():
                raise ValueError(f"{where} roots.{_shown(rname)}: {path!r} is not absolute")
            made.append(Root(rname, Path(os.path.normpath(given)), given.resolve()))
        if "deny" not in d:
            raise ValueError(
                f"{where} deny must be stated: the private folders to leave out, or [] for none"
            )
        deny = d["deny"]
        if not isinstance(deny, list) or not all(isinstance(x, str) and x for x in deny):
            raise ValueError(f"{where} deny must be a list of non-empty strings")

        def cap(k: str, dflt: int, ceiling: int) -> int:
            v = d.get(k, dflt)
            if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= ceiling:
                raise ValueError(f"{where} {k} must be a whole number from 1 to {ceiling}")
            return v

        return cls(
            roots=tuple(made),
            deny=tuple(deny),
            max_bytes=cap("max_bytes", DFLT_MAX_BYTES, MAX_MAX_BYTES),
            max_entries=cap("max_entries", DFLT_MAX_ENTRIES, MAX_MAX_ENTRIES),
        )

    def guarding(self, *paths: str | Path) -> Tree:
        """This tree with ``paths`` (the gate's own config and records) denied as well."""
        return replace(self, deny=self.deny + tuple(str(p) for p in paths))


def trees_from_config(d: Mapping) -> dict[str, Tree]:
    """Every ``[trees.NAME]`` table of a config, parsed."""
    if not isinstance(d, Mapping):
        raise ValueError("[trees] must be a table of trees: [trees.NAME]")  # noqa: TRY004  # a config error, read as one
    return {name: Tree.from_mapping(t, name=name) for name, t in d.items()}


def _shown(name: str) -> str:
    """A name of the config in a message of one line.

    >>> print(_shown("files"), _shown("a" + chr(10) + "b"))
    files 'a\\nb'
    """
    return name if name.isprintable() else repr(name)


@dataclass(frozen=True)
class Located:
    """A path the checks let through: its root, and its resolved path (no symlink in it)."""

    root: Root
    real: Path

    @property
    def shown(self) -> str:
        """``ROOT/rel``: how the path is named back to the agent (never the absolute path)."""
        rel = self.real.relative_to(self.root.real)
        return self.root.name + ("" if rel == Path(".") else f"/{rel.as_posix()}")


def _under(path: Path, base: Path) -> bool:
    return path == base or base in path.parents


def _root_of(path: Path, roots: Sequence[Root], *, attr: str) -> Root | None:
    """The deepest root ``path`` lies under (by the root's ``given`` or ``real`` folder)."""
    hits = [r for r in roots if _under(path, getattr(r, attr))]
    return max(hits, key=lambda r: len(getattr(r, attr).parts), default=None)


def _parts_hit(parts: Sequence[str], pattern: str) -> bool:
    """Does ``pattern`` (``a/b`` style, globs per part) name a prefix of ``parts``?"""
    pat = [p for p in PurePosixPath(pattern).parts if p != "/"]
    if not pat or len(pat) > len(parts):
        return False
    return all(_glob(a, b) for a, b in zip(parts, pat, strict=False))


def _bad_parts(parts: Sequence[str], deny: Sequence[str]) -> str:
    if any(p.startswith(".") for p in parts):
        return HIDDEN
    for pattern in DENY_FLOOR:
        if any(_glob(p, pattern) for p in parts):
            return DENIED
    for entry in deny:
        if entry.startswith(("/", "~")):
            continue  # absolute entries are checked on the whole path
        if "/" in entry:
            if _parts_hit(parts, entry):
                return DENIED
        elif any(_glob(p, entry) for p in parts):
            return DENIED
    return ""


def denial(path: Path, root: Root, *, deny: Sequence[str] = ()) -> str:
    """Why ``path`` (under ``root``) is never served, or ``""``.

    The floor is checked on every part below the root; a config entry is a name glob (no
    ``/``: any part), a path glob relative to every root (``clients/*``), or an absolute
    folder (``~/projects/clients``) that the path must not be in. Every comparison is by
    caseless key.

    >>> r = Root("PP", Path("/p"), Path("/p"))
    >>> denial(Path("/p/a/.git/config"), r)
    'hidden files and folders are never served'
    >>> denial(Path("/p/a/server.KEY"), r)
    'this file or folder is never served (secrets, keys and private folders)'
    >>> denial(Path("/p/Clients/x/notes.md"), r, deny=["/p/clients"])
    'this file or folder is never served (secrets, keys and private folders)'
    >>> denial(Path("/p/a/notes.md"), r, deny=["/p/clients", "*recordings*"])
    ''
    """
    for base in (root.real, root.given):
        if _under_k(path, base):  # by caseless key: the disk may spell the root otherwise
            parts = path.parts[len(base.parts) :]
            break
    else:
        return OUTSIDE
    if why := _bad_parts(parts, deny):
        return why
    for entry in deny:
        if entry.startswith(("/", "~")):
            target = Path(os.path.normpath(_expand(entry)))
            try:
                resolved = target.resolve()
            except (OSError, RuntimeError):
                resolved = target
            if _under_k(path, target) or _under_k(path, resolved):
                return DENIED
    return ""


def _asked(arg: str, roots: Sequence[Root]) -> Path | str:
    """The absolute path a request names, or why it names none."""
    arg = arg.strip().removeprefix("$")
    if not arg:
        return "an empty path"
    if "\x00" in arg:
        return "the path carries a NUL byte"
    if "//" in arg:
        return "an empty part ('//') is never allowed in a path"
    if any(p == ".." for p in PurePosixPath(arg).parts):
        return "'..' is never allowed in a path"
    if arg.startswith("~"):
        p = _expand(arg)
        if not p.is_absolute():  # ~someone that does not exist
            return OUTSIDE
        return Path(os.path.normpath(p))
    if arg.startswith("/"):
        return Path(os.path.normpath(arg))
    head, _, rest = arg.partition("/")
    named = [r for r in roots if r.name == head] or [
        r for r in roots if key(r.name) == key(head)
    ]
    if len(named) != 1:
        names = ", ".join(r.name for r in roots)
        return f"a path starts with /, ~ or a folder's name ({names})"
    return Path(os.path.normpath(named[0].given / rest)) if rest else named[0].given


def _root_refusal(root: Root) -> str:
    """A root whose folder is hidden or a secret, or is ``/``, the home folder or above it, is
    served by no request (a root link repointed after the config was written)."""
    home = Path.home().resolve()
    if root.real == home or root.real in home.parents:
        return f"the folder {root.name} now leads to the home folder or above it: not served"
    return _bad_parts(root.real.parts[1:], ())


def locate(arg: str, tree: Tree) -> Located | str:
    """Check the path ``arg`` names against ``tree``: a :class:`Located`, or why not.

    Both the path as asked and the path it resolves to must lie under a root and pass the
    deny list; a path that does not exist is refused like one outside (nothing about the
    machine's files outside the roots is said). Never raises for anything the path holds.
    """
    asked = _asked(arg, tree.roots)
    if isinstance(asked, str):
        return asked
    root_asked = _root_of(asked, tree.roots, attr="given") or _root_of(
        asked, tree.roots, attr="real"
    )
    if root_asked is None:
        return OUTSIDE
    if why := denial(asked, root_asked, deny=tree.deny):
        return why
    try:
        real = Path(os.path.realpath(asked))
        exists = os.path.lexists(real)
    except (OSError, RecursionError, RuntimeError, ValueError):
        return UNREADABLE
    root = _root_of(real, tree.roots, attr="real")
    if root is None:
        return OUTSIDE
    if why := _root_refusal(root) or denial(real, root, deny=tree.deny):
        return why
    if not exists:
        return f"nothing at {arg[:80]!r}"
    return Located(root, real)


class TreeRefusal(Exception):
    """A located path that still cannot be served (it changed, or it is not text)."""


def _fd_path(fd: int) -> Path | None:
    """The path the system gives an open file, spelled as on disk; ``None`` where the system
    has no way to say. Where it has one (macOS, Linux) and fails (the name was unlinked
    meanwhile, the path is too long), raise :class:`TreeRefusal`: the check fails closed."""
    if sys.platform != "darwin" and not sys.platform.startswith("linux"):
        return None
    try:
        if sys.platform == "darwin":
            import fcntl

            raw = fcntl.fcntl(fd, _F_GETPATH, b"\0" * 1024)
            got = os.fsdecode(raw.split(b"\0", 1)[0])
        else:
            got = os.readlink(f"/proc/self/fd/{fd}")
    except OSError:
        raise TreeRefusal("the file changed while it was opened: not served") from None
    if not got.startswith("/") or got.endswith(" (deleted)"):
        raise TreeRefusal("the file changed while it was opened: not served")
    return Path(got)


def _recheck(fd: int, located: Located, tree: Tree) -> None:
    """Check the open file's own path and device again; raise :class:`TreeRefusal` if not ok."""
    ondisk = _fd_path(fd)
    if ondisk is not None:
        hits = [r for r in tree.roots if _under_k(ondisk, r.real)]
        root = max(hits, key=lambda r: len(r.real.parts), default=None)
        if root is None:
            raise TreeRefusal(OUTSIDE)
        if why := denial(ondisk, root, deny=tree.deny):
            raise TreeRefusal(why)
    try:
        root_dev = os.stat(located.root.real).st_dev
    except OSError:
        raise TreeRefusal(UNREADABLE) from None
    if os.fstat(fd).st_dev != root_dev:
        raise TreeRefusal(f"{located.shown} is on another device (a mount): not served")


def _open_walk(path: Path, *, directory: bool) -> tuple[int, int]:
    """Open ``path`` one part at a time from ``/``, never following a symlink; return the
    open parent folder and the open ``path`` (close both).

    ``path`` is a resolved path, so it holds no symlink; one that appears now (a part swapped
    after the check) makes the open fail with ``OSError`` instead of leading elsewhere.
    """
    parent = -1
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        parts = path.parts[1:]
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            flags = os.O_RDONLY | os.O_NOFOLLOW
            if not last or directory:
                flags |= os.O_DIRECTORY
            else:
                flags |= os.O_NONBLOCK  # a FIFO opens at once; fstat then refuses it
            nxt = os.open(part, flags, dir_fd=fd)
            if parent >= 0:
                os.close(parent)
            parent, fd = fd, nxt
        return parent, fd
    except BaseException:
        os.close(fd)
        if parent >= 0:
            os.close(parent)
        raise


def _same_single_entry(parent: int, name: str, fd: int) -> bool:
    """Is the open file still the one entry ``name`` of ``parent``, with no other name?

    Checked after the read: a hard link put in and taken out again around the open (to get a
    file served under an innocent name, then hide the second name) fails it either way.
    """
    try:
        now = os.fstat(fd)
        entry = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except OSError:
        return False
    return (
        (now.st_dev, now.st_ino) == (entry.st_dev, entry.st_ino)
        and now.st_nlink == 1
        and entry.st_nlink == 1
    )


def read_text(located: Located | str, tree: Tree) -> str:
    """The text of one regular file, cut at ``tree.max_bytes`` with a line saying so."""
    if isinstance(located, str):
        raise TreeRefusal(located)
    try:
        parent, fd = _open_walk(located.real, directory=False)
    except IsADirectoryError:
        raise TreeRefusal(f"{located.shown} is a folder: list it instead") from None
    except OSError as e:
        raise TreeRefusal(f"{located.shown} cannot be opened ({e.strerror})") from None
    try:
        st = os.fstat(fd)
        if stat.S_ISDIR(st.st_mode):
            raise TreeRefusal(f"{located.shown} is a folder: list it instead")
        if not stat.S_ISREG(st.st_mode):
            raise TreeRefusal(f"{located.shown} is not a regular file")
        if st.st_nlink > 1:
            raise TreeRefusal(f"{located.shown} has other names (a hard link): not served")
        _recheck(fd, located, tree)
        os.set_blocking(fd, True)
        with os.fdopen(fd, "rb", closefd=False) as f:
            data = f.read(tree.max_bytes + 1)
        if not _same_single_entry(parent, located.real.name, fd):
            raise TreeRefusal(f"{located.shown} changed while it was read: not served")
    finally:
        os.close(fd)
        os.close(parent)
    if b"\x00" in data[:BINARY_PROBE]:
        raise TreeRefusal(f"{located.shown} is a binary file ({st.st_size} bytes): not shown")
    if SECRET_MARKERS.search(data):
        raise TreeRefusal(f"{located.shown} holds what looks like a private key or a token")
    text = data[: tree.max_bytes].decode("utf-8", errors="replace")
    if len(data) > tree.max_bytes:
        text += f"\n[cut at {tree.max_bytes} of {st.st_size} bytes]\n"
    return text


def _stamp(st: os.stat_result) -> str:
    return f"{datetime.fromtimestamp(st.st_mtime, UTC):%Y-%m-%dT%H:%M:%SZ}"


def list_dir(located: Located | str, tree: Tree) -> str:
    """One line per entry of a folder (``d``/``f``/``l``, time, size, name), cut at
    ``tree.max_entries``; never follows a link, and leaves out hidden and refused entries,
    saying how many."""
    if isinstance(located, str):
        raise TreeRefusal(located)
    try:
        parent, fd = _open_walk(located.real, directory=True)
        if parent >= 0:
            os.close(parent)
    except NotADirectoryError:
        raise TreeRefusal(f"{located.shown} is a file: read it instead") from None
    except OSError as e:
        raise TreeRefusal(f"{located.shown} cannot be opened ({e.strerror})") from None
    rows, left_out, more = [], 0, False
    try:
        _recheck(fd, located, tree)
        with os.scandir(fd) as entries:
            for entry in entries:
                if len(rows) >= tree.max_entries:
                    more = True
                    break
                if denial(located.real / entry.name, located.root, deny=tree.deny):
                    left_out += 1
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISLNK(st.st_mode):
                    rows.append((entry.name, f"l  {_stamp(st)}  {'-':>9}  {entry.name}@"))
                elif stat.S_ISDIR(st.st_mode):
                    rows.append((entry.name, f"d  {_stamp(st)}  {'-':>9}  {entry.name}/"))
                elif stat.S_ISREG(st.st_mode):
                    rows.append(
                        (entry.name, f"f  {_stamp(st)}  {st.st_size:>9}  {entry.name}")
                    )
    finally:
        os.close(fd)
    shown = [line for _, line in sorted(rows, key=lambda r: r[0].lower())]
    tail = []
    if more:
        tail.append(f"[more than {tree.max_entries} entries: the rest are not listed]")
    if left_out:
        tail.append(f"[{left_out} hidden or refused entries not listed]")
    return "\n".join([located.shown, *(shown or ["(empty)"]), *tail]) + "\n"


def _home_relative(p: Path) -> str:
    home = Path.home()
    return f"~/{p.relative_to(home).as_posix()}" if _under(p, home) and p != home else str(p)


def list_roots(tree: Tree) -> str:
    """The folders this tree serves, by name: what a path may start with."""
    return (
        "\n".join(f"{r.name}  {_home_relative(r.given)}" for r in tree.roots)
        + "\n(a path is NAME/sub/folder, or a path under one of these, ~/ or absolute)\n"
    )
