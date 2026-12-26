"""Where hatchway keeps its configuration and its records, and how a profile is found.

Config: ``$HATCHWAY_CONFIG_DIR`` or ``~/.config/hatchway/`` (``config.toml``, the flag
files such as ``allow-dispatch``, optional user profiles in ``profiles/``).
Data: ``$HATCHWAY_DATA_DIR`` or ``~/.local/share/hatchway/`` (``calls.jsonl``, the
snapshot in ``out/``, backups of files hatchway edited in ``backups/``).

A profile name is looked up in three places, first found wins: the config folder's
``profiles/``, then the folders installed packages contribute through the entry-point group
``hatchway.profiles`` (so a product built on hatchway ships its own profiles, and every
machine that installs it finds them with no config line), then hatchway's bundled ones.
``hatchway profiles`` prints where each name resolves.

The config file is optional; every key has a default::

    profile = "claude-fleet"      # a bundled profile name, or a path to a .toml
    path = ["/opt/bin"]           # prepended to PATH for the commands the gate runs
    timeout = 120                 # seconds before a command is stopped
    [roots]                       # directories file rules may serve, by name
    ledger = "~/.local/share/crowsnest/ledger"
    [dispatch]
    roots = ["~/projects"]        # where a dispatch (spawn) may start a session
    [trees.files]                 # folders a tree rule may list and read (hatchway.tree)
    roots = { PP = "~/projects" }
    deny = ["~/projects/clients"] # added to the built-in floor (keys, secrets, hidden files)
    [snapshot]
    to = ""                       # optional extra copy: a local dir or host:path (rsync)
"""

from __future__ import annotations

import contextlib
import difflib
import os
import re
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import metadata, util
from pathlib import Path

from hatchway.policy import (
    EXTENDING_KEYS,
    MCP_MODES,
    NARROW_KEYS,
    NARROW_VALUE_FLAG_KEYS,
    PROFILE_KEYS,
    Profile,
    Rule,
    is_match,
    profile_parts,
    refuse_unknown_keys,
    str_list,
    tables,
    tool_name,
)
from hatchway.tree import Tree, trees_from_config

DFLT_PROFILE = "claude-fleet"
DFLT_TIMEOUT = 120
#: The most seconds a ``timeout`` may name (a day): far under what overflows the system's timers.
MAX_TIMEOUT = 86_400
#: Seconds a concurrent call queues on the per-agent lock before it is answered ``busy``.
DFLT_BUSY_WAIT = 30
#: The most seconds a ``busy_wait`` may name: a call waiting holds an sshd session open.
MAX_BUSY_WAIT = 300
#: How many calls per agent may wait at once; one more is answered ``busy`` straight away.
DFLT_BUSY_QUEUE = 4
MAX_BUSY_QUEUE = 64
BUNDLED_PROFILES = Path(__file__).parent / "data" / "profiles"
#: Entry-point group through which an installed package contributes a folder of profiles.
#: Each entry point names a package (``module``) whose folder holds ``*.toml`` profiles::
#:
#:     [project.entry-points."hatchway.profiles"]
#:     bosun = "bosun_fleet.data.profiles"
PROFILES_ENTRY_POINT_GROUP = "hatchway.profiles"


DFLT_CONFIG_DIR = "~/.config/hatchway"
DFLT_DATA_DIR = "~/.local/share/hatchway"


def _folder(variable: str, default: str) -> Path:
    named = os.environ.get(variable, default)
    try:
        return Path(named).expanduser()
    except RuntimeError as e:  # "~nosuchuser/x": a home that is not there
        said = (
            f"{variable} is" if variable in os.environ else f"{variable} is not set, so it is"
        )
        raise ValueError(f"{said} {named!r}: {e}") from None


def config_dir() -> Path:
    return _folder("HATCHWAY_CONFIG_DIR", DFLT_CONFIG_DIR)


def data_dir() -> Path:
    return _folder("HATCHWAY_DATA_DIR", DFLT_DATA_DIR)


def _bounded(key: str, value, ceiling: float, *, floor: float = 0) -> float:
    """``value`` as a finite number from ``floor`` to ``ceiling``, else a ``ValueError`` naming the key.

    >>> _bounded("busy_wait", 5, 300)
    5.0
    >>> _bounded("busy_wait", float("inf"), 300)
    Traceback (most recent call last):
    ...
    ValueError: busy_wait must be a number from 0 to 300, not inf
    """
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not floor <= value <= ceiling
    ):
        raise ValueError(
            f"{key} must be a number from {floor:.12g} to {ceiling:.12g}, not {value!r:.60}"
        )
    return float(value)


