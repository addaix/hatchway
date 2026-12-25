"""The allowlist: which command lines an outside agent may run, decided without running anything.

A *profile* is data (a TOML file) listing *rules*. A rule names the words the agent
sends (``match``), what actually runs (``argv``), and exactly which extra flags and
positional arguments it may add. Everything not described is refused. Deciding is a
pure function of the request string, the profile and a little context (which flag
files exist, which directories dispatch may use), so it is tested without a shell.

>>> profile = Profile.from_dict({
...     "rule": [
...         {"match": ["crowsnest", "triage"], "argv": ["crowsnest", "triage", "-a"],
...          "flags": ["-q", "--json"]},
...     ]
... })
>>> decide("crowsnest triage -q", profile).argv
('crowsnest', 'triage', '-a', '-q')
>>> decide("crowsnest triage; rm -rf ~", profile).allowed
False
"""

from __future__ import annotations

import difflib
import re
import shlex
import string
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from hatchway.tree import DFLT_TREE, DFLT_TREE_PATTERN, Tree, locate

DFLT_POSITIONAL_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._@:+-]{0,127}"
DFLT_FILE_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}"
#: The longest command line: the whole request, less the text of a rule's ``stdin`` flag.
MAX_REQUEST_CHARS = 8192
#: The longest text for a rule's ``stdin`` flag: it never becomes an argument of the command.
MAX_STDIN_CHARS = 32_000
#: The longest request in bytes, quoted and encoded as it is sent. Over SSH a request is one
#: argument, then one environment string, and Linux refuses either over 128 KiB; the rest is
#: room for the variable's name and a marker word (:func:`hatchway.gate.mark_request`).
MAX_REQUEST_BYTES = 120_000
# Characters a shell would treat specially. The gate never uses a shell, but a request
# carrying any of them is not one a well-behaved agent sends, so it is refused outright
# rather than quoted through: refusing is easier to audit than reasoning about quoting.
# A value flag marked ``free`` (a prompt) is the one place they may appear, inside quotes.
_SHELL_META = set(";&|`$<>\\\n\r\x00")


def fullmatches(pattern: str, value: str, also: Sequence[str] = ()) -> bool:
    """Whether ``value`` fullmatches ``pattern`` and every pattern of ``also`` (the narrowings).

    >>> fullmatches("[a-z]+", "abc", ("[a-c]+",)), fullmatches("[a-z]+", "xyz", ("[a-c]+",))
    (True, False)
    """
    return re.fullmatch(pattern, value) is not None and all(
        re.fullmatch(a, value) for a in also
    )


def _check_pattern(pattern: object, where: str) -> str:
    """``pattern`` when it is a string that compiles, else a ``ValueError`` naming ``where``."""
    if not isinstance(pattern, str):
        raise ValueError(f"{where}: a pattern must be a string, got {pattern!r}")  # noqa: TRY004
    try:
        re.compile(pattern)
    except (re.error, OverflowError, RecursionError) as e:
        raise ValueError(f"{where}: pattern {pattern!r} does not compile ({e})") from None
    return pattern


def str_list(value: object, where: str, what: str = "strings") -> tuple[str, ...]:
    """``value`` as a tuple when it is a list of strings, else a ``ValueError`` naming ``where``.

    A bare string is refused: it would load as its characters.
    """
    if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{where} must be a list of {what}, got {value!r:.60}")
    return tuple(value)


#: The keys each table of a profile may carry. Any other key is refused when the profile loads:
#: an unknown key would be ignored, and some ignored keys widen access (``require_flag`` for
#: ``requires_flag`` leaves a class with no gate; ``rejects`` for ``reject`` drops a value
#: flag's refusals). Every load error is a ``ValueError`` (a ``TypeError`` would slip past the
#: loaders' ``except ValueError``), named by the table it is in.
PROFILE_KEYS = frozenset({"name", "rule", "classes", "snapshot", "instructions", "serve"})
RULE_KEYS = frozenset(
    {
        "match", "argv", "kind", "class", "flags", "value_flags", "max_positional",
        "min_positional", "positional_pattern", "positional_also", "root", "help", "tool",
        "arg", "param", "stdin", "reply", "tail", "tree", "action", "withhold",
    }
)  # fmt: skip
VALUE_FLAG_KEYS = frozenset(
    {"names", "pattern", "free", "path_under_roots", "required", "reject", "also"}
)
REJECT_KEYS = frozenset({"pattern", "reason"})
CLASS_KEYS = frozenset({"requires_flag", "destructive", "mcp"})
SNAPSHOT_KEYS = frozenset({"request", "file"})
#: The keys only a profile *file* carries, resolved away before the profile is built.
EXTENDING_KEYS = frozenset({"extends", "drop", "narrow"})
#: What a ``[[narrow]]`` table may carry: the rule it names and the two kinds of pattern.
NARROW_KEYS = frozenset({"tool", "positional_pattern", "value_flags"})
NARROW_VALUE_FLAG_KEYS = frozenset({"names", "pattern"})


