"""``drop``: a profile takes tools away from the one it extends, and a name that drops nothing is refused.

A misspelled ``drop`` name used to load, drop nothing, and leave served the tool it was
written to take away: access wider than written, with no word from the load or the check.
"""

import pytest

from hatchway import decide, load_profile
from hatchway.check import check_profile
from hatchway.config import ProfileError

BASE = """\
name = "base"
[[rule]]
tool = "remove_all"
match = ["thing", "remove"]
argv = ["true"]
[[rule]]
tool = "read_thing"
match = ["thing", "read"]
argv = ["true"]
[[rule]]
match = ["thing", "list"]
argv = ["true"]
"""


def _mine(tmp_path, body):
    (tmp_path / "base.toml").write_text(BASE)
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\n{body}'
    )
    return str(tmp_path / "mine.toml")


def _ok(profile, request):
    return decide(request, profile).allowed


def test_a_dropped_tool_is_no_longer_served(tmp_path):
    p = load_profile(_mine(tmp_path, 'drop = ["remove_all"]\n'))
    assert not _ok(p, "thing remove")
    assert _ok(p, "thing read")


def test_a_rule_without_a_tool_key_is_dropped_by_the_name_it_is_served_under(tmp_path):
    """The MCP server shows ``thing list`` as ``thing_list``: that name drops it."""
    p = load_profile(_mine(tmp_path, 'drop = ["thing_list"]\n'))
    assert not _ok(p, "thing list")
    assert _ok(p, "thing remove")


def test_a_misspelled_drop_is_refused_naming_it_and_the_near_name(tmp_path):
    """Abuse: ``remove_al`` for ``remove_all`` must not load with ``remove_all`` still served."""
    path = _mine(tmp_path, 'drop = ["remove_al"]\n')
    with pytest.raises(ProfileError, match=r"'remove_al'.*did you mean 'remove_all'") as e:
        load_profile(path)
    assert "mine.toml" in str(e.value)
    found = check_profile(path)
    assert any(f.kind == "invalid" and "remove_al" in f.message for f in found)


def test_one_good_and_one_misspelled_drop_is_still_refused(tmp_path):
    with pytest.raises(ProfileError, match="'remove_al'"):
        load_profile(_mine(tmp_path, 'drop = ["read_thing", "remove_al"]\n'))


def test_dropping_a_tool_only_this_profile_defines_is_refused(tmp_path):
    """``drop`` takes from the base: naming one of the profile's own tools drops nothing."""
    body = 'drop = ["mine_only"]\n[[rule]]\ntool = "mine_only"\nmatch = ["mine"]\nargv = ["true"]\n'
    with pytest.raises(ProfileError, match="'mine_only'"):
        load_profile(_mine(tmp_path, body))


def test_drop_without_extends_is_refused(tmp_path):
    f = tmp_path / "solo.toml"
    f.write_text(
        'name = "solo"\ndrop = ["x"]\n[[rule]]\ntool = "x"\nmatch = ["x"]\nargv = ["true"]\n'
    )
    with pytest.raises(ProfileError, match="`drop` needs `extends`"):
        load_profile(str(f))


def test_an_empty_drop_without_extends_still_loads(tmp_path):
    f = tmp_path / "solo.toml"
    f.write_text(
        'name = "solo"\ndrop = []\n[[rule]]\ntool = "x"\nmatch = ["x"]\nargv = ["true"]\n'
    )
    assert _ok(load_profile(str(f)), "x")


