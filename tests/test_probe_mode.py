"""A probe in a class that is not ``read`` travels with a mode its gate checks; a call marked
``off`` is never run; a cached fan-out answer is kept per expected rule, class and mode
(hatchway#119)."""

import pytest

import hatchway.mcp as m
from hatchway.mcp import Result, fan_out, probe_then_send
from hatchway.policy import Profile, decide


def _profile(probe_mcp):
    """``has`` (the probe) in class ``p`` with ``mcp = probe_mcp``; ``tell`` in class ``w``."""
    return Profile.from_dict(
        {
            "classes": {"p": {"mcp": probe_mcp}, "w": {"mcp": "on"}},
            "rule": [
                {"match": ["has"], "argv": ["has"], "class": "p", "max_positional": 1},
                {"match": ["tell"], "argv": ["tell"], "class": "w", "max_positional": 1},
            ],
        }
    )


def _gate(profile, *, sent, flags=frozenset()):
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
        if d.argv[0] == "has":
            return Result(0, "", "")
        sent.append(request)
        return Result(0, "told", "")

    return run


def _send(machines, **kw):
    return probe_then_send(
        machines,
        probe=lambda r: "has " + r.split()[-1],
        probe_match=["has"],
        none_status=3,
        **kw,
    )


@pytest.mark.parametrize("mode", ["", "off", "confirm", "ON", "maybe"])
def test_a_probe_class_that_is_not_read_without_on_or_flag_is_refused_before_any_machine(mode):
    asked = []
    with pytest.raises(ValueError, match="probe class 'p' is not read"):
        _send({"a": asked.append}, probe_class="p", probe_mode=mode)
    assert asked == []


def test_a_read_probe_takes_no_other_mode():
    with pytest.raises(ValueError, match="a read probe is always served on"):
        _send({"a": lambda r: Result(0, "", "")}, probe_mode="flag")


def test_a_probe_class_at_mcp_off_never_reaches_the_send():
    # before: the probe went out with no mode, so its gate checked none and `tell` was sent
    sent = []
    send = _send({"a": _gate(_profile("off"), sent=sent)}, probe_class="p", probe_mode="on")
    result = send("tell x")
    assert result.status == 126 and sent == []
    assert "mode 'on'" in result.err or "another mode" in result.err


def test_a_flag_probe_needs_the_machines_own_flag_file():
    sent = []
    off = _send({"a": _gate(_profile("flag"), sent=sent)}, probe_class="p", probe_mode="flag")
    assert off("tell x").status == 126 and sent == []
    on = _send(
        {"a": _gate(_profile("flag"), sent=sent, flags=frozenset({"allow-mcp-p"}))},
        probe_class="p",
        probe_mode="flag",
    )
    assert on("tell x").out == "told" and sent == ["tell x"]


def test_a_probe_served_on_where_its_class_is_on_is_sent():
    sent = []
    send = _send({"a": _gate(_profile("on"), sent=sent)}, probe_class="p", probe_mode="on")
    assert send("tell x").out == "told" and sent == ["tell x"]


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
