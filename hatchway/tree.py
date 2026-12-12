"""Read-only access to allowlisted folder trees: the ``tree`` rule kind.

A ``tree`` rule lets an agent list a folder or read a text file anywhere under the folders a
machine's ``config.toml`` names, and nowhere else::

    [trees.files]
    roots = { PP = "~/projects" }          # name -> folder; nothing is served without one
    deny = ["~/projects/clients", "*recordings*"]   # added to the built-in floor
    max_bytes = 524288                     # a read is cut there, and says so
    max_entries = 500                      # a listing is cut there, and says so

The rule names the tree and the action (``list`` or ``read``); the folders, the deny list and
the caps are the machine's, in one place (its config), never the profile's.

What keeps a request inside, in order:

1. **The words.** A path is absolute, ``~/...``, or starts with a root's name (``PP/...``,
   also ``$PP/...``); a ``..`` part is refused outright.
2. **The canonical path.** The path is resolved (every symlink followed) and both the path as
   asked and the path it resolves to must lie under a root. A symlink inside a root that leads
   out of every root is refused, whatever it is called.
3. **The deny list**, checked on the path as asked and on the path it resolves to: a built-in
   floor that a config cannot remove (any hidden part such as ``.env``, ``.git``, ``.ssh``; key,
   certificate, credential, token and secret files), plus the config's own entries.
4. **The open.** The resolved path is opened one part at a time from ``/`` with
   ``O_NOFOLLOW``, so a part swapped for a symlink after the check is refused rather than
   followed. Only a regular file is read, never a FIFO or a device, and a file with a NUL byte
   in its first block is refused as binary.

Nothing here writes, runs or creates anything. The gate logs every request, as for any rule.

>>> import tempfile, os
>>> d = Path(tempfile.mkdtemp()).resolve()
>>> _ = (d / "notes.md").write_text("hello")
>>> _ = (d / ".env").write_text("SECRET=1")
>>> t = Tree.from_mapping({"roots": {"PP": str(d)}})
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
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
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
#: The floor: names (matched without case, on every part of a path) that are never served,
#: whatever the config says. Hidden parts (``.env``, ``.git``, ``.ssh``) are refused separately.
DENY_FLOOR = (
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*.kdbx",
    "*.gpg",
    "*.ppk",
    "*.ovpn",
    "*.agekey",
    "key.txt",
    "keys.txt",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    "authorized_keys",
    "known_hosts",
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
    "service-account*.json",
)
OUTSIDE = "outside the allowed folders (a listing with no path names them)"
HIDDEN = "hidden files and folders are never served"
DENIED = "this file or folder is never served (secrets, keys and private folders)"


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

        >>> Tree.from_mapping({"roots": {}})
        Traceback (most recent call last):
        ...
        ValueError: [trees.files] roots must name at least one folder: {NAME = "path"}
        """
        where = f"[trees.{name}]"
        unknown = set(d) - {"roots", "deny", "max_bytes", "max_entries"}
        if unknown:
            raise ValueError(f"{where}: unknown keys {sorted(unknown)}")
        roots = d.get("roots")
        if not isinstance(roots, Mapping) or not roots:
            raise ValueError(f'{where} roots must name at least one folder: {{NAME = "path"}}')
        made = []
        for rname, path in roots.items():
            if not isinstance(path, str) or not path.strip():
                raise ValueError(f"{where} roots.{rname} must be a path")
            if not rname or "/" in rname or rname.startswith(("$", "~", ".")):
                raise ValueError(f"{where}: root name {rname!r} must be a plain word")
            given = _expand(path)
            if not given.is_absolute():
                raise ValueError(f"{where} roots.{rname}: {path!r} is not absolute")
            made.append(Root(rname, Path(os.path.normpath(given)), given.resolve()))
        deny = d.get("deny", [])
        if not isinstance(deny, list) or not all(isinstance(x, str) and x for x in deny):
            raise ValueError(f"{where} deny must be a list of non-empty strings")

        def cap(key: str, dflt: int, ceiling: int) -> int:
            v = d.get(key, dflt)
            if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= ceiling:
                raise ValueError(f"{where} {key} must be a whole number from 1 to {ceiling}")
            return v

        return cls(
            roots=tuple(made),
            deny=tuple(deny),
            max_bytes=cap("max_bytes", DFLT_MAX_BYTES, MAX_MAX_BYTES),
            max_entries=cap("max_entries", DFLT_MAX_ENTRIES, MAX_MAX_ENTRIES),
        )


