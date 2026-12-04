"""``extends`` takes one profile name or a list; lists merge in order."""

import json
from pathlib import Path

import pytest

from hatchway import load_profile
from hatchway.config import BUNDLED_PROFILES, _profile_dict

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
    return f'[[rule]]\ntool = "{tool}"\nmatch = ["{tool}"]\n'


def test_single_string_extends_unchanged(tmp_path):
    base = _write(tmp_path, "b", 'name = "b"\n' + _rule("t1"))
    child = _write(tmp_path, "c", f'extends = "{base}"\nname = "c"\n' + _rule("t2"))
    assert _tools(_profile_dict(child, settings=None)) == ["t1", "t2"]


def test_bundled_chantey_rules_still_reach_profiles():
    chantey = _tools(_profile_dict("chantey", settings=None))
    assert chantey == _BUNDLED_TOOLS["chantey"]
    for name in ("listening", "claude-ai", "claude-ai-summaries"):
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
        'name = "a"\n[[rule]]\ntool = "t"\nmatch = ["t"]\nnote = "A"\n' + _rule("only_a"),
    )
    b = _write(
        tmp_path,
        "b",
        'name = "b"\n[[rule]]\ntool = "t"\nmatch = ["t"]\nnote = "B"\n' + _rule("only_b"),
    )
    c = _write(tmp_path, "c", f'extends = ["{a}", "{b}"]\nname = "c"\n' + _rule("own"))
    d = _profile_dict(c, settings=None)
    assert _tools(d) == ["only_a", "only_b", "own", "t"]
    assert [r["note"] for r in d["rule"] if r["tool"] == "t"] == ["B"]
    # the profile itself overrides all its bases
    c2 = _write(
        tmp_path,
        "c2",
        f'extends = ["{a}", "{b}"]\nname = "c2"\n[[rule]]\ntool = "t"\nmatch = ["t"]\nnote = "C"\n',
    )
    assert [
        r["note"] for r in _profile_dict(c2, settings=None)["rule"] if r["tool"] == "t"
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
        tmp_path, "c", f'extends = ["{a}", "{b}"]\nname = "c"\n[classes.k1]\nextra = 1\n'
    )
    cl = _profile_dict(c, settings=None)["classes"]
    assert cl["k1"] == {"requires_flag": "fa", "extra": 1}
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
