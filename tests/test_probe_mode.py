"""A probe in a class that is not ``read`` is checked on the server as a tool's own rule is,
and travels with its mode for each gate to check; a call marked ``off`` is never run; a cached
fan-out answer is kept per expected rule, class and mode (hatchway#119)."""

import sys

import pytest

import hatchway.mcp as m
from hatchway.mcp import Result, fan_out, probe_then_send, ssh_runner
from hatchway.policy import Profile, decide

NO_FLAGS = frozenset()


def _profile(probe_mcp):
    """``has`` (the probe) in class ``p`` with ``mcp = probe_mcp``; ``tell`` in class ``w``."""
    return Profile.from_dict(
        {
            "classes": {"p": {"mcp": probe_mcp}, "w": {"mcp": "on"}},
            "rule": [
                {"match": ["has"], "argv": ["true"], "class": "p", "max_positional": 1},
                {
                    "match": ["tell"],
                    "argv": ["echo", "TOLD"],
                    "class": "w",
                    "max_positional": 1,
                },
            ],
        }
    )


def _gate(profile, *, sent, flags=NO_FLAGS):
    """A machine's gate, in process, checking the rule, class and mode the call expects."""

    def run(request):
        d = decide(
            request,
            profile,
            flags_present=flags,
            expect=m._EXPECT.get(),
            expect_class=m._EXPECT_CLASS.get(),
            expect_mode=m._EXPECT_MODE.get(),
        )
        if not d.allowed:
            return Result(126, "", f"hatchway: refused: {d.reason}")
        if d.argv[0] == "true":
            return Result(0, "", "")
        sent.append(request)
        return Result(0, "told", "")

    return run


def _send(machines, **kw):
    kw.setdefault("flags_present", lambda: NO_FLAGS)
    kw.setdefault("default_mode", "on")
    return probe_then_send(
        machines,
        probe=lambda r: "has " + r.split()[-1],
        probe_match=["has"],
        none_status=3,
        **kw,
    )


def test_a_probe_needs_the_servers_profile():
    # before: probe_class="p" with no profile sent the probe with no mode, and an unmarked
    # runner reached a class the server never serves
    with pytest.raises(TypeError, match="profile"):
        probe_then_send(
            {"a": lambda r: Result(0, "", "")},
            probe=lambda r: "has x",
            probe_match=["has"],
            none_status=3,
            probe_class="p",
        )


def test_the_probes_words_must_be_the_probe_rule_not_a_longer_one():
    """An unmarked runner carries no rule: the server checks the words, as mk_tool does."""
    server = Profile.from_dict(
        {
            "classes": {"w": {"mcp": "off"}},
            "rule": [
                {"match": ["has"], "argv": ["true"], "max_positional": 1},
                {"match": ["has", "close"], "argv": ["echo", "CLOSED"], "class": "w"},
            ],
        }
    )
    asked = []

    def machine(request):
        asked.append(request)
        return Result(0, "", "")

    send = _send({"a": machine}, profile=server)
    result = send("tell close")  # the probe "has close" is the `w` rule, served off
    assert result.status == 126 and "is not ['has']" in result.err and asked == []
    assert send("tell x").status == 0 and asked[0] == "has x"


@pytest.mark.parametrize("mode", ["off", "confirm"])
def test_a_probe_class_served_off_or_by_confirmation_is_refused_when_built(mode):
    asked = []
    with pytest.raises(ValueError, match="cannot be put to a person"):
        _send({"a": asked.append}, profile=_profile(mode))
    assert asked == []


def test_the_profile_decides_the_probe_class():
    with pytest.raises(ValueError, match="files the probe in 'p'"):
        _send({"a": lambda r: Result(0, "", "")}, probe_class="q", profile=_profile("on"))
    with pytest.raises(ValueError, match="no rule of the profile"):
        probe_then_send(
            {"a": lambda r: Result(0, "", "")},
            probe=str,
            probe_match=["nope"],
            none_status=3,
            profile=_profile("on"),
        )


