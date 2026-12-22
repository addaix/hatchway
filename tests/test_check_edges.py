"""Profiles check-profile calls fine and the gate or the MCP server treats otherwise."""

import pytest

from hatchway.check import check_profile
from hatchway.config import load_profile, load_settings
from hatchway.mcp import Result, mk_tools
from hatchway.policy import decide


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "cfg" / "profiles").mkdir(parents=True)
    return tmp_path


def write(box, text, name="p"):
    (box / "cfg" / "profiles" / f"{name}.toml").write_text(text)


R = '[[rule]]\nmatch=["x"]\nargv=["true"]\n'
UNSERVABLE = {
    "flag_and_argument_name": R + 'max_positional=1\nvalue_flags=[{names=["--name"]}]\n',
    "offset_flag": R + 'value_flags=[{names=["--offset"], pattern="[0-9]+"}]\n',
    "param_with_a_hyphen": R + 'max_positional=1\nparam="issue-number"\n',
    "two_rules_one_tool": R + 'tool="t"\n[[rule]]\nmatch=["y"]\nargv=["true"]\ntool="t"\n',
}


@pytest.mark.parametrize("text", UNSERVABLE.values(), ids=UNSERVABLE)
def test_a_profile_no_server_can_be_built_from_is_a_finding(box, text):
    write(box, text)
    with pytest.raises(ValueError):
        mk_tools(load_profile("p"), runner=lambda r: Result(0, "", ""))
    assert [f.kind for f in check_profile("p")] == ["not-served"]


def test_more_arguments_required_than_taken_is_a_finding(box):
    write(box, R + "min_positional=1\n")
    p = load_profile("p")
    assert not any(decide(q, p).allowed for q in ("x", "x a", "x a b"))
    assert check_profile("p"), "check-profile: no findings"


def test_a_flag_file_the_gate_never_reads_is_a_finding(box):
    write(box, '[classes.w]\nrequires_flag="dispatch-ok"\n' + R + 'class="w"\n')
    (box / "cfg" / "dispatch-ok").touch()
    s = load_settings()
    assert not decide("x", load_profile("p"), flags_present=s.flags_present()).allowed
    assert check_profile("p"), "check-profile: no findings"


@pytest.mark.parametrize("mode", ["off", "flag", "confirm"])
def test_an_mcp_mode_written_for_read_is_kept_or_reported(box, mode):
    write(box, f'[classes.read]\nmcp="{mode}"\n' + R)
    p = load_profile("p")
    (x,) = mk_tools(p, runner=lambda r: Result(0, "ran", ""))
    assert x() != "ran" or check_profile("p"), "served, and check-profile: no findings"


def test_a_gated_class_with_a_flag_and_more_arguments_than_required_is_fine(box):
    write(
        box,
        '[classes.w]\nrequires_flag="allow-w"\nmcp="flag"\n'
        + R
        + 'class="w"\nmin_positional=1\nmax_positional=1\n',
    )
    assert check_profile("p") == []


def test_a_rule_no_server_offers_is_no_finding(box):
    rule = 'class="w"\nmax_positional=1\nparam="name"\nvalue_flags=[{names=["--name"]}]\n'
    write(box, 'serve=["read"]\n[classes.w]\nmcp="off"\n' + R + rule)
    assert check_profile("p") == []
