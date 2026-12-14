"""``[[narrow]]``: a private profile narrows a rule of the profile it extends, and can never widen it."""

import pytest

from hatchway import decide, load_profile

BASE = """\
name = "base"
[[rule]]
tool = "read_thing"
match = ["thing", "read"]
argv = ["thing", "read"]
flags = ["--json"]
class = "read"
max_positional = 1
min_positional = 1
positional_pattern = "[a-z]+/[a-z]+"
[[rule.value_flags]]
names = ["--state"]
pattern = "open|closed|all"
"""


def _profile(tmp_path, body):
    (tmp_path / "base.toml").write_text(BASE)
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\n{body}'
    )
    return load_profile(str(tmp_path / "mine.toml"))


def _ok(profile, request):
    return decide(request, profile).allowed


def test_a_positional_is_narrowed_and_argv_flags_and_class_are_inherited(tmp_path):
    p = _profile(
        tmp_path, '[[narrow]]\ntool = "read_thing"\npositional_pattern = "mine/[a-z]+"\n'
    )
    assert _ok(p, "thing read mine/x --json")
    assert not _ok(p, "thing read other/x")
    rule = p.rules[0]
    assert rule.argv == ("thing", "read") and rule.klass == "read" and "--json" in rule.flags


def test_a_value_flag_is_narrowed(tmp_path):
    p = _profile(
        tmp_path,
        '[[narrow]]\ntool = "read_thing"\n[[narrow.value_flags]]\nnames = ["--state"]\npattern = "open"\n',
    )
    assert _ok(p, "thing read a/b --state open")
    assert not _ok(p, "thing read a/b --state closed")


@pytest.mark.parametrize("pattern", ["[a-z]+/[a-z]+|evil", ".*", "[A-Z]+"])
def test_a_wider_or_unrelated_pattern_cannot_widen_the_rule(tmp_path, pattern):
    p = _profile(
        tmp_path, f"[[narrow]]\ntool = \"read_thing\"\npositional_pattern = '{pattern}'\n"
    )
    assert not _ok(p, "thing read evil")
    assert not _ok(p, "thing read ../etc")
    assert not _ok(p, "thing read A/B")  # outside the bundled pattern whatever the narrow says


@pytest.mark.parametrize(
    "body",
    [
        '[[narrow]]\ntool = "nope"\npositional_pattern = "a"\n',
        '[[narrow]]\npositional_pattern = "a"\n',
        '[[narrow]]\ntool = "read_thing"\nargv = ["x"]\n',
        '[[narrow]]\ntool = "read_thing"\nclass = "write"\n',
        '[[narrow]]\ntool = "read_thing"\n[[narrow.value_flags]]\nnames = ["--nope"]\npattern = "a"\n',
        '[[narrow]]\ntool = "read_thing"\npositional_pattern = "("\n',
    ],
)
def test_a_narrow_that_is_not_just_a_pattern_of_a_known_rule_is_refused_at_load(
    tmp_path, body
):
    with pytest.raises(ValueError):
        _profile(tmp_path, body)


def test_narrow_without_extends_is_refused(tmp_path):
    f = tmp_path / "solo.toml"
    f.write_text('name = "solo"\n[[narrow]]\ntool = "x"\npositional_pattern = "a"\n')
    with pytest.raises(ValueError, match="extends"):
        load_profile(str(f))


def test_a_narrowed_profile_can_itself_be_extended(tmp_path):
    _profile(tmp_path, '[[narrow]]\ntool = "read_thing"\npositional_pattern = "mine/[a-z]+"\n')
    (tmp_path / "grand.toml").write_text(
        f'extends = "{tmp_path / "mine.toml"}"\nname = "grand"\n[[narrow]]\ntool = "read_thing"\npositional_pattern = "mine/a[a-z]*"\n'
    )
    p = load_profile(str(tmp_path / "grand.toml"))
    assert _ok(p, "thing read mine/abc") and not _ok(p, "thing read mine/xyz")


def test_a_file_rule_keeps_its_own_stricter_default_when_narrowed(tmp_path):
    (tmp_path / "base.toml").write_text(
        'name = "base"\n[[rule]]\ntool = "f"\nmatch = ["f"]\nkind = "file"\nroot = "r"\nmax_positional = 1\n'
    )
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\n[[narrow]]\ntool = "f"\npositional_pattern = ".*"\n'
    )
    mine = load_profile(str(tmp_path / "mine.toml"))
    from hatchway.policy import fullmatches

    rule = mine.rules[0]
    for token in ("a@b", "a:b", "a+b"):
        assert not fullmatches(rule.positional_pattern, token, rule.positional_also), token
    assert fullmatches(rule.positional_pattern, "ok.txt", rule.positional_also)


@pytest.mark.parametrize("new", ["(", "(?P<x>a)(?P<x>b)", 5])
def test_a_pattern_that_is_not_a_regular_expression_is_refused_at_load(tmp_path, new):
    value = new if isinstance(new, int) else f"'{new}'"
    with pytest.raises(ValueError):
        _profile(tmp_path, f'[[narrow]]\ntool = "read_thing"\npositional_pattern = {value}\n')


def test_a_narrowing_is_kept_apart_from_the_pattern_it_narrows(tmp_path):
    """No string splicing: the rule's own pattern is unchanged and each narrowing stays readable."""
    _profile(tmp_path, '[[narrow]]\ntool = "read_thing"\npositional_pattern = "mine/[a-z]+"\n')
    rule = load_profile(str(tmp_path / "mine.toml")).rules[0]
    assert rule.positional_pattern == "[a-z]+/[a-z]+"
    assert rule.positional_also == ("mine/[a-z]+",)


