"""``hatchway check-profile``: a private profile that redefines a bundled rule, or restates one without its class (addaix/hatchway#14)."""

import sys
from importlib import metadata

import pytest

from hatchway import config, load_profile
from hatchway.__main__ import main
from hatchway.check import check_profile
from hatchway.config import PROFILES_ENTRY_POINT_GROUP
from hatchway.policy import decide

BUNDLED = """
name = "claude-ai"
[classes.write]
[[rule]]
tool = "read_issue"
match = ["gh", "issue", "view"]
argv = ["gh", "issue", "view", "--json", "title,body"]
class = "read"
positional_pattern = '^[0-9]+$'
[[rule]]
tool = "close_issue"
match = ["gh", "issue", "close"]
argv = ["gh", "issue", "close"]
class = "write"
positional_pattern = '^[0-9]+$'
"""


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A contributed ``claude-ai`` profile (the reference) and an empty config folder for private ones."""
    pkg = tmp_path / "site" / "fakeprod"
    (pkg / "profiles").mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "profiles" / "claude-ai.toml").write_text(BUNDLED)
    monkeypatch.syspath_prepend(str(tmp_path / "site"))
    eps = [
        metadata.EntryPoint(
            name="fakeprod", value="fakeprod.profiles", group=PROFILES_ENTRY_POINT_GROUP
        )
    ]
    real = metadata.entry_points
    monkeypatch.setattr(
        config.metadata,
        "entry_points",
        lambda **kw: eps if kw.get("group") == PROFILES_ENTRY_POINT_GROUP else real(**kw),
    )
    config.contributed_profile_dirs.cache_clear()
    cdir = tmp_path / "config"
    (cdir / "profiles").mkdir(parents=True)
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(cdir))
    yield config.Settings(config_dir=cdir, data_dir=tmp_path / "data"), cdir / "profiles"
    config.contributed_profile_dirs.cache_clear()
    sys.modules.pop("fakeprod", None)


def _private(folder, body, name="mine"):
    (folder / f"{name}.toml").write_text(body)
    return name


def test_a_bundled_profile_has_nothing_to_shadow(world):
    settings, _ = world
    assert check_profile("claude-ai", settings=settings) == []
    assert check_profile("chantey", settings=settings) == []


def test_a_profile_that_only_extends_is_clean(world):
    settings, folder = world
    _private(
        folder,
        'extends = "claude-ai"\n[[rule]]\ntool = "mine"\nmatch = ["mine"]\nargv = ["true"]\n',
    )
    assert check_profile("mine", settings=settings) == []


def test_a_redefined_rule_with_an_old_argv_is_reported_with_what_differs(world):
    settings, folder = world
    _private(
        folder,
        'extends = "claude-ai"\n[[rule]]\ntool = "read_issue"\nmatch = ["gh", "issue", "view"]\n'
        'argv = ["gh", "issue", "view", "--comments"]\nclass = "read"\n',
    )
    [finding] = check_profile("mine", settings=settings)
    assert (finding.kind, finding.rule) == ("shadows", "read_issue")
    assert "argv" in finding.message and "later fix" in finding.message
    assert "only patterns differ" not in finding.message


def test_a_rule_that_only_changes_a_pattern_is_still_a_copy_but_says_so(world):
    settings, folder = world
    _private(
        folder,
        'extends = "claude-ai"\n[[rule]]\ntool = "read_issue"\nmatch = ["gh", "issue", "view"]\n'
        'argv = ["gh", "issue", "view", "--json", "title,body"]\nclass = "read"\n'
        "positional_pattern = '^12$'\n",
    )
    [finding] = check_profile("mine", settings=settings)
    assert (
        "positional_pattern (pattern)" in finding.message
        and "only patterns differ" in finding.message
        and "[[narrow]]" in finding.message
    )


def test_the_wording_never_calls_a_restated_pattern_a_narrowing(world):
    """``.*`` admits more than the bundled pattern. No regular expressions are compared, so this
    pins the wording only: the finding must not reassure the reader."""
    settings, folder = world
    _private(
        folder,
        'extends = "claude-ai"\n[[rule]]\ntool = "read_issue"\nmatch = ["gh", "issue", "view"]\n'
        'argv = ["gh", "issue", "view", "--json", "title,body"]\nclass = "read"\n'
        "positional_pattern = '.*'\n",
    )
    [finding] = check_profile("mine", settings=settings)
    assert "narrowing" not in finding.message and "can widen" in finding.message


def test_a_restated_rule_without_its_class_falls_back_to_read_and_is_reported(world):
    settings, folder = world
    _private(
        folder,
        'extends = "claude-ai"\n[[rule]]\ntool = "close_issue"\nmatch = ["gh", "issue", "close"]\nargv = ["gh", "issue", "close"]\n',
    )
    kinds = {f.kind: f for f in check_profile("mine", settings=settings)}
    assert set(kinds) == {"shadows", "drops-class"}
    assert (
        "`write`" in kinds["drops-class"].message
        and "falls back to `read`" in kinds["drops-class"].message
    )


def test_a_profile_that_does_not_extend_and_copies_by_hand_is_reported_too(world):
    settings, folder = world
    _private(folder, BUNDLED.replace('name = "claude-ai"', 'name = "mine"'))
    found = check_profile("mine", settings=settings)
    assert {f.rule for f in found} == {"read_issue", "close_issue"}
    assert all("identical copy" in f.message for f in found if f.kind == "shadows")


def test_loading_with_check_fills_the_warnings_and_without_it_does_not(world):
    settings, folder = world
    _private(
        folder,
        'extends = "claude-ai"\n[[rule]]\ntool = "close_issue"\nmatch = ["gh", "issue", "close"]\nargv = ["gh", "issue", "close"]\n',
    )
    assert load_profile("mine", settings=settings).warnings == ()
    warned = load_profile("mine", settings=settings, check=True).warnings
    assert len(warned) == 2 and all(w.startswith("mine: close_issue: ") for w in warned)


def test_the_command_prints_the_findings_and_strict_makes_them_an_exit_status(world, capsys):
    _, folder = world
    _private(
        folder,
        'extends = "claude-ai"\n[[rule]]\ntool = "close_issue"\nmatch = ["gh", "issue", "close"]\nargv = ["gh", "issue", "close"]\n',
    )
    assert main(["check-profile", "mine"]) == 0
    assert "drops-class" in capsys.readouterr().out
    assert main(["check-profile", "mine", "--strict"]) == 1
    assert main(["check-profile", "claude-ai", "--strict"]) == 0
    assert "no findings" in capsys.readouterr().out


def test_each_narrow_table_is_an_informational_finding(tmp_path, monkeypatch):
    # a base whose rules take what the narrows narrow, so the profile loads
    base = BUNDLED.replace(
        "positional_pattern = '^[0-9]+$'\n",
        "positional_pattern = '^[0-9]+$'\nmax_positional = 1\n",
    )
    base = base.replace(
        'argv = ["gh", "issue", "close"]\n',
        # inline: a `[[rule.value_flags]]` header here would take the rule's later keys
        # (its class) into the value flag, which is refused as an unknown key (#121)
        'argv = ["gh", "issue", "close"]\nvalue_flags = [{ names = ["--x"], pattern = "[a-z]+" }]\n',
    )
    (tmp_path / "base.toml").write_text(base)
    own = tmp_path / "mine.toml"
    own.write_text(
        f'extends = "{tmp_path / "base.toml"}"\n'
        '[[narrow]]\ntool = "read_issue"\npositional_pattern = "1[0-9]"\n'
        '[[narrow]]\ntool = "close_issue"\n[[narrow.value_flags]]\nnames = ["--x"]\npattern = "a"\n'
    )
    found = [f for f in check_profile(str(own)) if f.kind == "narrows"]
    assert [f.rule for f in found] == ["read_issue", "close_issue"]
    assert "positional_pattern" in found[0].message and all(f.informational for f in found)
    assert (
        main(["check-profile", str(own), "--strict"]) == 0
    )  # informational: never fails --strict


def test_a_rule_repeating_a_flag_name_is_reported(world):
    settings, folder = world
    _private(
        folder,
        '[[rule]]\ntool = "dup"\nmatch = ["dup"]\nargv = ["true"]\nflags = ["--both"]\n'
        '[[rule.value_flags]]\nnames = ["--both"]\n',
    )
    [finding] = check_profile("mine", settings=settings)
    assert (finding.kind, finding.rule) == ("duplicate-name", "dup")
    assert "'--both'" in finding.message and not finding.informational


def test_a_duplicate_name_in_a_rule_that_shadows_a_bundled_one_is_reported_not_a_crash(world):
    settings, folder = world
    _private(
        folder,
        'extends = "claude-ai"\n[[rule]]\ntool = "read_issue"\nmatch = ["gh", "issue", "view"]\n'
        'argv = ["gh", "issue", "view"]\nflags = ["--x"]\n[[rule.value_flags]]\nnames = ["--x"]\n',
    )
    [finding] = check_profile("mine", settings=settings)
    assert (finding.kind, finding.rule) == ("duplicate-name", "read_issue")


def test_a_copy_that_drops_a_reject_is_a_hard_difference():
    """A value flag's ``reject`` refuses some values; a copy without it lets them through,
    so it is never "only patterns differ"."""
    from hatchway.check import _differences
    from hatchway.policy import Rule

    flag = {"names": ["--text"], "free": True}
    base = {"match": ["note"], "argv": ["note"], "value_flags": [flag]}
    guarded = {
        **base,
        "value_flags": [
            {**flag, "reject": [{"pattern": "(?i)secret", "reason": "no secrets"}]}
        ],
    }
    assert _differences(Rule.from_dict(base), Rule.from_dict(guarded)) == ["value_flags"]


def test_an_identical_copy_never_says_only_patterns_differ(world):
    settings, folder = world
    _private(folder, BUNDLED.replace('name = "claude-ai"', 'name = "mine"'))
    for f in check_profile("mine", settings=settings):
        assert "only patterns differ" not in f.message


def test_two_rules_with_one_match_are_reported_as_the_load_refuses_them(world):
    settings, folder = world
    _private(
        folder,
        'extends = "claude-ai"\n'
        '[[rule]]\ntool = "a"\nmatch = ["zz", "x"]\nargv = ["true"]\n'
        '[[rule]]\ntool = "b"\nmatch = ["zz", "x"]\nargv = ["false"]\n',
    )
    found = [
        f for f in check_profile("mine", settings=settings) if f.kind == "duplicate-match"
    ]
    assert [f.rule for f in found] == ["zz x"] and "refused" in found[0].message
    with pytest.raises(ValueError, match="more than one rule has the match"):
        load_profile("mine", settings=settings)


def test_a_rule_the_load_refuses_for_another_reason_is_reported_not_raised(world):
    settings, folder = world
    _private(folder, '[[rule]]\ntool = "all"\nmatch = []\nargv = ["true"]\n')
    [finding] = check_profile("mine", settings=settings)
    assert finding.kind == "invalid" and "non-empty" in finding.message


@pytest.mark.parametrize("match", ['[["x"]]', "[1]", '[""]'])
def test_a_match_that_is_not_words_is_reported_and_fails_the_check(world, match):
    """Reported as ``invalid`` (never a traceback), and never counted as a repeated match."""
    settings, folder = world
    _private(
        folder,
        f'[[rule]]\nmatch = {match}\nargv = ["true"]\n[[rule]]\nmatch = {match}\nargv = ["true"]\n',
    )
    found = check_profile("mine", settings=settings)
    assert {f.kind for f in found} == {"invalid"}
    assert main(["check-profile", "mine"]) == 1  # the gate would refuse it: not a pass


def test_check_profile_fails_without_strict_on_a_profile_that_does_not_load(world):
    _, folder = world
    _private(
        folder,
        '[[rule]]\nmatch = ["zz"]\nargv = ["true"]\n[[rule]]\nmatch = ["zz"]\nargv = ["true"]\n',
    )
    assert main(["check-profile", "mine"]) == 1


# --- #93: every load refusal is a finding, never "no findings" or a traceback ----------


@pytest.mark.parametrize(
    "body, says",
    [
        # a class with no table: refused above the single rule
        ('[[rule]]\nmatch = ["zz"]\nargv = ["true"]\nclass = "wx"\n', "wx"),
        # a narrow naming a tool the base does not have
        (
            'extends = "claude-ai"\n[[narrow]]\ntool = "nope"\npositional_pattern = "^1$"\n',
            "nope",
        ),
    ],
)
def test_a_profile_refused_above_the_rule_is_reported_and_fails(world, body, says):
    settings, folder = world
    _private(folder, body)
    with pytest.raises(ValueError):
        load_profile("mine", settings=settings)
    found = [f for f in check_profile("mine", settings=settings) if f.kind == "invalid"]
    assert [f.rule for f in found] == ["(profile)"] and says in found[0].message
    assert main(["check-profile", "mine"]) == 1


@pytest.mark.parametrize(
    "extra",
    [
        "max_positional = [1]\n",
        "value_flags = [1]\n",
        "reply = 1\n",
        '[[rule.value_flags]]\npattern = "a"\n',  # no `names`
    ],
)
def test_a_rule_of_the_wrong_shape_is_invalid_not_a_traceback(world, extra):
    settings, folder = world
    _private(folder, f'[[rule]]\ntool = "t"\nmatch = ["zz"]\nargv = ["true"]\n{extra}')
    found = check_profile("mine", settings=settings)
    assert found and all(f.kind == "invalid" for f in found)
    assert main(["check-profile", "mine"]) == 1


@pytest.mark.parametrize("body", ["rule = [1]\n", '[rule]\nmatch = ["zz"]\nargv = ["true"]\n'])
def test_rules_that_are_not_tables_are_invalid_not_a_crash(world, body):
    settings, folder = world
    _private(folder, body)
    found = check_profile("mine", settings=settings)
    assert found and found[0].kind == "invalid"
    assert main(["check-profile", "mine"]) == 1


def test_a_match_that_is_not_words_under_extends_says_why(world):
    settings, folder = world
    _private(folder, 'extends = "claude-ai"\n[[rule]]\nmatch = [["x"]]\nargv = ["true"]\n')
    with pytest.raises(ValueError, match="non-empty list of words"):
        load_profile("mine", settings=settings)


def test_a_contributed_profile_is_still_checked_for_what_refuses_it(world, tmp_path):
    settings, _ = world
    bad = tmp_path / "site" / "fakeprod" / "profiles" / "claude-ai.toml"
    bad.write_text(
        BUNDLED + '[[rule]]\ntool = "again"\nmatch = ["gh", "issue", "view"]\nargv = ["x"]\n'
    )
    found = check_profile("claude-ai", settings=settings)
    assert [f.kind for f in found] == ["duplicate-match"]


@pytest.mark.parametrize("match", ["5", "true", '"zz"'])
def test_a_scalar_match_is_invalid_not_a_traceback(world, match):
    settings, folder = world
    _private(folder, f'[[rule]]\nmatch = {match}\nargv = ["true"]\n')
    found = check_profile("mine", settings=settings)
    assert found and all(f.kind == "invalid" for f in found)


def test_a_profile_that_is_not_toml_is_invalid_not_a_traceback(world):
    settings, folder = world
    _private(folder, "[[rule]\n")
    [finding] = check_profile("mine", settings=settings)
    assert (finding.kind, finding.rule) == (
        "invalid",
        "(profile)",
    ) and "TOML" in finding.message
    assert main(["check-profile", "mine"]) == 1


def test_a_rule_table_under_extends_says_to_write_an_array(world):
    settings, folder = world
    _private(folder, 'extends = "claude-ai"\n[rule]\nmatch = ["zz"]\nargv = ["true"]\n')
    with pytest.raises(ValueError, match=r"write \[\[rule\]\]"):
        load_profile("mine", settings=settings)


@pytest.mark.parametrize(
    "body",
    [
        '[[rule]]\nmatch = ["zz"]\nargv = ["true"]\npositional_also = ["("]\n',
        (
            '[[rule]]\nmatch = ["zz"]\nargv = ["true"]\n[[rule.value_flags]]\nnames = ["--x"]\n'
            '[[rule.value_flags.reject]]\npattern = "("\nreason = "r"\n'
        ),
        'extends = "claude-ai"\n[[narrow]]\ntool = "read_issue"\nvalue_flags = 1\n',
        'extends = "claude-ai"\n[[narrow]]\ntool = "read_issue"\n[[narrow.value_flags]]\nnames = 1\npattern = "x"\n',
        'extends = "claude-ai"\n[[narrow]]\ntool = "read_issue"\n[[narrow.value_flags]]\nnames = [1]\npattern = "x"\n',
    ],
)
def test_a_bad_pattern_or_narrow_shape_is_a_finding_not_a_traceback(world, body):
    settings, folder = world
    _private(folder, body)
    found = check_profile("mine", settings=settings)
    assert any(f.kind == "invalid" for f in found)
    assert main(["check-profile", "mine"]) == 1


def test_a_profile_that_cannot_be_read_is_invalid_not_a_traceback(world):
    settings, folder = world
    (folder / "mine.toml").write_bytes(b"\xff\xfe\x00")
    [finding] = check_profile("mine", settings=settings)
    assert (finding.kind, finding.rule) == ("invalid", "(profile)")
    (folder / "dir.toml").mkdir()
    [finding] = check_profile(str(folder / "dir.toml"), settings=settings)
    assert finding.kind == "invalid" and "cannot be opened" in finding.message


def test_a_contributed_profile_only_the_load_refuses_is_reported(world, tmp_path):
    """Its rules each pass, but a class has no table: only the real load says so."""
    settings, _ = world
    bad = tmp_path / "site" / "fakeprod" / "profiles" / "claude-ai.toml"
    bad.write_text(
        BUNDLED + '[[rule]]\ntool = "x"\nmatch = ["zz"]\nargv = ["x"]\nclass = "nope"\n'
    )
    [finding] = check_profile("claude-ai", settings=settings)
    assert (finding.kind, finding.rule) == (
        "invalid",
        "(profile)",
    ) and "nope" in finding.message


def test_a_broken_contributed_profile_does_not_break_checking_another(world, tmp_path):
    settings, folder = world
    profiles = tmp_path / "site" / "fakeprod" / "profiles"
    (profiles / "broken.toml").write_text('[rule]\nmatch = ["zz"]\nargv = ["x"]\n')
    (profiles / "worse.toml").write_text(
        '[[rule]]\nmatch = ["yy"]\nargv = ["x"]\nvalue_flags = 5\n'
    )
    (profiles / "binary.toml").write_bytes(b"\xff\xfe")
    _private(folder, '[[rule]]\ntool = "t"\nmatch = ["zz"]\nargv = ["true"]\n')
    assert check_profile("mine", settings=settings) == []
    assert load_profile("mine", settings=settings, check=True).warnings == ()


@pytest.mark.parametrize("rule", ["{}", '""'])
def test_a_rule_that_is_not_an_array_is_refused_by_the_load_too(world, rule):
    settings, folder = world
    _private(folder, f"rule = {rule}\n")
    with pytest.raises(ValueError, match=r"\[\[rule\]\]"):
        load_profile("mine", settings=settings)
    assert main(["check-profile", "mine"]) == 1


_DEEP = 5000  # tomllib recurses once per nesting level: far past the interpreter's limit


def test_a_profile_nested_thousands_deep_is_a_finding_not_a_traceback(world, capsys):
    settings, folder = world
    name = _private(folder, "a = " + "[" * _DEEP + "]" * _DEEP + "\n", name="deep")
    found = check_profile(name, settings=settings)
    assert [f.kind for f in found] == ["invalid"] and "nested too deeply" in found[0].message
    from hatchway.__main__ import main

    assert main(["check-profile", name]) == 1
    assert "nested too deeply" in capsys.readouterr().out


def test_a_profile_nested_thousands_deep_is_refused_at_load_in_one_line(world):
    settings, folder = world
    name = _private(folder, "a = " + "[" * _DEEP + "]" * _DEEP + "\n", name="deep")
    with pytest.raises(config.ProfileError, match="nested too deeply") as e:
        config.load_profile(name, settings=settings)
    assert "deep.toml" in str(e.value) and "\n" not in str(e.value)


def test_a_base_nested_thousands_deep_is_refused_naming_the_base(world):
    settings, folder = world
    _private(folder, "a = " + "[" * _DEEP + "]" * _DEEP + "\n", name="deep")
    name = _private(folder, 'extends = "deep"\n', name="child")
    with pytest.raises(config.ProfileError, match="nested too deeply") as e:
        config.load_profile(name, settings=settings)
    assert str(e.value).startswith(str(folder / "deep.toml"))


def _narrowed(tmp_path, sibling, *, narrowed='positional_pattern = "safe"\n'):
    (tmp_path / "base.toml").write_text(
        'name = "base"\n[[rule]]\ntool = "remove"\nmatch = ["thing", "remove"]\n'
        'argv = ["true"]\nmax_positional = 1\npositional_pattern = "[^/]+"\n'
    )
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\n'
        '[[narrow]]\ntool = "remove"\n' + narrowed + sibling
    )
    return str(tmp_path / "mine.toml")


@pytest.mark.parametrize(
    ("narrowed", "longer", "word"),
    [
        ('positional_pattern = "safe"\n', '["thing", "remove", "danger"]', "danger"),
        # #168 review: a word no fixed probe holds
        ('positional_pattern = "main"\n', '["thing", "remove", "release"]', "release"),
    ],
)
def test_check_profile_says_when_a_longer_rule_gets_around_a_narrow(
    tmp_path, narrowed, longer, word
):
    """#159: ``[[narrow]]`` refuses ``thing remove danger``; a rule whose match is that very
    request (a longer match decides first) still serves it."""
    sibling = f'[[rule]]\ntool = "that_one"\nmatch = {longer}\nargv = ["true"]\n'
    path = _narrowed(tmp_path, sibling, narrowed=narrowed)
    assert decide(f"thing remove {word}", load_profile(path)).allowed
    (finding,) = [f for f in check_profile(path) if f.kind == "narrow-still-allowed"]
    assert f"would refuse 'thing remove {word}'" in finding.message
    assert finding.rule == "thing remove" and not finding.informational


def test_a_longer_rule_the_narrowed_rule_never_took_is_not_reported(tmp_path):
    """``a/b`` never fit the rule's own pattern: the narrow is not what refuses it."""
    sibling = (
        '[[rule]]\ntool = "that_one"\nmatch = ["thing", "remove", "a/b"]\nargv = ["true"]\n'
    )
    path = _narrowed(tmp_path, sibling)
    assert not [f for f in check_profile(path) if f.kind == "narrow-still-allowed"]