@dataclass
class Settings:
    """The resolved configuration the gate and the snapshot run with."""

    profile: str = DFLT_PROFILE
    path: list[str] = field(default_factory=list)
    timeout: int = DFLT_TIMEOUT
    busy_wait: float = DFLT_BUSY_WAIT
    busy_queue: int = DFLT_BUSY_QUEUE
    roots: dict[str, str] = field(default_factory=dict)
    dispatch_roots: list[str] = field(default_factory=list)
    #: ``[trees.NAME]``: the folders each tree rule may read, parsed (a bad table raises)
    trees: dict[str, Tree] = field(default_factory=dict)
    snapshot_to: str = ""
    #: how a class that does not say ``mcp`` is reached over MCP (``config.toml`` ``[mcp] default``):
    #: ``on`` (the long-standing behaviour) or ``flag`` (needs ``allow-mcp-NAME``)
    mcp_default: str = "on"
    config_dir: Path = field(default_factory=config_dir)
    data_dir: Path = field(default_factory=data_dir)

    @classmethod
    def from_mapping(cls, d: Mapping, **overrides) -> Settings:
        s = cls(
            profile=_string("profile", d.get("profile", DFLT_PROFILE)),
            path=_strings("path", d.get("path", [])),
            timeout=int(
                _bounded("timeout", d.get("timeout", DFLT_TIMEOUT), MAX_TIMEOUT, floor=1)
            ),
            busy_wait=_bounded("busy_wait", d.get("busy_wait", DFLT_BUSY_WAIT), MAX_BUSY_WAIT),
            busy_queue=int(
                _bounded("busy_queue", d.get("busy_queue", DFLT_BUSY_QUEUE), MAX_BUSY_QUEUE)
            ),
            roots=_table("[roots]", d.get("roots", {})),
            dispatch_roots=_strings(
                "[dispatch] roots",
                _table("[dispatch]", d.get("dispatch", {})).get("roots", []),
            ),
            trees=trees_from_config(d.get("trees", {})),
            snapshot_to=_string(
                "[snapshot] to", _table("[snapshot]", d.get("snapshot", {})).get("to", "")
            ),
            mcp_default=_mcp_default(_table("[mcp]", d.get("mcp", {})).get("default", "on")),
        )
        for k, v in overrides.items():
            if v is not None:
                setattr(s, k, v)
        return s

    @property
    def out_dir(self) -> Path:
        return self.data_dir / "out"

    def all_roots(self) -> dict[str, str]:
        """File-rule roots: ``out`` (the snapshot) always, plus the configured ones."""
        return {"out": str(self.out_dir), **self.roots}

    def served_trees(self) -> dict[str, Tree]:
        """The configured trees, each also refusing the gate's own config and records."""
        guard = (self.config_dir, self.data_dir)
        return {name: t.guarding(*guard) for name, t in self.trees.items()}

    def flags_present(self) -> frozenset[str]:
        d = self.config_dir
        if not d.is_dir():
            return frozenset()
        return frozenset(
            p.name for p in d.iterdir() if p.is_file() and p.name.startswith("allow-")
        )


def _table(key: str, value) -> dict:
    # dict() reads a list of two-letter strings as pairs: ["ab"] would name a root "a"
    if not isinstance(value, Mapping):
        raise ValueError(  # noqa: TRY004 - what every bad setting raises
            f"{key} must be a table, got {value!r:.60}"
        )
    return dict(value)


def _string(key: str, value) -> str:
    if not isinstance(value, str):
        raise ValueError(  # noqa: TRY004 - what every bad setting raises
            f"{key} must be a string, got {value!r:.60}"
        )
    return value


def _strings(key: str, value) -> list[str]:
    # a string is a list of its letters to Python: "/opt/bin" would name "/" and seven more
    if not isinstance(value, list | tuple) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{key} must be a list of strings, got {value!r:.60}")
    return list(value)


def _mcp_default(value) -> str:
    if value not in ("on", "confirm", "flag"):
        raise ValueError(f"[mcp] default must be 'on', 'confirm' or 'flag', got {value!r}")
    return value


def load_settings(*, config_file: str | Path | None = None, **overrides) -> Settings:
    """Read ``config.toml`` (absent is fine) into :class:`Settings`."""
    cdir = config_dir()
    path = Path(config_file) if config_file else cdir / "config.toml"
    if path.is_dir():
        raise ValueError(f"{path.name} is a folder")
    if path.is_symlink() and not path.exists():
        raise ValueError(f"{path.name} is a link that leads to no file")
    d = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return Settings.from_mapping(d, config_dir=cdir, data_dir=data_dir(), **overrides)


def _folder_of(module: str) -> Path | None:
    """The folder of a dotted package name, found without importing the package.

    Only the top-level name is looked up with ``find_spec``, which runs the import
    system's finders (an editable install's finder among them) but never the package's
    own ``__init__``; the rest of the dotted name is a folder path under it. Each part must
    be an identifier and the result must stay inside the package: an entry point cannot
    point the gate at any other folder.
    """
    top, *rest = module.split(".")
    if not all(part.isidentifier() for part in (top, *rest)):
        raise ValueError(f"not a dotted package name: {module!r}")
    spec = util.find_spec(top)
    if spec is None or not spec.submodule_search_locations:
        return None
    for base in spec.submodule_search_locations:
        d = Path(base).joinpath(*rest)
        if d.is_dir() and d.resolve().is_relative_to(Path(base).resolve()):
            return d
    return None