def test_a_global_flag_in_a_narrowing_only_narrows(tmp_path):
    _profile(
        tmp_path, "[[narrow]]\ntool = \"read_thing\"\npositional_pattern = '(?i)mine/.*'\n"
    )
    p = load_profile(str(tmp_path / "mine.toml"))
    assert _ok(p, "thing read mine/abc") and not _ok(p, "thing read other/abc")
    assert not _ok(p, "thing read MINE/abc")  # the base pattern is still case-sensitive


def test_the_did_you_mean_hint_survives_a_narrowing(tmp_path):
    (tmp_path / "base.toml").write_text(
        'name = "base"\n[[rule]]\ntool = "t"\nmatch = ["t"]\nargv = ["t"]\nmax_positional = 1\n'
        "positional_pattern = '(?:thorwhalen|Northwind-Travel|i2mint)'\n"
    )
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\n[[narrow]]\ntool = "t"\npositional_pattern = "i2mint|thorwhalen"\n'
    )
    p = load_profile(str(tmp_path / "mine.toml"))
    reason = decide("t northwind", p).reason
    assert (
        "allowed: thorwhalen, i2mint" in reason
    )  # the name the narrowing removed is not suggested


def test_narrowings_stack_across_extends_and_on_one_flag(tmp_path):
    _profile(tmp_path, '[[narrow]]\ntool = "read_thing"\npositional_pattern = "mine/[a-z]+"\n')
    (tmp_path / "grand.toml").write_text(
        f'extends = "{tmp_path / "mine.toml"}"\nname = "grand"\n'
        '[[narrow]]\ntool = "read_thing"\npositional_pattern = ".*abc"\n'
    )
    p = load_profile(str(tmp_path / "grand.toml"))
    assert _ok(p, "thing read mine/abc")
    assert not _ok(p, "thing read other/abc")  # the parent's narrowing still holds
    assert not _ok(p, "thing read mine/xyz")  # and so does the grandchild's


def test_the_same_value_flag_narrowed_twice_needs_both(tmp_path):
    _profile(
        tmp_path,
        '[[narrow]]\ntool = "read_thing"\n[[narrow.value_flags]]\nnames = ["--state"]\npattern = "open|closed"\n',
    )
    (tmp_path / "grand.toml").write_text(
        f'extends = "{tmp_path / "mine.toml"}"\nname = "grand"\n'
        '[[narrow]]\ntool = "read_thing"\n[[narrow.value_flags]]\nnames = ["--state"]\npattern = "open|all"\n'
    )
    p = load_profile(str(tmp_path / "grand.toml"))
    assert _ok(p, "thing read a/b --state open")
    assert not _ok(p, "thing read a/b --state closed")
    assert not _ok(p, "thing read a/b --state all")  # `all` is outside the first narrowing


def test_also_on_a_free_or_path_flag_is_refused(tmp_path):
    from hatchway.policy import ValueFlag

    for extra in ("free", "path_under_roots"):
        with pytest.raises(ValueError, match="also"):
            ValueFlag.from_dict({"names": ["--x"], extra: True, "also": ["a"]})
    for bad in ("a", 5, {"a": 1}):
        with pytest.raises(ValueError, match="list of patterns"):
            ValueFlag.from_dict({"names": ["--x"], "also": bad})


def test_a_narrow_naming_a_flag_by_a_plain_string_touches_only_that_flag(tmp_path):
    """``names = "--title"`` is one name, not the characters of one: it must not match
    ``--repo`` (they share ``-``, ``t``, ``e``...)."""
    (tmp_path / "base.toml").write_text(
        'name = "base"\n[[rule]]\ntool = "t"\nmatch = ["t"]\nargv = ["t"]\n'
        '[[rule.value_flags]]\nnames = "--repo"\npattern = "[a-z]+"\n'
        '[[rule.value_flags]]\nnames = ["--title"]\npattern = "[a-z]+"\n'
    )
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\n'
        '[[narrow]]\ntool = "t"\n[[narrow.value_flags]]\nnames = "--title"\npattern = "safe"\n'
    )
    p = load_profile(str(tmp_path / "mine.toml"))
    assert _ok(p, "t --title safe --repo anything")
    assert not _ok(p, "t --title danger")


def test_a_rule_without_a_tool_key_is_narrowed_by_the_name_it_is_served_under(tmp_path):
    (tmp_path / "base.toml").write_text(
        'name = "base"\n[[rule]]\nmatch = ["thing", "show"]\nargv = ["true"]\n'
        'max_positional = 1\nmin_positional = 1\npositional_pattern = "[a-z]+"\n'
    )
    (tmp_path / "mine.toml").write_text(
        f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\n'
        '[[narrow]]\ntool = "thing_show"\npositional_pattern = "ab+"\n'
    )
    p = load_profile(str(tmp_path / "mine.toml"))
    assert _ok(p, "thing show abb")
    assert not _ok(p, "thing show cd")


def test_a_misspelled_key_in_a_narrowed_value_flag_is_named(tmp_path):
    body = (
        '[[narrow]]\ntool = "read_thing"\n[[narrow.value_flags]]\n'
        'names = ["--state"]\npatern = "open"\n'
    )
    with pytest.raises(ValueError, match=r"unknown key 'patern' \(did you mean 'pattern'\?\)"):
        _profile(tmp_path, body)
