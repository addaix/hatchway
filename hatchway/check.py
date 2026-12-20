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
from dataclasses import dataclass
from pathlib import Path

from hatchway.config import (
    BUNDLED_PROFILES,
    DFLT_PROFILE,
    Settings,
    contributed_profile_dirs,
    dropped_matches,
    load_profile,
    profile_path,
)
from hatchway.policy import (
    DuplicateFlagName,
    Profile,
    Rule,
    decide,
    is_match,
    repeated_matches,
)

#: ``rule`` fields that hold patterns: listed apart, since a restated pattern may narrow the
#: bundled rule (what a private profile is for) or widen it, which this check cannot tell.
PATTERN_FIELDS = frozenset({"positional_pattern", "positional_also"})


#: Finding kinds that report what a profile does without calling it a problem.
INFORMATIONAL = frozenset({"narrows"})
#: Finding kinds the profile is refused for when it loads: the gate would refuse every request.
REFUSED_AT_LOAD = frozenset({"duplicate-name", "duplicate-match", "invalid"})


@dataclass(frozen=True)
class Finding:
    """One thing a profile file does that its reader should know about."""

    profile: str
    rule: str
    #: "shadows", "drops-class", "drop-still-allowed", "duplicate-name", "duplicate-match",
    #: "invalid", or "narrows" (informational)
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
                path.stem, profile, dropped_matches(name_or_path, settings=settings)
            )
    return found


def _drop_still_allowed(
    profile_name: str, profile: Profile, dropped: dict[tuple[str, ...], str]
) -> list[Finding]:
    """One finding per dropped rule whose bare request another rule still allows.

    A ``drop`` removes a rule, not a request: a wider rule (``match = ["echo"]`` with a
    positional) still serves what the dropped ``echo a`` did. Asked with every gate's flag
    present, so a gated rule that allows it counts too.
    """
    flags = frozenset(
        str(c["requires_flag"]) for c in profile.classes.values() if c.get("requires_flag")
    )
    found = []
    for match, by in sorted(dropped.items()):
        request = shlex.join(match)
        d = decide(request, profile, flags_present=flags)
        if d.allowed:
            found.append(
                Finding(
                    profile_name,
                    request,
                    "drop-still-allowed",
                    f"profile {by!r} drops this rule, but the rule {' '.join(d.rule.match)!r} "
                    f"(class {d.rule.klass!r}) still allows its bare words: a drop removes a "
                    "rule, not a request; narrow or drop that rule too",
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