def trees_from_config(d: Mapping) -> dict[str, Tree]:
    """Every ``[trees.NAME]`` table of a config, parsed."""
    if not isinstance(d, Mapping):
        raise ValueError("[trees] must be a table of trees: [trees.NAME]")  # noqa: TRY004  # a config error, read as one
    return {name: Tree.from_mapping(t, name=name) for name, t in d.items()}


@dataclass(frozen=True)
class Located:
    """A path the checks let through: its root, and its resolved path (no symlink in it)."""

    root: Root
    real: Path

    @property
    def shown(self) -> str:
        """``ROOT/rel``: how the path is named back to the agent."""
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
    return all(fnmatch.fnmatchcase(a.lower(), b.lower()) for a, b in zip(parts, pat))


def denial(path: Path, root: Root, *, deny: Sequence[str] = ()) -> str:
    """Why ``path`` (under ``root``) is never served, or ``""``.

    The floor is checked on every part below the root; a config entry is a name glob (no
    ``/``: any part), a path glob relative to every root (``clients/*``), or an absolute
    folder (``~/projects/clients``) that the path must not be in.

    >>> r = Root("PP", Path("/p"), Path("/p"))
    >>> denial(Path("/p/a/.git/config"), r)
    'hidden files and folders are never served'
    >>> denial(Path("/p/a/server.KEY"), r)
    'this file or folder is never served (secrets, keys and private folders)'
    >>> denial(Path("/p/clients/x/notes.md"), r, deny=["clients"])
    'this file or folder is never served (secrets, keys and private folders)'
    >>> denial(Path("/p/a/notes.md"), r, deny=["/p/clients", "*recordings*"])
    ''
    """
    for base in (root.real, root.given):
        if _under(path, base):
            parts = path.relative_to(base).parts
            break
    else:
        return OUTSIDE
    if any(p.startswith(".") for p in parts):
        return HIDDEN
    for pattern in DENY_FLOOR:
        if any(fnmatch.fnmatchcase(p.lower(), pattern) for p in parts):
            return DENIED
    for entry in deny:
        if entry.startswith(("/", "~")):
            target = Path(os.path.normpath(_expand(entry)))
            if _under(path, target) or _under(path, target.resolve()):
                return DENIED
        elif "/" in entry:
            if _parts_hit(parts, entry):
                return DENIED
        elif any(fnmatch.fnmatchcase(p.lower(), entry.lower()) for p in parts):
            return DENIED
    return ""


def _asked(arg: str, roots: Sequence[Root]) -> Path | str:
    """The absolute path a request names, or why it names none."""
    arg = arg.strip().removeprefix("$")
    if not arg:
        return "an empty path"
    if "\x00" in arg:
        return "the path carries a NUL byte"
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
        r for r in roots if r.name.lower() == head.lower()
    ]
    if len(named) != 1:
        names = ", ".join(r.name for r in roots)
        return f"a path starts with /, ~ or a folder's name ({names})"
    return Path(os.path.normpath(named[0].given / rest)) if rest else named[0].given


