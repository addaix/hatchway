"""The MCP transport: every tool's request is one the gate allows, and abuse is refused."""

from __future__ import annotations

import asyncio
import shlex
from pathlib import Path

import pytest

from hatchway.config import Settings, load_profile
from hatchway.mcp import Result, _page, mk_tools, tool_name
from hatchway.policy import Profile, decide

SAMPLE = Path(__file__).parent / "fixtures" / "profiles" / "sample.toml"


@pytest.fixture
def claude_ai():
    """A small sample profile: the mechanisms, not any product's rules."""
    return load_profile(str(SAMPLE))


def _decided(profile, flags=frozenset()):
    """A runner that decides each request with the profile and records the decision."""
    seen = []

    def run(request):
        d = decide(request, profile, flags_present=frozenset(flags))
        seen.append(d)
        return Result(0 if d.allowed else 126, " ".join(d.argv), d.reason)

    return run, seen


def _tool(tools, name):
    return next(t for t in tools if t.__name__ == name)


def test_every_rule_is_a_uniquely_named_tool(claude_ai):
    tools = mk_tools(
        claude_ai,
        runner=lambda r: Result(0, "", ""),
        classes=(
            "read",
            "handoff",
            "work_request",
            "issue_write",
            "issue_close",
            "session_message",
            "reminder",
            "pile",
            "listen",
            "alerts_write",
        ),
    )
    assert [t.__name__ for t in tools] == [tool_name(r) for r in claude_ai.rules]
    assert "post_handoff" not in {t.__name__ for t in mk_tools(claude_ai, runner=None)}


def test_handoff_is_off_until_its_flag_exists(claude_ai):
    run, _ = _decided(claude_ai)
    post = _tool(mk_tools(claude_ai, runner=run, classes=("handoff",)), "post_handoff")
    assert "switched off" in post(title="t", text="x")


def test_handoff_text_goes_to_stdin_not_argv(claude_ai):
    run, seen = _decided(claude_ai, flags={"allow-handoff"})
    post = _tool(mk_tools(claude_ai, runner=run, classes=("handoff",)), "post_handoff")
    post(title="From the car", text="- decided: ship v1\n- next: $HOME `x`; rm")
    (d,) = seen
    assert d.allowed and d.stdin == "- decided: ship v1\n- next: $HOME `x`; rm"
    assert d.argv[-2:] == ("--title", "From the car")
    assert "--text" not in d.argv
    assert "handoff" in d.argv
    assert "offset" not in post.__signature__.parameters  # paging would publish twice


def test_long_answers_are_paged():
    text = "x" * 25
    first = _page(text, offset=0, max_chars=10)
    assert first.startswith("x" * 10) and "offset=10" in first
    assert "offset" not in _page(text, offset=20, max_chars=10).split("]")[0].split(";")[-1]
    assert _page("short", offset=0, max_chars=10) == "short"


def test_failure_and_refusal_are_said_plainly(claude_ai):
    tools = mk_tools(claude_ai, runner=lambda r: Result(126, "", "hatchway: refused: no\n"))
    assert _tool(tools, "session_triage")() == "refused: no"
    tools = mk_tools(claude_ai, runner=lambda r: Result(1, "", "boom"))
    assert _tool(tools, "session_triage")() == "failed (exit 1): boom"


def test_extends_adds_and_replaces_rules(tmp_path):
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles" / "mine.toml").write_text(
        f'extends = "{SAMPLE}"\n'
        '[[rule]]\nmatch = ["crowsnest", "triage"]\nargv = ["true"]\ntool = "session_triage"\n'
        '[[rule]]\nmatch = ["desk"]\nargv = ["true"]\ntool = "needs_me"\n'
    )
    settings = Settings.from_mapping({}, config_dir=tmp_path, data_dir=tmp_path)
    p = load_profile("mine", settings=settings)
    names = [tool_name(r) for r in p.rules]
    assert names.count("session_triage") == 1 and names[-1] == "needs_me"
    assert next(r for r in p.rules if r.tool == "session_triage").argv == ("true",)
    assert p.instructions and "handoff" in p.classes


def test_served_over_mcp(claude_ai):
    fastmcp = pytest.importorskip("fastmcp")
    from hatchway.mcp import mk_server

    requests = []
    server = mk_server(
        claude_ai,
        runner=lambda r: requests.append(r) or Result(0, "ok", ""),
        classes=("read", "handoff"),
    )

    async def go():
        async with fastmcp.Client(server) as c:
            tools = {t.name: t for t in await c.list_tools()}
            res = await c.call_tool("read_issue", {"number": "7", "repo": "a/b"})
            return tools, res

    tools, res = asyncio.run(go())
    assert tools["read_issue"].inputSchema["required"] == ["number"]
    assert tools["read_issue"].annotations.readOnlyHint is True
    assert tools["post_handoff"].annotations.readOnlyHint is False
    assert res.content[0].text == "ok"
    assert shlex.split(requests[0]) == [
        "gh",
        "issue",
        "view",
        "--repo",
        "a/b",
        "7",
    ]


def test_a_tag_marks_every_tool_and_says_what_to_search_for(claude_ai):
    fastmcp = pytest.importorskip("fastmcp")
    from hatchway.mcp import mk_server

    server = mk_server(
        claude_ai,
        runner=lambda r: Result(0, "ok", ""),
        classes=("read", "handoff"),
        tag="Fleet",
    )

    async def go():
        async with fastmcp.Client(server) as c:
            told = getattr(c, "instructions", None)  # where FastMCP 4 has them
            return await c.list_tools(), told or c.initialize_result.instructions

    tools, instructions = asyncio.run(go())
    assert tools and all(t.description.startswith("Fleet: ") for t in tools)
    assert "search your tools for 'Fleet'" in instructions
    untagged = mk_server(claude_ai, runner=lambda r: Result(0, "ok", ""))
    assert "search your tools" not in (untagged.instructions or "")


def test_the_words_offered_for_the_search_are_the_server_s_own(claude_ai):
    pytest.importorskip("fastmcp")
    from hatchway.mcp import mk_server

    server = mk_server(
        claude_ai,
        runner=lambda r: Result(0, "ok", ""),
        tag="Voice",
        tag_words=("style", "note"),
    )
    assert server.instructions.endswith("(style, note).")
    assert "message)" not in server.instructions


@pytest.fixture
def logged():
    """Every line logged during a test, at the levels a server has by default (not at DEBUG)."""
    import logging

    lines, handler = [], logging.Handler()
    handler.emit = lambda record: lines.append(  # with its traceback
        f"{record.name}: {logging.Formatter().format(record)}"
    )
    loggers = [
        logging.getLogger(),
        logging.getLogger("fastmcp"),
    ]  # it does not pass its lines on
    for logger in loggers:
        logger.addHandler(handler)
    yield lines
    for logger in loggers:
        logger.removeHandler(handler)


def _fastmcp_version() -> int:
    from importlib.metadata import version

    return int(version("fastmcp").partition(".")[0])


