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
    (tmp_path / "mine.toml").write_text(f'extends = "{tmp_path / "base.toml"}"\nname = "mine"\n{body}')
    return load_profile(str(tmp_path / "mine.toml"))


def _ok(profile, request):
    return decide(request, profile).allowed


def test_a_positional_is_narrowed_and_argv_flags_and_class_are_inherited(tmp_path):
    p = _profile(tmp_path, '[[narrow]]\ntool = "read_thing"\npositional_pattern = "mine/[a-z]+"\n')
    assert _ok(p, "thing read mine/x --json")
    assert not _ok(p, "thing read other/x")
    rule = p.rules[0]
    assert rule.argv == ("thing", "read") and rule.klass == "read" and "--json" in rule.flags


def test_a_value_flag_is_narrowed(tmp_path):
    p = _profile(tmp_path, '[[narrow]]\ntool = "read_thing"\n[[narrow.value_flags]]\nnames = ["--state"]\npattern = "open"\n')
    assert _ok(p, "thing read a/b --state open")
    assert not _ok(p, "thing read a/b --state closed")


@pytest.mark.parametrize("pattern", ["[a-z]+/[a-z]+|evil", ".*", "[A-Z]+"])
def test_a_wider_or_unrelated_pattern_cannot_widen_the_rule(tmp_path, pattern):
    p = _profile(tmp_path, f'[[narrow]]\ntool = "read_thing"\npositional_pattern = \'{pattern}\'\n')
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
def test_a_narrow_that_is_not_just_a_pattern_of_a_known_rule_is_refused_at_load(tmp_path, body):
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
