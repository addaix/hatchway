"""A status of 255 is ssh's alone, and what a config or a refused call says (#181)."""

import errno
import json
import logging
import sys

import pytest

from hatchway import mcp
from hatchway.config import MAX_TIMEOUT, Settings
from hatchway.gate import gate
from hatchway.mcp import (
    Result,
    first_to_accept,
    mk_tools,
    probe_then_send,
    unreachable,
    with_fallback,
)
from hatchway.policy import Profile


def _run(tmp_path, code):
    """(what the gate leaves with, what its log says) for a command running ``code``."""
    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    rule = {"match": ["x"], "argv": [sys.executable, "-c", code]}
    status = gate("x", profile=Profile.from_dict({"rule": [rule]}), settings=settings)
    lines = [json.loads(x) for f in (tmp_path / "d").rglob("*.jsonl") for x in f.open()]
    return status, next(x["status"] for x in lines if x.get("phase") == "end")


@pytest.mark.parametrize(
    "code, status, logged",
    [
        ("import sys; sys.exit(255)", 254, 255),
        ("import os; os.kill(os.getpid(), 1)", 254, -1),  # SIGHUP: -1 leaves as 255 too
        ("import sys; sys.exit(254)", 254, 254),
        ("import sys; sys.exit(7)", 7, 7),
        ("import os; os.kill(os.getpid(), 9)", -9, -9),
        ("pass", 0, 0),
    ],
)
def test_a_commands_own_255_is_never_the_gates(tmp_path, code, status, logged):
    assert _run(tmp_path, code) == (status, logged)


def test_254_is_no_way_to_say_not_here(tmp_path):
    """A machine whose command lost its own ssh is one that could not answer."""
    lost = lambda r: Result(254, "", "Connection to inner closed by remote host")
    with pytest.raises(ValueError, match="none_status=254"):
        first_to_accept({"a": lost, "b": lost}, none_status=254)
    assert first_to_accept({"a": lost, "b": lost}, none_status=3)("x").status == 254


def test_a_far_command_that_lost_its_own_connection_is_not_run_twice(tmp_path):
    """The far gate ran a command that ends with 255 and says ``reset by peer``."""
    status, _ = _run(tmp_path, "import sys; sys.exit(255)")
    far = Result(status, "", "Connection reset by peer")
    ran = []
    run = with_fallback(lambda r: far, lambda r: ran.append(r) or Result(0, "again", ""))
    assert run("x") == far and not ran


@pytest.mark.parametrize(
    "err",
    [
        "banner exchange: Connection to UNKNOWN port 65535: Broken pipe",
        "banner exchange: Connection to 100.64.0.1 port 22: Connection refused",
    ],
)
def test_a_proxy_that_dies_before_the_banner_did_not_reach_the_gate(err):
    assert unreachable(Result(255, "", err + "\r\n"))
    assert not unreachable(Result(254, "", err))
    assert not unreachable(
        Result(255, "", err + "\nclient_loop: send disconnect: Broken pipe")
    )


@pytest.mark.parametrize("bad", [1000000000000, 0, -5, 0.5, True, "120", float("nan")])
def test_a_timeout_out_of_bounds_is_refused_with_its_name(bad):
    with pytest.raises(ValueError, match="timeout must be a number from 1 to 86400"):
        Settings.from_mapping({"timeout": bad})


def test_a_timeout_within_bounds_loads():
    for good in (1, 120, 600.0, MAX_TIMEOUT):
        assert Settings.from_mapping({"timeout": good}).timeout == good


@pytest.mark.parametrize("d", [{"path": "/usr/bin"}, {"dispatch": {"roots": "/srv"}}])
def test_a_string_where_a_list_is_meant_is_refused(d):
    """Read as its letters, ``"/srv"`` would name ``/``, the whole machine."""
    with pytest.raises(ValueError, match="must be a list of strings"):
        Settings.from_mapping(d)