def test_a_drop_reaches_a_tool_of_any_base_in_a_list(tmp_path):
    (tmp_path / "a.toml").write_text(
        'name = "a"\n[[rule]]\ntool = "only_a"\nmatch = ["a"]\nargv = ["true"]\n'
    )
    (tmp_path / "b.toml").write_text(
        'name = "b"\n[[rule]]\ntool = "only_b"\nmatch = ["b"]\nargv = ["true"]\n'
    )
    bases = f'["{tmp_path / "a.toml"}", "{tmp_path / "b.toml"}"]'
    (tmp_path / "c.toml").write_text(f'extends = {bases}\nname = "c"\ndrop = ["only_b"]\n')
    p = load_profile(str(tmp_path / "c.toml"))
    assert _ok(p, "a") and not _ok(p, "b")
    (tmp_path / "d.toml").write_text(f'extends = {bases}\nname = "d"\ndrop = ["only_c"]\n')
    with pytest.raises(ProfileError, match="'only_c'"):
        load_profile(str(tmp_path / "d.toml"))


def test_a_drop_the_profile_restates_by_match_under_another_name_is_refused(tmp_path):
    """Abuse: the drop passes the name check, but the request stays served as ``zap``."""
    body = (
        'drop = ["remove_all"]\n[[rule]]\ntool = "zap"\n'
        'match = ["thing", "remove"]\nargv = ["true"]\n'
    )
    with pytest.raises(ProfileError, match="again as 'zap'"):
        load_profile(_mine(tmp_path, body))


def test_a_drop_then_a_restatement_under_the_same_name_is_a_replacement(tmp_path):
    """A machine's own rule for a base tool, written beside a drop of it (as bosun-fleet does)."""
    body = (
        'drop = ["remove_all"]\n[[rule]]\ntool = "remove_all"\n'
        'match = ["thing", "remove"]\nargv = ["false"]\nclass = "read"\n'
    )
    p = load_profile(_mine(tmp_path, body))
    (rule,) = [r for r in p.rules if r.tool == "remove_all"]
    assert rule.argv == ("false",)


def test_restating_a_rule_without_dropping_it_still_loads(tmp_path):
    body = '[[rule]]\ntool = "remove_all"\nmatch = ["thing", "remove"]\nargv = ["false"]\n'
    assert _ok(load_profile(_mine(tmp_path, body)), "thing remove")


def test_a_drop_takes_every_rule_served_under_its_name(tmp_path):
    """Two base rules served under one name (a ``tool`` key and joined words): both go."""
    (tmp_path / "base.toml").write_text(
        'name = "base"\n[[rule]]\ntool = "x"\nmatch = ["y"]\nargv = ["true"]\n'
        '[[rule]]\nmatch = ["x"]\nargv = ["true"]\n'
        '[[rule]]\nmatch = ["z"]\nargv = ["true"]\n'
    )
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\ndrop = ["x"]\n'
    )
    p = load_profile(str(tmp_path / "mine.toml"))
    assert not _ok(p, "y") and not _ok(p, "x") and _ok(p, "z")


def test_a_narrow_naming_two_rules_served_under_one_name_is_refused(tmp_path):
    (tmp_path / "base.toml").write_text(
        'name = "base"\n[[rule]]\ntool = "x"\nmatch = ["y"]\nargv = ["true"]\n'
        'max_positional = 1\npositional_pattern = "[a-z]+"\n'
        '[[rule]]\nmatch = ["x"]\nargv = ["true"]\nmax_positional = 1\npositional_pattern = "[a-z]+"\n'
    )
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\n'
        '[[narrow]]\ntool = "x"\npositional_pattern = "a"\n'
    )
    with pytest.raises(ProfileError, match="names more than one rule"):
        load_profile(str(tmp_path / "mine.toml"))


def test_a_rule_with_a_tool_key_is_not_dropped_by_its_joined_words(tmp_path):
    """``remove_all`` is served as ``remove_all``: ``thing_remove`` names nothing."""
    with pytest.raises(ProfileError, match="'thing_remove'"):
        load_profile(_mine(tmp_path, 'drop = ["thing_remove"]\n'))


