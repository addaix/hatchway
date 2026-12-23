"""A status of 255 is ssh's alone, and what a config or a refused call says (#181)."""

import logging
import sys

import pytest

from hatchway import mcp
from hatchway.config import MAX_TIMEOUT, Settings
from hatchway.gate import run_decision
from hatchway.mcp import Result, mk_tools, unreachable, with_fallback
from hatchway.policy import Decision, Profile


def _run(tmp_path, code):
    settings = Settings(config_dir=tmp_path / "c", data_dir=tmp_path / "d")
    decision = Decision(True, "allowed", argv=(sys.executable, "-c", code))
    return run_decision(decision, settings=settings, out=lambda text: None)


@pytest.mark.parametrize(
    "code, status",
    [
        ("import sys; sys.exit(255)", 254),
        ("import os; os.kill(os.getpid(), 1)", 254),  # ended by SIGHUP: -1 leaves as 255 too
        ("import sys; sys.exit(254)", 254),
        ("import sys; sys.exit(7)", 7),
        ("import os; os.kill(os.getpid(), 9)", -9),
        ("", 0),
    ],
)
def test_a_commands_own_255_is_never_the_gates(tmp_path, code, status):
    assert _run(tmp_path, code) == status


def test_a_far_command_that_lost_its_own_connection_is_not_run_twice(tmp_path):
    """The far gate ran a command that ends with 255 and says ``reset by peer``."""
    far = Result(_run(tmp_path, "import sys; sys.exit(255)"), "", "Connection reset by peer")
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
        ("ask", {"name": "secret-5"}, "no person said yes"),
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