def _posted(server, message=None, **params) -> str:
    """The answer to a ``tools/call`` with these ``params``, or to a ``message``, sent over HTTP as they are."""
    from starlette.testclient import TestClient

    call = message or {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    accept = {"accept": "application/json, text/event-stream"}
    app = server.http_app(stateless_http=True, json_response=True)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        return client.post("/mcp", json=call, headers=accept).text


@pytest.fixture
def notes(claude_ai):
    """A server that offers the sample's ``post_handoff``, whose text goes to stdin."""
    pytest.importorskip("fastmcp")
    from hatchway.mcp import mk_server

    return lambda classes=("read", "handoff"): mk_server(
        claude_ai, runner=lambda r: Result(0, "ok", ""), classes=classes
    )


def test_a_refused_call_s_values_are_not_in_the_server_s_log(notes, logged):
    import fastmcp

    server = notes()

    async def go():
        async with fastmcp.Client(server) as c:
            await c.call_tool(
                "post_handoff",
                {"title": ["PRIVATE WORDS"], "wrong_name": "PRIVATE WORDS"},
                raise_on_error=False,
            )

    asyncio.run(go())
    (line,) = [line for line in logged if "Invalid arguments" in line]
    assert "'post_handoff'" in line and "string_type" in line
    assert "unexpected_keyword_argument" in line and "wrong_name" not in line
    if _fastmcp_version() < 4:  # from then on it says the kinds of mistake alone
        assert "title (string_type)" in line and "name withheld (unexpected" in line
    assert not any("PRIVATE WORDS" in line for line in logged)


@pytest.mark.parametrize(
    "params",
    [
        {"name": "post_handoff", "arguments": "PRIVATE"},
        {"name": "post_handoff", "arguments": ["PRIVATE"]},
        {"arguments": {"text": "PRIVATE"}},
        {"name": "post_handoff", "arguments": {"PRIVATE": 1}},
        {"name": "post_handoff", "arguments": {"title": {"PRIVATE": 1}}},
    ],
)
def test_what_a_call_that_cannot_be_read_holds_is_not_in_the_log(notes, logged, params):
    answer = _posted(notes(), **params)
    assert "error" in answer.lower()
    if _fastmcp_version() < 4:  # from then on such a message is not logged
        assert any("detail withheld" in line or "Invalid arguments" in line for line in logged)
    assert not any("PRIVATE" in line for line in logged)


@pytest.mark.parametrize(
    "message",
    [
        {"jsonrpc": "2.0", "id": "PRIVATE", "result": {}},
        {"jsonrpc": "2.0", "id": 77, "result": {"x": "PRIVATE"}},
        {"jsonrpc": "2.0", "id": 77, "error": {"code": 1, "message": "PRIVATE"}},
    ],
)
def test_an_answer_to_nothing_that_was_asked_is_logged_without_what_it_holds(
    notes, logged, message
):
    _posted(notes(), message)
    if _fastmcp_version() < 4:
        assert any("detail withheld" in line for line in logged)
    assert not any("PRIVATE" in line for line in logged)


def test_the_mistakes_in_a_traceback_are_named_without_the_values(notes, logged):
    import logging

    class Wrong(ValueError):
        def errors(self):
            return [{"type": "string_type", "loc": ("title",), "input": "PRIVATE"}]

    notes()
    log = logging.getLogger("fastmcp.server.server")

    class Odd(ValueError):
        errors = ["PRIVATE"]

    class Broken(ValueError):
        def errors(self):
            raise TypeError("PRIVATE")

    for error in (Wrong("PRIVATE"), ValueError("PRIVATE"), Odd("PRIVATE"), Broken("PRIVATE")):
        try:
            raise error
        except ValueError:
            log.exception("Error validating tool 'post_handoff'")
    start = "fastmcp.server.server: Invalid arguments for tool 'post_handoff': "
    assert logged == [start + "title (string_type)", *[start + "detail withheld"] * 3]


def test_the_kinds_of_mistake_alone_are_said_as_they_are(notes, logged):
    import logging

    notes()
    log = logging.getLogger("fastmcp.server.server")
    detail = {"error_count": 1, "error_types": ["string_type"], "input": "PRIVATE"}
    log.warning("Invalid arguments for tool %r: %s", "post_handoff", detail)
    assert logged == [
        "fastmcp.server.server: Invalid arguments for tool 'post_handoff': string_type"
    ]


def test_a_tool_that_is_not_there_is_logged_without_its_name(notes, logged):
    import logging

    notes()
    log = logging.getLogger("mcp.server.lowlevel.server")
    log.warning("Tool '%s' not listed, no validation will be performed", "PRIVATE")
    # some versions of FastMCP drop the line
    assert logged in ([], ["mcp.server.lowlevel.server: Tool: detail withheld"])


def test_a_request_that_is_not_one_is_logged_without_its_id(notes, logged):
    import logging

    notes()
    log = logging.getLogger("mcp.server.stdio")
    log.warning("Rejected malformed request (id %r): %s", "PRIVATE", "Invalid request")
    assert logged == ["mcp.server.stdio: Rejected malformed request: detail withheld"]


def test_a_message_the_event_stream_cannot_read_is_logged_without_it(notes, logged):
    import logging

    notes()
    log = logging.getLogger("mcp.server.sse")
    try:
        raise ValueError("PRIVATE")
    except ValueError:
        log.exception("Failed to parse message")
        log.exception("Something else")
    first, second = [line for line in logged if line.startswith("mcp.server.sse")]
    assert first == "mcp.server.sse: Failed to parse message: detail withheld"
    assert "ValueError" in second, "any other line keeps its traceback"


def test_a_line_that_is_not_the_library_s_is_logged_as_it_is(notes, logged):
    import logging

    class Odd:
        def __str__(self):
            return "Failed to validate request"

    notes()
    logging.warning("Invalid arguments for %s: %s", "my-tool", ["--foo"])
    logging.warning("Failed to validate request signature of %s", "a page")
    logging.warning(Odd())
    assert logged == [
        "root: Invalid arguments for my-tool: ['--foo']",
        "root: Failed to validate request signature of a page",
        "root: Failed to validate request",
    ]


@pytest.mark.parametrize("args", [(), ("f",), ("f", 3), ("f", ["PRIVATE"]), ({"PRIVATE": 1},)])
def test_a_refused_call_logged_in_another_shape_holds_no_detail(notes, logged, args):
    import logging

    notes()
    logging.getLogger("fastmcp.server.server").warning("Invalid arguments PRIVATE", *args)
    (line,) = logged
    assert "detail withheld" in line and "PRIVATE" not in line


@pytest.mark.parametrize(
    "logger", ["fastmcp.server.mixins.mcp_operations", "sse_starlette.sse"]
)
def test_a_server_says_that_a_log_at_debug_holds_what_its_profile_withholds(
    notes, caplog, logger
):
    def said(*classes):
        caplog.clear()
        notes(classes)
        return [r.getMessage() for r in caplog.records if r.name == "hatchway.mcp"]

    assert said("read", "handoff") == [], "not at the default level"
    with caplog.at_level("DEBUG", logger=logger):
        (line,) = said("read", "handoff")
        notes(c for c in ("read", "handoff"))
        assert len(caplog.records) == 2, "whatever kind of iterable the classes are"
        assert logger in line and "post_handoff" in line
        assert said("read") == [], "no rule offered keeps anything out of the log"


def test_routing_and_fallback():
    from hatchway.mcp import UNREACHABLE, routed_runner, with_fallback

    laptop = lambda r: Result(UNREACHABLE, "", "ssh: connect: timed out")
    server = lambda r: Result(0, f"server: {r}", "")
    run = routed_runner(server, {"crowsnest": with_fallback(laptop, server, note="[asleep] ")})
    assert run("gh repo view a/b").out == "server: gh repo view a/b"
    assert run("crowsnest triage").out == "[asleep] server: crowsnest triage"
    up = with_fallback(lambda r: Result(126, "", "refused"), server)
    assert up("crowsnest x").status == 126  # a refusal is an answer, not an outage
    ran = with_fallback(lambda r: Result(255, "", "remote command failed"), server)
    assert ran("crowsnest x").status == 255  # it reached the far side: never run twice
    slow = with_fallback(lambda r: Result(124, "", "no answer after 150s"), server)
    assert slow("crowsnest x").status == 124


def test_fan_out_merges_and_names_the_missing():
    from hatchway.mcp import REFUSED, UNREACHABLE, fan_out

    seen = []

    def machine(name, status=0, out="", err=""):
        def run(r):
            seen.append((name, r))
            return Result(status, out, err)

        return run

    run = fan_out(
        {
            "mac": machine(
                "mac", UNREACHABLE, err="ssh: connect to host: Operation timed out"
            ),
            "tw": machine("tw", out="busy  a\nidle  b\n"),
            "iq": machine("iq", out="idle  c\n"),
            "box": machine("box", out=""),
        }
    )
    got = run("crowsnest roster --brief")
    assert got.status == 0
    assert got.out.splitlines() == [
        "[tw] busy  a",
        "[tw] idle  b",
        "[iq] idle  c",
        "[mac] (did not answer: ssh: connect to host: Operation timed out)",
        "[box] (nothing)",
    ]
    assert sorted(seen) == sorted(
        (n, "crowsnest roster --brief") for n in ("mac", "tw", "iq", "box")
    )

    # a session lives on one machine: the others' failures are named, the answer stands
    one = fan_out(
        {"tw": machine("tw", 1, err="no session named x"), "iq": machine("iq", out="x: ok")}
    )
    assert (
        one("crowsnest recap x").out
        == "[iq] x: ok\n[tw] (failed, exit 1: no session named x)\n"
    )

    # nobody answered: the call fails, naming every part; a refusal everywhere stays one
    none = fan_out(
        {"a": machine("a", UNREACHABLE, err="ssh: connect: refused"), "b": machine("b", 2)}
    )
    r = none("crowsnest roster")
    assert (
        r.status == 2  # the first part that reached its machine
        and "[a] (did not answer" in r.err
        and "[b] (failed, exit 2)" in r.err
    )
    assert fan_out({"a": machine("a", REFUSED, err="no rule")})("x").status == REFUSED

    # a part that raises is a missing part, not a failed call
    def boom(r):
        raise OSError("no ssh binary")

    mixed = fan_out({"a": boom, "b": machine("b", out="ok")})("x")
    assert mixed.status == 0 and "[a] (failed, exit 1: OSError: no ssh binary)" in mixed.out


def test_fan_out_deadline_cache_and_refusal():
    import time as _time

    from hatchway.mcp import BUSY, REFUSED, UNREACHABLE, fan_out

    calls = []

    def fast(r):
        calls.append(r)
        return Result(0, f"n={len(calls)}\n", "")

    def slow(r):
        _time.sleep(2)
        return Result(0, "late\n", "")

    t0 = _time.monotonic()
    got = fan_out({"a": fast, "b": slow}, deadline=0.3, ttl=0)("x")
    assert _time.monotonic() - t0 < 1.5  # the late part is not waited for
    assert got.out == "[a] n=1\n[b] (failed, exit 124: no answer within 0.3s)\n"

    now = [100.0]
    cached = fan_out({"a": fast}, ttl=30, clock=lambda: now[0])
    first = cached("y").out
    assert cached("y").out == first  # pages of one answer hold still
    now[0] += 31
    assert cached("y").out != first  # and expire

    # the Mac asleep does not mask a refusal from the others
    down = lambda r: Result(UNREACHABLE, "", "ssh: connect: refused")
    no = lambda r: Result(REFUSED, "", "no rule")
    assert fan_out({"mac": down, "tw": no}, ttl=0)("x").status == REFUSED
    busy = lambda r: Result(BUSY, "", "another call is running")
    assert (
        "[tw] (busy: another call is running)"
        in fan_out({"tw": busy, "a": fast}, ttl=0)("x").out
    )


def test_reply_template_shapes_a_successful_answer():
    import pytest

    from hatchway.policy import Profile, Rule

    rule = {
        "match": ["annals", "publish"],
        "argv": ["annals", "publish", "-"],
        "class": "handoff",
        "value_flags": [{"names": ["--text"], "free": True}],
        "stdin": "--text",
        "reply": "Paste: read {out}",
    }
    p = Profile.from_dict({"classes": {"handoff": {"mcp": "on"}}, "rule": [rule]})
    ok = mk_tools(p, runner=lambda r: Result(0, "https://x/d/1\n", ""), classes=("handoff",))
    assert ok[0](text="hi") == "Paste: read https://x/d/1"
    failed = mk_tools(p, runner=lambda r: Result(1, "", "boom"), classes=("handoff",))
    assert failed[0](text="hi").startswith("failed (exit 1)")
    with pytest.raises(ValueError, match="only use"):
        Rule.from_dict({**rule, "reply": "{out} {secret}"})


def test_a_text_for_stdin_is_never_logged_even_when_refused(tmp_path, monkeypatch):
    import json as _json

    from hatchway.config import Settings
    from hatchway.gate import gate

    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path))
    settings = Settings(profile=str(SAMPLE))
    req = "correspond send issue --title t --text 'SECRET BODY' github:o/r"
    gate(req, agent="t", profile=str(SAMPLE), settings=settings)
    logged = "".join(p.read_text() for p in tmp_path.rglob("*.jsonl"))
    assert logged and "SECRET BODY" not in logged and "text withheld" in logged
    assert all(_json.loads(line)["decision"] == "refused" for line in logged.splitlines())


AUDIO_TOOLS = {
    "audio_list",
    "audio_play",
    "audio_pause",
    "audio_resume",
    "audio_next",
    "audio_previous",
    "audio_seek",
    "audio_set_speed",
    "audio_status",
}


def test_listening_serves_only_the_nine_audio_tools_by_default():
    p = load_profile("listening")
    names = {t.__name__ for t in mk_tools(p, runner=lambda r: Result(0, "", ""))}
    assert names == AUDIO_TOOLS
    assert p.instructions and "audio_list" in p.instructions


def test_listening_refuses_everything_that_is_not_listening():
    from hatchway.policy import decide

    p = load_profile("listening")
    assert decide("chantey audio-pause", p, flags_present=set()).allowed
    for request in ("crowsnest roster", "gh issue list", "annals post --title x"):
        assert not decide(request, p, flags_present=set()).allowed


# --- a write class over MCP: the caller may be an autonomous client -------------------------