def refuse_unknown_keys(d: Mapping, known: frozenset[str], where: str) -> None:
    """A ``ValueError`` naming ``where`` and the first key of ``d`` that ``known`` lacks, if any.

    >>> refuse_unknown_keys({"requires_flag": "x"}, CLASS_KEYS, "class 'w'")
    >>> refuse_unknown_keys({"require_flag": "x"}, CLASS_KEYS, "class 'w'")
    Traceback (most recent call last):
    ...
    ValueError: class 'w': unknown key 'require_flag' (did you mean 'requires_flag'?); known: destructive, mcp, requires_flag
    """
    for key in d:
        if key not in known:
            near = difflib.get_close_matches(str(key), known, n=1)
            hint = f" (did you mean {near[0]!r}?)" if near else ""
            raise ValueError(
                f"{where}: unknown key {key!r}{hint}; known: {', '.join(sorted(known))}"
            )


def _bool(d: Mapping, key: str, where: str, default: bool = False) -> bool:
    """``d[key]`` when it is a real boolean, else a ``ValueError`` naming ``where``.

    ``bool("false")`` is true: a quoted string must not widen a flag to free text.
    """
    value = d.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(  # noqa: TRY004
            f"{where}: {key} must be true or false (not quoted), got {value!r:.60}"
        )
    return value


def _text(d: Mapping, key: str, where: str, default: str = "") -> str:
    """``d[key]`` when it is a string, else a ``ValueError`` naming ``where``."""
    value = d.get(key, default)
    if not isinstance(value, str):
        raise ValueError(f"{where}: {key} must be a string, got {value!r:.60}")  # noqa: TRY004
    return value


def tables(d: Mapping, key: str, where: str) -> tuple[Mapping, ...]:
    """``d[key]`` when it is a list of tables (a bare table or string is refused)."""
    value = d.get(key, ())
    if not isinstance(value, (list, tuple)) or not all(isinstance(v, Mapping) for v in value):
        raise ValueError(f"{where}: {key} must be a list of tables, got {value!r:.60}")
    return tuple(value)


def _int(d: Mapping, key: str, where: str, default: int = 0) -> int:
    """``d[key]`` when it is a real, non-negative integer (not a boolean, float or string)."""
    value = d.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(
            f"{where}: {key} must be a whole number of 0 or more, got {value!r:.60}"
        )
    return value


def _also(d: Mapping, key: str, where: str = "") -> tuple[str, ...]:
    """The narrowing patterns of a rule or value flag (``key``), each checked to compile."""
    where = f"{where} {key}".strip()
    also = str_list(d.get(key, ()), where, "patterns")
    for a in also:
        _check_pattern(
            a, where
        )  # a bad pattern fails when the profile loads, not on a request
    return tuple(also)


class DuplicateFlagName(ValueError):
    """A rule names the same flag twice (see :func:`duplicate_flag_names`)."""


def duplicate_flag_names(flags, value_flags) -> str:
    """The first name that appears twice among a rule's ``flags`` and its value flags' names, else ''.

    A repeated name is ambiguous (``--a v --b w`` refused as "given twice"; a name that is
    both boolean and value lets ``--both --both=1`` through), so a rule may not carry one.

    >>> duplicate_flag_names(["-q"], [ValueFlag(("--a",)), ValueFlag(("--a", "--b"))])
    '--a'
    >>> duplicate_flag_names(["--both"], [ValueFlag(("--both",))])
    '--both'
    >>> duplicate_flag_names(["-q"], [ValueFlag(("--a", "-a"))])
    ''
    """
    seen: set[str] = set()
    for name in (*flags, *(n for v in value_flags for n in v.names)):
        if name in seen:
            return name
        seen.add(name)
    return ""


@dataclass(frozen=True)
class ValueFlag:
    """A flag that takes one value, checked against ``pattern`` (or free text, or a
    directory under one of the dispatch roots). ``required``: a request without it is
    refused (a close that must carry its comment, say). ``reject``: pairs of (regex,
    reason); a value any regex finds (``re.search``) is refused with that reason, which
    says what to send instead (a handoff body that carries a note to the person, say).
    The patterns are the profile's data, so a profile adds a check without code."""

    names: tuple[str, ...]
    pattern: str = DFLT_POSITIONAL_PATTERN
    free: bool = False
    path_under_roots: bool = False
    required: bool = False
    reject: tuple[tuple[str, str], ...] = ()
    #: narrowings of ``pattern`` (``[[narrow]]``): a value must fullmatch every one as well
    also: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, d: Mapping, *, where: str = "") -> ValueFlag:
        """A value flag from its table; ``where`` names what holds it (``rule ['gh', 'x']``)."""
        names = d.get("names")
        names = (names,) if isinstance(names, str) else names
        names = str_list(
            names if names is not None else None, f"{where} value flag names".strip()
        )
        if not names or not all(n.strip() for n in names):
            raise ValueError(
                f"{where} value flag names must be non-empty strings, got {names!r}".strip()
            )
        where = f"{where} value flag {names!r}".strip()
        refuse_unknown_keys(d, VALUE_FLAG_KEYS, where)
        free, under_roots = _bool(d, "free", where), _bool(d, "path_under_roots", where)
        also = _also(d, "also", where)
        if also and (free or under_roots):
            raise ValueError(
                f"{where}: `also` narrows a pattern, which a free or path flag has none of"
            )
        return cls(
            names=names,
            pattern=_check_pattern(
                d.get("pattern", DFLT_POSITIONAL_PATTERN), f"{where} pattern"
            ),
            free=free,
            path_under_roots=under_roots,
            required=_bool(d, "required", where),
            reject=tuple(_reject_pair(r, where) for r in tables(d, "reject", where)),
            also=also,
        )

    def rejection(self, value: str) -> str:
        r"""The reason of the first ``reject`` pattern found in ``value``, else ''.

        >>> vf = ValueFlag(("--text",), free=True, reject=((r"(?im)^paste this", "no"),))
        >>> vf.rejection("Paste this into a chat:\nhello"), vf.rejection("hello")
        ('no', '')
        """
        return next((why for pat, why in self.reject if re.search(pat, value)), "")


