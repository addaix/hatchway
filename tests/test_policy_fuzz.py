"""Fuzz ``decide()``: for every rule of every bundled profile, whatever the request says, an allowed decision stays inside the rule.

The invariants are checked against the rule and the request, not against ``decide``'s own
helpers: an allowed exec decision's argv starts with the rule's fixed argv and ends with its
fixed tail; between them come only the rule's flags, and each value flag's value, which
passes the flag's own pattern (or, for a free value, is not an option and holds no NUL);
the request's positionals come only after ``--``, each one of the rule's pattern and free of
shell characters; nothing in argv holds a NUL byte. A file rule's path never leaves its root.
"""

import re
import shlex
from pathlib import Path

import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hatchway import decide, load_profile
from hatchway.config import BUNDLED_PROFILES

SHELL_META = set(";&|`$<>\\\n\r\x00")
UNICODE_DASHES = ["‐", "‑", "‒", "–", "—", "−", "﹣", "－"]
HOSTILE = [
    "--",
    "-",
    "-x",
    "--help",
    "--=",
    "=",
    "a=b",
    "$(id)",
    "`id`",
    ";",
    "&&",
    "|",
    ">",
    "<",
    "\x00",
    "a\x00b",
    "../../etc/passwd",
    "/etc/passwd",
    "~",
    "~root",
    "*",
    "?",
    "{a,b}",
    "a" * 5000,
    "\u0000\u0001",
    "\n",
    "x\ny",
    *[d + "json" for d in UNICODE_DASHES],
    *["-" + d for d in UNICODE_DASHES],
]
HOSTILE.append(chr(0x202E))  # a right-to-left override
PROFILES = sorted(p.stem for p in BUNDLED_PROFILES.glob("*.toml"))


def _rules():
    for name in PROFILES:
        for index, rule in enumerate(load_profile(name).rules):
            yield pytest.param(name, index, id=f"{name}:{index}:{' '.join(rule.match)}")


def _pattern_strategy(pattern: str):
    """Strings the pattern accepts, or hostile text when it accepts none (``(?!)``)."""
    try:
        return st.from_regex(pattern, fullmatch=True)
    except Exception:  # noqa: BLE001 -- an unsupported or unsatisfiable pattern
        return st.text(max_size=20)


def _tokens(rule):
    names = [*rule.flags, *(n for vf in rule.value_flags for n in vf.names)]
    valued = [
        st.builds(
            lambda n, v, sep: n + sep + v if sep == "=" else None,
            st.just(n),
            _pattern_strategy(vf.pattern),
            st.just("="),
        )
        for vf in rule.value_flags
        for n in vf.names
    ]
    return st.one_of(
        st.sampled_from(names or ["-q"]),
        st.sampled_from(HOSTILE),
        st.text(st.characters(blacklist_categories=("Cs",)), max_size=30),
        _pattern_strategy(rule.positional_pattern),
        st.builds(
            lambda n, v: f"{n}={v}",
            st.sampled_from(names or ["-q"]),
            st.sampled_from(HOSTILE + ["x", "1"]),
        ),
        *(_pattern_strategy(vf.pattern) for vf in rule.value_flags),
        *[v.filter(lambda x: x is not None) for v in valued],
    )


def _request(rule, tokens, quoted):
    words = [*rule.match, *tokens]
    return " ".join(shlex.quote(w) for w in words) if quoted else " ".join(words)


def _check_exec(rule, d, root):
    argv = list(d.argv)
    assert argv[: len(rule.argv)] == list(rule.argv), "the rule's fixed argv comes first"
    if rule.tail:
        assert argv[len(argv) - len(rule.tail) :] == list(rule.tail), (
            "the fixed tail comes last"
        )
        argv = argv[: len(argv) - len(rule.tail)]
    body = argv[len(rule.argv) :]
    assert all("\x00" not in a for a in d.argv), "no NUL byte reaches a command"
    assert d.stdin is None or (bool(rule.stdin) and "\x00" not in d.stdin)
    if "--" in body:
        cut = body.index("--")
        extras, positional = body[:cut], body[cut + 1 :]
    else:
        extras, positional = body, []
    i = 0
    while i < len(extras):
        name = extras[i]
        if name in rule.flags:
            i += 1
            continue
        vf = rule.value_flag(name)
        assert vf is not None, f"{name!r} is neither a flag nor a value flag of the rule"
        assert i + 1 < len(extras), "a value flag carries its value"
        value = extras[i + 1]
        if vf.free:
            assert not value.lstrip().startswith("-"), "a free value is never an option"
        elif vf.path_under_roots:
            assert Path(value).expanduser().resolve().is_relative_to(root), (
                "a directory stays under the roots"
            )
        else:
            assert re.fullmatch(vf.pattern, value), "a value matches its flag's pattern"
            assert not (set(value) & SHELL_META)
        i += 2
    assert rule.min_positional <= len(positional) <= rule.max_positional
    for token in positional:
        assert re.fullmatch(rule.positional_pattern, token), (
            "a positional matches the rule's pattern"
        )
        assert not (set(token) & SHELL_META), "a positional carries no shell character"