def _write_profile(mode=None):
    from hatchway.policy import Profile

    table = {} if mode is None else {"mcp": mode}
    return Profile.from_dict(
        {
            "classes": {"w": table},
            "rule": [{"match": ["do", "it"], "argv": ["do", "it"], "class": "w"}],
        }
    )


def _calls():
    calls = []
    return calls, lambda req: calls.append(req) or Result(0, "done", "")


def test_a_write_class_is_off_over_mcp_until_its_mcp_flag_exists():
    calls, run = _calls()
    flags = set()
    (do_it,) = mk_tools(
        _write_profile("flag"), runner=run, classes=("w",), flags_present=lambda: flags
    )
    assert "allow-mcp-w" in do_it() and do_it().startswith("refused:")
    assert calls == []  # nothing reached the gate
    flags.add("allow-mcp-w")  # read at each call: no restart
    assert do_it() == "done" and calls == ["do it"]
    flags.clear()
    assert do_it().startswith("refused:") and calls == ["do it"]


def test_flags_given_as_a_string_are_names_not_a_substring():
    """#150: a flags_present that returns a string was read by substring in the tools
    ("allow-mcp-w" in "allow-mcp-write"), so they served a call probe_then_send refuses."""
    calls, run = _calls()
    (do_it,) = mk_tools(
        _write_profile("flag"),
        runner=run,
        classes=("w",),
        flags_present=lambda: "allow-mcp-write",
    )
    # #157: said as what it is, not as a missing flag file that does exist
    with pytest.raises(TypeError, match="not a string"):
        do_it()
    assert calls == []


def test_flags_are_read_only_for_a_class_served_under_flag():
    """#157: a read or ``on`` tool never calls flags_present, so one that fails (here it
    returns None) leaves them served, as on main; a ``flag`` tool still reads it."""
    from hatchway.policy import Profile

    calls, run = _calls()
    read_profile = Profile.from_dict({"rule": [{"match": ["x"], "argv": ["x"]}]})
    (x,) = mk_tools(read_profile, runner=run, flags_present=lambda: None)
    (on,) = mk_tools(
        _write_profile("on"), runner=run, classes=("w",), flags_present=lambda: None
    )
    assert x() == "done" and on() == "done"
    (flagged,) = mk_tools(
        _write_profile("flag"), runner=run, classes=("w",), flags_present=lambda: None
    )
    with pytest.raises(TypeError):
        flagged()
    assert calls == ["x", "do it"]


@pytest.mark.parametrize("flags", ["allow-mcp-write", b"allow-mcp-write"])
def test_every_public_check_reads_flags_one_way(flags):
    """#157: mcp_refusal and decide are public; a string is refused there too, never
    tested by substring."""
    from hatchway.mcp import mcp_refusal
    from hatchway.policy import decide

    profile = _write_profile("flag")
    with pytest.raises(TypeError, match="not a string"):
        mcp_refusal(profile.rules[0], profile, flags_present=flags)
    with pytest.raises(TypeError, match="not a string"):
        decide("do it", profile, flags_present=flags)


def test_mcp_on_serves_without_a_flag_and_off_never():
    calls, run = _calls()
    (on,) = mk_tools(
        _write_profile("on"),
        runner=run,
        classes=("w",),
        flags_present=lambda: set(),
        default_mode="flag",
    )
    assert on() == "done"
    (off,) = mk_tools(
        _write_profile("off"),
        runner=run,
        classes=("w",),
        flags_present=lambda: {"allow-mcp-w"},
    )
    assert "mcp = off" in off() and calls == ["do it"]


def test_reading_needs_no_mcp_flag():
    from hatchway.policy import Profile

    p = Profile.from_dict({"rule": [{"match": ["x"], "argv": ["x"]}]})
    calls, run = _calls()
    (x,) = mk_tools(p, runner=run, flags_present=lambda: set())
    assert x() == "done"


def test_an_unknown_mcp_mode_is_refused_when_the_profile_loads():
    with pytest.raises(ValueError, match="mcp must be one of"):
        _write_profile("sometimes")


def test_a_child_cannot_loosen_the_mcp_mode_of_its_base(tmp_path):
    base = tmp_path / "base.toml"
    base.write_text('name = "base"\n[classes.w]\nmcp = "off"\n')
    child = tmp_path / "child.toml"
    child.write_text(f'extends = "{base}"\n[classes.w]\nmcp = "on"\n')
    with pytest.raises(ValueError, match="only tighten"):
        load_profile(str(child))
    child.write_text(f'extends = "{base}"\n[classes.w]\nmcp = "off"\n')
    assert load_profile(str(child)).classes["w"]["mcp"] == "off"
    base.write_text('name = "base"\n[classes.w]\nmcp = "flag"\n')
    child.write_text(f'extends = "{base}"\n[classes.w]\nmcp = "off"\n')  # tightening is fine
    assert load_profile(str(child)).classes["w"]["mcp"] == "off"


def test_the_bundled_dispatch_class_needs_the_mcp_flag_and_the_listening_one_does_not():
    fleet = load_profile("claude-fleet")
    assert fleet.classes["dispatch"]["mcp"] == "flag"
    assert load_profile("chantey").classes["listen"]["mcp"] == "on"
    assert load_profile("beaconry").classes["alerts_write"]["mcp"] == "on"


def test_the_gate_logs_that_a_call_came_over_mcp_and_who_said_it_was(
    tmp_path, monkeypatch, off_sshd
):
    import json

    from hatchway.gate import gate

    monkeypatch.setenv("HATCHWAY_VIA", "mcp")
    monkeypatch.setenv("HATCHWAY_CLIENT", "id=duet ua=Agent/1\nforged line\x1b[2J")
    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    gate("nonsense request", agent="mcp", profile=_write_profile(), settings=settings)
    (line,) = (tmp_path / "d" / "calls.jsonl").read_text().splitlines()
    record = json.loads(line)
    assert record["via"] == "mcp" and record["client"].startswith("id=duet ua=Agent/1")
    assert "\n" not in record["client"] and "\x1b" not in record["client"]
    monkeypatch.delenv("HATCHWAY_VIA")
    gate("nonsense request", agent="ssh", profile=_write_profile(), settings=settings)
    last = json.loads((tmp_path / "d" / "calls.jsonl").read_text().splitlines()[-1])
    assert "via" not in last and "client" not in last


def test_local_runner_tells_the_gate_it_is_mcp(monkeypatch):
    import hatchway.mcp as m

    seen = {}
    monkeypatch.setattr(
        m,
        "_run_gate",
        lambda argv, *, env, timeout, busy_retries: seen.update(env) or Result(0, "", ""),
    )
    token = m._CLIENT.set("id=x")
    try:
        m.local_runner()("crowsnest triage")
    finally:
        m._CLIENT.reset(token)
    assert seen["HATCHWAY_VIA"] == "mcp" and seen["HATCHWAY_CLIENT"] == "id=x"


def test_a_class_that_says_nothing_follows_the_machines_default():
    calls, run = _calls()
    kw = dict(runner=run, classes=("w",), flags_present=lambda: set())
    (legacy,) = mk_tools(_write_profile(), **kw)  # default_mode "on" in the settings
    assert legacy() == "done"
    (strict,) = mk_tools(_write_profile(), default_mode="flag", **kw)
    assert strict().startswith("refused:")


def test_settings_read_the_mcp_default_and_refuse_a_bad_one():
    assert Settings.from_mapping({}).mcp_default == "on"
    assert Settings.from_mapping({"mcp": {"default": "flag"}}).mcp_default == "flag"
    with pytest.raises(ValueError, match="default must be"):
        Settings.from_mapping({"mcp": {"default": "off"}})


def test_a_child_cannot_move_a_rule_out_of_a_restricted_class(tmp_path):
    base = tmp_path / "base.toml"
    base.write_text(
        'name = "base"\n[classes.w]\nmcp = "off"\n'
        '[[rule]]\nmatch = ["do"]\nargv = ["do"]\nclass = "w"\n'
    )
    child = tmp_path / "child.toml"
    child.write_text(
        f'extends = "{base}"\n[[rule]]\nmatch = ["do"]\nargv = ["do"]\nclass = "read"\n'
    )
    with pytest.raises(ValueError, match="only tighten"):
        load_profile(str(child))
    child.write_text(
        f'extends = "{base}"\n[classes.free]\nmcp = "on"\n'
        '[[rule]]\nmatch = ["do"]\nargv = ["do"]\nclass = "free"\n'
    )
    with pytest.raises(ValueError, match="only tighten"):
        load_profile(str(child))


def test_a_requires_flag_may_not_take_an_mcp_flags_name():
    from hatchway.policy import Profile

    with pytest.raises(ValueError, match="allow-mcp-"):
        Profile.from_dict({"classes": {"w": {"requires_flag": "allow-mcp-w"}}, "rule": []})


def test_the_client_label_has_nothing_unprintable_and_an_inherited_value_is_not_logged(
    monkeypatch,
):
    import hatchway.mcp as m

    seen = {}
    monkeypatch.setattr(
        m,
        "_run_gate",
        lambda argv, *, env, timeout, busy_retries: seen.update(env) or Result(0, "", ""),
    )
    monkeypatch.setenv("HATCHWAY_CLIENT", "inherited")
    m.local_runner()("crowsnest triage")
    assert "HATCHWAY_CLIENT" not in seen
    assert m.client_label() == ""  # no request context here


# --- mcp = "confirm": a person is asked at each call ----------------------------------------


def _confirm_tools(confirmer, **kw):
    calls, run = _calls()
    tools = mk_tools(
        _write_profile("confirm"),
        runner=run,
        classes=("w",),
        flags_present=lambda: {"allow-mcp-w"},  # a flag file does not stand in for a person
        confirmer=confirmer,
        **kw,
    )
    return calls, tools[0]


def test_confirm_runs_only_when_the_confirmer_says_yes_and_shows_it_the_call():
    asked = []
    calls, do_it = _confirm_tools(lambda q: asked.append(q) or True)
    assert do_it() == "done" and calls == ["do it"]
    assert len(asked) == 1 and "do it" in asked[0] and "class 'w'" in asked[0]


def test_confirm_refuses_on_no_and_nothing_reaches_the_gate():
    calls, do_it = _confirm_tools(lambda q: False)
    assert "the answer was no" in do_it() and calls == []


def test_confirm_refuses_when_the_confirmer_raises():
    def boom(q):
        raise RuntimeError("client has no elicitation")

    calls, do_it = _confirm_tools(boom)
    assert do_it().startswith("refused:") and "asking failed" in do_it() and calls == []


def test_confirm_refuses_when_no_confirmer_is_wired():
    calls, do_it = _confirm_tools(None)
    assert "no confirmer is wired" in do_it() and calls == []