def _reject_pair(r: Mapping, where: str) -> tuple[str, str]:
    refuse_unknown_keys(r, REJECT_KEYS, f"{where} reject")
    pattern, reason = r.get("pattern", ""), r.get("reason", "")
    if not (isinstance(pattern, str) and isinstance(reason, str) and pattern and reason):
        raise ValueError(f"{where}: a reject entry needs a pattern and a reason")
    _check_pattern(pattern, f"{where} reject")  # fails at load, not on a request
    return pattern, reason


#: How a class that is not ``read`` may be reached over MCP (``[classes.NAME] mcp = ...``):
#: ``flag`` (the default: only while the file ``allow-mcp-NAME`` exists in the config folder),
#: ``on`` (the profile says the class is safe without anyone present: reversible, audited),
#: ``confirm`` (asked of a person at each call, through an injected confirmer: fails closed
#: when none is wired), ``off`` (never over MCP). Strictest last.
MCP_MODES = ("on", "confirm", "flag", "off")


def _checked_classes(classes: Mapping) -> dict:
    """The ``[classes]`` tables, each with a ``requires_flag`` that is a non-empty string or absent.

    A blank or non-string flag would read as "no gate" in :func:`decide`, so it is refused
    when the profile loads, however the profile was built (standalone, extended, in code).
    """
    if not isinstance(classes, Mapping) or not all(
        isinstance(t, Mapping) for t in classes.values()
    ):
        raise ValueError("[classes] must be a table of tables")
    for klass, table in classes.items():
        refuse_unknown_keys(table, CLASS_KEYS, f"class {klass!r}")
        if "requires_flag" in table:
            flag = table["requires_flag"]
            if not isinstance(flag, str) or not flag.strip():
                raise ValueError(
                    f"class {klass!r}: requires_flag must be a non-empty string, got {flag!r} "
                    "(a blank value would drop the gate)"
                )
        if str(table.get("requires_flag", "")).startswith("allow-mcp-"):
            raise ValueError(
                f"class {klass!r}: requires_flag may not start with 'allow-mcp-': those "
                "flag files are the MCP switch of a class"
            )
        if "destructive" in table and not isinstance(table["destructive"], bool):
            raise ValueError(
                f"class {klass!r}: destructive must be true or false (not quoted), "
                f"got {table['destructive']!r:.60}"
            )
        if "mcp" in table and table["mcp"] not in MCP_MODES:
            raise ValueError(
                f"class {klass!r}: mcp must be one of {', '.join(MCP_MODES)}, got {table['mcp']!r}"
            )
    return dict(classes)