@pytest.mark.parametrize(
    "sibling",
    ["", '[[rule]]\ntool = "any"\nmatch = ["thing"]\nargv = ["true"]\nmax_positional = 2\n'],
)
def test_check_profile_is_quiet_when_nothing_gets_around_a_narrow(tmp_path, sibling):
    """A shorter sibling never sees ``thing remove ...``: the longest match decides."""
    path = _narrowed(tmp_path, sibling)
    assert not decide("thing remove danger", load_profile(path)).allowed
    assert not [f for f in check_profile(path) if f.kind == "narrow-still-allowed"]


def _git_checkout(tmp_path, longer):
    (tmp_path / "base.toml").write_text(
        'name = "base"\n[[rule]]\ntool = "co"\nmatch = ["git", "checkout"]\nargv = ["true"]\n'
        'flags = ["--all", "--force"]\nmax_positional = 2\npositional_pattern = "[-a-z]+"\n'
        'value_flags = [{names = ["--state"], pattern = "[a-z]+"}]\n'
    )
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\n'
        '[[narrow]]\ntool = "co"\npositional_pattern = "main"\n'
        'value_flags = [{names = ["--state"], pattern = "open"}]\n'
        f'[[rule]]\ntool = "that_one"\nmatch = {longer}\nargv = ["true"]\n'
    )
    return str(tmp_path / "mine.toml")