def test_a_drop_whose_name_a_new_rule_takes_replaces_the_tool(tmp_path):
    """The drop takes ``thing remove`` away; the new rule serves the name for ``thing zap``."""
    body = (
        'drop = ["remove_all"]\n[[rule]]\ntool = "remove_all"\n'
        'match = ["thing", "zap"]\nargv = ["true"]\n'
    )
    p = load_profile(_mine(tmp_path, body))
    assert not _ok(p, "thing remove") and _ok(p, "thing zap")


def test_a_drop_beside_a_new_rule_of_another_name_loads(tmp_path):
    body = 'drop = ["remove_all"]\n[[rule]]\ntool = "zap"\nmatch = ["thing", "zap"]\nargv = ["true"]\n'
    p = load_profile(_mine(tmp_path, body))
    assert not _ok(p, "thing remove") and _ok(p, "thing zap")


@pytest.mark.parametrize(
    ("base", "restated", "named"),
    [
        # two base rules named x: one restated as x, the other as z
        (
            '[[rule]]\ntool = "x"\nmatch = ["thing", "a"]\nargv = ["true"]\n'
            '[[rule]]\ntool = "x"\nmatch = ["thing", "b"]\nargv = ["true"]\n',
            '[[rule]]\ntool = "x"\nmatch = ["thing", "a"]\nargv = ["true"]\n'
            '[[rule]]\ntool = "z"\nmatch = ["thing", "b"]\nargv = ["true"]\n',
            "'z'",
        ),
        # a tool-keyed base rule restated with no tool: served as its joined words
        (
            '[[rule]]\ntool = "x"\nmatch = ["thing", "a"]\nargv = ["true"]\n',
            '[[rule]]\nmatch = ["thing", "a"]\nargv = ["true"]\n',
            "'thing_a'",
        ),
    ],
)
def test_every_dropped_rule_restated_under_another_name_is_refused(
    tmp_path, base, restated, named
):
    (tmp_path / "base.toml").write_text('name = "base"\n' + base)
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\ndrop = ["x"]\n' + restated
    )
    with pytest.raises(ProfileError, match=f"again as {named}"):
        load_profile(str(tmp_path / "mine.toml"))


# A drop in a middle base, and a list of bases that still holds the rule (#129).


def _three(tmp_path, order, c_body=""):
    """``mid`` drops ``remove_all`` from ``base``; ``c`` extends both, in ``order``."""
    (tmp_path / "base.toml").write_text(BASE)
    (tmp_path / "mid.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mid"\ndrop = ["remove_all"]\n'
    )
    bases = ", ".join(f'"{tmp_path / f"{n}.toml"}"' for n in order)
    (tmp_path / "c.toml").write_text(f'extends = [{bases}]\nname = "c"\n{c_body}')
    return str(tmp_path / "c.toml")


@pytest.mark.parametrize("order", [("base", "mid"), ("mid", "base")])
def test_a_list_of_bases_cannot_bring_back_a_rule_a_middle_base_dropped(tmp_path, order):
    """Abuse: ``base`` still serves ``remove_all``; through the list it would come back."""
    path = _three(tmp_path, order)
    with pytest.raises(ProfileError, match=r"'remove_all'.*profile 'mid' drops it") as e:
        load_profile(path)
    assert "c.toml" in str(e.value)
    assert any(f.kind == "invalid" and "mid" in f.message for f in check_profile(path))


@pytest.mark.parametrize("order", [("base", "mid"), ("mid", "base")])
def test_dropping_it_again_in_the_extending_profile_loads(tmp_path, order):
    p = load_profile(_three(tmp_path, order, 'drop = ["remove_all"]\n'))
    assert not _ok(p, "thing remove") and _ok(p, "thing read")


@pytest.mark.parametrize("order", [("base", "mid"), ("mid", "base")])
def test_restating_it_in_the_extending_profile_serves_it_on_purpose(tmp_path, order):
    body = '[[rule]]\ntool = "remove_all"\nmatch = ["thing", "remove"]\nargv = ["true"]\n'
    p = load_profile(_three(tmp_path, order, body))
    assert _ok(p, "thing remove")