@dataclass(frozen=True)
class Rule:
    """One allowed command shape.

    ``kind`` is ``exec`` (run ``argv`` plus the checked extras), ``file`` (print one
    file, named by the single positional argument, from the directory ``root``) or ``tree``
    (``action`` ``list`` or ``read``: a folder or a text file anywhere under the folders the
    machine's config names for the tree ``tree``; see :mod:`hatchway.tree`).
    ``klass`` groups rules for gating: a class listed in the profile's ``[classes]``
    table with ``requires_flag`` is refused until that flag file exists.

    ``tool``, ``param`` and ``arg`` only name things for other transports (the MCP
    tool's name, its positional parameter's name and that parameter's description); ``stdin`` names a ``free`` value flag
    whose value is written to the command's standard input instead of its arguments,
    so a body of text (a note to publish) never lands in ``argv``. ``reply`` shapes a
    successful answer for those transports: a template whose only field is ``{out}``, the
    command's output stripped (a published link turned into a line to paste elsewhere).
    ``tail`` is fixed words placed after the request's arguments (``-``, for a command
    that reads its text from standard input only in that position). ``withhold`` keeps the
    request's arguments out of the gate's log (the rule's words and the arguments' length
    are logged instead), for arguments that are themselves personal data: search words, a
    conversation's reference naming the person written to.
    """

    match: tuple[str, ...]
    argv: tuple[str, ...] = ()
    kind: str = "exec"
    klass: str = "read"
    flags: frozenset[str] = frozenset()
    value_flags: tuple[ValueFlag, ...] = ()
    max_positional: int = 0
    min_positional: int = 0
    positional_pattern: str = DFLT_POSITIONAL_PATTERN
    root: str = ""
    help: str = ""
    tool: str = ""
    arg: str = ""
    param: str = ""
    stdin: str = ""
    reply: str = ""
    tail: tuple[str, ...] = ()
    #: narrowings of ``positional_pattern`` (``[[narrow]]``): an argument must fullmatch every one too
    positional_also: tuple[str, ...] = ()
    #: a ``tree`` rule: the configured tree (``[trees.NAME]``) and ``list`` or ``read``
    tree: str = ""
    action: str = ""
    withhold: bool = False

    @classmethod
    def from_dict(cls, d: Mapping) -> Rule:
        if not isinstance(d, Mapping):
            raise ValueError(f"a rule must be a table ([[rule]]), got {d!r:.60}")  # noqa: TRY004
        match = d.get("match")
        where = f"rule {match!r}"
        if not is_match(match):
            # an empty match (or an empty word) prefixes every request: a catch-all no profile
            # means to write; a word that is not a string never matches a request at all
            raise ValueError(f"{where}: match must be a non-empty list of words")
        refuse_unknown_keys(d, RULE_KEYS, where)
        kind = d.get("kind", "exec")
        if kind not in ("exec", "file", "tree"):
            raise ValueError(f"{where}: unknown kind {kind!r}")
        # a bare string would load as its characters: `argv = "gh"` would run `g h`
        argv = str_list(d.get("argv", ()), f"{where}: argv")
        tail = str_list(d.get("tail", ()), f"{where}: tail")
        if kind == "exec" and not argv:
            raise ValueError(f"{where}: an exec rule needs argv")
        action = d.get("action", "")
        if kind == "tree":
            if action not in ("list", "read"):
                raise ValueError(f"{where}: a tree rule's action is list or read")
            if argv or tail or d.get("value_flags") or d.get("flags") or d.get("stdin"):
                raise ValueError(f"{where}: a tree rule takes one path and nothing else")
        elif action or d.get("tree"):
            raise ValueError(f"{where}: action and tree are for a tree rule")
        flags = str_list(d.get("flags", ()), f"{where}: flags")
        value_flags = tuple(
            ValueFlag.from_dict(v, where=where) for v in tables(d, "value_flags", where)
        )
        if dup := duplicate_flag_names(flags, value_flags):
            raise DuplicateFlagName(
                f"{where}: flag name {dup!r} appears twice among its flags and value flags"
            )
        stdin = _text(d, "stdin", where)
        if stdin and not any(stdin in v.names and v.free for v in value_flags):
            raise ValueError(f"{where}: stdin {stdin!r} must name a free value flag")
        reply = _text(d, "reply", where)
        fields = {f for _, f, _, _ in string.Formatter().parse(reply) if f is not None}
        if fields - {"out"}:
            raise ValueError(
                f"{where}: reply may only use {{out}}, not {sorted(fields - {'out'})}"
            )
        return cls(
            match=tuple(match),
            argv=tuple(argv),
            kind=kind,
            klass=_text(d, "class", where, "read"),
            flags=frozenset(flags),
            value_flags=value_flags,
            max_positional=1
            if kind == "tree"
            else _int(d, "max_positional", where, 1 if kind == "file" else 0),
            min_positional=(1 if action == "read" else 0)
            if kind == "tree"
            else _int(d, "min_positional", where),
            positional_pattern=_check_pattern(
                d.get(
                    "positional_pattern",
                    {"file": DFLT_FILE_PATTERN, "tree": DFLT_TREE_PATTERN}.get(
                        kind, DFLT_POSITIONAL_PATTERN
                    ),
                ),
                f"{where} positional_pattern",
            ),
            positional_also=_also(d, "positional_also", where),
            root=_text(d, "root", where),
            help=_text(d, "help", where),
            tool=_text(d, "tool", where),
            arg=_text(d, "arg", where),
            param=_text(d, "param", where),
            stdin=stdin,
            reply=reply,
            tail=tail,
            tree=(_text(d, "tree", where, DFLT_TREE) or DFLT_TREE) if kind == "tree" else "",
            action=action,
            withhold=_bool(d, "withhold", where),
        )

    def value_flag(self, name: str) -> ValueFlag | None:
        return next((v for v in self.value_flags if name in v.names), None)


def is_match(match) -> bool:
    """Whether ``match`` is what a rule's ``match`` must be: a non-empty list of non-empty strings.

    >>> [is_match(m) for m in (["gh", "issue"], [], [""], [1], "gh", [["x"]])]
    [True, False, False, False, False, False]
    """
    return (
        isinstance(match, (list, tuple))
        and bool(match)
        and all(isinstance(w, str) and w for w in match)
    )


def tool_name(tool: str, match: Sequence[str]) -> str:
    """The name a rule is served under: its ``tool`` key, else its words joined by underscores.

    The one spelling every name lookup uses (an MCP tool, a ``drop``, a ``[[narrow]]``), so a
    name the operator reads in one place finds the same rule in another.

    >>> tool_name("", ["gh", "issue", "list"]), tool_name("issues", ["gh", "issue", "list"])
    ('gh_issue_list', 'issues')
    >>> tool_name("", ["crowsnest", "--brief"])
    'crowsnest___brief'
    """
    return tool or re.sub(r"[^0-9A-Za-z_]", "_", "_".join(match))


def repeated_matches(matches: Iterable[Sequence[str]]) -> list[tuple[str, ...]]:
    """Each ``match`` that appears more than once, in the order of its second appearance.

    >>> repeated_matches([["a"], ["a", "b"], ["a"], ["c"], ["a"]])
    [('a',)]
    >>> repeated_matches([["a"], ["a", "b"]])
    []
    """
    seen: set[tuple[str, ...]] = set()
    repeated: list[tuple[str, ...]] = []
    for m in map(tuple, matches):
        if m in seen and m not in repeated:
            repeated.append(m)
        seen.add(m)
    return repeated