@pytest.mark.parametrize(
    ("longer", "found"),
    [
        ('["git", "checkout", "--all"]', False),  # a flag the rule takes: no narrow refuses it
        ('["git", "checkout", "--state", "closed"]', True),
        ('["git", "checkout", "--state=closed"]', True),
        ('["git", "checkout", "--force", "release"]', True),
        ('["git", "checkout", "main", "release"]', True),
    ],
)
def test_a_longer_rule_is_read_as_the_gate_reads_it(tmp_path, longer, found):
    """#168 review: words were read by hand, so a flag passed for a positional (a false
    finding) and a narrowed value flag, ``--x=v`` or a later word went unchecked."""
    path = _git_checkout(tmp_path, longer)
    kinds = [f.kind for f in check_profile(path)]
    assert ("narrow-still-allowed" in kinds) is found, (longer, kinds)


def _own_also(tmp_path, body):
    """A rule written with its own ``positional_also``, a longer rule under it, and ``body``."""
    (tmp_path / "base.toml").write_text(
        'name = "base"\n[[rule]]\ntool = "co"\nmatch = ["git", "checkout"]\nargv = ["true"]\n'
        'max_positional = 1\npositional_pattern = "[a-z0-9]+"\npositional_also = ["[a-z]+"]\n'
        '[[rule]]\ntool = "that_one"\nmatch = ["git", "checkout", "x1"]\nargv = ["true"]\n'
    )
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\n{body}'
    )
    return str(tmp_path / "mine.toml")


