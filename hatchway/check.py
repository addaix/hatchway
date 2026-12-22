"""Check a private profile against the rules it shadows.

A machine's private profile that redefines a bundled rule (to narrow its repository pattern,
say) replaces it whole, so a later fix to the bundled rule never reaches that machine, and a
restated rule without ``class`` quietly becomes a ``read`` rule, outside the gate of its
class. :func:`check_profile` finds both: for each rule a profile file defines it looks for a
rule of the same ``tool`` (else the same ``match``) in the reference profiles, which are the
ones installed packages contribute and the bundled ones, and reports what differs.

A reference profile is never checked against itself; a rule whose only differences are its
patterns (``positional_pattern``, a value flag's ``pattern``) is still reported, as a copy that
will not follow fixes, and says so. Whether a restated pattern narrows the bundled one or widens
it is not decided here (no regular-expression comparison is): it is labelled ``(pattern)``, and
the finding points at ``[[narrow]]``, which keeps the bundled pattern beside the new one and so
can only narrow.

>>> Finding("p", "read_issue", "shadows", "restates a bundled rule").line()
'p: read_issue: shadows: restates a bundled rule'
"""

from __future__ import annotations

import shlex
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path

from hatchway.config import (
    BUNDLED_PROFILES,
    DFLT_PROFILE,
    Settings,
    contributed_profile_dirs,
    dropped_rules,
    load_profile,
    narrowed_rules,
    profile_path,
)
from hatchway.policy import (
    _LITERALS,
    DuplicateFlagName,
    Profile,
    Rule,
    decide,
    fullmatches,
    is_match,
    repeated_matches,
)

#: ``rule`` fields that hold patterns: listed apart, since a restated pattern may narrow the
#: bundled rule (what a private profile is for) or widen it, which this check cannot tell.
PATTERN_FIELDS = frozenset({"positional_pattern", "positional_also"})

#: values tried for a positional or a flag's value when a check needs one the rule accepts:
#: the first that fits the pattern is used (no general way to make a value fit a regex)
PLACEHOLDERS = ("x", "a", "1", "main", "file.txt", "x/y", "x-1", "A")


#: Finding kinds that report what a profile does without calling it a problem.
INFORMATIONAL = frozenset({"narrows"})
#: Finding kinds the profile is refused for when it loads: the gate would refuse every request.
REFUSED_AT_LOAD = frozenset({"duplicate-name", "duplicate-match", "invalid"})


@dataclass(frozen=True)
class Finding:
    """One thing a profile file does that its reader should know about."""

    profile: str
    rule: str
    #: "shadows", "drops-class", "drop-still-allowed", "narrow-still-allowed",
    #: "duplicate-name", "duplicate-match", "invalid", "never-allowed", "not-served",
    #: "ignored", or "narrows" (informational)
    kind: str
    message: str

    @property
    def refused_at_load(self) -> bool:
        """The profile does not load at all, so ``check-profile`` fails even without ``--strict``."""
        return self.kind in REFUSED_AT_LOAD

    @property
    def informational(self) -> bool:
        """Said for the reader's benefit; neither ``--strict`` nor a load warning counts it."""
        return self.kind in INFORMATIONAL

    def line(self) -> str:
        return f"{self.profile}: {self.rule}: {self.kind}: {self.message}"


def _reference_dirs() -> list[Path]:
    return [*contributed_profile_dirs(), BUNDLED_PROFILES]


def _reference_rules(*, skip: Path) -> list[dict]:
    """Every rule of the contributed and bundled profiles, except those of the file ``skip``.

    A broken reference profile, or a broken rule in one, is not this profile's finding: it
    is left out (checking that profile by name reports it).
    """

    def loads(r) -> bool:
        try:
            Rule.from_dict(r)
        except Exception:  # noqa: BLE001 - any refusal: not a reference
            return False
        return True

    rules: list[dict] = []
    for d in _reference_dirs():
        for path in sorted(d.glob("*.toml")):
            if path.resolve() == skip.resolve():
                continue
            try:
                found = tomllib.loads(path.read_text()).get("rule", [])
            except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError):
                continue
            rules += (
                [r for r in found if isinstance(r, dict) and loads(r)]
                if isinstance(found, list)
                else []
            )
    return rules