def _snapshot_entry(entry: Mapping, where: str) -> Mapping:
    """A ``[[snapshot]]`` table, when it names a request and a plain file name to keep it in."""
    refuse_unknown_keys(entry, SNAPSHOT_KEYS, where)
    request, file = entry.get("request"), entry.get("file")
    if not (isinstance(request, str) and request.strip()):
        raise ValueError(f"{where}: request must be a non-empty string, got {request!r:.60}")
    if not (isinstance(file, str) and re.fullmatch(DFLT_FILE_PATTERN, file)):
        # the answer is written to this name in the snapshot folder: never a path
        raise ValueError(f"{where}: file must be a plain file name, got {file!r:.60}")
    return entry


def profile_parts(d: Mapping, *, name: str = "") -> dict:
    """The fields of a :class:`Profile` read from one table, each checked for its keys and type.

    What one profile file can be refused for on its own, before ``extends`` merges it with
    another, so a refusal names the file it is in. :meth:`Profile.from_dict` adds what only the
    whole profile can tell (a match given twice, a class with no table).
    """
    if not isinstance(d, Mapping):
        raise ValueError(f"profile {name!r} must be a table, got {d!r:.60}")  # noqa: TRY004
    where = f"profile {name!r}"
    refuse_unknown_keys(d, PROFILE_KEYS, where)
    if not isinstance(d.get("rule", []), (list, tuple)):  # `[rule]` (a table) or `rule = ""`
        raise ValueError(f"{where}: `rule` must be an array of tables: write [[rule]]")  # noqa: TRY004
    return {
        "rules": tuple(Rule.from_dict(r) for r in tables(d, "rule", where)),
        "classes": _checked_classes(d.get("classes", {})),
        "name": _text(d, "name", where, name),
        "snapshot": tuple(
            _snapshot_entry(e, f"{where} snapshot") for e in tables(d, "snapshot", where)
        ),
        "instructions": _text(d, "instructions", where),
        "serve": str_list(d.get("serve", ()), f"{where}: serve"),
    }


@dataclass(frozen=True)
class Profile:
    """A named set of rules plus the gating of their classes."""

    rules: tuple[Rule, ...]
    classes: Mapping[str, Mapping] = field(default_factory=dict)
    name: str = ""
    snapshot: tuple[Mapping, ...] = ()
    instructions: str = ""
    #: the classes a connector over this profile offers when the caller names none (empty:
    #: reading only). A profile made for one purpose (``listening``) says so here.
    serve: tuple[str, ...] = ()
    #: what :func:`hatchway.check.check_profile` found when the profile was loaded with
    #: ``check=True`` (one line each); empty otherwise. Never consulted by a decision.
    warnings: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, d: Mapping, *, name: str = "") -> Profile:
        parts = profile_parts(d, name=name)
        where = f"profile {parts['name'] or name!r}"
        rules = parts["rules"]
        if twice := repeated_matches(r.match for r in rules):
            # rule_for keeps the first, so a later one never decides a request: its tool is
            # served and then always refused, and its class or argv silently does nothing
            raise ValueError(
                f"{where}: more than one rule has the match "
                f"{', '.join(repr(list(m)) for m in twice)}; keep one of each (a profile that "
                "extends another replaces a rule by its match)"
            )
        undeclared = sorted({r.klass for r in rules} - set(parts["classes"]) - {"read"})
        if undeclared:
            # a class with no [classes] table has no gate at all: a typo ("W" for "w")
            # would turn a gated rule into an open one
            raise ValueError(
                f"{where}: rule class(es) {undeclared} have no "
                "[classes.NAME] table; declare each (with its requires_flag) or use 'read'"
            )
        return cls(**parts)

    def rule_for(self, tokens: Sequence[str]) -> Rule | None:
        """The rule with the longest ``match`` that prefixes ``tokens``."""
        candidates = [r for r in self.rules if tuple(tokens[: len(r.match)]) == r.match]
        return max(candidates, key=lambda r: len(r.match), default=None)


@dataclass(frozen=True)
class Decision:
    """What the gate does with a request: run ``argv``, print ``path``, or refuse."""

    allowed: bool
    request: str
    reason: str = ""
    rule: Rule | None = None
    argv: tuple[str, ...] = ()
    path: str = ""
    stdin: str | None = None
    #: a ``tree`` rule's checked path (``tree.Located``), carried to the gate that opens it
    located: object = None
    #: a refusal whose ``reason`` quotes a word of the request: not for the log of a rule
    #: whose words may be private
    quotes: bool = False

    @property
    def klass(self) -> str:
        return self.rule.klass if self.rule else ""


def flag_names(flags: Iterable[str]) -> frozenset[str]:
    """The flag file names in ``flags``, as one set: the one reading every check of a flag uses.

    A string is refused rather than read as its letters (or tested by substring, where
    ``"allow-mcp-w" in "allow-mcp-write"`` would be true).

    >>> sorted(flag_names(["allow-mcp-w", "allow-mcp-w"]))
    ['allow-mcp-w']
    >>> flag_names("allow-mcp-w")
    Traceback (most recent call last):
    ...
    TypeError: flags are a set of flag file names, not a string
    """
    if isinstance(flags, (str, bytes)):
        raise TypeError("flags are a set of flag file names, not a string")
    return frozenset(flags)


def effective_mcp_mode(rule: Rule, profile: Profile, *, default: str = "on") -> str:
    """How ``rule`` may be reached over MCP: ``on`` (a ``read`` rule always), ``confirm``,
    ``flag`` or ``off``; ``default`` (the machine's ``[mcp] default``) when its class says nothing.

    >>> p = Profile.from_dict({"classes": {"w": {"mcp": "confirm"}},
    ...     "rule": [{"match": ["x"], "argv": ["x"], "class": "w"}]})
    >>> effective_mcp_mode(p.rules[0], p)
    'confirm'
    """
    if rule.klass == "read":
        return "on"
    return profile.classes.get(rule.klass, {}).get("mcp", default)


