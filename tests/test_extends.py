"""``extends`` takes one profile name or a list; lists merge in order."""

import json
from pathlib import Path

import pytest

from hatchway import load_profile
from hatchway.config import ProfileError, _profile_dict

# Resolved bundled profiles, snapshotted before `extends` accepted a list.
_BUNDLED_TOOLS = {
    "chantey": [
        "audio_list",
        "audio_next",
        "audio_pause",
        "audio_play",
        "audio_previous",
        "audio_resume",
        "audio_seek",
        "audio_set_speed",
        "audio_status",
    ],
}


def _tools(d):
    return sorted(r.get("tool", "?") for r in d.get("rule", ()))


def _write(tmp_path, name, body):
    (tmp_path / f"{name}.toml").write_text(body)
    return str(tmp_path / f"{name}.toml")


def _rule(tool, arg="x"):
    return f'[[rule]]\ntool = "{tool}"\nmatch = ["{tool}"]\nargv = ["true"]\n'


def test_single_string_extends_unchanged(tmp_path):
    base = _write(tmp_path, "b", 'name = "b"\n' + _rule("t1"))
    child = _write(tmp_path, "c", f'extends = "{base}"\nname = "c"\n' + _rule("t2"))
    assert _tools(_profile_dict(child, settings=None)) == ["t1", "t2"]


def test_bundled_chantey_rules_still_reach_profiles():
    chantey = _tools(_profile_dict("chantey", settings=None))
    assert chantey == _BUNDLED_TOOLS["chantey"]
    for name in ("listening",):
        assert set(chantey) <= set(_tools(_profile_dict(name, settings=None))), name
        load_profile(name)


def test_bundled_tool_names_equal_pre_change_snapshot():
    snap = Path(__file__).parent / "extends_snapshot.json"
    expected = json.loads(snap.read_text())
    for name, tools in expected.items():
        assert _tools(_profile_dict(name, settings=None)) == tools, name


def test_list_merges_in_order_later_wins(tmp_path):
    a = _write(
        tmp_path,
        "a",
        'name = "a"\n[[rule]]\ntool = "t"\nmatch = ["t"]\nargv = ["true"]\nhelp = "A"\n'
        + _rule("only_a"),
    )
    b = _write(
        tmp_path,
        "b",
        'name = "b"\n[[rule]]\ntool = "t"\nmatch = ["t"]\nargv = ["true"]\nhelp = "B"\n'
        + _rule("only_b"),
    )
    c = _write(tmp_path, "c", f'extends = ["{a}", "{b}"]\nname = "c"\n' + _rule("own"))
    d = _profile_dict(c, settings=None)
    assert _tools(d) == ["only_a", "only_b", "own", "t"]
    assert [r["help"] for r in d["rule"] if r["tool"] == "t"] == ["B"]
    # the profile itself overrides all its bases
    c2 = _write(
        tmp_path,
        "c2",
        f'extends = ["{a}", "{b}"]\nname = "c2"\n[[rule]]\ntool = "t"\nmatch = ["t"]\nargv = ["true"]\nhelp = "C"\n',
    )
    assert [
        r["help"] for r in _profile_dict(c2, settings=None)["rule"] if r["tool"] == "t"
    ] == ["C"]
    # drop applies to every base
    c3 = _write(
        tmp_path, "c3", f'extends = ["{a}", "{b}"]\ndrop = ["only_a", "only_b"]\nname = "c3"\n'
    )
    assert _tools(_profile_dict(c3, settings=None)) == ["t"]


def test_class_gates_from_both_bases_merge(tmp_path):
    a = _write(tmp_path, "a", 'name = "a"\n[classes.k1]\nrequires_flag = "fa"\n')
    b = _write(tmp_path, "b", 'name = "b"\n[classes.k2]\nrequires_flag = "fb"\n')
    c = _write(
        tmp_path,
        "c",
        f'extends = ["{a}", "{b}"]\nname = "c"\n[classes.k1]\ndestructive = true\n',
    )
    cl = _profile_dict(c, settings=None)["classes"]
    assert cl["k1"] == {"requires_flag": "fa", "destructive": True}
    assert cl["k2"] == {"requires_flag": "fb"}


def test_cycle_raises(tmp_path):
    a = tmp_path / "a.toml"
    b = tmp_path / "b.toml"
    a.write_text(f'name = "a"\nextends = ["{b}"]\n')
    b.write_text(f'name = "b"\nextends = ["{a}"]\n')
    with pytest.raises(ValueError, match="cycle|extends itself"):
        _profile_dict(str(a), settings=None)
    s = tmp_path / "s.toml"
    s.write_text(f'name = "s"\nextends = ["{s}"]\n')
    with pytest.raises(ValueError):
        _profile_dict(str(s), settings=None)


@pytest.mark.parametrize("bad", ['""', '"  "', "false", "0", "[]"])
def test_extending_cannot_blank_a_gate(tmp_path, bad):
    """An extending profile with an empty or non-string requires_flag is refused, so the base gate survives."""
    base = _write(tmp_path, "b", 'name = "b"\n[classes.k]\nrequires_flag = "fa"\n')
    child = _write(tmp_path, "c", f'extends = "{base}"\n[classes.k]\nrequires_flag = {bad}\n')
    with pytest.raises(ValueError, match="requires_flag"):
        load_profile(child)
    assert _profile_dict(base, settings=None)["classes"]["k"] == {"requires_flag": "fa"}