def test_a_drop_is_carried_through_a_profile_that_extends_the_dropping_one(tmp_path):
    """Abuse: ``mid2`` extends ``mid`` and drops nothing itself; the drop still counts."""
    _three(tmp_path, ("mid",))
    (tmp_path / "mid2.toml").write_text(
        f'extends = "{tmp_path / "mid.toml"}"\nname = "mid2"\n'
    )
    bases = f'["{tmp_path / "mid2.toml"}", "{tmp_path / "base.toml"}"]'
    (tmp_path / "top.toml").write_text(f'extends = {bases}\nname = "top"\n')
    with pytest.raises(ProfileError, match="profile 'mid' drops it"):
        load_profile(str(tmp_path / "top.toml"))


def test_the_refusal_names_each_base_by_its_file_not_its_toml_name(tmp_path):
    """#140: a base ``x.toml`` with ``name = "decoy"`` is named ``x``, as the dropping one is."""
    (tmp_path / "base.toml").write_text(BASE)
    (tmp_path / "x.toml").write_text(f'extends = "{tmp_path / "base.toml"}"\nname = "decoy"\n')
    (tmp_path / "mid.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "also-decoy"\ndrop = ["remove_all"]\n'
    )
    bases = f'["{tmp_path / "mid.toml"}", "{tmp_path / "x.toml"}"]'
    (tmp_path / "c.toml").write_text(f'extends = {bases}\nname = "c"\n')
    with pytest.raises(ProfileError) as e:
        load_profile(str(tmp_path / "c.toml"))
    assert "profile 'mid' drops it, and profile 'x'," in str(e.value)
    assert "decoy" not in str(e.value)


def test_a_base_given_by_a_dotted_name_is_named_by_it(tmp_path, monkeypatch):
    """#140: a name is not a path: ``my.base`` is the file my.base.toml, named ``my.base``."""
    from hatchway.config import Settings

    folder = tmp_path / "cfg" / "profiles"
    folder.mkdir(parents=True)
    (folder / "base.toml").write_text(BASE)
    (folder / "my.base.toml").write_text('extends = "base"\nname = "decoy"\n')
    (folder / "mid.toml").write_text('extends = "base"\nname = "mid"\ndrop = ["remove_all"]\n')
    (folder / "c.toml").write_text('extends = ["mid", "my.base"]\nname = "c"\n')
    settings = Settings(config_dir=tmp_path / "cfg", data_dir=tmp_path / "data")
    with pytest.raises(ProfileError, match="profile 'mid' drops it, and profile 'my.base',"):
        load_profile("c", settings=settings)
    # a name with a folder in it is the file sub/other.toml, named by its stem as 'mid' is
    (folder / "sub").mkdir()
    (folder / "sub" / "other.toml").write_text('extends = "base"\nname = "decoy"\n')
    (folder / "d.toml").write_text('extends = ["mid", "sub/other"]\nname = "d"\n')
    with pytest.raises(ProfileError, match="profile 'mid' drops it, and profile 'other',"):
        load_profile("d", settings=settings)


def _mid2(tmp_path, rule):
    """``mid2`` extends ``mid`` (which drops ``remove_all``) and serves its match again as ``rule``."""
    _three(tmp_path, ("mid",))
    (tmp_path / "mid2.toml").write_text(
        f'extends = "{tmp_path / "mid.toml"}"\nname = "mid2"\n' + rule
    )


def _top(tmp_path, order):
    bases = ", ".join(f'"{tmp_path / f"{n}.toml"}"' for n in order)
    (tmp_path / "top.toml").write_text(f'extends = [{bases}]\nname = "top"\n')
    return str(tmp_path / "top.toml")


ZAP = '[[rule]]\ntool = "zap"\nmatch = ["thing", "remove"]\nargv = ["echo", "restated"]\n'