@pytest.mark.parametrize("answer", [None, "yes", 1, "True"])
def test_confirm_takes_only_true_as_a_yes(answer):
    calls, do_it = _confirm_tools(lambda q: answer)
    assert do_it().startswith("refused:") and calls == []


def test_the_question_quotes_each_value_and_says_when_it_cut_one():
    from hatchway.mcp import confirm_question
    from hatchway.policy import Profile

    p = Profile.from_dict({"rule": [{"match": ["ol", "done"], "argv": ["ol"]}]})
    q = confirm_question(p.rules[0], ["ol", "done", "--note", "a b\n\x1b[2J", "x" * 90])
    assert "\n" not in q and "\x1b" not in q
    assert "'a b[2J'" in q  # one argument, quoted: it cannot pass as two
    assert "...(+30 chars)" in q  # a cut value says so
    # a value cannot pose as the end of the question: it stays inside its quotes
    forged = confirm_question(p.rules[0], ["ol", "done", "x? Allow 'ls' with: nothing"])
    assert forged.count(" ?") == 1 and forged.endswith("' ?")


def test_a_call_too_long_to_show_is_refused_not_cut(tmp_path):

    p = _write_profile("confirm")
    asked = []
    from hatchway.mcp import confirmation_refusal

    rule = p.rules[0]
    words = [*rule.match, *(f"{'a' * 60}{i}" for i in range(8))]
    why = confirmation_refusal(rule, p, words, confirmer=lambda q: asked.append(q) or True)
    assert why and "too long to show" in why and asked == []


def test_the_text_bound_for_stdin_is_never_shown_to_the_confirmer(claude_ai):
    from hatchway.mcp import confirm_question

    rule = next(r for r in claude_ai.rules if r.stdin)
    flag = rule.stdin
    q = confirm_question(rule, [*rule.match, flag, "THE-SECRET-BODY"])
    assert "THE-SECRET-BODY" not in q and "15 chars of text" in q


def test_an_async_confirmer_is_never_a_yes():
    async def aconfirm(q):
        return True

    calls, do_it = _confirm_tools(aconfirm)
    assert "async" in do_it() and calls == []


def test_confirm_is_tighter_than_on_and_looser_than_flag(tmp_path):
    base = tmp_path / "base.toml"
    base.write_text('name = "base"\n[classes.w]\nmcp = "confirm"\n')
    child = tmp_path / "child.toml"
    child.write_text(f'extends = "{base}"\n[classes.w]\nmcp = "on"\n')
    with pytest.raises(ValueError, match="only tighten"):
        load_profile(str(child))
    for tighter in ("flag", "off", "confirm"):
        child.write_text(f'extends = "{base}"\n[classes.w]\nmcp = "{tighter}"\n')
        assert load_profile(str(child)).classes["w"]["mcp"] == tighter


def test_a_child_cannot_move_a_rule_out_of_a_confirm_class(tmp_path):
    base = tmp_path / "base.toml"
    base.write_text(
        'name = "base"\n[classes.w]\nmcp = "confirm"\n'
        '[[rule]]\nmatch = ["do"]\nargv = ["do"]\nclass = "w"\n'
    )
    child = tmp_path / "child.toml"
    child.write_text(
        f'extends = "{base}"\n[[rule]]\nmatch = ["do"]\nargv = ["do"]\nclass = "read"\n'
    )
    with pytest.raises(ValueError, match="only tighten"):
        load_profile(str(child))


def test_the_machine_default_may_be_confirm(tmp_path):
    calls, run = _calls()
    (do_it,) = mk_tools(
        _write_profile(),  # the class says nothing: the machine's default applies
        runner=run,
        classes=("w",),
        flags_present=lambda: set(),
        default_mode="confirm",
    )
    assert "no confirmer is wired" in do_it() and calls == []
    assert Settings.from_mapping({"mcp": {"default": "confirm"}}).mcp_default == "confirm"


# --- ssh_runner carries the via/client marker to the far gate -------------------------------


def test_ssh_marker_round_trip_reaches_the_far_gates_log(tmp_path, monkeypatch):
    import json

    import hatchway.mcp as m
    from hatchway.gate import gate

    sent = []
    monkeypatch.setattr(
        m, "_run_gate", lambda argv, **kw: sent.append(argv) or Result(0, "", "")
    )
    token = m._CLIENT.set("auth=duet claimed=a b\nforged\x1b[2J")
    try:
        m.ssh_runner("far", mark=True)("do it")
        m.ssh_runner("far")("do it")  # off by default: the old wire format
    finally:
        m._CLIENT.reset(token)
    marked, plain = sent[0][-1], sent[1][-1]
    assert plain == "do it" and marked.startswith("HATCHWAY-MARK:")
    assert (
        "\n" not in marked and "\x1b" not in marked and " " in marked
    )  # one word, then the request
    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    profile = _write_profile()
    d = decide(marked.partition(" ")[2], profile)
    assert d.allowed  # the request the gate decides is the unmarked one
    gate(marked, agent="ssh", profile=profile, settings=settings)
    gate(
        marked.partition(" ")[0] + " nonsense", agent="ssh", profile=profile, settings=settings
    )
    lines = (tmp_path / "d" / "calls.jsonl").read_text().splitlines()
    record, refused = json.loads(lines[-2]), json.loads(lines[-1])
    assert record["via"] == "mcp" and "client" not in record
    assert record["relayed_client"].startswith("auth=duet claimed=a b")
    assert refused["decision"] == "refused" and refused["request"] == "nonsense"
    assert record["request"] == "do it" and "\n" not in record["relayed_client"]


def test_a_marker_never_changes_what_the_gate_decides(tmp_path):
    from hatchway.gate import mark_request, split_mark

    assert split_mark(mark_request("crowsnest --brief", "x")) == (
        "crowsnest --brief",
        "mcp",
        "x",
    )
    huge = "HATCHWAY-MARK:mcp:" + "a" * 5000 + " ol"
    assert split_mark(huge) == (huge, "", "")  # an overlong marker is not one
    for odd in ("HATCHWAY-MARK:mcp:x", "HATCHWAY-MARK:other ol", "do it"):
        assert split_mark(odd)[1] == ""  # no marker word, or nothing after it: left as it is


@pytest.mark.parametrize("extra,mark", [([], False), (["--mark"], True)])
def test_cli_mark_reaches_the_ssh_runner(monkeypatch, extra, mark):
    import hatchway.mcp as m
    from hatchway.__main__ import main

    seen = {}

    def fake_ssh_runner(destination, **kw):
        seen.update(kw, destination=destination)
        return lambda request: None

    monkeypatch.setattr(m, "ssh_runner", fake_ssh_runner)
    argv = ["mcp", "--ssh", "far", "--profile", "claude-fleet", "--list", *extra]
    assert main(argv) == 0
    assert seen["destination"] == "far" and seen["mark"] is mark


def test_cli_mark_without_ssh_is_refused():
    from hatchway.__main__ import main

    with pytest.raises(SystemExit):
        main(["mcp", "--mark", "--list"])


def test_a_long_non_ascii_client_label_still_makes_a_marker_the_gate_reads():
    from hatchway.gate import mark_request, split_mark

    request, via, client = split_mark(mark_request("ol", "\U0001f600" * 160))
    assert (request, via) == ("ol", "mcp") and set(client) == {"\U0001f600"}


def test_a_read_tool_cannot_spell_a_longer_unserved_rule():
    """The gate picks the rule with the longest match, and a read tool's positional values
    could supply its next words: ``gh_issue(args=["close", "5"])`` would run ``gh issue
    close``, whose class is not served. Such a call is refused before anything runs."""
    from hatchway.policy import Profile

    profile = Profile.from_dict(
        {
            "rule": [
                {
                    "tool": "gh_issue",
                    "match": ["gh", "issue"],
                    "argv": ["gh", "issue"],
                    "max_positional": 3,
                },
                {
                    "tool": "gh_close",
                    "match": ["gh", "issue", "close"],
                    "argv": ["gh", "issue", "close"],
                    "class": "w",
                    "max_positional": 1,
                },
            ],
            "classes": {"w": {"requires_flag": "allow-w", "mcp": "off"}},
        }
    )
    ran = []
    tools = mk_tools(
        profile, runner=lambda r: ran.append(r) or Result(0, "ok", ""), flags_present=frozenset
    )
    read = _tool(tools, "gh_issue")
    assert read(args=["close", "5"]).startswith("refused:") and not ran
    assert read(args=["view", "5"]) == "ok" and ran == ["gh issue view 5"]


def test_the_local_runner_waits_as_long_as_the_loaded_settings_say(monkeypatch):
    """Killing the gate before its own busy_wait + timeout lets its command run on while the
    freed lock admits the next call: the default wait follows the loaded settings."""
    from hatchway import mcp

    seen = {}
    monkeypatch.setattr(mcp, "load_settings", lambda: Settings(busy_wait=300, timeout=600))
    monkeypatch.setattr(
        mcp, "_run_gate", lambda argv, **kw: seen.update(kw) or Result(0, "", "")
    )
    run = mcp.local_runner()
    run("x")
    assert seen["timeout"] == 300 + 600 + mcp.GATE_MARGIN_S
    # read at each call, as the gate reads it: a later edit of the settings is followed
    monkeypatch.setattr(mcp, "load_settings", lambda: Settings(busy_wait=10, timeout=20))
    run("x")
    assert seen["timeout"] == 10 + 20 + mcp.GATE_MARGIN_S


# --- the rule a tool was built from travels with its request ---------------------------------


def _longer_rule_profile():
    """``gh issue view`` (read) with a longer ``gh issue view close`` (class ``w``) under it."""
    from hatchway.policy import Profile

    return Profile.from_dict(
        {
            "classes": {"w": {"requires_flag": "allow-w"}},
            "rule": [
                {
                    "match": ["gh", "issue", "view"],
                    "argv": ["echo", "view"],
                    "max_positional": 3,
                    "positional_pattern": "[a-z0-9]+",
                },
                {
                    "match": ["gh", "issue", "view", "close"],
                    "argv": ["echo", "close"],
                    "class": "w",
                    "max_positional": 1,
                    "positional_pattern": "[0-9]+",
                },
            ],
        }
    )


def test_a_tool_tells_its_runner_which_rule_it_was_built_from():
    import hatchway.mcp as m
    from hatchway.policy import Profile

    seen = []

    def run(request):
        seen.append(m._EXPECT.get())
        return Result(0, "ok", "")

    profile = Profile.from_dict(
        {"rule": [{"match": ["gh", "issue", "view"], "argv": ["echo"], "max_positional": 1}]}
    )
    (tool,) = mk_tools(profile, runner=run)
    tool(name="5")
    assert seen == [("gh", "issue", "view")] and m._EXPECT.get() == ()  # reset after