@lru_cache
def contributed_profile_dirs(group: str = PROFILES_ENTRY_POINT_GROUP) -> tuple[Path, ...]:
    """The profile folders installed packages contribute, in entry-point name order.

    Each entry point's value is a dotted package name; its folder is found without
    importing it (:func:`_folder_of`). A contribution whose folder cannot be found is
    skipped with a line on stderr: one broken package must not stop the gate answering
    with every other profile. Read once per process (``cache_clear()`` to read again): the
    gate is a new process per call and sees an install at once; a long-lived server (the
    MCP connector) sees one after a restart.
    """
    dirs = []
    for ep in sorted(metadata.entry_points(group=group), key=lambda e: (e.name, e.value)):
        try:
            d = _folder_of(ep.module)
        except (ImportError, ValueError) as e:
            d, why = None, str(e)
        else:
            why = "no such package folder"
        if d is None:
            print(f"hatchway: skipped profiles from {ep.value!r}: {why}", file=sys.stderr)
        elif d not in dirs:
            dirs.append(d)
    return tuple(dirs)


def profile_dirs(*, settings: Settings | None = None) -> list[Path]:
    """Where a profile name is looked up, first found wins: config, contributed, bundled."""
    cdir = settings.config_dir if settings else config_dir()
    return [cdir / "profiles", *contributed_profile_dirs(), BUNDLED_PROFILES]


def profile_candidates(name: str, *, settings: Settings | None = None) -> list[Path]:
    """Every file named ``<name>.toml`` in :func:`profile_dirs`, in lookup order.

    The first is what ``name`` means; a later one is what that first one shadows (and what a
    profile of the same name extends: ``extends = "claude-ai"`` in a local ``claude-ai.toml``).
    """
    found = [p for d in profile_dirs(settings=settings) if (p := d / f"{name}.toml").is_file()]
    contributed = [p for p in found if p.parent in contributed_profile_dirs()]
    if len(contributed) > 1:
        # entry-point order follows discovery, which differs between environments: which
        # policy a gate decides with must never depend on it
        raise ValueError(
            f"profile {name!r} is contributed by more than one installed package: "
            + ", ".join(map(str, contributed))
        )
    return found


def profile_path(name_or_path: str, *, settings: Settings | None = None) -> Path:
    """A profile by path, else the first ``<name>.toml`` in :func:`profile_dirs`."""
    try:
        p = Path(name_or_path).expanduser()
    except RuntimeError as e:  # "~nosuchuser/base": a home that is not there
        raise FileNotFoundError(f"no profile {name_or_path!r}: {e}") from None
    if p.suffix == ".toml" and p.is_file():
        return p
    found = profile_candidates(name_or_path, settings=settings)
    if found:
        return found[0]
    known = sorted(
        {
            q.stem
            for d in profile_dirs(settings=settings)
            for q in d.glob("*.toml")
            if q.is_file()
        }
    )
    raise FileNotFoundError(
        f"no profile {name_or_path!r}; known: {', '.join(known)}. A product's profiles come "
        f"from its package (entry-point group {PROFILES_ENTRY_POINT_GROUP!r}): is it "
        "installed in this interpreter?"
    )


def _shadowed_by(name: str, path: Path, *, settings) -> Path | None:
    """The ``<name>.toml`` that comes after ``path`` in lookup order, if any."""
    found = profile_candidates(name, settings=settings)
    later = found[found.index(path) + 1 :] if path in found else found
    return later[0] if later else None


def _names(names, where: str = "value flag") -> set[str]:
    """A value flag's ``names`` as a set of names: a plain string is one name, not its
    characters (``set("--title")`` would match ``--repo`` on the shared ``-``, ``t``...).

    >>> sorted(_names("--title")), sorted(_names(["-t", "--title"])), _names(None)
    (['--title'], ['--title', '-t'], set())
    """
    if names is None:
        return set()
    return {names} if isinstance(names, str) else set(str_list(names, f"{where} names"))


def _narrowed(also: tuple[str, ...] | list[str], new: str) -> list[str]:
    """``also`` with the narrowing pattern ``new`` added: a value must fullmatch each.

    A narrowing is one more pattern to fullmatch, never spliced into the rule's own, so it
    can only ever remove what a rule allowed, whatever ``new`` says: "never widens" is a
    property of the construction, not of a check. Each stays readable on its own.

    >>> _narrowed(["[a-c]+"], "ab+")
    ['[a-c]+', 'ab+']
    """
    if not isinstance(new, str):
        raise ValueError(f"[[narrow]] pattern {new!r} is not a string")  # noqa: TRY004
    try:
        re.compile(new)
    except (re.error, OverflowError, RecursionError) as error:
        raise ValueError(
            f"[[narrow]] pattern {new!r} is not a regular expression: {error}"
        ) from None
    return [*also, new]