@pytest.mark.parametrize(
    "body", ["", '[[narrow]]\ntool = "co"\npositional_pattern = "[a-z0-9]+"\n']
)
def test_a_rules_own_also_patterns_are_not_taken_for_a_narrow(tmp_path, body):
    """#170: with no [[narrow]], or one that refuses nothing more, the rule's own
    ``positional_also`` was dropped too, and ``x1`` reported as taken away by a narrow."""
    path = _own_also(tmp_path, body)
    assert not [f for f in check_profile(path) if f.kind == "narrow-still-allowed"]


def test_a_narrow_on_a_rule_with_its_own_also_is_judged_against_it(tmp_path):
    """The narrow takes ``abc`` away; the rule's own ``also`` already refused ``x1``."""
    path = _own_also(
        tmp_path,
        '[[narrow]]\ntool = "co"\npositional_pattern = "main"\n'
        '[[rule]]\ntool = "abc"\nmatch = ["git", "checkout", "abc"]\nargv = ["true"]\n',
    )
    (finding,) = [f for f in check_profile(path) if f.kind == "narrow-still-allowed"]
    assert "'git checkout abc'" in finding.message and "x1" not in finding.message


def test_a_narrowed_rule_that_needs_a_flag_is_asked_with_it(tmp_path):
    """#170: ``pub`` needs ``--text``; ``pub danger`` as its own rule went unreported, since
    the rule before its narrow refused ``pub danger`` for the missing flag."""
    (tmp_path / "base.toml").write_text(
        'name = "base"\n[[rule]]\ntool = "pub"\nmatch = ["pub"]\nargv = ["true"]\n'
        'max_positional = 1\nvalue_flags = [{names = ["--text"], free = true, required = true}]\n'
    )
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\n'
        '[[narrow]]\ntool = "pub"\npositional_pattern = "safe"\n'
        '[[rule]]\ntool = "loud"\nmatch = ["pub", "danger"]\nargv = ["true"]\n'
    )
    path = str(tmp_path / "mine.toml")
    (finding,) = [f for f in check_profile(path) if f.kind == "narrow-still-allowed"]
    assert "would refuse 'pub danger'" in finding.message
    assert "that rule too" in finding.message