def _refuse(
    request: str, reason: str, rule: Rule | None = None, *, quotes: bool = False
) -> Decision:
    return Decision(False, request, reason, rule, quotes=quotes)


def _under(path: Path, roots: Sequence[Path]) -> bool:
    return any(path == r or r in path.parents for r in roots)


_LITERALS = re.compile(r"\(\?:([A-Za-z0-9_.\-|]+)\)|([A-Za-z0-9_.\-|]+)")


def _did_you_mean(tok: str, pattern: str, also: Sequence[str] = ()) -> str:
    """When ``pattern`` is a plain list of names (``(?:a|b|c)``), the one ``tok`` most
    likely meant, matched without case and hyphens, else the names themselves; else ``""``.

    A model that says "northwind" for the organisation ``Northwind-Travel`` is told the
    spelling once, instead of guessing variations.

    >>> _did_you_mean("northwind", "(?:thorwhalen|Northwind-Travel)")
    "; did you mean 'Northwind-Travel'?"
    >>> _did_you_mean("acme", "(?:thorwhalen|i2mint)")
    '; allowed: thorwhalen, i2mint'
    >>> _did_you_mean("x", "[a-z]{1,3}/[0-9]+")
    ''
    >>> _did_you_mean("acme", "(?:thorwhalen|i2mint)", ("i2.*",))  # a narrowing hides what it removed
    '; allowed: i2mint'
    """
    m = _LITERALS.fullmatch(pattern)
    if not m:
        return ""
    names = [
        n for n in (m.group(1) or m.group(2)).split("|") if n and fullmatches(pattern, n, also)
    ]
    if not names or len(names) > 20:
        return ""

    def squash(s: str) -> str:
        return re.sub(r"[^a-z0-9]", "", s.lower())

    want = squash(tok)
    close = [n for n in names if want and (squash(n) == want or squash(n).startswith(want))]
    if len(close) == 1:
        return f"; did you mean {close[0]!r}?"
    return "; allowed: " + ", ".join(names)


def _too_long(what: str) -> str:
    """``what`` is over which length, in words nobody can read as a limit on how many requests
    may be sent, and what to do instead. It quotes nothing of the request.

    >>> _too_long("--text has 40000 characters and the most is 32000")[:62]
    'too long: --text has 40000 characters and the most is 32000. T'
    """
    return (
        f"too long: {what}. This is about length, not about how many requests were sent. "
        "Nothing was run: send something shorter, or send it in parts, or put the long text in "
        "a document and send its link"
    )


def _long_line(request: str) -> str:
    return _too_long(
        f"the request has {len(request)} characters and the most is {MAX_REQUEST_CHARS}"
    )


def _takes_text(request: str, profile: Profile) -> bool:
    """Whether ``request`` starts with the words of a rule that takes a text on standard input."""
    words = tuple(request[:MAX_REQUEST_CHARS].split())
    return any(r.stdin and words[: len(r.match)] == r.match for r in profile.rules)