def test_a_restatement_in_a_later_base_wins_as_written(tmp_path):
    """``mid2`` serves ``thing remove`` again on purpose; listed after ``base`` its form wins."""
    _mid2(tmp_path, ZAP)
    p = load_profile(_top(tmp_path, ("base", "mid2")))
    (rule,) = [r for r in p.rules if r.match == ("thing", "remove")]
    assert rule.tool == "zap" and rule.argv == ("echo", "restated")


def test_a_base_listed_later_cannot_undo_a_restatement(tmp_path):
    """Abuse: listed after ``mid2``, ``base`` would serve the original rule ``mid`` dropped."""
    _mid2(tmp_path, ZAP)
    with pytest.raises(ProfileError, match=r"'remove_all'.*profile 'mid2' changes it"):
        load_profile(_top(tmp_path, ("mid2", "base")))


@pytest.mark.parametrize("order", [("base", "mid"), ("mid", "base")])
def test_a_list_of_bases_cannot_undo_a_narrow(tmp_path, order):
    """Abuse: ``mid`` narrows ``thing remove`` to ``safe``; ``base`` listed after it would lift
    the narrow. Listed before, ``mid``'s narrowed rule is what the merge keeps."""
    (tmp_path / "base.toml").write_text(
        BASE.replace(
            'match = ["thing", "remove"]\n',
            'match = ["thing", "remove"]\nmax_positional = 1\n',
        )
    )
    (tmp_path / "mid.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mid"\n'
        '[[narrow]]\ntool = "remove_all"\npositional_pattern = "safe"\n'
    )
    path = _top(tmp_path, order)
    if order == ("base", "mid"):
        p = load_profile(path)
        assert _ok(p, "thing remove safe") and not _ok(p, "thing remove danger")
    else:
        with pytest.raises(ProfileError, match="profile 'mid' changes it"):
            load_profile(path)


def test_a_sibling_serving_the_dropped_match_under_another_name_is_refused(tmp_path):
    """Abuse: an unrelated base serves ``thing remove`` as ``nuke``; ``mid`` dropped it."""
    _three(tmp_path, ("mid",))
    (tmp_path / "other.toml").write_text(
        'name = "other"\n[[rule]]\ntool = "nuke"\nmatch = ["thing", "remove"]\nargv = ["true"]\n'
    )
    with pytest.raises(
        ProfileError, match=r"'nuke'.*profile 'mid' drops it.*drop = \[\"nuke\"\]"
    ):
        load_profile(_top(tmp_path, ("mid", "other")))


def test_bases_that_override_each_other_without_a_change_still_merge_in_order(tmp_path):
    """Neither base changed what it inherited: a later base overrides an earlier, as documented."""
    (tmp_path / "a.toml").write_text(
        'name = "a"\n[[rule]]\ntool = "t"\nmatch = ["t"]\nargv = ["echo", "a"]\n'
    )
    (tmp_path / "b.toml").write_text(
        'name = "b"\n[[rule]]\ntool = "t"\nmatch = ["t"]\nargv = ["echo", "b"]\n'
    )
    (rule,) = load_profile(_top(tmp_path, ("a", "b"))).rules
    assert rule.argv == ("echo", "b")


def test_extending_the_dropping_base_alone_keeps_it_dropped(tmp_path):
    p = load_profile(_three(tmp_path, ("mid",)))
    assert not _ok(p, "thing remove") and _ok(p, "thing read")


def test_dropped_matches_names_the_profile_whose_drop_it_was(tmp_path):
    from hatchway.config import dropped_matches

    path = _three(tmp_path, ("mid",))
    assert dropped_matches(path) == {("thing", "remove"): "mid"}
    assert dropped_matches(str(tmp_path / "base.toml")) == {}