def test_local_runner_hands_the_expected_rule_to_the_gate_and_never_an_inherited_one(
    monkeypatch,
):
    import hatchway.mcp as m

    seen = {}
    monkeypatch.setattr(
        m,
        "_run_gate",
        lambda argv, *, env, timeout, busy_retries: seen.update(env) or Result(0, "", ""),
    )
    monkeypatch.setenv("HATCHWAY_EXPECT", "inherited")
    m.local_runner()("crowsnest triage")
    assert "HATCHWAY_EXPECT" not in seen
    token = m._EXPECT.set(("gh", "issue", "view"))
    try:
        m.local_runner()("gh issue view 5")
    finally:
        m._EXPECT.reset(token)
    assert seen["HATCHWAY_EXPECT"] == "gh issue view"


def test_the_far_gate_refuses_a_request_its_profile_decides_with_a_longer_rule(tmp_path):
    """The served copy of the profile has only ``gh issue view``; the far one also has a
    longer write rule, whose flag is present there. Marked with the tool's rule, the call is
    refused instead of closing the issue."""
    import json

    import hatchway.mcp as m
    from hatchway.gate import REFUSED, gate

    sent = []
    m_run_gate = m._run_gate
    try:
        m._run_gate = lambda argv, **kw: sent.append(argv[-1]) or Result(0, "", "")
        token = m._EXPECT.set(("gh", "issue", "view"))
        try:
            m.ssh_runner("far", mark=True)("gh issue view close 5")
        finally:
            m._EXPECT.reset(token)
    finally:
        m._run_gate = m_run_gate
    (marked,) = sent
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "allow-w").touch()  # the far machine has the write class switched on
    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    assert "allow-w" in settings.flags_present()
    far = _longer_rule_profile()
    assert decide("gh issue view close 5", far, flags_present=frozenset({"allow-w"})).allowed
    assert gate(marked, agent="ssh", profile=far, settings=settings) == REFUSED
    record = json.loads((tmp_path / "d" / "calls.jsonl").read_text().splitlines()[-1])
    assert record["decision"] == "refused" and "another rule than the tool" in record["reason"]
    assert "close" not in record["reason"]  # the far rule is never named to the caller
    assert record["expect"] == "gh issue view"


def test_the_expected_rule_lets_the_request_it_names_through(tmp_path):
    from hatchway.gate import gate, mark_request

    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    marked = mark_request("gh issue view abc", "x", expect=["gh", "issue", "view"])
    assert gate(marked, agent="ssh", profile=_longer_rule_profile(), settings=settings) == 0


def test_the_gate_reads_the_local_runners_expected_rule(tmp_path, monkeypatch, off_sshd):
    from hatchway.gate import REFUSED, gate

    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "allow-w").touch()
    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    monkeypatch.setenv("HATCHWAY_EXPECT", "gh issue view")
    far = _longer_rule_profile()
    assert (
        gate("gh issue view close 5", agent="mcp", profile=far, settings=settings) == REFUSED
    )
    monkeypatch.delenv("HATCHWAY_EXPECT")
    assert gate("gh issue view close 5", agent="mcp", profile=far, settings=settings) == 0


@pytest.mark.parametrize(
    "word",
    [
        "HATCHWAY-MARK:mcp:x:expect=",  # an empty rule
        "HATCHWAY-MARK:mcp:x:expect=%22",  # an unbalanced quote
        "HATCHWAY-MARK:mcp:x:other=1",  # a field this gate does not know
        "HATCHWAY-MARK:mcp:x:expect=ol:by=x",  # a known part, then an unknown one
        "HATCHWAY-MARK:mcp:x:expect=ol:expect=ol",  # a part given twice
    ],
)
def test_a_marker_part_the_gate_cannot_read_leaves_the_word_to_be_refused(word):
    from hatchway.gate import parse_mark

    assert parse_mark(f"{word} ol") == (f"{word} ol", "", "", (), "", "")


def test_a_long_label_is_shortened_but_the_expected_rule_is_kept():
    from hatchway.gate import MARK_MAX_CHARS, mark_request, parse_mark

    marked = mark_request("gh issue view 5", "a" * 5000, expect=["gh", "issue", "view"])
    assert len(marked.partition(" ")[0]) <= MARK_MAX_CHARS
    mark = parse_mark(marked)
    assert mark.expect == ("gh", "issue", "view") and mark.request == "gh issue view 5"


def test_a_claimed_authenticated_id_over_ssh_never_lands_in_client(tmp_path):
    """Anyone holding the key can write ``auth=...`` into a marker: it is logged apart."""
    import json

    from hatchway.gate import gate, mark_request

    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    gate(
        mark_request("nonsense", "auth=claude-ai-connector"),
        agent="ssh",
        profile=_write_profile(),
        settings=settings,
    )
    record = json.loads((tmp_path / "d" / "calls.jsonl").read_text().splitlines()[-1])
    assert "client" not in record and record["relayed_client"] == "auth=claude-ai-connector"


def test_fan_out_parts_see_the_calls_client_and_expected_rule():
    import hatchway.mcp as m

    seen = []

    def part(request):
        seen.append((m._CLIENT.get(), m._EXPECT.get()))
        return Result(0, "x\n", "")

    run = m.fan_out({"a": part, "b": part}, ttl=0)
    tokens = m._CLIENT.set("id=x"), m._EXPECT.set(("ol",))
    try:
        run("ol")
    finally:
        m._EXPECT.reset(tokens[1])
        m._CLIENT.reset(tokens[0])
    assert seen == [("id=x", ("ol",))] * 2


@pytest.fixture
def off_sshd(monkeypatch):
    """The test process as the gate run by local_runner: no SSH_CONNECTION."""
    monkeypatch.delenv("SSH_CONNECTION", raising=False)


def test_a_far_profile_with_only_a_broader_rule_refuses_too(tmp_path, off_sshd):
    """Profiles that drift apart refuse; they never run something else."""
    from hatchway.policy import Profile

    broad = Profile.from_dict(
        {"rule": [{"match": ["gh"], "argv": ["echo"], "max_positional": 3}]}
    )
    assert decide("gh issue view", broad).allowed
    d = decide("gh issue view", broad, expect=["gh", "issue", "view"])
    assert not d.allowed and "another rule than the tool" in d.reason


def test_expect_given_as_a_string_is_a_programming_error():
    with pytest.raises(TypeError, match="not a string"):
        decide("do it", _write_profile(), expect="do it")


@pytest.mark.parametrize(
    "word", ["HATCHWAY-MARK:mcp:x:other=1", "HATCHWAY-MARK:mcp:" + "a" * 2000]
)
def test_an_unreadable_marker_is_refused_with_a_reason_that_says_so(tmp_path, word, off_sshd):
    import json

    from hatchway.gate import REFUSED, gate

    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    assert (
        gate(f"{word} do it", agent="ssh", profile=_write_profile(), settings=settings)
        == REFUSED
    )
    record = json.loads((tmp_path / "d" / "calls.jsonl").read_text().splitlines()[-1])
    assert "marker word this gate cannot read" in record["reason"]


def test_behind_sshd_the_runners_environment_is_never_believed(tmp_path, monkeypatch):
    """A server's AcceptEnv or a key's environment= could set them: a claimed auth= stays out."""
    import json

    from hatchway.gate import gate

    monkeypatch.setenv("SSH_CONNECTION", "10.0.0.9 5000 10.0.0.1 22")
    monkeypatch.setenv("HATCHWAY_VIA", "mcp")
    monkeypatch.setenv("HATCHWAY_CLIENT", "auth=claude-ai-connector")
    monkeypatch.setenv("HATCHWAY_EXPECT", "not this")
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "allow-w").touch()
    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    far = _longer_rule_profile()
    assert gate("gh issue view abc", agent="ssh", profile=far, settings=settings) == 0
    record = json.loads((tmp_path / "d" / "calls.jsonl").read_text().splitlines()[-1])
    assert "client" not in record and "via" not in record and "expect" not in record


def test_local_runner_passes_the_gate_no_ssh_variable(monkeypatch):
    import hatchway.mcp as m

    seen = {}
    monkeypatch.setattr(
        m,
        "_run_gate",
        lambda argv, *, env, timeout, busy_retries: seen.update(env) or Result(0, "", ""),
    )
    monkeypatch.setenv("SSH_CONNECTION", "10.0.0.9 5000 10.0.0.1 22")
    monkeypatch.setenv("SSH_CLIENT", "10.0.0.9 5000 22")
    m.local_runner()("crowsnest triage")
    assert not [k for k in seen if k.startswith("SSH_") and k != "SSH_ORIGINAL_COMMAND"]


def test_expect_is_read_once_and_a_string_is_refused_before_anything_else():
    with pytest.raises(TypeError, match="not a string"):
        decide("zzz", _write_profile(), expect="zzz")  # no rule matches: still an error
    words = (w for w in ["gh", "issue", "view"])  # a generator: consumed once, still named
    d = decide("gh issue view close 5", _longer_rule_profile(), expect=words)
    assert not d.allowed and d.reason.endswith("the tool's 'gh issue view'")
    ok = decide(
        "gh issue view abc", _longer_rule_profile(), expect=iter(["gh", "issue", "view"])
    )
    assert ok.allowed


def test_the_logged_expect_is_printable(tmp_path, off_sshd):
    import json

    from hatchway.gate import gate, mark_request

    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    marked = mark_request("do it", "x", expect=["do\x1b[2J", "it"])
    gate(marked, agent="ssh", profile=_write_profile(), settings=settings)
    record = json.loads((tmp_path / "d" / "calls.jsonl").read_text().splitlines()[-1])
    assert "\x1b" not in record["expect"]


# --- runners for a request exactly one machine can carry out (#92) -------------------


def _machine(name, *, has, sent, status_if_not=3, slow=0.0):
    """A machine: ``has X`` answers 0 when it has it; anything else is the real request."""
    import time as _time

    def run(request):
        if slow:
            _time.sleep(slow)
        if request.startswith("has "):
            return Result(0 if has else status_if_not, "", "" if has else "not here")
        sent.append(name)
        return Result(0, f"done on {name}", "")

    return run


#: the server's profile for the probes below: one read rule, ``has NAME``
_HAS = Profile.from_dict({"rule": [{"match": ["has"], "argv": ["has"], "max_positional": 1}]})


def _probe(request):
    return "has " + request.split()[-1]


def test_probe_then_send_sends_only_to_the_one_machine_that_has_it():
    from hatchway.mcp import probe_then_send

    sent = []
    machines = {n: _machine(n, has=n == "b", sent=sent) for n in "abc"}
    result = probe_then_send(
        machines, probe=_probe, probe_match=["has"], profile=_HAS, none_status=3
    )("tell x")
    assert (result.status, result.out, sent) == (0, "done on b", ["b"])