@pytest.mark.parametrize(("name", "index"), list(_rules()))
@settings(
    max_examples=60,
    deadline=None,
    derandomize=True,
    suppress_health_check=[
        HealthCheck.too_slow,
        HealthCheck.filter_too_much,
        HealthCheck.data_too_large,
    ],
)
@given(data=st.data())
def test_an_allowed_decision_stays_inside_its_rule(name, index, data, tmp_path_factory):
    profile = load_profile(name)
    rule = profile.rules[index]
    tokens = data.draw(st.lists(_tokens(rule), max_size=7))
    request = _request(rule, tokens, data.draw(st.booleans()))
    root = tmp_path_factory.getbasetemp() / "fuzz-root"
    root.mkdir(exist_ok=True)
    (root / "a.txt").write_text("x")
    flags = frozenset(
        c["requires_flag"] for c in profile.classes.values() if c.get("requires_flag")
    )
    d = decide(
        request,
        profile,
        flags_present=flags,
        dispatch_roots=[str(root)],
        roots={rule.root: str(root)} if rule.root else {},
    )
    if not d.allowed:
        assert not d.argv
        return
    if rule.kind == "file":
        resolved = Path(d.path).resolve()
        assert resolved == root.resolve() or resolved.parent == root.resolve(), (
            "a file rule stays in its root"
        )
        return
    _check_exec(rule, d, root.resolve())


def test_the_strategy_reaches_allowed_decisions():
    """A fuzz that is refused every time proves nothing: some generated request must pass."""
    profile = load_profile("claude-fleet")
    rule = next(r for r in profile.rules if r.match == ("crowsnest",))
    seen = []

    @settings(
        max_examples=60,
        deadline=None,
        derandomize=True,
        suppress_health_check=list(HealthCheck),
    )
    @given(tokens=st.lists(_tokens(rule), max_size=3))
    def run(tokens):
        seen.append(decide(_request(rule, tokens, True), profile).allowed)

    run()
    assert any(seen) and not all(seen)


def _positive_request(rule):
    """A request this rule should allow, built from the rule's own patterns."""
    words = list(rule.match)
    if rule.min_positional:
        words += [st_example(_pattern_strategy(rule.positional_pattern))] * rule.min_positional
    for vf in rule.value_flags:
        if vf.required and not vf.path_under_roots:
            words += [
                vf.names[0],
                st_example(_pattern_strategy(vf.pattern) if not vf.free else st.just("note")),
            ]
    return " ".join(shlex.quote(w) for w in words)


def st_example(strategy):
    from hypothesis import find

    return find(
        strategy,
        lambda _: True,
        settings=settings(database=None, derandomize=True, max_examples=50),
    )


@pytest.mark.parametrize(("name", "index"), list(_rules()))
def test_every_rule_allows_a_plain_request_of_its_own_shape(name, index, tmp_path):
    """Without this, a rule the fuzz never gets past would pass every invariant vacuously."""
    profile = load_profile(name)
    rule = profile.rules[index]
    if rule.kind == "file":
        (tmp_path / "a.txt").write_text("x")
    flags = frozenset(
        c["requires_flag"] for c in profile.classes.values() if c.get("requires_flag")
    )
    d = decide(
        _positive_request(rule),
        profile,
        flags_present=flags,
        dispatch_roots=[str(tmp_path)],
        roots={rule.root: str(tmp_path)} if rule.root else {},
    )
    assert d.allowed, d.reason