def test_check_profile_says_when_a_wider_rule_still_allows_a_dropped_request(tmp_path):
    """Abuse: dropping ``thing remove`` while adding ``thing`` with a positional still allows it."""
    body = (
        'drop = ["remove_all"]\n[[rule]]\ntool = "thing_any"\nmatch = ["thing"]\n'
        'argv = ["true"]\nmax_positional = 1\n'
    )
    path = _mine(tmp_path, body)
    assert _ok(load_profile(path), "thing remove")  # what the finding is about
    found = [f for f in check_profile(path) if f.kind == "drop-still-allowed"]
    assert len(found) == 1 and "'thing'" in found[0].message and "'mine'" in found[0].message
    assert not found[0].informational
    assert any("drop-still-allowed" in w for w in load_profile(path, check=True).warnings)


def test_check_profile_is_quiet_when_a_dropped_request_is_refused(tmp_path):
    path = _mine(tmp_path, 'drop = ["remove_all"]\n')
    assert not [f for f in check_profile(path) if f.kind == "drop-still-allowed"]


def _narrowing(tmp_path, name, pattern):
    (tmp_path / f"{name}.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "{name}"\n'
        f'[[narrow]]\ntool = "remove_all"\npositional_pattern = "{pattern}"\n'
    )


def _wide_base(tmp_path):
    (tmp_path / "base.toml").write_text(
        BASE.replace(
            'match = ["thing", "remove"]\n',
            'match = ["thing", "remove"]\nmax_positional = 1\n',
        )
    )


def test_two_bases_narrowing_one_rule_differently_are_refused_naming_the_winner(tmp_path):
    _wide_base(tmp_path)
    _narrowing(tmp_path, "a", "safe")
    _narrowing(tmp_path, "b", "ok")
    with pytest.raises(ProfileError, match="profile 'a' changes it, and profile 'b'"):
        load_profile(_top(tmp_path, ("a", "b")))


def test_a_restatement_identical_to_the_base_is_no_change(tmp_path):
    (tmp_path / "base.toml").write_text(BASE)
    (tmp_path / "same.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "same"\n'
        '[[rule]]\ntool = "remove_all"\nmatch = ["thing", "remove"]\nargv = ["true"]\n'
    )
    assert _ok(load_profile(_top(tmp_path, ("same", "base"))), "thing remove")


def test_a_profile_that_restates_a_base_change_away_is_named_for_it(tmp_path):
    """``m`` keeps ``x``'s wide rule over ``a``'s narrow: the change is ``m``'s, not ``a``'s."""
    _wide_base(tmp_path)
    _narrowing(tmp_path, "a", "safe")
    (tmp_path / "x.toml").write_text(BASE.replace('name = "base"', 'name = "x"'))
    wide = BASE.split("[[rule]]")[1]
    (tmp_path / "m.toml").write_text(
        f'extends = ["{tmp_path / "a.toml"}", "{tmp_path / "x.toml"}"]\nname = "m"\n'
        "[[rule]]" + wide
    )
    from hatchway.config import _resolved

    assert _resolved(str(tmp_path / "m.toml"), settings=None)[1] == {("thing", "remove"): "m"}
    with pytest.raises(ProfileError, match="profile 'm' changes it"):
        load_profile(_top(tmp_path, ("m", "a")))


def test_two_bases_with_one_stem_are_named_apart_in_a_refusal(tmp_path):
    """#152: ``a/base`` drops ``remove_all``, ``b/base`` still serves it; both are stem 'base',
    so the refusal names each as ``extends`` gave it."""
    (tmp_path / "root.toml").write_text(BASE)
    for d, body in (("a", 'drop = ["remove_all"]\n'), ("b", "")):
        (tmp_path / d).mkdir()
        (tmp_path / d / "base.toml").write_text(
            f'extends = "{tmp_path / "root.toml"}"\nname = "{d}"\n{body}'
        )
    a, b = (str(tmp_path / d / "base.toml") for d in "ab")
    (tmp_path / "top.toml").write_text(f'extends = ["{a}", "{b}"]\nname = "top"\n')
    with pytest.raises(ProfileError) as e:
        load_profile(str(tmp_path / "top.toml"))
    assert f"profile {a!r} drops it, and profile {b!r}" in str(e.value)