def _same_rule(own: dict, reference: dict) -> bool:
    if own.get("tool") and reference.get("tool"):
        return own["tool"] == reference["tool"]
    return tuple(own["match"]) == tuple(reference["match"])


def _differences(own: Rule, reference: Rule) -> list[str]:
    """Names of the fields in which two rules differ, the pattern ones last, marked ``(pattern)``."""
    names = sorted(
        f
        for f in Rule.__dataclass_fields__
        if f not in {"value_flags", "help", *PATTERN_FIELDS}
        and getattr(own, f) != getattr(reference, f)
    )
    own_flags = {v.names: v for v in own.value_flags}
    ref_flags = {v.names: v for v in reference.value_flags}
    if own_flags.keys() != ref_flags.keys() or any(
        (
            own_flags[n].free,
            own_flags[n].required,
            own_flags[n].path_under_roots,
            own_flags[n].reject,
        )
        != (
            ref_flags[n].free,
            ref_flags[n].required,
            ref_flags[n].path_under_roots,
            ref_flags[n].reject,
        )
        for n in own_flags
    ):
        names.append("value_flags")
    patterns = [f for f in PATTERN_FIELDS if getattr(own, f) != getattr(reference, f)]
    patterns += [
        "value_flags[pattern]"
        for n in own_flags
        if n in ref_flags
        and (own_flags[n].pattern, own_flags[n].also)
        != (ref_flags[n].pattern, ref_flags[n].also)
    ]
    return [("class" if n == "klass" else n) for n in names] + [
        f"{n} (pattern)" for n in patterns
    ]