def test_a_flag_probe_is_refused_here_before_any_machine_is_asked():
    asked, sent = [], []

    def far(request):
        asked.append(request)
        return _gate(_profile("flag"), sent=sent, flags=frozenset({"allow-mcp-p"}))(request)

    send = _send({"a": far}, profile=_profile("flag"))
    result = send("tell x")
    assert result.status == 126 and "allow-mcp-p" in result.err and asked == [] and sent == []
    # with the server's file present, each machine still needs its own
    ok = _send({"a": far}, profile=_profile("flag"), flags_present=lambda: {"allow-mcp-p"})
    assert ok("tell x").out == "told" and sent == ["tell x"]
    alone = _send(
        {"a": _gate(_profile("flag"), sent=sent)},
        profile=_profile("flag"),
        flags_present=lambda: {"allow-mcp-p"},
    )
    assert alone("tell y").status == 126 and sent == ["tell x"]


def test_a_probe_served_on_here_and_off_on_the_machine_is_refused_there():
    sent = []
    send = _send({"a": _gate(_profile("off"), sent=sent)}, profile=_profile("on"))
    result = send("tell x")
    assert result.status == 126 and sent == []


def test_a_read_probe_travels_on():
    seen = []

    def run(request):
        seen.append((m._EXPECT_CLASS.get(), m._EXPECT_MODE.get()))
        return Result(0, "", "")

    read = Profile.from_dict(
        {"rule": [{"match": ["has"], "argv": ["true"], "max_positional": 1}]}
    )
    _send({"a": run}, profile=read)("tell x")
    assert seen[0] == ("read", "on")


def test_a_call_marked_off_is_refused_even_where_the_profile_says_off():
    d = decide("has x", _profile("off"), expect=("has",), expect_class="p", expect_mode="off")
    assert not d.allowed and "'off'" in d.reason


def test_a_cached_fan_out_answer_is_not_reused_under_another_mode():
    calls = []

    def part(request):
        calls.append(m._EXPECT_MODE.get())
        return Result(0, f"answer {len(calls)}\n", "")

    ask = fan_out({"a": part}, ttl=30, clock=lambda: 0.0)
    for mode in ("on", "on", "flag"):
        token = m._EXPECT_MODE.set(mode)
        try:
            ask("crowsnest roster")
        finally:
            m._EXPECT_MODE.reset(token)
    assert calls == ["on", "flag"]  # the second "on" came from the cache; "flag" did not


FAKE_SSH = '''
"""Stands in for `ssh ... dest request`: runs the gate as sshd would (SSH_CONNECTION set)."""
import os
import sys

os.environ["SSH_CONNECTION"] = "1.2.3.4 1 5.6.7.8 22"
from hatchway.gate import gate
from hatchway.policy import Profile

FAR = os.environ["FAR_PROBE_MCP"]
PROFILE = Profile.from_dict(
    {
        "classes": {"p": {"mcp": FAR}, "w": {"mcp": "on"}},
        "rule": [
            {"match": ["has"], "argv": ["true"], "class": "p", "max_positional": 1},
            {"match": ["tell"], "argv": ["echo", "TOLD"], "class": "w", "max_positional": 1},
        ],
    }
)
sys.exit(gate(sys.argv[-1], agent="t", profile=PROFILE))
'''


@pytest.mark.parametrize("mark", [False, True])
@pytest.mark.parametrize(
    ("here", "far", "told"), [("on", "on", True), ("on", "off", None), ("flag", "flag", False)]
)
def test_through_ssh_marked_or_not(tmp_path, monkeypatch, mark, here, far, told):
    """End to end through ``ssh_runner`` and a real gate behind a fake ssh."""
    fake = tmp_path / "fake_ssh.py"
    fake.write_text(FAKE_SSH)
    monkeypatch.setenv("FAR_PROBE_MCP", far)
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(tmp_path / "cfg"))
    runner = ssh_runner("far", ssh=[sys.executable, str(fake)], mark=mark)
    result = _send({"far": runner}, profile=_profile(here))("tell x")
    if told is None:  # the far machine never serves the probe: only a mark tells it so
        told = not mark
    assert ("TOLD" in result.out) is told, result