@pytest.mark.parametrize(
    "answers,status,head",
    [
        ({"a": True, "b": True}, 126, "more than one machine said yes"),
        ({"a": True, "b": "down"}, 126, "another could not be checked"),
        ({"a": True, "b": "refused"}, 126, "another could not be checked"),
        ({"a": False, "b": False}, 3, "No machine has it"),
        ({"a": "refused", "b": "refused"}, 126, "Every machine refused"),
        # no yes, and one could not answer: never "no machine has it"
        ({"a": False, "b": "down"}, 255, "not every one could be checked"),
        ({"a": "down", "b": "down"}, 255, "not every one could be checked"),
        ({"a": False, "b": "refused"}, 126, "not every one could be checked"),
    ],
)
def test_probe_then_send_sends_nothing_unless_exactly_one_machine_is_sure(
    answers, status, head
):
    from hatchway.mcp import UNREACHABLE, probe_then_send

    sent = []

    def machine(name, answer):
        def run(request):
            if not request.startswith("has "):
                sent.append(name)
                return Result(0, "done", "")
            if answer == "down":
                return Result(UNREACHABLE, "", "ssh: connect to host: timed out")
            if answer == "refused":
                return Result(126, "", "hatchway: refused: class 'w' is switched off")
            return Result(0 if answer else 3, "", "" if answer else "not here")

        return run

    machines = {n: machine(n, a) for n, a in answers.items()}
    result = probe_then_send(
        machines, probe=_probe, probe_match=["has"], profile=_HAS, none_status=3
    )("tell x")
    assert sent == [] and result.status == status and head in result.err
    assert all(f"[{n}]" in result.err for n in answers)


def test_a_yes_for_something_else_is_not_the_machine():
    from hatchway.mcp import probe_then_send

    sent = []
    machines = {
        "a": _machine("a", has=True, sent=sent),
        "b": _machine("b", has=False, sent=sent),
    }
    result = probe_then_send(
        machines,
        probe=_probe,
        probe_match=["has"],
        profile=_HAS,
        none_status=3,
        confirms=lambda request, yes: False,
    )("tell x")
    assert sent == [] and "for something else" in result.err


def test_a_send_that_runs_late_says_it_may_have_run():
    from hatchway.mcp import LATE, probe_then_send

    def slow_sender(request):
        if request.startswith("has "):
            return Result(0, "", "")
        import time as _time

        _time.sleep(1)
        return Result(0, "done", "")

    result = probe_then_send(
        {"a": slow_sender},
        probe=_probe,
        probe_match=["has"],
        profile=_HAS,
        none_status=3,
        send_deadline=0.1,
    )("tell x")
    assert result.status == LATE and "may still run" in result.err


def test_first_to_accept_answers_with_the_first_yes_without_waiting_for_the_rest():
    import time as _time

    from hatchway.mcp import first_to_accept

    sent = []
    machines = {
        "slow": _machine("slow", has=False, sent=sent, slow=2.0),
        "fast": lambda r: Result(0, "found", ""),
    }
    start = _time.monotonic()
    result = first_to_accept(machines, none_status=3, deadline=5)("job x")
    assert result.out == "found" and _time.monotonic() - start < 1.5


def test_first_to_accept_names_every_machine_when_none_has_it():
    from hatchway.mcp import UNREACHABLE, first_to_accept

    machines = {
        "a": lambda r: Result(3, "", "no job x here"),
        "b": lambda r: Result(UNREACHABLE, "", "ssh: connect to host b: timed out"),
    }
    result = first_to_accept(machines, none_status=3)("job x")
    # b could not answer, so "nowhere" would be a guess: not none_status
    assert result.status == UNREACHABLE
    assert "[a] no job x here" in result.err and "[b] did not answer" in result.err
    machines["b"] = lambda r: Result(3, "", "no job x there")
    assert first_to_accept(machines, none_status=3)("job x").status == 3
    machines["c"] = lambda r: Result(126, "", "hatchway: refused: no rule allows 'job x'")
    assert first_to_accept(machines, none_status=3)("job x").status == 126


def test_the_combinators_carry_the_calls_context_to_every_machine():
    import hatchway.mcp as m

    seen = []

    def part(request):
        seen.append((request.split()[0], m._EXPECT.get()))
        if request.startswith("has "):
            return Result(0, "", "")  # the one machine has it: the request is sent
        if request.startswith("job "):
            # "not here" from both: first_to_accept then waits for every part, so no part
            # appends after the clear below (an early "yes" let the other one race it)
            return Result(3, "", "not here")
        return Result(0, "ok", "")

    token = m._EXPECT.set(("tell",))
    try:
        m.first_to_accept({"a": part, "b": part}, none_status=3)("job x")
        assert seen == [("job", ("tell",))] * 2
        seen.clear()
        m.probe_then_send(
            {"a": part}, probe=_probe, probe_match=["has"], profile=_HAS, none_status=3
        )("tell x")
    finally:
        m._EXPECT.reset(token)
    # the probe expects its own (read) rule, the request the caller's
    assert seen == [("has", ("has",)), ("tell", ("tell",))]


@pytest.mark.parametrize("status", [0, 1, 2, 75, 124, 126, 127, 255])
def test_a_none_status_that_means_something_else_on_the_way_is_refused(status):
    """A machine that was down, late, refused or raised must never read as "not here"."""
    from hatchway.mcp import first_to_accept, probe_then_send

    machines = {"a": lambda r: Result(0, "", "")}
    with pytest.raises(ValueError, match="none_status"):
        probe_then_send(
            machines, probe=_probe, probe_match=["has"], profile=_HAS, none_status=status
        )
    with pytest.raises(ValueError, match="none_status"):
        first_to_accept(machines, none_status=status)


def test_no_runners_or_a_bad_probe_match_is_an_error():
    from hatchway.mcp import first_to_accept, probe_then_send

    with pytest.raises(ValueError, match="no runners"):
        probe_then_send({}, probe=_probe, probe_match=["has"], profile=_HAS, none_status=3)
    with pytest.raises(ValueError, match="no runners"):
        first_to_accept({}, none_status=3)
    for bad in ("has", []):
        with pytest.raises(ValueError, match="probe_match"):
            probe_then_send(
                {"a": lambda r: Result(0, "", "")},
                probe=_probe,
                probe_match=bad,
                none_status=3,
                profile=_HAS,
            )


def _gate(profile, *, has, sent, name):
    """A machine's gate, in process: ``policy.decide`` with the expected rule, then a fake run."""
    import hatchway.mcp as m
    from hatchway.policy import decide

    def run(request):
        decision = decide(
            request, profile, flags_present=frozenset({"allow-w"}), expect=m._EXPECT.get()
        )
        if not decision.allowed:
            return Result(126, "", f"hatchway: refused: {decision.reason}")
        if decision.argv[0] == "has":
            return Result(0 if has else 3, "", "" if has else "not here")
        sent.append(name)
        return Result(0, f"told on {name}", "")

    return run


def test_probe_then_send_works_under_a_real_tool_and_gate():
    """Through ``mk_tool``: the probe passes each gate's expected-rule check as a read."""
    from hatchway.mcp import probe_then_send
    from hatchway.policy import Profile

    profile = Profile.from_dict(
        {
            "classes": {"w": {"requires_flag": "allow-w", "mcp": "on"}},
            "rule": [
                {
                    "match": ["has"],
                    "argv": ["has"],
                    "positional_pattern": "[a-z]+",
                    "max_positional": 1,
                },
                {
                    "match": ["tell"],
                    "argv": ["tell"],
                    "class": "w",
                    "positional_pattern": "[a-z]+",
                    "max_positional": 1,
                },
            ],
        }
    )
    sent = []
    machines = {
        "a": _gate(profile, has=False, sent=sent, name="a"),
        "b": _gate(profile, has=True, sent=sent, name="b"),
    }
    runner = probe_then_send(
        machines,
        probe=lambda r: "has " + r.split()[-1],
        probe_match=["has"],
        profile=_HAS,
        none_status=3,
    )
    tools = {
        t.__name__: t
        for t in mk_tools(
            profile, runner=runner, classes=("w",), flags_present=lambda: frozenset()
        )
    }
    assert tools["tell"](name="x") == "told on b" and sent == ["b"]


def test_is_none_asks_for_more_than_the_status():
    """A status equal to none_status without the command's own words is not "not here"."""
    from hatchway.mcp import probe_then_send

    sent = []
    machines = {
        "a": lambda r: Result(3, "", "some other failure"),
        "b": _machine("b", has=True, sent=sent),
    }
    result = probe_then_send(
        machines,
        probe=_probe,
        probe_match=["has"],
        profile=_HAS,
        none_status=3,
        is_none=lambda r: "not here" in r.err,
    )("tell x")
    assert sent == [] and "could not be checked" in result.err
    assert result.status == 126  # ambiguous: a yes beside an unchecked machine


def test_first_to_accept_never_says_nowhere_when_a_part_may_still_run():
    import time as _time

    from hatchway.mcp import LATE, UNREACHABLE, first_to_accept

    gone = lambda r: Result(3, "", "not here")
    down = lambda r: Result(UNREACHABLE, "", "ssh: connect to host b: timed out")

    def slow(r):
        _time.sleep(1)
        return Result(3, "", "not here")

    assert (
        first_to_accept({"a": gone, "b": slow}, none_status=3, deadline=0.2)("x").status
        == LATE
    )
    assert first_to_accept({"a": gone, "b": down}, none_status=3)("x").status == UNREACHABLE
    usage = lambda r: Result(2, "", "usage: x [-h]")
    assert first_to_accept({"a": gone, "b": usage}, none_status=3)("x").status == 2


def test_a_late_probe_beside_a_yes_sends_nothing_and_no_probe_says_nowhere():
    import time as _time

    from hatchway.mcp import LATE, probe_then_send

    sent = []

    def slow(request):
        _time.sleep(1)
        return Result(3, "", "not here")

    yes = {"a": _machine("a", has=True, sent=sent), "b": slow}
    send = probe_then_send(
        yes, probe=_probe, probe_match=["has"], profile=_HAS, none_status=3, probe_deadline=0.2
    )
    assert send("tell x").status == 126 and sent == []
    none = {"a": _machine("a", has=False, sent=sent), "b": slow}
    send = probe_then_send(
        none,
        probe=_probe,
        probe_match=["has"],
        profile=_HAS,
        none_status=3,
        probe_deadline=0.2,
    )
    assert send("tell x").status == LATE and sent == []