def decide(
    request: str,
    profile: Profile,
    *,
    flags_present: Iterable[str] = frozenset(),
    dispatch_roots: Sequence[str | Path] = (),
    roots: Mapping[str, str | Path] | None = None,
    trees: Mapping[str, Tree] | None = None,
    expect: Sequence[str] = (),
    expect_class: str = "",
    expect_mode: str = "",
    mcp_default: str = "on",
) -> Decision:
    """Decide what to do with ``request`` (the agent's command line, as SSH hands it).

    ``flags_present`` names the flag files that exist (a gated class needs its flag);
    ``dispatch_roots`` are the directories a ``path_under_roots`` value must sit in;
    ``roots`` maps a file rule's ``root`` name to a directory; ``trees`` maps a tree rule's
    ``tree`` name to its configured :class:`~hatchway.tree.Tree` (none: every tree rule is
    refused).

    ``expect`` (a rule's ``match``, sent by an MCP server with the request) refuses a request
    this profile decides with any other rule, longer or shorter: a tool built from one
    machine's copy of a rule cannot reach a longer rule only the deciding machine's profile
    has, nor run under a broader rule when that profile lacks the tool's own. It can only
    refuse; left empty, nothing changes.

    ``expect_mode`` (the mode the tool serves that rule in, :func:`effective_mcp_mode` of the tool's
    machine) refuses a request whose rule this profile reaches over MCP in another mode, with
    ``mcp_default`` (this machine's ``[mcp] default``) standing for a class that says nothing.

    ``expect_class`` (the class of that rule, sent the same way) refuses a request this profile
    decides with the same ``match`` under another class: an MCP mode (``flag``, ``confirm``,
    ``off``) is enforced only from the server's own copy of the profile, so a far profile
    that files the rule under a different class (say a stricter one, whose mode the server
    never applied) must not serve it. It compares class names, not modes.

    >>> q = Profile.from_dict({"rule": [{"match": ["gh", "issue"], "argv": ["gh", "issue"]},
    ...     {"match": ["gh", "issue", "close"], "argv": ["gh", "issue", "close"]}]})
    >>> decide("gh issue close 5", q, expect=["gh", "issue"]).reason
    "this machine decides the request with another rule than the tool's 'gh issue'"

    >>> p = Profile.from_dict({"rule": [
    ...     {"match": ["snapshot"], "kind": "file", "root": "out"}]})
    >>> decide("snapshot ../../.ssh/id_ed25519", p, roots={"out": "/tmp/o"}).allowed
    False
    """
    flags_present = flag_names(flags_present)
    if isinstance(expect, str):  # a string would be read as its characters
        raise TypeError("expect is a rule's match: a sequence of words, not a string")
    expect = tuple(expect)  # once: a generator is not used up by the check and the reason
    # Before anything reads it: what one SSH command cannot carry. A lone surrogate has no
    # encoding, and is counted rather than raised on.
    size = len(request.encode("utf-8", "surrogatepass"))
    if size > MAX_REQUEST_BYTES:
        why = _too_long(
            f"the whole request is {size} bytes and the most is {MAX_REQUEST_BYTES}"
        )
        return _refuse(request[:200], why)
    # Splitting a long word takes time that grows with its square: a long request is split only
    # when its first words are those of a rule that takes a text.
    if len(request) > MAX_REQUEST_CHARS and not _takes_text(request, profile):
        return _refuse(request[:200], _long_line(request))
    try:
        tokens = shlex.split(request)
    except ValueError as e:
        return _refuse(request, f"cannot parse: {e}")
    if not tokens:
        return _refuse(request, "empty request (an interactive shell is never offered)")
    rule = profile.rule_for(tokens)
    if rule is None:
        return _refuse(request, f"no rule allows {' '.join(tokens[:2])[:60]!r}", quotes=True)
    if not rule.stdin and len(request) > MAX_REQUEST_CHARS:
        return _refuse(request[:200], _long_line(request), rule)
    if expect and expect != rule.match:
        # the reason goes back to the caller: it names the tool's rule, never this profile's
        return _refuse(
            request,
            f"this machine decides the request with another rule than the tool's "
            f"{' '.join(expect)[:60]!r}",
            rule,
        )
    if expect_class and expect_class != rule.klass:
        return _refuse(
            request,
            f"this machine decides the request under another class than the tool's "
            f"{expect_class[:60]!r}",
            rule,
        )
    if expect_mode == "off":
        # no tool sends it (an MCP server refuses an `off` class before it asks): only a forged
        # or broken caller does, and `off` means never, whatever this machine's profile says
        return _refuse(
            request, "a call marked as served in mode 'off' over MCP is never run", rule
        )
    if expect_mode and expect_mode != effective_mcp_mode(rule, profile, default=mcp_default):
        # a far profile may keep the class name and set another `mcp` mode, or the machine's
        # `[mcp] default` may differ: the tool was built to serve it under a mode that is not
        # the one this machine would give it
        return _refuse(
            request,
            f"this machine reaches the request over MCP in another mode than the tool's "
            f"{expect_mode[:60]!r} (restart the MCP server if its settings changed)",
            rule,
        )
    if expect_mode == "flag" and f"allow-mcp-{rule.klass}" not in flags_present:
        # both sides say `flag`: this machine's own switch counts too, not only the server's
        return _refuse(
            request,
            f"class {rule.klass!r} is switched off over MCP on this machine "
            f"(flag 'allow-mcp-{rule.klass}' absent)",
            rule,
        )
    gate = profile.classes.get(rule.klass, {})
    needed = gate.get("requires_flag")
    if needed and needed not in flags_present:
        return _refuse(
            request, f"class {rule.klass!r} is switched off (flag {needed!r} absent)", rule
        )
    extras, positional, stdin, given = [], [], None, set()
    rest = list(tokens[len(rule.match) :])
    # What a ``stdin`` rule is given besides its text is held to the command line's cap, word by
    # word, before any pattern reads the word.
    line = len(" ".join(rule.match))

    def over(word: str) -> str:
        nonlocal line
        line += 1 + len(word)
        if line <= MAX_REQUEST_CHARS:
            return ""
        return _too_long(
            f"the request without {rule.stdin} is over the most, {MAX_REQUEST_CHARS} characters"
        )

    while rest:
        tok = rest.pop(0)
        if tok.startswith("-") and tok != "-":
            name, eq, inline = tok.partition("=")
            vf = rule.value_flag(name)
            to_stdin = vf is not None and bool(rule.stdin) and rule.stdin in vf.names
            if why := over(name if to_stdin else tok):
                return _refuse(request, why, rule)
            if name in rule.flags and not eq:
                extras.append(name)
                continue
            if vf is None:
                return _refuse(
                    request, f"flag {name[:40]!r} is not allowed here", rule, quotes=True
                )
            if vf.names[0] in given:
                return _refuse(request, f"flag {name[:40]!r} given twice", rule)
            if eq:
                value = inline
            elif rest:
                value = rest.pop(0)
            else:
                return _refuse(request, f"flag {name[:40]!r} needs a value", rule)
            if to_stdin and len(value) > MAX_STDIN_CHARS:
                why = _too_long(
                    f"{rule.stdin} has {len(value)} characters and the most is {MAX_STDIN_CHARS}"
                )
                return _refuse(request, why, rule)
            if not (to_stdin or eq) and (why := over(value)):
                return _refuse(request, why, rule)
            # A value written to stdin is never read as an option, so it may start with '-'
            # (a markdown list); it still may not carry a NUL byte.
            problem = (
                ("contains a NUL byte" if "\x00" in value else "")
                if to_stdin
                else _check_value(value, vf, dispatch_roots)
            )
            if not problem and vf.required and not re.search(r"\w", value):
                problem = "a required value needs at least one letter or digit"
            if not problem:
                problem = vf.rejection(value)
            if problem:
                return _refuse(request, f"{name[:40]}: {problem}", rule)
            given.add(vf.names[0])
            if vf.path_under_roots:
                value = str(Path(value).expanduser().resolve())
            if to_stdin:
                stdin = value
                continue
            extras += [name, value]
            continue
        if why := over(tok):
            return _refuse(request, why, rule)
        if rule.kind == "tree" and tok.startswith("$"):
            tok = tok[1:]  # `$PP/x` names the root PP: the one place a `$` means nothing else
        if any(c in _SHELL_META for c in tok):
            return _refuse(
                request, f"argument {tok[:40]!r} carries shell characters", rule, quotes=True
            )
        if not fullmatches(rule.positional_pattern, tok, rule.positional_also):
            expected = f" (expected {rule.arg}, one this profile allows)" if rule.arg else ""
            return _refuse(
                request,
                f"argument {tok[:40]!r} is not an allowed name{expected}"
                + _did_you_mean(tok, rule.positional_pattern, rule.positional_also),
                rule,
                quotes=True,
            )
        positional.append(tok)
    if not rule.min_positional <= len(positional) <= rule.max_positional:
        return _refuse(
            request,
            f"takes {rule.min_positional}..{rule.max_positional} arguments, "
            f"got {len(positional)}",
            rule,
        )
    if rule.stdin and stdin is None:
        return _refuse(request, f"{rule.stdin} is required", rule)
    for vf in rule.value_flags:
        if vf.required and vf.names[0] not in given:
            return _refuse(request, f"{vf.names[0]} is required", rule)
    if rule.kind == "file":
        return _decide_file(request, rule, positional, roots or {})
    if rule.kind == "tree":
        return _decide_tree(request, rule, positional, trees or {})
    # Positionals go after `--` so a name can never be read as an option by the tool.
    argv = rule.argv + tuple(extras) + (("--", *positional) if positional else ()) + rule.tail
    return Decision(True, request, "allowed", rule, argv, stdin=stdin)