def check_profile(
    name_or_path: str | None = None, *, settings: Settings | None = None
) -> list[Finding]:
    """What the profile file ``name_or_path`` (default: the configured one) does to the rules it
    shadows, and whether it loads at all.

    A profile that is itself contributed or bundled has nothing to shadow, but is still
    checked for what would refuse it (and so every profile that extends it).
    """
    name_or_path = name_or_path or (settings.profile if settings else DFLT_PROFILE)
    try:
        path = profile_path(name_or_path, settings=settings)
        parsed = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as e:
        return [Finding(path.stem, "(profile)", "invalid", f"not valid TOML: {e}")]
    except RecursionError:
        # tomllib recurses once per nesting level: thousands deep is not TOML anyone wrote
        return [
            Finding(
                path.stem, "(profile)", "invalid", "not valid TOML: nested too deeply to read"
            )
        ]
    except (OSError, UnicodeDecodeError, ValueError) as e:
        # missing, unreadable, a folder, not text, a name two packages contribute
        stem = Path(str(name_or_path)).stem
        return [Finding(stem, "(profile)", "invalid", f"cannot be opened: {_reason(e)}")]
    is_reference = path.parent in _reference_dirs()
    raw = parsed.get("rule", [])
    found: list[Finding] = []
    if not isinstance(raw, list):  # `[rule]` written as a table, not `[[rule]]`
        found.append(
            Finding(
                path.stem,
                "rule",
                "invalid",
                "`rule` must be an array of tables: write [[rule]]",
            )
        )
        raw = []
    references = [] if is_reference else _reference_rules(skip=path)
    for own_d in raw:
        if not isinstance(own_d, dict):
            found.append(
                Finding(path.stem, repr(own_d), "invalid", "a rule must be a table ([[rule]])")
            )
            continue
        m = own_d.get("match")
        label = str(own_d.get("tool") or (" ".join(m) if is_match(m) else repr(m)))
        try:
            own = Rule.from_dict(own_d)
        except (
            DuplicateFlagName
        ) as e:  # the refusal the profile gets at load, reported here too
            found.append(Finding(path.stem, label, "duplicate-name", str(e)))
            continue
        except Exception as e:  # noqa: BLE001 - any other refusal at load (an empty match,
            # a bad flag list, a wrong type, a pattern that does not compile): a finding
            found.append(Finding(path.stem, label, "invalid", _reason(e)))
            continue
        for ref_d in (r for r in references if _same_rule(own_d, r)):
            ref = Rule.from_dict(ref_d)
            diff = _differences(own, ref)
            hard = [d for d in diff if not d.endswith("(pattern)")]
            how = "an identical copy of" if not diff else f"differs from ({', '.join(diff)})"
            found.append(
                Finding(
                    path.stem,
                    label,
                    "shadows",
                    f"redefines a bundled rule, {how} it: a later fix to the bundled rule will not reach this machine"
                    + (
                        ""
                        if hard or not diff
                        else "; only patterns differ, and a restated pattern can widen the rule as "
                        "well as narrow it: a [[narrow]] table keeps the bundled pattern too, so it "
                        "only narrows, and keeps the fixes"
                    ),
                )
            )
            if "class" not in own_d and ref.klass != "read":
                found.append(
                    Finding(
                        path.stem,
                        label,
                        "drops-class",
                        f"restates the rule without `class`, so it falls back to `read` (the bundled rule is `{ref.klass}`)",
                    )
                )
            break  # one reference is enough: the first found is what it shadows
    found += [
        Finding(
            path.stem,
            " ".join(m),
            "duplicate-match",
            "more than one rule of this file has this match: the profile is refused when it "
            "loads (only the first would ever decide a request); keep one",
        )
        for m in repeated_matches(
            r["match"] for r in raw if isinstance(r, dict) and is_match(r.get("match"))
        )
    ]
    found += _narrow_findings(path.stem, parsed.get("narrow", ()))
    if not any(f.refused_at_load for f in found):
        # what refuses the profile above a single rule (a class, a base, a narrow, a gate)
        try:
            profile = load_profile(name_or_path, settings=settings)
        except Exception as e:  # noqa: BLE001 - every refusal is a finding, never a traceback
            found.append(
                Finding(path.stem, "(profile)", "invalid", f"refused at load: {_reason(e)}")
            )
        else:
            found += _drop_still_allowed(
                path.stem, profile, dropped_rules(name_or_path, settings=settings)
            )
            found += _narrow_still_allowed(
                path.stem, profile, narrowed_rules(name_or_path, settings=settings)
            )
            found += _does_nothing(path.stem, profile)
    return found


def _does_nothing(name: str, profile: Profile) -> list[Finding]:
    """What the profile loads with and no request can use: a rule the gate always refuses, a
    setting it never reads, and tools no MCP server can be built from. All of it fails closed,
    so none refuses the profile: one mistaken rule must not take a machine's others with it."""
    found = []
    for rule in profile.rules:
        if rule.min_positional > rule.max_positional:
            found.append(
                Finding(
                    name,
                    " ".join(rule.match),
                    "never-allowed",
                    f"needs {rule.min_positional} arguments and takes at most "
                    f"{rule.max_positional}: every request is refused; set max_positional",
                )
            )
    for klass, table in profile.classes.items():
        flag = table.get("requires_flag", "")
        if flag and not flag.startswith("allow-"):
            found.append(
                Finding(
                    name,
                    f"[classes.{klass}]",
                    "never-allowed",
                    f"requires_flag {flag!r} does not start with 'allow-', and only such files "
                    "are looked for: the class is always refused",
                )
            )
        if klass == "read" and table.get("mcp", "on") != "on":
            found.append(
                Finding(
                    name,
                    "[classes.read]",
                    "ignored",
                    f"mcp = {table['mcp']!r} does nothing: a read rule is always served over "
                    "MCP; put the rules it is meant for in a class of their own",
                )
            )
    try:
        from hatchway.mcp import Result, mk_tools

        every = {r.klass for r in profile.rules}
        mk_tools(
            profile,
            runner=lambda request: Result(0, "", ""),
            classes=every,
            flags_present=frozenset,
            default_mode="on",
        )
    except Exception as e:  # noqa: BLE001 - whatever stops a server from starting
        found.append(
            Finding(
                name,
                "(tools)",
                "not-served",
                f"no MCP server can be built from it: {_reason(e)}",
            )
        )
    return found