def test_a_narrow_on_a_required_flag_is_not_blamed_for_a_value_made_up_here(tmp_path):
    """#171 review: the value made up for ``--repo`` fitted the original pattern, not the
    narrowed one, so the narrow was said to refuse a request that never carried the flag."""
    (tmp_path / "base.toml").write_text(
        'name = "base"\n[[rule]]\ntool = "create"\nmatch = ["gh", "pr", "create"]\n'
        'argv = ["true"]\nmax_positional = 1\n'
        'value_flags = [{names = ["-R", "--repo"], pattern = "[a-z]+", required = true}]\n'
    )
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\n'
        '[[narrow]]\ntool = "create"\nvalue_flags = [{names = ["--repo"], pattern = "safe"}]\n'
        '[[rule]]\ntool = "web"\nmatch = ["gh", "pr", "create", "web"]\nargv = ["true"]\n'
    )
    path = str(tmp_path / "mine.toml")
    assert not [f for f in check_profile(path) if f.kind == "narrow-still-allowed"]


def test_many_longer_rules_make_one_finding_per_narrow(tmp_path):
    """#170: one finding per longer rule (1500 for one narrow); now one, naming three."""
    longer = "".join(
        f'[[rule]]\ntool = "r{i}"\nmatch = ["thing", "remove", "w{i}"]\nargv = ["true"]\n'
        for i in range(6)
    )
    path = _narrowed(tmp_path, longer)
    (finding,) = [f for f in check_profile(path) if f.kind == "narrow-still-allowed"]
    assert "and 3 more" in finding.message and "so do 'thing remove w1'" in finding.message