def test_one_base_by_its_stem_is_still_named_by_it(tmp_path):
    """Bases whose stems differ keep the short name (the message the earlier tests read)."""
    _mid2(tmp_path, ZAP)
    with pytest.raises(ProfileError, match=r"profile 'mid2' changes it, and profile 'base'"):
        load_profile(_top(tmp_path, ("mid2", "base")))


FLAGGED = """\
name = "base"
[[rule]]
tool = "remove_all"
match = ["thing", "remove"]
argv = ["true"]
flags = ["--all"]
max_positional = 1
positional_pattern = "[a-z]+"
[[rule]]
tool = "read_thing"
match = ["thing", "read"]
argv = ["true"]
"""


@pytest.mark.parametrize(
    ("wider", "form"),
    [
        ('match = ["thing", "remove", "--all"]\n', "--all"),
        ('match = ["thing"]\nmax_positional = 2\nmin_positional = 2\n', "'thing remove x'"),
    ],
)
def test_check_profile_tries_each_form_of_a_dropped_rule(tmp_path, wider, form):
    """#159: only the bare words were asked, so a wider rule that allows only the flagged or
    longer form of the dropped rule went unreported."""
    from hatchway.check import check_profile

    (tmp_path / "base.toml").write_text(FLAGGED)
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\ndrop = ["remove_all"]\n'
        f'[[rule]]\ntool = "wide"\nargv = ["true"]\n{wider}'
    )
    path = str(tmp_path / "mine.toml")
    assert not _ok(load_profile(path), "thing remove")  # the bare words are refused
    (finding,) = [f for f in check_profile(path) if f.kind == "drop-still-allowed"]
    assert finding.rule == "thing remove" and form in finding.message
    assert "a form it took" in finding.message


def test_dropped_rules_keep_the_rule_as_it_was_served(tmp_path):
    from hatchway.config import dropped_rules

    path = _three(tmp_path, ("mid",))
    ((match, (by, rule)),) = dropped_rules(path).items()
    assert (match, by, rule["tool"]) == (("thing", "remove"), "mid", "remove_all")


@pytest.mark.parametrize("choice", ["open|closed", "(?:open|closed)", "^(open|closed)$"])
def test_a_dropped_rule_with_a_required_choice_is_tried_with_one_of_its_words(
    tmp_path, choice
):
    """#168 review: no placeholder fits ``open|closed``, so only the bare words were asked."""
    from hatchway.check import check_profile

    (tmp_path / "base.toml").write_text(
        'name = "base"\n[[rule]]\ntool = "list_all"\nmatch = ["thing", "list"]\n'
        f'argv = ["true"]\nvalue_flags = [{{names = ["--state"], pattern = "{choice}", '
        "required = true}]\n"
    )
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\ndrop = ["list_all"]\n'
        '[[rule]]\ntool = "wide"\nmatch = ["thing", "list", "--state", "open"]\n'
        'argv = ["true"]\n'
    )
    (finding,) = [
        f for f in check_profile(str(tmp_path / "mine.toml")) if f.kind == "drop-still-allowed"
    ]
    assert "'thing list --state open'" in finding.message


def test_a_form_the_dropped_rule_never_allowed_is_not_reported(tmp_path):
    """#168 review: ``thing remove x`` is not a form of a rule that takes no positional."""
    from hatchway.check import check_profile

    (tmp_path / "base.toml").write_text(BASE)
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\ndrop = ["remove_all"]\n'
        '[[rule]]\ntool = "wide"\nmatch = ["thing", "remove", "x"]\nargv = ["true"]\n'
    )
    assert not [
        f for f in check_profile(str(tmp_path / "mine.toml")) if f.kind == "drop-still-allowed"
    ]