def _alternatives(pattern: str) -> tuple[str, ...]:
    """The words of a pattern that is a plain choice (``open|closed``, ``(?:a|b)``, ``(a|b)``,
    anchored or not), which no placeholder fits: values a check can try. Read as the gate's
    "did you mean" reads them (``policy._LITERALS``); every value is still checked against
    the pattern before use.

    >>> _alternatives("(open|closed)"), _alternatives("^(?:a|b)$"), _alternatives("[a-z]+")
    (('open', 'closed'), ('a', 'b'), ())
    """
    inner = pattern.removeprefix("^").removesuffix("$")
    if inner.startswith("(") and not inner.startswith("(?") and inner.endswith(")"):
        inner = inner[1:-1]
    m = _LITERALS.fullmatch(inner)
    return tuple(w for w in (m.group(1) or m.group(2)).split("|") if w) if m else ()


def _fitting(pattern: str, also=(), *, among=PLACEHOLDERS) -> str | None:
    """The first of ``among`` (then of the pattern's own alternatives) that fullmatches
    ``pattern`` and every ``also``, if any.

    >>> _fitting("[0-9]+"), _fitting("[0-9]+", ("2",)), _fitting("[q-z]{9}"), _fitting("open|closed")
    ('1', None, None, 'open')
    """
    candidates = (*among, *_alternatives(pattern))
    return next((v for v in candidates if fullmatches(pattern, v, also)), None)


def _value(flag) -> str | None:
    """A value ``flag`` (a :class:`~hatchway.policy.ValueFlag`) takes, if one can be made: none
    for a path that must be under a root, or a pattern no placeholder fits."""
    if flag.path_under_roots:
        return None
    return "x" if flag.free else _fitting(flag.pattern, flag.also)


def _required(rule: Rule) -> list[str] | None:
    """The words every request of ``rule`` carries after its match: its required value
    flags, then its fewest positionals; ``None`` when no value for one can be made."""
    words: list[str] = []
    for v in (v for v in rule.value_flags if v.required):
        if (value := _value(v)) is None:
            return None
        words += [v.names[0], value]
    positional = _fitting(rule.positional_pattern, rule.positional_also)
    if rule.min_positional and positional is None:
        return None
    return words + [positional] * rule.min_positional


def _forms(rule: Rule) -> list[tuple[str, ...]]:
    """Requests ``rule`` allows: its bare words, the same with what it requires, then once
    with each boolean flag, each optional value flag given a value its pattern takes, and
    one more positional. What no value can be made for is left out (#159)."""
    required = _required(rule)
    if required is None:
        return [rule.match]  # no form of it can be built: its bare words only
    base = [*rule.match, *required]
    extras = [[f] for f in sorted(rule.flags)]
    extras += [
        [v.names[0], value]
        for v in rule.value_flags
        if not v.required and (value := _value(v)) is not None
    ]
    positional = _fitting(rule.positional_pattern, rule.positional_also)
    if rule.max_positional > rule.min_positional and positional is not None:
        extras.append([positional])
    forms = [tuple(base), *(tuple(base + extra) for extra in extras)]
    return list(dict.fromkeys([rule.match, *forms]))


def _gate_flags(profile: Profile) -> frozenset[str]:
    """Every gate's flag: a request is asked with all present, so a gated rule counts too."""
    return frozenset(
        str(c["requires_flag"]) for c in profile.classes.values() if c.get("requires_flag")
    )