def _narrow_rule(rule: dict, narrow: dict) -> dict:
    """``rule`` with the patterns of ``narrow`` added as narrowings of its own."""
    extra = set(narrow) - NARROW_KEYS
    if extra:
        raise ValueError(
            f"[[narrow]] {narrow.get('tool')!r}: only patterns may be narrowed, not {sorted(extra)}"
        )
    out = dict(rule)
    effective = Rule.from_dict(
        rule
    )  # the defaults the gate really applies (a file rule's differ)
    if "positional_pattern" in narrow:
        if not effective.max_positional:
            raise ValueError(
                f"[[narrow]] {_served_as(rule)!r}: the rule takes no positional argument"
            )
        out["positional_also"] = _narrowed(
            effective.positional_also, narrow["positional_pattern"]
        )
    flags = [dict(vf) for vf in rule.get("value_flags", ())]
    where = f"[[narrow]] {_served_as(rule)!r}"
    for want in tables(narrow, "value_flags", where):
        refuse_unknown_keys(want, NARROW_VALUE_FLAG_KEYS, f"{where} value flag")
        wanted = _names(want.get("names"), f"{where} value flag")
        hit = [vf for vf in flags if _names(vf.get("names")) & wanted]
        if len(hit) > 1:
            raise ValueError(
                f"[[narrow]] {_served_as(rule)!r}: {want.get('names')!r} names more than one value flag"
            )
        if not hit:
            raise ValueError(
                f"[[narrow]] {_served_as(rule)!r}: no value flag {want.get('names')!r}"
            )
        if "pattern" not in want or hit[0].get("free") or hit[0].get("path_under_roots"):
            raise ValueError(
                f"[[narrow]] {_served_as(rule)!r}: a value flag is narrowed by `names` and "
                "`pattern` only, and not a free or path flag"
            )
        hit[0]["also"] = _narrowed(hit[0].get("also", ()), want["pattern"])
    out["value_flags"] = flags
    return out


def _served_as(rule: dict) -> str:
    """The name a rule dict is served under (:func:`hatchway.policy.tool_name`)."""
    return tool_name(rule.get("tool") or "", rule["match"])


def _refuse_idle_drop(base: dict, d: dict, drop) -> None:
    """Refuse a ``drop`` that leaves what it names served without saying so.

    A misspelled name would drop nothing and leave the tool it meant to take away served:
    access wider than written. So would a ``[[rule]]`` of the profile that restates a dropped
    rule's ``match`` under another name: the request stays served, under a name the drop
    does not mention. A restatement under the same name is a replacement written in the same
    file (the drop is redundant, as it was before drops were checked), and so is a new rule
    that takes the dropped name for another match. A name is a rule's ``tool``, else the name
    its words give it (:func:`hatchway.policy.tool_name`), as the MCP server shows it.
    """
    known = {_served_as(r) for r in base.get("rule", ())}
    own_names = {tuple(r["match"]): _served_as(r) for r in d.get("rule", ())}
    for name in sorted(set(drop)):
        if name not in known:
            near = difflib.get_close_matches(name, known, n=1)
            hint = f" (did you mean {near[0]!r}?)" if near else ""
            raise ValueError(f"drop {name!r}: names no tool of the profile it extends{hint}")
        for r in base.get("rule", ()):
            renamed = own_names.get(tuple(r["match"]))
            if _served_as(r) == name and renamed not in (None, name):
                raise ValueError(
                    f"drop {name!r}: this profile serves its match {list(r['match'])!r} again "
                    f"as {renamed!r}, so the request stays allowed; drop nothing, or remove "
                    "that [[rule]]"
                )


def _apply_narrows(rules: list[dict], narrows) -> list[dict]:
    """``rules`` with each ``[[narrow]]`` applied to the rule it names (:func:`_served_as`)."""
    rules = list(rules)
    if narrows and not (
        isinstance(narrows, list) and all(isinstance(n, dict) for n in narrows)
    ):
        raise ValueError("`narrow` must be written as [[narrow]] tables")
    for narrow in narrows or ():
        name = narrow.get("tool")
        at = [i for i, r in enumerate(rules) if _served_as(r) == name] if name else []
        if len(at) != 1:
            raise ValueError(
                f"[[narrow]] tool = {name!r}: "
                + (
                    "names no rule of the profile it extends"
                    if not at
                    else "names more than one rule"
                )
            )
        rules[at[0]] = _narrow_rule(rules[at[0]], narrow)
    return rules