def locate(arg: str, tree: Tree) -> Located | str:
    """Check the path ``arg`` names against ``tree``: a :class:`Located`, or why not.

    Both the path as asked and the path it resolves to must lie under a root and pass the
    deny list; a path that does not exist is refused like one outside (nothing about the
    machine's files outside the roots is said).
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
    real = Path(os.path.realpath(asked))
    root = _root_of(real, tree.roots, attr="real")
    if root is None:
        return OUTSIDE
    if why := denial(real, root, deny=tree.deny):
        return why
    if not os.path.lexists(real):
        return f"nothing at {arg[:80]!r}"
    return Located(root, real)


def _open_nofollow(path: Path, *, directory: bool) -> int:
    """Open ``path`` one part at a time from ``/``, never following a symlink.

    ``path`` is a resolved path, so it holds no symlink; one that appears now (a part swapped
    after the check) makes the open fail with ``OSError`` instead of leading elsewhere.
    """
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
            os.close(fd)
            fd = nxt
        return fd
    except BaseException:
        os.close(fd)
        raise


class TreeRefusal(Exception):
    """A located path that still cannot be served (it changed, or it is not text)."""


def read_text(located: Located | str, tree: Tree) -> str:
    """The text of one regular file, cut at ``tree.max_bytes`` with a line saying so."""
    if isinstance(located, str):
        raise TreeRefusal(located)
    try:
        fd = _open_nofollow(located.real, directory=False)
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
        os.set_blocking(fd, True)
        with os.fdopen(fd, "rb", closefd=False) as f:
            data = f.read(tree.max_bytes + 1)
    finally:
        os.close(fd)
    if b"\x00" in data[:BINARY_PROBE]:
        raise TreeRefusal(f"{located.shown} is a binary file ({st.st_size} bytes): not shown")
    text = data[: tree.max_bytes].decode("utf-8", errors="replace")
    if len(data) > tree.max_bytes:
        text += f"\n[cut at {tree.max_bytes} of {st.st_size} bytes]\n"
    return text


def _stamp(st: os.stat_result) -> str:
    return f"{datetime.fromtimestamp(st.st_mtime, UTC):%Y-%m-%dT%H:%M:%SZ}"


def list_dir(located: Located | str, tree: Tree) -> str:
    """One line per entry of a folder (``d``/``f``/``l``, time, size, name); never follows a
    link, and leaves out hidden and refused entries, saying how many."""
    if isinstance(located, str):
        raise TreeRefusal(located)
    try:
        fd = _open_nofollow(located.real, directory=True)
    except NotADirectoryError:
        raise TreeRefusal(f"{located.shown} is a file: read it instead") from None
    except OSError as e:
        raise TreeRefusal(f"{located.shown} cannot be opened ({e.strerror})") from None
    rows, left_out = [], 0
    try:
        names = sorted(os.listdir(fd), key=str.lower)
        for name in names:
            path = located.real / name
            if denial(path, located.root, deny=tree.deny):
                left_out += 1
                continue
            try:
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                rows.append(f"l  {_stamp(st)}  {'-':>9}  {name}@")
            elif stat.S_ISDIR(st.st_mode):
                rows.append(f"d  {_stamp(st)}  {'-':>9}  {name}/")
            elif stat.S_ISREG(st.st_mode):
                rows.append(f"f  {_stamp(st)}  {st.st_size:>9}  {name}")
    finally:
        os.close(fd)
    head = [f"{located.shown}  ({located.real})"]
    shown = rows[: tree.max_entries]
    tail = []
    if len(rows) > len(shown):
        tail.append(f"[and {len(rows) - len(shown)} more entries not listed]")
    if left_out:
        tail.append(f"[{left_out} hidden or refused entries not listed]")
    return "\n".join(head + (shown or ["(empty)"]) + tail) + "\n"


def list_roots(tree: Tree) -> str:
    """The folders this tree serves, by name: what a path may start with."""
    return (
        "\n".join(f"{r.name}  {r.given}" for r in tree.roots)
        + "\n(a path is NAME/sub/folder, or an absolute path under one of these)\n"
    )