def _drop_still_allowed(
    profile_name: str, profile: Profile, dropped: dict[tuple[str, ...], tuple[str, dict]]
) -> list[Finding]:
    """One finding per dropped rule that another rule still serves in one of its forms.

    A ``drop`` removes a rule, not a request: a wider rule (``match = ["echo"]`` with a
    positional) still serves what the dropped ``echo a`` did. Each form the dropped rule
    took is asked (:func:`_forms`: its bare words, then each flag, value flag and
    positional), with every gate's flag present, so a gated rule that allows it counts too.
    """
    flags = _gate_flags(profile)
    found = []
    for match, (by, rule_d) in sorted(dropped.items()):
        try:
            rule = Rule.from_dict(rule_d)
            alone = replace(profile, rules=(rule,), warnings=())
            # its bare words, then only the forms the dropped rule itself allowed: asked of
            # it alone, which an exec rule can answer (a file or a tree rule needs this
            # machine's roots and trees, so only its bare words are tried)
            forms = [match] + [
                f
                for f in (_forms(rule)[1:] if rule.kind == "exec" else [])
                if decide(shlex.join(f), alone, flags_present=flags).allowed
            ]
        except Exception:  # noqa: BLE001 - a base's rule it cannot read: its bare words still
            forms = [match]
        for form in forms:
            request = shlex.join(form)
            d = decide(request, profile, flags_present=flags)
            if not d.allowed:
                continue
            bare = form == match
            found.append(
                Finding(
                    profile_name,
                    shlex.join(match),
                    "drop-still-allowed",
                    f"profile {by!r} drops this rule, but the rule {' '.join(d.rule.match)!r} "
                    f"(class {d.rule.klass!r}) still allows "
                    + ("its bare words" if bare else f"{request!r}, a form it took")
                    + ": a drop removes a rule, not a request; narrow or drop that rule too",
                )
            )
            break  # one form is enough to say so
    return found


#: how many longer rules a ``narrow-still-allowed`` finding names (the rest are counted)
_LONGER_NAMED_AT_MOST = 3


def _lacking_made_optional(rule: Rule, form: tuple[str, ...]) -> Rule:
    """``rule`` with each required value flag that ``form`` lacks made optional: the rule is
    asked about the words the longer rule serves, not refused for a flag the longer rule had
    no need of, and no value is made up for it, which the narrow might refuse in turn or no
    placeholder might fit (#170, #171 review).

    >>> r = Rule.from_dict({"match": ["p"], "argv": ["true"], "value_flags": [{"names": ["--t"], "free": True, "required": True}]})
    >>> _lacking_made_optional(r, ("p",)).value_flags[0].required
    False
    >>> _lacking_made_optional(r, ("p", "--t=1")).value_flags[0].required
    True
    >>> s = Rule.from_dict({"match": ["p"], "argv": ["true"], "stdin": "--t",
    ...                     "value_flags": [{"names": ["--t"], "free": True}]})
    >>> _lacking_made_optional(s, ("p",)).stdin, _lacking_made_optional(s, ("p", "--t", "x")).stdin
    ('', '--t')
    """
    given = {w.partition("=")[0] for w in form if w.startswith("-")}
    flags = tuple(
        replace(v, required=False) if v.required and not given & set(v.names) else v
        for v in rule.value_flags
    )
    stdin = rule.value_flag(rule.stdin) if rule.stdin else None
    lacks_stdin = stdin is not None and not given & set(stdin.names)
    # a stdin flag is needed whether or not it is marked required (#172)
    return replace(rule, value_flags=flags, stdin="" if lacks_stdin else rule.stdin)