def _refuse_leaving_a_gated_class(base: dict, d: dict, classes: dict) -> None:
    """Refuse a restated base rule that names another class than the gated one it had.

    ``classes`` is the merged ``[classes]`` table (so a child's class table that adds no
    ``requires_flag`` does not hide the base's gate). A move between two gated classes is
    refused too: conservative, and it weakens nothing.

    A rule of ``d`` with the ``match`` of a base rule replaces it. If the base rule's class
    is gated (a ``requires_flag``) and the restatement names no class, or another, the rule
    would leave the gate and be allowed without the flag: fail closed, at load.
    """
    gated = {k for k, v in classes.items() if v.get("requires_flag")}
    base_class = {tuple(r["match"]): r.get("class", "read") for r in base.get("rule", ())}
    for r in d.get("rule", ()):
        before = base_class.get(tuple(r["match"]))
        if before in gated and r.get("class", "read") != before:
            raise ValueError(
                f"rule {list(r['match'])!r} restates a base rule of the gated class "
                f"{before!r} with class {r.get('class', 'read')!r}: it would leave the gate. "
                f"Name class = {before!r}, or narrow the rule with [[narrow]]"
            )


def _refuse_renamed_gate(base: dict, d: dict) -> None:
    """Refuse a child that gives a gated base class another ``requires_flag``.

    A gate's name is fixed by the base: the base's flag file must keep unlocking the class,
    and a flag the child's author names is one the operator never agreed to create.
    Restating the same value is fine, and so is adding a gate to an ungated base class.
    """
    base_classes = base.get("classes", {})
    for klass, table in d.get("classes", {}).items():
        if "requires_flag" not in table:
            continue
        before = base_classes.get(klass, {}).get("requires_flag")
        if before and table["requires_flag"] != before:
            raise ValueError(
                f"class {klass!r}: requires_flag = {table['requires_flag']!r} renames the gate "
                f"{before!r} of the profile it extends; a gate's name is fixed by the base"
            )


def _refuse_loosened_mcp(base: dict, d: dict, classes: dict) -> None:
    """Refuse a child that gives a base class a looser ``mcp`` mode than the base stated, or
    moves a base rule into a class that is looser than the one it was in.

    The order is ``off`` > ``flag`` > ``confirm`` > ``on`` > ``read`` (a class that says nothing counts as
    ``on``; a rule is held only to a mode its class states). Extending may add a restriction, never lift one the base wrote:
    neither by restating the class table nor by restating a rule under another class.
    """
    order = {
        mode: i for i, mode in enumerate(MCP_MODES)
    }  # on, confirm, flag, off: stricter later

    def rank(klass: str) -> int:
        return -1 if klass == "read" else order.get(classes.get(klass, {}).get("mcp", "on"), 0)

    for klass, table in d.get("classes", {}).items():
        before = base.get("classes", {}).get(klass, {}).get("mcp")
        after = table.get("mcp")
        if before in order and after in order and order[after] < order[before]:
            raise ValueError(
                f"class {klass!r}: mcp = {after!r} loosens {before!r} of the profile it "
                "extends; a child can only tighten how a class is reached over MCP"
            )
    base_class = {tuple(r["match"]): r.get("class", "read") for r in base.get("rule", ())}
    for r in d.get("rule", ()):
        before = base_class.get(tuple(r["match"]))
        stated = classes.get(before, {}).get("mcp") if before is not None else None
        if stated in order and rank(r.get("class", "read")) < order[stated]:
            raise ValueError(
                f"rule {list(r['match'])!r} moves from class {before!r} (mcp = {stated!r}) to "
                f"{r.get('class', 'read')!r}, which is reached over MCP more freely; a child "
                "can only tighten how a rule is reached over MCP"
            )


def _merge_profiles(base: dict, d: dict, drop=()) -> dict:
    """``d`` over ``base``: its rules replace a base rule with the same ``match``; its ``[[narrow]]`` tables then narrow rules by name; ``drop`` names base tools to leave out (each must exist)."""
    if not isinstance(d.get("rule", []), list):
        # a profile refusal, as every other one is: callers catch ValueError
        raise ValueError("`rule` must be an array of tables: write [[rule]]")  # noqa: TRY004
    for r in d.get("rule", ()):  # before the matches go into a set: say why, not "unhashable"
        if not isinstance(r, dict) or not is_match(r.get("match")):
            what = r.get("tool") or r.get("match") if isinstance(r, dict) else r
            raise ValueError(f"rule {what!r}: match must be a non-empty list of words")
    own = {tuple(r["match"]) for r in d.get("rule", ())}
    classes = {
        # per class, merged: a profile that extends another can add a gate, never drop one
        k: {**base.get("classes", {}).get(k, {}), **v}
        for k, v in {**base.get("classes", {}), **d.get("classes", {})}.items()
    }
    _refuse_renamed_gate(base, d)
    _refuse_leaving_a_gated_class(base, d, classes)
    _refuse_loosened_mcp(base, d, classes)
    _refuse_idle_drop(base, d, drop)
    rules = [
        r
        for r in base.get("rule", ())
        if tuple(r["match"]) not in own and _served_as(r) not in drop
    ]
    narrows = d.get("narrow")
    return {
        **{k: v for k, v in {**base, **d}.items() if k != "narrow"},
        "rule": _apply_narrows(rules + list(d.get("rule", ())), narrows),
        "classes": classes,
        "snapshot": list(base.get("snapshot", ())) + list(d.get("snapshot", ())),
    }


