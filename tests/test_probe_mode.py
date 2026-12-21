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
    return Profile.from_dict(_dict(probe_mcp))


def _dict(probe_mcp):
    return {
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
    kw.setdefault("classes", ("read", "p", "w"))  # the server offers the probe's class
    kw.setdefault("probe", lambda r: "has " + r.split()[-1])
    return probe_then_send(
        machines,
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


def test_flags_given_as_a_string_refuse_the_probe_and_say_why():
    """#157: the operator's flags_present returning a string is a refusal naming the
    flags check, not a probe sent, and not a missing flag file that does exist."""
    sent = []
    send = _send(
        {"a": _gate(_profile("flag"), sent=sent)},
        profile=_profile("flag"),
        flags_present=lambda: "allow-mcp-p",
    )
    result = send("tell x")
    assert result.status == 126 and sent == []
    assert "flags_present check failed (TypeError)" in result.err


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


# hatchway#126: the probe against the served classes, and smaller edges


def test_a_probe_in_a_class_the_server_does_not_offer_is_refused_when_built():
    """Abuse: the probe rule is in ``p``; a server offering only ``w`` never serves ``p``."""
    with pytest.raises(ValueError, match="class 'p' is not one this server offers"):
        _send({"a": lambda r: Result(0, "", "")}, profile=_profile("on"), classes=("w",))


def test_the_offered_classes_default_to_the_profiles_serve_then_reading():
    served = Profile.from_dict({**_dict("on"), "serve": ["p", "w"]})
    _send({"a": lambda r: Result(0, "", "")}, profile=served, classes=None)
    with pytest.raises(ValueError, match=r"not one this server offers \(\['read'\]\)"):
        _send({"a": lambda r: Result(0, "", "")}, profile=_profile("on"), classes=None)


def test_probe_class_may_only_repeat_the_profiles():
    """``read`` for a probe the profile files in ``p`` was accepted before; now refused."""
    with pytest.raises(ValueError, match="files the probe in 'p'"):
        _send({"a": lambda r: Result(0, "", "")}, probe_class="read", profile=_profile("on"))
    assert _send({"a": lambda r: Result(0, "", "")}, probe_class="p", profile=_profile("on"))


def _boom(request):
    raise RuntimeError("operator bug")


@pytest.mark.parametrize(
    ("probe", "said"),
    [(_boom, "the probe failed (RuntimeError)"), (lambda r: None, "gave NoneType")],
)
def test_a_probe_that_raises_or_gives_no_text_is_a_refusal(probe, said):
    asked = []
    send = probe_then_send(
        {"a": asked.append},
        probe=probe,
        probe_match=["has"],
        none_status=3,
        profile=_profile("on"),
        classes=("p",),
        flags_present=lambda: NO_FLAGS,
        default_mode="on",
    )
    result = send("tell x")
    assert result.status == 126 and said in result.err and asked == []


@pytest.mark.parametrize("asked", ["", "   ", "has 'unclosed", "hasx"])
def test_an_empty_unparseable_or_other_probe_is_refused(asked):
    seen = []
    send = probe_then_send(
        {"a": seen.append},
        probe=lambda r: asked,
        probe_match=["has"],
        none_status=3,
        profile=_profile("on"),
        classes=("p",),
        flags_present=lambda: NO_FLAGS,
        default_mode="on",
    )
    result = send("tell x")
    assert result.status == 126 and "is not ['has']" in result.err and seen == []


def test_a_refusal_through_a_tool_says_refused_once():
    from hatchway.mcp import mk_tools

    (tool,) = [
        t
        for t in mk_tools(
            _profile("on"),
            runner=lambda r: Result(126, "", "hatchway: refused: not here\n"),
            classes=("p",),
            flags_present=lambda: NO_FLAGS,
            default_mode="on",
        )
    ]
    assert tool(positional=["x"]) == "refused: not here"


def test_explicit_classes_override_the_profiles_serve():
    served = Profile.from_dict({**_dict("on"), "serve": ["p"]})
    with pytest.raises(ValueError, match="not one this server offers"):
        _send({"a": lambda r: Result(0, "", "")}, profile=served, classes=("w",))


def test_classes_given_as_a_string_are_refused():
    with pytest.raises(TypeError, match="not a string"):
        _send({"a": lambda r: Result(0, "", "")}, profile=_profile("on"), classes="p")


def test_a_raising_probe_is_logged_by_type_and_place_never_its_message(caplog):
    """Its message may quote a withheld argument: neither the caller nor the log gets it."""
    send = _send({"a": lambda r: Result(0, "", "")}, profile=_profile("on"), probe=_quoting)
    result = send("tell PERSONAL-NAME")
    assert "PERSONAL" not in result.err and "the probe failed (KeyError)" in result.err
    assert "PERSONAL" not in caplog.text
    assert "KeyError" in caplog.text and "_quoting" in caplog.text


def _quoting(request):
    raise KeyError(request)


def test_classes_override_serve_both_ways():
    served = Profile.from_dict({**_dict("on"), "serve": ["w"]})
    assert _send({"a": lambda r: Result(0, "", "")}, profile=served, classes=("p",))


# -- the operator's checks: a raise is a refusal, never a raise out of the tool (#144)


def _machines():
    sent = []

    def machine(name, here):
        def run(request):
            if request.startswith("has "):  # "not here" quotes the request, as a command may
                return Result(0 if here else 3, "", "" if here else f"not here: {request}")
            sent.append(name)
            return Result(0, f"done on {name}", "")

        return run

    return {"a": machine("a", False), "b": machine("b", True)}, sent


@pytest.mark.parametrize(
    ("check", "fn"),
    [
        ("confirms", lambda r, a: {}[r]),
        ("is_none", lambda a: {}[a.err]),  # each raises with the request in its message
        ("is_down", lambda a: {}[a.err]),
        ("is_refusal", lambda a: {}[a.err]),
        ("confirms", lambda r, a: _Untruthy(r)),
        ("flags_present", None),
    ],
)
def test_a_check_that_raises_is_a_refusal_naming_only_its_type(check, fn, caplog):
    machines, sent = _machines()
    if check == "flags_present":  # read before any machine is asked
        withheld = "tell " + "SEC" + "RET"  # built, so no source line the log shows quotes it
        send = _send(machines, profile=_profile("flag"), flags_present=lambda: {}[withheld])
    else:
        send = _send(machines, profile=_profile("on"), **{check: fn})
    result = send("tell SECRET")
    assert result.status == 126 and sent == []
    assert result.err.startswith(f"hatchway: refused: the {check} check failed (")
    assert "SECRET" not in result.err and "SECRET" not in caplog.text
    assert f"the {check} check raised" in caplog.text


@pytest.mark.parametrize(
    ("check", "fn", "said"),
    [
        ("confirms", lambda r, a: a.status == 0, "done on b"),
        ("is_none", lambda a: a.err.startswith("not here"), "done on b"),
    ],
)
def test_a_check_that_answers_is_used(check, fn, said):
    machines, sent = _machines()
    assert _send(machines, profile=_profile("on"), **{check: fn})("tell x").out == said
    assert sent == ["b"]


def test_a_chained_raise_logs_neither_message(caplog):
    def chained(request):
        try:
            raise KeyError(request)
        except KeyError as e:
            raise RuntimeError(request) from e

    send = _send({"a": lambda r: Result(0, "", "")}, profile=_profile("on"), probe=chained)
    result = send("tell PERSONAL-NAME")
    assert "the probe failed (RuntimeError)" in result.err
    assert "PERSONAL" not in result.err and "PERSONAL" not in caplog.text


class _Untruthy:
    def __init__(self, request):
        self.request = request

    def __bool__(self):
        raise ValueError(self.request)