def _check_value(value: str, vf: ValueFlag, dispatch_roots: Sequence) -> str:
    if vf.free:
        # A value that starts with '-' could be read as an option by whatever the
        # command passes it on to (a prompt handed to `claude`, say): never allowed.
        if value.lstrip().startswith("-"):
            return "value may not start with '-'"
        return "" if "\x00" not in value else "contains a NUL byte"
    if any(c in _SHELL_META for c in value):
        return "value carries shell characters"
    if vf.path_under_roots:
        if not dispatch_roots:
            return "no dispatch roots are configured"
        try:
            resolved = Path(value).expanduser().resolve()
            roots = [Path(r).expanduser().resolve() for r in dispatch_roots]
        except (OSError, RuntimeError):  # "~nobody/x", or links in a circle
            return "directory cannot be found"
        return "" if _under(resolved, roots) else "directory is outside the dispatch roots"
    return "" if fullmatches(vf.pattern, value, vf.also) else "value is not allowed"


def _decide_file(
    request: str, rule: Rule, positional: list[str], roots: Mapping[str, str | Path]
) -> Decision:
    base = roots.get(rule.root)
    if not base:
        return _refuse(request, f"no directory configured for root {rule.root!r}", rule)
    base = Path(base).expanduser().resolve()
    if not positional:
        return Decision(True, request, "list", rule, path=str(base))
    name = positional[0]
    if name.startswith("."):
        return _refuse(request, "hidden files are never served", rule)
    target = (base / name).resolve()
    if target.parent != base or not target.is_file():
        return _refuse(request, f"no file {name[:40]!r} under {rule.root}", rule)
    return Decision(True, request, "file", rule, path=str(target))


def _decide_tree(
    request: str, rule: Rule, positional: list[str], trees: Mapping[str, Tree]
) -> Decision:
    tree = trees.get(rule.tree)
    if tree is None:
        return _refuse(request, f"no folders are configured for tree {rule.tree!r} here", rule)
    if not positional:  # list with no path: the roots themselves
        return Decision(True, request, "tree-roots", rule, path="(the tree's roots)")
    located = locate(positional[0], tree)
    if isinstance(located, str):
        return _refuse(request, located, rule)
    return Decision(
        True, request, f"tree-{rule.action}", rule, path=str(located.real), located=located
    )


def describe(profile: Profile) -> list[str]:
    """One line per rule, for the ``help`` answer an agent gets."""
    lines = []
    for r in profile.rules:
        words = " ".join(r.match)
        flags = sorted(r.flags) + [f"{'|'.join(v.names)} VALUE" for v in r.value_flags]
        args = ""
        if r.max_positional:
            args = " NAME" if r.max_positional == 1 else f" NAME...(≤{r.max_positional})"
            if r.min_positional == 0:
                args = f" [{args.strip()}]"
        gated = profile.classes.get(r.klass, {}).get("requires_flag")
        tail = f"  [{r.klass}{', gated' if gated else ''}]"
        opt = f" [{' '.join(flags)}]" if flags else ""
        lines.append(f"{words}{args}{opt}{tail}  {r.help}".rstrip())
    return lines