class ProfileError(ValueError):
    """A profile refused when it loads, its message naming the file the refusal is in.

    A ``ValueError``, as every load refusal is, so a caller catching that still does.
    """


class RootRefusal(ValueError):
    """As root, a refusal to run or point root at something another user can change
    (:func:`hatchway.install.hatchway_bin`): the CLI prints it as one line, as it does a
    :class:`ProfileError`. Here, beside it, so the CLI catches it without importing the
    installer on the gate's path."""


class UnitNotWritten(OSError):
    """A file of a launchd or systemd job, or the ``config.toml`` of ``setup``, that cannot be
    written, with its path and why (:func:`hatchway.jobs.load_user_job`). Here for the reason :class:`RootRefusal` is."""


@contextlib.contextmanager
def _naming(path: Path):
    """Turn a load refusal raised inside into a :class:`ProfileError` naming ``path``
    (one already naming its own file, a base's, passes through unchanged)."""
    try:
        yield
    except ProfileError:
        raise
    except ValueError as e:  # a TOMLDecodeError is one too
        raise ProfileError(f"{path}: {e}") from None


def _checked_file(d: dict, path: Path) -> dict:
    """One profile file's own tables, checked before ``extends`` merges it with another.

    So a refusal names the file it is in (not the profile that extends it), and a table is
    checked as written, before a merge flattens it (``[snapshot]`` for ``[[snapshot]]``).
    What only the whole profile can tell (a rule's class declared by a base) waits for it.
    """
    where = f"profile {path.stem!r}"
    refuse_unknown_keys(d, PROFILE_KEYS | EXTENDING_KEYS, where)
    extends = d.get("extends", [])
    names = [extends] if isinstance(extends, str) else extends
    str_list(names, f"{where}: extends", "names")
    if any(not n.strip() for n in names):  # "" would mean a file named ".toml"
        raise ValueError(f"{where}: extends: an empty name names no profile")
    str_list(d.get("drop", []), f"{where}: drop", "tool names")
    profile_parts({k: v for k, v in d.items() if k not in EXTENDING_KEYS}, name=path.stem)
    return d


def _profile_dict(name_or_path: str, *, settings, seen: tuple = ()) -> dict:
    """A profile's TOML as a dict, with ``extends`` resolved (:func:`_resolved`)."""
    return _resolved(name_or_path, settings=settings, seen=seen)[0]


#: a rule's ``match``, mapped to the name of the profile that changed it (dropped, narrowed
#: or restated it), carried up through every profile that extends that one
Changed = dict[tuple[str, ...], str]


def dropped_matches(
    name_or_path: str = DFLT_PROFILE, *, settings: Settings | None = None
) -> Changed:
    """The ``match`` of every rule a ``drop`` took away from this profile, here or in a base,
    each with the name (file stem) of the profile that last changed it: the one whose ``drop``
    it was, or one that kept another base's form of it (none for a profile that drops nothing).

    A rule the profile serves again (restated by ``[[rule]]``) is not listed.
    ``hatchway check-profile`` asks of each whether another rule still allows its request.
    """
    return {m: by for m, (by, _) in dropped_rules(name_or_path, settings=settings).items()}


def dropped_rules(
    name_or_path: str = DFLT_PROFILE, *, settings: Settings | None = None
) -> dict[tuple[str, ...], tuple[str, dict]]:
    """:func:`dropped_matches`, each with the rule itself as the profile it was dropped from
    served it (its flags, value flags and positionals): ``hatchway check-profile`` tries
    each form of it, not only its bare words (#159)."""
    d, changed, gone, _ = _resolved(name_or_path, settings=settings)
    served = {tuple(r["match"]) for r in d.get("rule", ())}
    return {m: (by, gone[m]) for m, by in changed.items() if m not in served and m in gone}


def narrowed_rules(
    name_or_path: str = DFLT_PROFILE, *, settings: Settings | None = None
) -> dict[tuple[str, ...], dict]:
    """Each rule a ``[[narrow]]`` narrowed, here or in a base, as it was before any narrow
    (its own ``also`` patterns kept): ``hatchway check-profile`` asks what the narrow took
    away, and only of rules a narrow touched (#170)."""
    return _resolved(name_or_path, settings=settings)[3]


def _by_match(profile: dict) -> dict[tuple[str, ...], dict]:
    return {tuple(r["match"]): r for r in profile.get("rule", ())}