def test_the_send_waits_for_its_runner_by_default():
    """No deadline of its own: a long write is not abandoned (and then repeated) at a fixed time."""
    import threading

    from hatchway.mcp import probe_then_send

    threads = []

    def machine(request):
        if request.startswith("has "):
            return Result(0, "", "")
        threads.append(threading.current_thread())
        return Result(0, "done", "")

    send = probe_then_send(
        {"a": machine}, probe=_probe, probe_match=["has"], profile=_HAS, none_status=3
    )
    assert send("tell x").out == "done" and threads == [threading.current_thread()]


def test_first_to_accept_is_none_asks_for_more_than_the_status():
    from hatchway.mcp import first_to_accept

    machines = {"a": lambda r: Result(3, "", "not here"), "b": lambda r: Result(3, "", "boom")}
    result = first_to_accept(machines, none_status=3, is_none=lambda r: r.err == "not here")(
        "x"
    )
    # b's 3 without the command's words is a failure, so the answer is not "not here"
    assert result.status == 1 and "[b] failed, exit 3: boom" in result.err
    assert first_to_accept(machines, none_status=3)("x").status == 3


def test_a_status_is_none_rejects_never_reads_as_no_machine_has_it():
    from hatchway.mcp import probe_then_send

    machines = {"a": lambda r: Result(3, "", "boom"), "b": lambda r: Result(3, "", "not here")}
    result = probe_then_send(
        machines,
        probe=_probe,
        probe_match=["has"],
        profile=_HAS,
        none_status=3,
        is_none=lambda r: r.err == "not here",
    )("tell x")
    assert result.status == 1 and "not every one could be checked" in result.err
    assert "[a] failed, exit 3: boom" in result.err


def test_every_bundled_profile_states_an_mcp_mode_for_each_write_class(tmp_path):
    """So flipping the machine's ``[mcp] default`` (addaix/hatchway#81) changes no bundled tool."""
    from hatchway.config import BUNDLED_PROFILES, Settings

    # bundled only: a private profile of the same name in the user's config must not count
    settings = Settings(config_dir=tmp_path)
    for path in sorted(BUNDLED_PROFILES.glob("*.toml")):
        profile = load_profile(str(path), settings=settings)
        silent = sorted(
            r.klass
            for r in profile.rules
            if r.klass != "read" and "mcp" not in profile.classes.get(r.klass, {})
        )
        assert not silent, f"{path.stem}: no `mcp` mode for {silent}"


# --- one machine per runner is enforced (#102) -----------------------------------------


def _composites():
    import hatchway.mcp as m

    one = lambda r: Result(0, "", "")  # noqa: E731
    return {
        "fan_out": m.fan_out({"x": one}),
        "with_fallback": m.with_fallback(one, one),
        "routed_runner": m.routed_runner(one, {"a": one}),
        "first_to_accept": m.first_to_accept({"x": one}, none_status=3),
        "probe_then_send": m.probe_then_send(
            {"x": one}, probe=_probe, probe_match=["has"], profile=_HAS, none_status=3
        ),
    }


@pytest.mark.parametrize(
    "kind", ["fan_out", "with_fallback", "routed_runner", "first_to_accept", "probe_then_send"]
)
def test_a_composite_runner_is_refused_as_a_machine(kind):
    import hatchway.mcp as m

    part = _composites()[kind]
    with pytest.raises(ValueError, match="not one machine"):
        m.first_to_accept({"a": part}, none_status=3)
    with pytest.raises(ValueError, match="not one machine"):
        m.probe_then_send(
            {"a": part}, probe=_probe, probe_match=["has"], profile=_HAS, none_status=3
        )


def test_a_plain_runner_and_the_ssh_and_local_runners_are_still_one_machine():
    import hatchway.mcp as m

    for part in (lambda r: Result(0, "", ""), m.local_runner(), m.ssh_runner("far")):
        m.first_to_accept({"a": part}, none_status=3)


def test_first_to_accept_says_late_before_refused_when_a_part_may_still_run():
    import threading

    import hatchway.mcp as m

    refused = lambda r: Result(126, "", "hatchway: refused: no rule")  # noqa: E731
    release = threading.Event()
    slow = lambda r: (release.wait(5), Result(0, "found", ""))[1]  # noqa: E731
    try:
        result = m.first_to_accept({"a": refused, "b": slow}, none_status=3, deadline=0.2)("x")
    finally:
        release.set()
    assert result.status == m.LATE
    assert "[a] refused" in result.err and "[b]" in result.err  # both kept in the text


def test_a_mock_runner_is_one_machine_and_a_wrapped_composite_is_seen_only_with_wraps():
    import functools
    from unittest import mock

    import hatchway.mcp as m

    m.first_to_accept({"a": mock.MagicMock(return_value=Result(0, "", ""))}, none_status=3)
    fan = _composites()["fan_out"]

    @functools.wraps(fan)
    def wrapped(request):
        return fan(request)

    with pytest.raises(ValueError, match="not one machine"):
        m.first_to_accept({"a": wrapped}, none_status=3)
    m.first_to_accept({"a": lambda r: fan(r)}, none_status=3)  # documented: the mark is lost


def test_a_composite_may_be_a_part_of_a_fan_out():
    import hatchway.mcp as m

    m.fan_out({"a": _composites()["fan_out"]})


# --- the expected rule's class (#97) --------------------------------------------------


def _far_class_profile(klass):
    """The far machine's copy of a ``gh issue view`` rule, filed under ``klass``."""
    from hatchway.policy import Profile

    return Profile.from_dict(
        {
            "classes": {"w": {}},
            "rule": [
                {
                    "match": ["gh", "issue", "view"],
                    "argv": ["echo"],
                    "class": klass,
                    "max_positional": 1,
                }
            ],
        }
    )


def test_a_far_profile_cannot_serve_the_rule_under_another_class():
    far = _far_class_profile("w")
    kw = {"expect": ["gh", "issue", "view"]}
    assert decide("gh issue view 5", far, expect_class="w", **kw).allowed
    d = decide("gh issue view 5", far, expect_class="read", **kw)
    assert not d.allowed and "another class than the tool's 'read'" in d.reason
    assert "'w'" not in d.reason  # the far class is never named to the caller
    assert decide("gh issue view 5", far, **kw).allowed  # left empty, nothing changes


def test_a_tool_tells_its_runner_its_class_and_resets_it():
    import hatchway.mcp as m
    from hatchway.policy import Profile

    seen = []

    def run(request):
        seen.append(m._EXPECT_CLASS.get())
        return Result(0, "ok", "")

    profile = Profile.from_dict(
        {
            "classes": {"w": {}},
            "rule": [{"match": ["do", "it"], "argv": ["echo"], "class": "w"}],
        }
    )
    (tool,) = mk_tools(profile, runner=run, classes=("w",))
    tool()
    assert seen == ["w"] and m._EXPECT_CLASS.get() == ""


def test_a_marker_carries_the_class_and_the_gate_refuses_another(tmp_path):
    import json

    from hatchway.gate import REFUSED, gate, mark_request, parse_mark

    marked = mark_request("gh issue view 5", "x", expect=["gh", "issue", "view"], klass="read")
    assert parse_mark(marked).klass == "read"
    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    far = _far_class_profile("w")
    assert gate(marked, agent="ssh", profile=far, settings=settings) == REFUSED
    ok = mark_request("gh issue view 5", "x", expect=["gh", "issue", "view"], klass="w")
    assert gate(ok, agent="ssh", profile=far, settings=settings) == 0
    record = json.loads((tmp_path / "d" / "calls.jsonl").read_text().splitlines()[-1])
    assert record["expect_class"] == "w"


@pytest.mark.parametrize(
    "word",
    [
        "HATCHWAY-MARK:mcp:x:class=",  # an empty class
        "HATCHWAY-MARK:mcp:x:class=%20",  # a blank one
        "HATCHWAY-MARK:mcp:x:class=a:class=b",  # a part given twice
    ],
)
def test_a_class_part_the_gate_cannot_read_leaves_the_word_to_be_refused(word):
    from hatchway.gate import Mark, parse_mark

    assert parse_mark(f"{word} ol") == Mark(f"{word} ol")


def test_a_long_label_is_shortened_but_the_class_is_kept():
    from hatchway.gate import MARK_MAX_CHARS, mark_request, parse_mark

    marked = mark_request("ol", "a" * 5000, expect=["ol"], klass="read")
    assert len(marked.partition(" ")[0]) <= MARK_MAX_CHARS
    assert parse_mark(marked).klass == "read"


def test_the_gate_reads_the_local_runners_class_off_sshd_only(tmp_path, monkeypatch, off_sshd):
    from hatchway.gate import REFUSED, gate

    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    far = _far_class_profile("w")
    monkeypatch.setenv("HATCHWAY_CLASS", "read")
    assert gate("gh issue view 5", agent="mcp", profile=far, settings=settings) == REFUSED
    monkeypatch.setenv("SSH_CONNECTION", "10.0.0.9 5000 10.0.0.1 22")  # behind sshd: ignored
    assert gate("gh issue view 5", agent="mcp", profile=far, settings=settings) == 0


def test_local_runner_hands_the_class_to_the_gate_and_never_an_inherited_one(monkeypatch):
    import hatchway.mcp as m

    seen = {}
    monkeypatch.setattr(
        m,
        "_run_gate",
        lambda argv, *, env, timeout, busy_retries: seen.update(env) or Result(0, "", ""),
    )
    monkeypatch.setenv("HATCHWAY_CLASS", "inherited")
    m.local_runner()("ol")
    assert "HATCHWAY_CLASS" not in seen
    token = m._EXPECT_CLASS.set("w")
    try:
        m.local_runner()("ol")
    finally:
        m._EXPECT_CLASS.reset(token)
    assert seen["HATCHWAY_CLASS"] == "w"


def test_the_probe_of_probe_then_send_is_not_held_to_the_requests_class():
    import hatchway.mcp as m

    seen = []

    def run(request):
        seen.append(m._EXPECT_CLASS.get())
        return Result(0, "", "")

    send = m.probe_then_send(
        {"a": run}, probe=lambda r: "has x", probe_match=["has"], profile=_HAS, none_status=3
    )
    token = m._EXPECT_CLASS.set("w")
    try:
        send("tell x")
    finally:
        m._EXPECT_CLASS.reset(token)
    assert seen == ["read", "w"]  # the probe is a read; the request keeps its class


def _far_mode_profile(mode):
    """The far machine's copy of a ``do it`` rule, in class ``w`` whose ``mcp`` mode is *mode*."""
    from hatchway.policy import Profile

    table = {"mcp": mode} if mode else {}
    return Profile.from_dict(
        {
            "classes": {"w": table},
            "rule": [{"match": ["do", "it"], "argv": ["echo"], "class": "w"}],
        }
    )