@pytest.mark.parametrize("bad", [["ab"], "ab", 5])
def test_roots_must_be_a_table(bad):
    with pytest.raises(ValueError, match=r"\[dispatch\] must be a table"):
        Settings.from_mapping({"dispatch": bad})
    with pytest.raises(ValueError, match=r"\[roots\] must be a table"):
        Settings.from_mapping({"roots": bad})


def test_a_refused_timeout_is_shown_as_it_was_written():
    with pytest.raises(ValueError, match="not '120'"):
        Settings.from_mapping({"timeout": "120"})


def test_a_request_too_long_to_send_leaves_a_line_without_it(caplog):
    with caplog.at_level(logging.WARNING, logger=mcp._log.name):
        got = mcp._not_sent(OSError(errno.E2BIG, "secret-5"))
    assert got.status == mcp.REFUSED
    assert caplog.messages == ["a request was not sent to the gate: it is too long"]


PROFILE = {
    "classes": {"w": {"mcp": "flag"}, "c": {"mcp": "confirm"}},
    "rule": [
        {"match": ["say"], "argv": ["say"], "class": "w", "max_positional": 1},
        {"match": ["ask"], "argv": ["ask"], "class": "c", "max_positional": 1},
        {"match": ["gh", "view"], "argv": ["gh"], "max_positional": 2},
        {"match": ["gh", "view", "secret-5"], "argv": ["gh"], "max_positional": 0},
    ],
}


@pytest.mark.parametrize(
    "tool, given, said",
    [
        ("say", {"name": "secret-5"}, "its class is not served over MCP"),
        ("ask", {"name": "secret-5"}, "it was not confirmed"),
        ("gh_view", {"args": ["secret-5"]}, "its values make another command"),
    ],
)
def test_a_call_the_server_refuses_itself_leaves_a_line_without_its_values(
    monkeypatch, caplog, tool, given, said
):
    monkeypatch.setattr(mcp, "client_label", lambda: "auth=abc")
    ran = []
    tools = mk_tools(
        Profile.from_dict(PROFILE),
        classes=("read", "w", "c"),
        runner=lambda r: ran.append(r) or Result(0, "", ""),
        flags_present=list,
        confirmer=lambda q: False,
    )
    call = {t.__name__: t for t in tools}[tool]
    with caplog.at_level(logging.WARNING, logger=mcp._log.name):
        assert call(**given).startswith("refused: ")
    assert not ran
    assert caplog.messages == [f"refused {tool} to auth=abc, before the gate: {said}"]


@pytest.mark.parametrize(
    "probe_match, probed, said",
    [
        (("gh", "view"), "gh view secret-5", "its words are another rule's"),
        (("gh", "view"), 5, "it is no request"),
        (("say",), "say secret-5", "its class is not served over MCP"),
    ],
)
def test_a_probe_refused_here_leaves_a_line_without_its_words(
    caplog, probe_match, probed, said
):
    asked = []
    run = probe_then_send(
        {"a": lambda r: asked.append(r) or Result(0, "", "")},
        probe=lambda request: probed,
        probe_match=probe_match,
        profile=Profile.from_dict(PROFILE),
        classes=("read", "w"),
        none_status=3,
        flags_present=list,
    )
    with caplog.at_level(logging.WARNING, logger=mcp._log.name):
        assert run("say x").status == mcp.REFUSED
    assert not asked
    assert caplog.messages == [
        f"a probe of {list(probe_match)} was refused, before any gate: {said}"
    ]


def test_a_confirmer_that_fails_is_logged_without_the_question(caplog):
    def confirmer(question):
        raise RuntimeError(question)

    tools = mk_tools(
        Profile.from_dict(PROFILE),
        classes=("c",),
        runner=lambda r: Result(0, "", ""),
        confirmer=confirmer,
    )
    with caplog.at_level(logging.WARNING, logger=mcp._log.name):
        assert tools[0](name="secret-5").endswith("asking failed")
    assert "confirmer failed: RuntimeError" in caplog.text
    assert "raise RuntimeError(question)" in caplog.text  # where, for the operator
    assert "secret-5" not in caplog.text