def _refuse_a_change_undone(
    bases: list[tuple[str, dict, Changed]],
    merged: dict,
    *,
    restated: set,
    drop: set,
    given: list[str] | None = None,
) -> None:
    """Refuse a list of bases in which one undoes what another changed.

    A base that dropped, narrowed or restated a rule it inherited (``Changed``) left that rule
    as it wanted it: gone, or in its own form. The bases merge in order, and a later one
    replaces an earlier one's rule of the same ``match``, so another base that still holds
    the rule as it was (the one the changing base extends, say) would bring it back through
    the list: access wider than the profile that changed it wrote. So each changed rule must
    come out of the merge (``merged``, before this profile's own tables) exactly as its base
    left it, unless this profile restates it by ``[[rule]]`` (``restated``) or drops it
    (``drop``, by served name). A ``[[narrow]]`` of this profile is not enough: it narrows
    whichever form won. Rules are compared as written (an added default is a difference).
    Bases that merely override each other, where neither changed the rule, merge in order as
    before. A form that won is refused even when it is narrower than the changing base's:
    "another form" is any difference (fail closed). Each base in ``bases`` comes with its file
    stem, the name both profiles are given by (a TOML ``name`` may say anything); ``given``,
    each base as ``extends`` names it, names the bases that share a stem.
    """
    after = _by_match(merged)
    stems = [stem for stem, _, _ in bases]
    # a base by its file stem, or as ``extends`` gave it when two bases share a stem
    # (``a/base`` and ``b/base``), so the refusal says which one
    shown = [g if stems.count(s) > 1 else s for s, g in zip(stems, given or stems)]
    for i, (stem, one, changed) in enumerate(bases):
        left = _by_match(one)
        for m, by in changed.items():
            got = after.get(m)
            if left.get(m) == got or m in restated or (got and _served_as(got) in drop):
                continue
            how = "drops it" if m not in left else "changes it"
            name = _served_as(got or left[m])
            won = next(
                (
                    shown[j]
                    for j in reversed(range(len(bases)))
                    if _by_match(bases[j][1]).get(m) == got
                ),
                "another",  # never: the form that won came from one of the bases
            )
            if by == stem:  # the base itself changed it
                by = shown[i]
            raise ValueError(
                f"{name!r} {list(m)!r}: profile {by!r} {how}, and profile {won!r}, which this "
                "one also extends, serves it in another form; drop it here too "
                f'(drop = ["{name}"]), or restate it with a [[rule]] (a [[narrow]] is not '
                "enough)"
            )