def test_extending_cannot_rename_a_gate(tmp_path):
    """The base's flag file must keep unlocking the class: a changed flag name is refused at load."""
    base = _write(tmp_path, "b", 'name = "b"\n[classes.k]\nrequires_flag = "fa"\n')
    child = _write(
        tmp_path, "c", f'extends = "{base}"\n[classes.k]\nrequires_flag = "other"\n'
    )
    with pytest.raises(ValueError, match=r"'other'.*'fa'"):
        load_profile(child)


def test_extending_may_restate_the_same_gate(tmp_path):
    base = _write(tmp_path, "b", 'name = "b"\n[classes.k]\nrequires_flag = "fa"\n')
    child = _write(tmp_path, "c", f'extends = "{base}"\n[classes.k]\nrequires_flag = "fa"\n')
    assert load_profile(child).classes["k"]["requires_flag"] == "fa"


def test_extending_may_add_a_gate_to_an_ungated_class(tmp_path):
    base = _write(
        tmp_path,
        "b",
        'name = "b"\n[classes.k]\ndestructive = false\n[classes.j]\nmcp = "flag"\n',
    )
    child = _write(tmp_path, "c", f'extends = "{base}"\n[classes.k]\nrequires_flag = "new"\n')
    cl = load_profile(child).classes
    assert cl["k"]["requires_flag"] == "new" and "requires_flag" not in cl["j"]


def test_a_later_base_cannot_rename_an_earlier_bases_gate(tmp_path):
    a = _write(tmp_path, "a", 'name = "a"\n[classes.k]\nrequires_flag = "fa"\n')
    b = _write(tmp_path, "b", 'name = "b"\n[classes.k]\nrequires_flag = "fb"\n')
    child = _write(tmp_path, "c", f'extends = ["{a}", "{b}"]\n')
    with pytest.raises(ValueError, match="renames"):
        load_profile(child)


def test_extending_keeps_base_gate_when_unset(tmp_path):
    base = _write(tmp_path, "b", 'name = "b"\n[classes.k]\nrequires_flag = "fa"\n')
    child = _write(tmp_path, "c", f'extends = "{base}"\n[classes.k]\ndestructive = true\n')
    assert _profile_dict(child, settings=None)["classes"]["k"]["requires_flag"] == "fa"


@pytest.mark.parametrize("bad", ['""', "false"])
def test_a_standalone_profile_cannot_have_a_blank_gate(tmp_path, bad):
    solo = _write(tmp_path, "s", f'name = "s"\n[classes.k]\nrequires_flag = {bad}\n')
    with pytest.raises(ValueError, match="requires_flag"):
        load_profile(solo)


def test_malformed_classes_is_a_value_error(tmp_path):
    bad = _write(tmp_path, "m", 'name = "m"\n[classes]\nk = "requires_flag"\n')
    with pytest.raises(ValueError, match="classes"):
        load_profile(bad)


_GATED_BASE = (
    'name = "b"\n[classes.write]\nrequires_flag = "w"\n'
    '[[rule]]\nmatch = ["tool", "go"]\nargv = ["true"]\nclass = "write"\n'
)


@pytest.mark.parametrize("restated", ["", 'class = "read"\n', 'class = "other"\n'])
def test_extending_cannot_restate_a_gated_rule_out_of_its_class(tmp_path, restated):
    """A child restating a gated base rule with no class, or another, is refused: the rule would be allowed without the flag."""
    base = _write(tmp_path, "b", _GATED_BASE)
    child = _write(
        tmp_path,
        "c",
        f'extends = "{base}"\n[[rule]]\nmatch = ["tool", "go"]\nargv = ["true"]\n{restated}',
    )
    with pytest.raises(ValueError, match="leave the gate"):
        load_profile(child)


def test_a_restated_gated_rule_keeping_its_class_still_needs_the_flag(tmp_path):
    from hatchway.policy import decide

    base = _write(tmp_path, "b", _GATED_BASE)
    child = _write(
        tmp_path,
        "c",
        f'extends = "{base}"\n[[rule]]\nmatch = ["tool", "go"]\nargv = ["true"]\nclass = "write"\n',
    )
    profile = load_profile(child)
    assert not decide("tool go", profile).allowed
    assert decide("tool go", profile, flags_present=frozenset({"w"})).allowed


def test_a_child_class_table_without_a_flag_does_not_hide_the_gate_from_the_check(tmp_path):
    """The child's [classes.write] table merges over the base's, so the rule is still in a gated class."""
    base = _write(tmp_path, "b", _GATED_BASE)
    child = _write(
        tmp_path,
        "c",
        f'extends = "{base}"\n[classes.write]\ndestructive = true\n'
        '[[rule]]\nmatch = ["tool", "go"]\nargv = ["true"]\n',
    )
    with pytest.raises(ValueError, match="leave the gate"):
        load_profile(child)


@pytest.mark.parametrize("extends", ['""', '[""]', '["  "]'])
def test_an_empty_base_name_is_refused(tmp_path, extends):
    """#152: ``extends = [""]`` used to mean a file named ``.toml``; ``extends = ""``, no base."""
    (tmp_path / ".toml").write_text('name = "dot"\n' + _rule("t1"))
    child = _write(tmp_path, "c", f'extends = {extends}\nname = "c"\n' + _rule("t2"))
    with pytest.raises(ProfileError, match="extends: an empty name names no profile"):
        load_profile(child)


def test_a_base_in_a_home_that_is_not_there_is_a_profile_error(tmp_path):
    """#152: ``~nosuchuser/base`` raised a bare RuntimeError out of ``expanduser``."""
    child = _write(
        tmp_path, "c", 'extends = ["~nosuchuser-152/base"]\nname = "c"\n' + _rule("t2")
    )
    with pytest.raises(ProfileError, match=r"extends '~nosuchuser-152/base': no profile"):
        load_profile(child)