def _narrow_still_allowed(
    profile_name: str, profile: Profile, unnarrowed: dict[tuple[str, ...], dict]
) -> list[Finding]:
    """One finding per narrowed rule that longer rules get around.

    A ``[[narrow]]`` narrows one rule, not a request. The longest match decides, so only a
    rule whose ``match`` extends the narrowed rule's can serve a request that starts with
    it: ``git checkout release``, its own rule, with ``git checkout`` narrowed to ``main``.
    Each request a longer exec rule allows (:func:`_forms`) is put to the narrowed rule
    alone, and to that rule as it was before any narrow (``unnarrowed``, from
    :func:`~hatchway.config.narrowed_rules`: its own ``also`` patterns kept), through
    :func:`decide` itself, so flags, ``--x=v`` and positionals are read as the gate reads
    them; a required flag, or the flag the rule reads as stdin, is made optional on both
    sides when the request lacks it (:func:`_lacking_made_optional`).
    Reported when the narrow refuses what the original took and the longer rule serves it
    (#159, #170). Exec rules only: a file or a tree rule needs this machine's roots and
    trees to answer.
    """
    flags = _gate_flags(profile)
    found = []
    for rule in profile.rules:
        if rule.kind != "exec" or rule.match not in unnarrowed:
            continue
        try:
            original = Rule.from_dict(unnarrowed[rule.match])
        except Exception:  # noqa: BLE001, S112 - a form it cannot read: nothing to compare with
            continue
        n = len(rule.match)
        around: list[tuple[str, Rule, str]] = []  # (request, longer rule, why refused)
        for longer in profile.rules:
            if (
                longer.kind != "exec"
                or len(longer.match) <= n
                or longer.match[:n] != rule.match
            ):
                continue
            for form in _forms(longer):
                request = shlex.join(form)
                served = decide(request, profile, flags_present=flags)
                if (
                    not served.allowed
                    or served.rule is None
                    or served.rule.match != longer.match
                ):
                    continue
                alone = replace(
                    profile, rules=(_lacking_made_optional(rule, form),), warnings=()
                )
                before = replace(
                    profile, rules=(_lacking_made_optional(original, form),), warnings=()
                )
                now = decide(request, alone, flags_present=flags)
                if now.allowed or not decide(request, before, flags_present=flags).allowed:
                    continue  # the narrow lets it through, or the rule never took it
                around.append((request, longer, now.reason))
                break
        if not around:
            continue
        request, longer, why = around[0]
        others = [" ".join(r.match) for _, r, _ in around[1:_LONGER_NAMED_AT_MOST]]
        more = len(around) - _LONGER_NAMED_AT_MOST
        found.append(
            Finding(
                profile_name,
                " ".join(rule.match),
                "narrow-still-allowed",
                f"the narrowed rule would refuse {request!r} ({why}), which it took before "
                f"the [[narrow]], but the longer rule {' '.join(longer.match)!r} (class "
                f"{longer.klass!r}) serves it"
                + (f"; so do {', '.join(map(repr, others))}" if others else "")
                + (f" and {more} more" if more > 0 else "")
                + ": a narrow narrows one rule, not a request; narrow or drop "
                + ("those rules too" if len(around) > 1 else "that rule too"),
            )
        )
    return found


def _reason(e: BaseException) -> str:
    """An exception as a reader wants it: the message, named by type when it is not a ValueError.

    >>> _reason(ValueError("bad")), _reason(KeyError("names"))
    ('bad', "KeyError: 'names'")
    """
    return str(e) if isinstance(e, ValueError) else f"{type(e).__name__}: {e}"


def _narrow_findings(profile: str, narrows) -> list[Finding]:
    """One informational finding per ``[[narrow]]``: which rule it narrows, and what."""
    found = []
    for n in narrows if isinstance(narrows, list) else ():
        if not isinstance(n, dict):
            continue
        flags = n.get("value_flags", [])
        what = (["positional_pattern"] if "positional_pattern" in n else []) + [
            f"{'/'.join(map(str, names if isinstance(names, list) else [names]))} pattern"
            for v in (flags if isinstance(flags, list) else [])
            if isinstance(v, dict)
            for names in [v.get("names", [])]
        ]
        found.append(
            Finding(
                profile,
                str(n.get("tool", "?")),
                "narrows",
                "narrows the rule it extends ("
                + (", ".join(what) or "nothing")
                + "): a value must still fit the original pattern too",
            )
        )
    return found
