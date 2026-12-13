"""A profile's booleans, tables and names are checked for their type when it loads (hatchway#106)."""

import pytest

from hatchway.policy import Profile


def _profile(**rule):
    return Profile.from_dict(
        {"rule": [{"match": ["do"], "argv": ["echo"], "max_positional": 1, **rule}]}
    )


def _flag(**vf):
    return _profile(value_flags=[{"names": ["--x"], **vf}])


def test_real_booleans_load_and_mean_what_they_say():
    vf = _flag(free=True, required=True).rules[0].value_flags[0]
    assert vf.free is True and vf.required is True and vf.path_under_roots is False


@pytest.mark.parametrize("key", ["free", "path_under_roots", "required"])
@pytest.mark.parametrize("bad", ["false", "true", 1, 0, "yes", []])
def test_a_quoted_or_numeric_boolean_is_refused(key, bad):
    with pytest.raises(ValueError, match=f"{key} must be true or false"):
        _flag(**{key: bad})


def test_value_flags_must_be_a_list_of_tables():
    assert _flag(pattern="[a-z]+").rules[0].value_flags[0].names == ("--x",)
    for bad in ("--x", {"names": ["--x"]}, ["--x"], 1):
        with pytest.raises(ValueError, match="value_flags must be a list of tables"):
            _profile(value_flags=bad)


@pytest.mark.parametrize("bad", ["x", {"pattern": "a", "reason": "b"}, ["x"], 1])
def test_reject_must_be_a_list_of_tables(bad):
    with pytest.raises(ValueError, match="reject must be a list of tables"):
        _flag(reject=bad)


def test_a_reject_entry_with_a_non_string_pattern_or_reason_is_refused():
    assert _flag(reject=[{"pattern": "a", "reason": "no"}]).rules[0].value_flags[0].reject
    for bad in ({"pattern": 1, "reason": "no"}, {"pattern": "a", "reason": 2}):
        with pytest.raises(ValueError, match="needs a pattern and a reason"):
            _flag(reject=[bad])


@pytest.mark.parametrize("names", [[], [""], ["  "], [1], 1, None, ["--x", ""]])
def test_value_flag_names_must_be_non_empty_strings(names):
    with pytest.raises(ValueError, match="names|value flag"):
        _profile(value_flags=[{"names": names}])


def test_one_name_may_be_a_bare_string():
    assert _profile(value_flags=[{"names": "--x"}]).rules[0].value_flags[0].names == ("--x",)


@pytest.mark.parametrize(
    "key", ["reply", "stdin", "help", "tool", "arg", "param", "root", "class"]
)
def test_a_text_field_must_be_a_string(key):
    with pytest.raises(ValueError, match=f"{key} must be a string"):
        _profile(**{key: 1})


def test_a_reply_that_is_a_string_still_loads():
    assert _profile(reply="{out}").rules[0].reply == "{out}"


@pytest.mark.parametrize("key", ["max_positional", "min_positional"])
@pytest.mark.parametrize("bad", ["99", True, 2.9, -1, None, float("inf")])
def test_a_positional_count_must_be_a_whole_number(key, bad):
    with pytest.raises(ValueError, match=f"{key} must be a whole number"):
        _profile(**{key: bad})


def test_positional_counts_that_are_integers_load():
    r = _profile(max_positional=3, min_positional=1).rules[0]
    assert (r.min_positional, r.max_positional) == (1, 3)


@pytest.mark.parametrize("bad", ["rw", "read", 1, [1]])
def test_serve_must_be_a_list_of_class_names(bad):
    with pytest.raises(ValueError, match="serve"):
        Profile.from_dict({"serve": bad})
    assert Profile.from_dict({"serve": ["read"]}).serve == ("read",)


@pytest.mark.parametrize("key", ["name", "instructions"])
def test_a_profiles_name_and_instructions_must_be_strings(key):
    with pytest.raises(ValueError, match=f"{key} must be a string"):
        Profile.from_dict({key: 1})


def test_snapshot_must_be_a_list_of_tables():
    with pytest.raises(ValueError, match="snapshot must be a list of tables"):
        Profile.from_dict({"snapshot": "x"})
    entry = {"request": "crowsnest triage", "file": "triage.md"}
    assert Profile.from_dict({"snapshot": [entry]}).snapshot == (entry,)


@pytest.mark.parametrize("bad", [False, 1, ["x"]])
def test_a_tree_name_must_be_a_string(bad):
    with pytest.raises(ValueError, match="tree must be a string"):
        Profile.from_dict(
            {"rule": [{"match": ["ls"], "kind": "tree", "action": "list", "tree": bad}]}
        )


@pytest.mark.parametrize("bad", [0, "", "false", 1])
def test_destructive_must_be_a_real_boolean(bad):
    with pytest.raises(ValueError, match="destructive must be true or false"):
        Profile.from_dict({"classes": {"w": {"destructive": bad}}})
    assert Profile.from_dict({"classes": {"w": {"destructive": False}}}).classes["w"]


@pytest.mark.parametrize(
    "build",
    [
        lambda big: _profile(help=[big]),
        lambda big: _flag(free=big),
        lambda big: _profile(argv=big),
        lambda big: _profile(max_positional=big),
        lambda big: _profile(value_flags=big),
        lambda big: Profile.from_dict({"serve": big}),
    ],
)
def test_an_error_does_not_echo_a_long_value(build):
    with pytest.raises(ValueError) as e:
        build("q" * 5000)
    assert len(str(e.value)) < 300