@pytest.mark.parametrize("repo", ["myorg/app|myorg/lib", "myorg/[a-z]+"])
def test_a_narrowed_required_flag_no_placeholder_fits_still_lets_the_check_run(tmp_path, repo):
    """#171 review: with ``--repo`` narrowed to a list, no value could be made for it, the
    request was skipped, and ``gh pr create danger`` got around the positional narrow
    unreported."""
    (tmp_path / "base.toml").write_text(
        'name = "base"\n[[rule]]\ntool = "create"\nmatch = ["gh", "pr", "create"]\n'
        'argv = ["true"]\nmax_positional = 1\n'
        'value_flags = [{names = ["--repo"], pattern = "[a-z]+/[a-z]+", required = true}]\n'
    )
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\n'
        '[[narrow]]\ntool = "create"\npositional_pattern = "safe"\n'
        f'value_flags = [{{names = ["--repo"], pattern = "{repo}"}}]\n'
        '[[rule]]\ntool = "danger"\nmatch = ["gh", "pr", "create", "danger"]\nargv = ["true"]\n'
    )
    path = str(tmp_path / "mine.toml")
    (finding,) = [f for f in check_profile(path) if f.kind == "narrow-still-allowed"]
    assert "would refuse 'gh pr create danger'" in finding.message


@pytest.mark.parametrize("required", ["true", "false"])
def test_a_narrowed_rule_that_reads_stdin_is_checked_too(tmp_path, required):
    """#172: the stdin flag was still needed on both sides, so ``x danger`` went unreported."""
    (tmp_path / "base.toml").write_text(
        'name = "base"\n[[rule]]\ntool = "x"\nmatch = ["x"]\nargv = ["true"]\n'
        'max_positional = 1\nstdin = "--body"\n'
        f'value_flags = [{{names = ["--body"], free = true, required = {required}}}]\n'
    )
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\n'
        '[[narrow]]\ntool = "x"\npositional_pattern = "safe"\n'
        '[[rule]]\ntool = "loud"\nmatch = ["x", "danger"]\nargv = ["true"]\n'
    )
    path = str(tmp_path / "mine.toml")
    (finding,) = [f for f in check_profile(path) if f.kind == "narrow-still-allowed"]
    assert "would refuse 'x danger'" in finding.message
