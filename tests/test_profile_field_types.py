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


def test_free_false_in_quotes_does_not_widen_a_flag_to_free_text():
    with pytest.raises(ValueError):
        _flag(free="false")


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
    with pytest.raises(ValueError):
        _profile(value_flags=[{"names": names}])


def test_one_name_may_be_a_bare_string():
    assert _profile(value_flags=[{"names": "--x"}]).rules[0].value_flags[0].names == ("--x",)


@pytest.mark.parametrize("key", ["reply", "stdin", "help", "tool", "arg", "param", "root", "class"])
def test_a_text_field_must_be_a_string(key):
    with pytest.raises(ValueError, match=f"{key} must be a string"):
        _profile(**{key: 1})


def test_a_reply_that_is_a_string_still_loads():
    assert _profile(reply="{out}").rules[0].reply == "{out}"