def _resolved(
    name_or_path: str, *, settings, seen: tuple = ()
) -> tuple[dict, Changed, dict[tuple[str, ...], dict], dict[tuple[str, ...], dict]]:
    """A profile's TOML as a dict, with ``extends`` resolved, and the rules it changed.

    The second item (``Changed``) maps the ``match`` of each rule this profile or a base
    dropped, narrowed or restated to the profile that did, so a list of bases cannot undo
    the change (:func:`_refuse_a_change_undone`; :func:`dropped_matches` reads the drops).
    The third maps the ``match`` of each rule taken away, here or in a base, to the rule as
    it was served before (:func:`dropped_rules`). The fourth maps the ``match`` of each rule
    still served that a ``[[narrow]]`` narrowed, here or in a base, to the rule as it was
    before any narrow (:func:`narrowed_rules`).

    ``extends = "claude-ai"`` takes that profile's rules, classes, snapshot and
    instructions first; this file's rules come after them and replace a rule with the
    same ``match``. So a machine's private profile adds what only it has without copying
    the bundled one. A class table is merged key by key, and a ``requires_flag`` of the
    base is kept and cannot be renamed, so extending never removes a gate. ``drop = ["tool_name", ...]`` removes
    those tools of the base (a narrower profile: the one thing extending cannot otherwise do).

    ``extends`` may also be a list of names: each is resolved as a single one would be,
    and they are merged in order (a later base overrides an earlier on the same tool),
    then this profile overrides them all. A rule one base dropped and another still serves is
    refused unless this profile drops it again or restates it.
    """
    path = profile_path(name_or_path, settings=settings)
    if path in seen:
        chain = " -> ".join(q.stem for q in (*seen, path))
        raise ProfileError(
            f"{path}: profile {path.stem!r} extends itself"
            + (f" (cycle: {chain})" if len(seen) else "")
        )
    with _naming(path):
        try:
            parsed = tomllib.loads(path.read_text())
        except RecursionError:  # tomllib recurses once per nesting level
            raise ValueError("not valid TOML: nested too deeply to read") from None
        d = _checked_file(parsed, path)
    d.setdefault("name", path.stem)
    base_names = d.pop("extends", None)
    if not base_names:
        if d.pop("drop", None):
            raise ProfileError(
                f"{path}: profile {path.stem!r}: `drop` needs `extends`: there is nothing to drop"
            )
        if d.pop("narrow", None):
            raise ProfileError(
                f"{path}: profile {path.stem!r}: [[narrow]] needs `extends`: there is nothing to narrow"
            )
        return d, {}, {}, {}
    if isinstance(base_names, str):
        base_names = [base_names]
    base: dict = {}
    gone: dict[tuple[str, ...], dict] = {}  # each rule taken away, as it was served
    # each base with its narrowed rules as they were before any narrow
    unnarrowed_by_base: list[tuple[dict, dict[tuple[str, ...], dict]]] = []
    bases: list[tuple[str, dict, Changed]] = []
    named: list[str] = []  # each base as extends names it
    for base_name in base_names:
        try:
            if base_name == path.stem:  # a local copy extends the one it shadows
                below = _shadowed_by(base_name, path, settings=settings)
                if below is not None:
                    base_name = str(below)
            one, one_changed, one_gone, one_unnarrowed = _resolved(
                base_name, settings=settings, seen=(*seen, path)
            )
            gone.update(one_gone)
            unnarrowed_by_base.append((one, one_unnarrowed))
            # as profile_path reads it: a .toml file by its stem, else a name (<name>.toml),
            # without its search of the profile folders again on the gate's path
            given = Path(base_name).expanduser()
            stem = (
                given
                if given.suffix == ".toml" and given.is_file()
                else Path(f"{base_name}.toml")
            ).stem
        except ProfileError:
            raise
        except (OSError, ValueError) as e:  # the base is missing, or two packages give it
            raise ProfileError(f"{path}: extends {base_name!r}: {e}") from None
        with _naming(path):
            base = _merge_profiles(base, one)
        bases.append((stem, one, one_changed))
        named.append(base_name)
    drop = set(d.pop("drop", ()))  # tools this profile takes away from what it extends
    restated = {
        tuple(r["match"])
        for r in d.get("rule", ())
        if isinstance(r, dict) and is_match(r.get("match"))
    }
    with _naming(path):
        _refuse_a_change_undone(bases, base, restated=restated, drop=drop, given=named)
        merged = _merge_profiles(base, d, drop)
        # the same without this profile's own [[narrow]] tables: what they changed
        plain = _by_match(
            _merge_profiles(base, {k: v for k, v in d.items() if k != "narrow"}, drop)
        )
    changed: Changed = {}
    before, after = _by_match(base), _by_match(merged)
    for _, one, one_changed in bases:
        left = _by_match(one)
        for m, by in one_changed.items():
            # a base's change this profile does not keep (it restated the rule otherwise) is
            # this profile's change now
            changed.setdefault(m, by if after.get(m) == left.get(m) else path.stem)
    # what this profile changed of what it took: a rule it dropped, narrowed or restated,
    # and one a base had dropped that it serves again
    changed.update(
        {m: path.stem for m in {*before, *changed} if after.get(m) != before.get(m)}
    )
    gone.update({m: r for m, r in before.items() if m not in after})
    unnarrowed: dict[tuple[str, ...], dict] = {}
    for one, one_unnarrowed in unnarrowed_by_base:
        left = _by_match(one)
        # a base's narrow still holds where this profile kept that base's form of the rule
        unnarrowed.update(
            {
                m: r
                for m, r in one_unnarrowed.items()
                if m in after and plain.get(m) == left.get(m)
            }
        )
    for m, rule in after.items():
        if rule != plain.get(
            m
        ):  # narrowed here: before it, the base's original if narrowed there
            unnarrowed.setdefault(m, plain[m])
    return merged, changed, gone, unnarrowed


def load_profile(
    name_or_path: str = DFLT_PROFILE, *, settings: Settings | None = None, check: bool = False
) -> Profile:
    """The profile, with ``extends`` resolved.

    ``check=True`` also fills :attr:`Profile.warnings` with what
    :func:`hatchway.check.check_profile` finds (a rule redefined from a bundled one, a class
    dropped, or a refusal at load, which loads the profile a second time). It is for
    long-lived callers that can say so (the MCP server, ``setup``), not the gate, which is
    a new process per request and must not pay for it or print it.
    """
    try:
        path = profile_path(name_or_path, settings=settings)
    except FileNotFoundError as e:  # its message names the profile already
        raise ProfileError(str(e)) from None
    except ValueError as e:  # contributed by two packages: its message names the profile
        raise ProfileError(str(e)) from None
    except OSError as e:
        raise ProfileError(f"profile {str(name_or_path)!r}: {e}") from None
    try:
        resolved = _profile_dict(name_or_path, settings=settings)
        with _naming(path):  # what only the whole profile can tell: refused as this file's
            profile = Profile.from_dict(resolved, name=path.stem)
    except ProfileError:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as e:
        # a refusal no check above words (a file unreadable mid-load, a shape nothing
        # expected): still one line naming the file, never a traceback at the gate
        raise ProfileError(f"{path}: {type(e).__name__}: {e}") from None
    if check:
        from dataclasses import replace

        from hatchway.check import check_profile

        try:
            found = tuple(
                f.line()
                for f in check_profile(name_or_path, settings=settings)
                if not f.informational
            )
        except (
            OSError,
            ValueError,
            KeyError,
        ) as e:  # a check that cannot run never blocks a load
            found = (f"{path.stem}: the profile check could not run ({type(e).__name__})",)
        profile = replace(profile, warnings=found)
    return profile