def test_a_far_profile_cannot_reach_the_rule_in_another_mcp_mode():
    kw = {"expect": ["do", "it"], "expect_class": "w"}
    far = _far_mode_profile("confirm")
    assert decide("do it", far, expect_mode="confirm", **kw).allowed
    d = decide("do it", far, expect_mode="on", **kw)
    assert not d.allowed and "another mode than the tool's 'on'" in d.reason
    assert "confirm" not in d.reason  # the far mode is never named to the caller
    assert decide("do it", far, **kw).allowed  # left empty, nothing changes


def test_the_machines_mcp_default_counts_when_the_class_says_nothing():
    far = _far_mode_profile("")
    on = frozenset({"allow-mcp-w"})
    assert decide(
        "do it", far, expect_mode="flag", mcp_default="flag", flags_present=on
    ).allowed
    assert not decide(
        "do it", far, expect_mode="on", mcp_default="flag", flags_present=on
    ).allowed
    assert decide("do it", far, expect_mode="on").allowed  # the default default is on


def test_a_marker_carries_the_mode_and_the_gate_refuses_another(tmp_path):
    import json

    from hatchway.gate import REFUSED, gate, mark_request, parse_mark

    marked = mark_request("do it", "x", expect=["do", "it"], klass="w", mode="on")
    assert parse_mark(marked).mode == "on"
    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    far = _far_mode_profile("confirm")
    assert gate(marked, agent="ssh", profile=far, settings=settings) == REFUSED
    ok = mark_request("do it", "x", expect=["do", "it"], klass="w", mode="confirm")
    assert gate(ok, agent="ssh", profile=far, settings=settings) == 0
    record = json.loads((tmp_path / "d" / "calls.jsonl").read_text().splitlines()[-1])
    assert record["expect_mode"] == "confirm"


@pytest.mark.parametrize(
    "word",
    [
        "HATCHWAY-MARK:mcp:x:mode=",  # empty
        "HATCHWAY-MARK:mcp:x:mode=%20",  # blank
        "HATCHWAY-MARK:mcp:x:mode=on:mode=off",  # given twice
    ],
)
def test_a_mode_part_the_gate_cannot_read_leaves_the_word_to_be_refused(word):
    from hatchway.gate import Mark, parse_mark

    assert parse_mark(f"{word} ol") == Mark(f"{word} ol")


def test_a_long_label_is_shortened_but_the_mode_is_kept():
    from hatchway.gate import MARK_MAX_CHARS, mark_request, parse_mark

    marked = mark_request("ol", "a" * 5000, expect=["ol"], klass="w", mode="confirm")
    assert len(marked.partition(" ")[0]) <= MARK_MAX_CHARS
    assert parse_mark(marked).mode == "confirm"


def test_the_gate_reads_the_local_runners_mode_off_sshd_only(tmp_path, monkeypatch, off_sshd):
    from hatchway.gate import REFUSED, gate

    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    far = _far_mode_profile("confirm")
    monkeypatch.setenv("HATCHWAY_MODE", "on")
    assert gate("do it", agent="mcp", profile=far, settings=settings) == REFUSED
    monkeypatch.setenv("SSH_CONNECTION", "10.0.0.9 5000 10.0.0.1 22")  # behind sshd: ignored
    assert gate("do it", agent="mcp", profile=far, settings=settings) == 0


def test_local_runner_hands_the_mode_to_the_gate_and_never_an_inherited_one(monkeypatch):
    import hatchway.mcp as m

    seen = {}
    monkeypatch.setattr(
        m,
        "_run_gate",
        lambda argv, *, env, timeout, busy_retries: seen.update(env) or Result(0, "", ""),
    )
    monkeypatch.setenv("HATCHWAY_MODE", "inherited")
    m.local_runner()("ol")
    assert "HATCHWAY_MODE" not in seen
    token = m._EXPECT_MODE.set("confirm")
    try:
        m.local_runner()("ol")
    finally:
        m._EXPECT_MODE.reset(token)
    assert seen["HATCHWAY_MODE"] == "confirm"


def test_a_tool_tells_its_runner_its_mode_and_resets_it():
    import hatchway.mcp as m
    from hatchway.policy import Profile

    seen = []

    def run(request):
        seen.append(m._EXPECT_MODE.get())
        return Result(0, "ok", "")

    profile = Profile.from_dict(
        {
            "classes": {"w": {"mcp": "confirm"}},
            "rule": [{"match": ["do", "it"], "argv": ["echo"], "class": "w"}],
        }
    )
    (tool,) = mk_tools(profile, runner=run, classes=("w",), confirmer=lambda q: True)
    tool()
    assert seen == ["confirm"] and m._EXPECT_MODE.get() == ""


def test_mark_class_wins_over_the_env_class_off_sshd(tmp_path, monkeypatch, off_sshd):
    from hatchway.gate import REFUSED, gate, mark_request

    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    far = _far_class_profile("w")
    monkeypatch.setenv("HATCHWAY_CLASS", "w")  # the env would allow it
    marked = mark_request("gh issue view 5", "x", expect=["gh", "issue", "view"], klass="read")
    assert (
        gate(marked, agent="mcp", profile=far, settings=settings) == REFUSED
    )  # the mark wins


def test_the_mode_is_the_extended_profiles_not_the_bases():
    """`extends` may tighten a class's `mcp`: the mode the gate expects is the merged one."""
    from hatchway.config import _merge_profiles
    from hatchway.policy import Profile

    base = {
        "classes": {"w": {"mcp": "on"}},
        "rule": [{"match": ["do", "it"], "argv": ["echo"], "class": "w"}],
    }
    merged = Profile.from_dict(_merge_profiles(base, {"classes": {"w": {"mcp": "confirm"}}}))
    assert decide("do it", merged, expect_mode="confirm").allowed
    assert not decide("do it", merged, expect_mode="on").allowed  # a tool built from the base


def test_a_flag_mode_also_needs_the_deciding_machines_own_mcp_flag():
    far = _far_mode_profile("flag")
    kw = {"expect": ["do", "it"], "expect_class": "w", "expect_mode": "flag"}
    d = decide("do it", far, **kw)
    assert not d.allowed and "allow-mcp-w" in d.reason
    assert decide("do it", far, flags_present=frozenset({"allow-mcp-w"}), **kw).allowed


def test_the_gate_uses_this_machines_mcp_default_for_a_class_that_states_no_mode(tmp_path):
    from hatchway.gate import REFUSED, gate, mark_request

    settings = Settings(
        config_dir=tmp_path / "c", data_dir=tmp_path / "d", mcp_default="confirm"
    )
    far = _far_mode_profile("")
    kw = {"expect": ["do", "it"], "klass": "w"}
    assert (
        gate(
            mark_request("do it", "x", mode="on", **kw),
            agent="ssh",
            profile=far,
            settings=settings,
        )
        == REFUSED
    )
    assert (
        gate(
            mark_request("do it", "x", mode="confirm", **kw),
            agent="ssh",
            profile=far,
            settings=settings,
        )
        == 0
    )


def test_the_probe_carries_on_and_the_send_carries_the_tools_mode():
    import hatchway.mcp as m

    seen = []

    def run(request):
        seen.append(m._EXPECT_MODE.get())
        return Result(0, "", "")

    send = m.probe_then_send(
        {"a": run}, probe=lambda r: "has x", probe_match=["has"], profile=_HAS, none_status=3
    )
    token = m._EXPECT_MODE.set("confirm")
    try:
        send("tell x")
    finally:
        m._EXPECT_MODE.reset(token)
    assert seen == ["on", "confirm"]


def test_ssh_runner_with_mark_sends_the_mode_in_the_marker(monkeypatch):
    import hatchway.mcp as m
    from hatchway.gate import parse_mark

    sent = []
    monkeypatch.setattr(
        m,
        "_run_gate",
        lambda argv, *, timeout, busy_retries, **k: sent.append(argv[-1]) or Result(0, "", ""),
    )
    token = m._EXPECT_MODE.set("flag")
    try:
        m.ssh_runner("far", mark=True)("do it")
    finally:
        m._EXPECT_MODE.reset(token)
    assert parse_mark(sent[0]).mode == "flag"


def test_mk_tools_sends_the_machines_default_mode_for_a_class_that_states_none():
    import hatchway.mcp as m

    seen = []

    def run(request):
        seen.append(m._EXPECT_MODE.get())
        return Result(0, "ok", "")

    (tool,) = mk_tools(
        _far_mode_profile(""),
        runner=run,
        classes=("w",),
        default_mode="confirm",
        confirmer=lambda q: True,
    )
    tool()
    assert seen == ["confirm"]


def test_the_gate_asks_for_the_machines_own_mcp_flag_in_flag_mode(tmp_path):
    from hatchway.gate import REFUSED, gate, mark_request

    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    far = _far_mode_profile("flag")
    marked = mark_request("do it", "x", expect=["do", "it"], klass="w", mode="flag")
    assert gate(marked, agent="ssh", profile=far, settings=settings) == REFUSED
    settings.config_dir.mkdir(parents=True, exist_ok=True)
    (settings.config_dir / "allow-mcp-w").write_text("")
    assert gate(marked, agent="ssh", profile=far, settings=settings) == 0


def test_local_runner_starts_the_gate_with_safe_path(monkeypatch):
    """`-P`: a `hatchway` module in the working folder never shadows the gate."""
    import hatchway.mcp as m

    seen = []
    monkeypatch.setattr(
        m, "_run_gate", lambda argv, **k: seen.append(argv) or Result(0, "", "")
    )
    m.local_runner()("crowsnest triage")
    assert seen[0][1:5] == ["-P", "-m", "hatchway", "gate"]


def test_as_root_the_gate_is_not_run_from_a_python_another_user_can_change(monkeypatch):
    """#162: the MCP runner starts ``sys.executable -m hatchway gate`` as root, unchecked."""
    from hatchway import install, mcp

    monkeypatch.setattr(install.jobs, "effective_uid", lambda: 0)
    monkeypatch.setattr(install, "foreign_python_code", lambda **k: ["/home/u/site"])
    with pytest.raises(install.RootRefusal, match="/home/u/site"):
        mcp.local_runner()


def test_as_root_the_gate_is_checked_again_at_each_call(monkeypatch):
    """#166 review: the server lives on; what its Python imports can change after it starts."""
    from hatchway import install, mcp

    monkeypatch.setattr(install.jobs, "effective_uid", lambda: 0)
    theirs = []
    monkeypatch.setattr(install, "foreign_python_code", lambda **k: list(theirs))
    monkeypatch.setattr(mcp, "_run_gate", lambda argv, **kw: Result(0, "ran", ""))
    run = mcp.local_runner(timeout=5)
    assert run("x").out == "ran"
    theirs.append("/home/u/site on sys.path")
    refused = run("x")
    assert refused.status == 126 and "/home/u/site on sys.path" in refused.err
