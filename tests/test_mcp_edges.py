"""A lost connection or exit 75 that sends twice; long arguments; what a confirmer is shown."""

import asyncio
import stat

import pytest

from hatchway.mcp import (
    Result,
    local_runner,
    mk_server,
    mk_tools,
    probe_then_send,
    ssh_runner,
    unreachable,
    with_fallback,
)
from hatchway.policy import Profile


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "cfg" / "profiles").mkdir(parents=True)
    return tmp_path


def write_profile(box, text):
    (box / "cfg" / "profiles" / "p.toml").write_text(text)


def test_a_command_that_exits_75_runs_once(box):
    did = box / "did"
    write_profile(
        box, f'[[rule]]\nmatch=["send"]\nargv=["sh","-c","echo sent >> {did}; exit 75"]\n'
    )
    local_runner(profile="p")("send")
    assert did.read_text() == "sent\n"


def test_a_connection_lost_while_the_command_runs_is_not_sent_elsewhere(tmp_path):
    did = tmp_path / "did"
    # what OpenSSH's client prints and exits with when an open session is reset
    ssh = tmp_path / "ssh"
    ssh.write_text(
        f"#!/bin/sh\necho a >> {did}\n"
        "echo 'Read from remote host box: Connection reset by peer' >&2\n"
        "echo 'client_loop: send disconnect: Broken pipe' >&2\nexit 255\n"
    )
    ssh.chmod(ssh.stat().st_mode | stat.S_IXUSR)

    def second(request):
        did.open("a").write("b\n")
        return Result(0, "done", "")

    with_fallback(ssh_runner("box", ssh=[str(ssh)]), second)("tell x")
    assert did.read_text() == "a\n"


def test_a_send_whose_runner_raises_is_an_answer():
    has = Profile.from_dict(
        {"rule": [{"match": ["has"], "argv": ["true"], "max_positional": 1}]}
    )

    def machine(request):
        if request.startswith("has"):
            return Result(0, "", "")
        raise OSError(7, "Argument list too long", "/srv/private/bin/python")

    send = probe_then_send(
        {"a": machine},
        probe=lambda r: "has x",
        probe_match=["has"],
        none_status=3,
        profile=has,
    )
    r = send("tell x")
    assert r.status != 0 and "/srv/private" not in r.err


LONG = '[[rule]]\nmatch=["note"]\nargv=["cat"]\nstdin="--text"\nvalue_flags=[{names=["--text"],free=true}]\n'


@pytest.mark.parametrize(
    "text", ["x" * 140_000, "a\x00b", "a\ud800b"], ids=["long", "nul", "surrogate"]
)
def test_an_odd_text_over_mcp_is_a_refusal_with_no_local_path(box, text):
    pytest.importorskip("fastmcp")
    import sys

    from fastmcp import Client

    write_profile(box, LONG)
    server = mk_server("p")

    async def call():
        async with Client(server) as c:
            return await c.call_tool("note", {"text": text}, raise_on_error=False)

    got = asyncio.run(call())
    said = got.content[0].text
    assert sys.executable not in said
    assert said.startswith("refused")


def test_the_text_for_stdin_is_not_shown_whatever_spelling_stdin_names():
    p = Profile.from_dict(
        {
            "classes": {"w": {"mcp": "confirm"}},
            "rule": [
                {
                    "match": ["note"],
                    "argv": ["cat"],
                    "class": "w",
                    "stdin": "-t",
                    "value_flags": [{"names": ["-t", "--text"], "free": True}],
                }
            ],
        }
    )
    asked = []
    (note,) = mk_tools(
        p,
        runner=lambda r: Result(0, "ok", ""),
        classes=["w"],
        flags_present=frozenset,
        default_mode="on",
        confirmer=lambda q: asked.append(q) or True,
    )
    note(text="private words")
    assert "private words" not in asked[0]


@pytest.mark.parametrize(
    ("err", "down"),
    [
        ("ssh: connect to host box port 22: Connection refused", True),
        ("ssh: Could not resolve hostname box: Name or service not known", True),
        ("kex_exchange_identification: read: Connection reset by peer\nConnection reset by 1.2.3.4 port 22", True),
        ("Connection timed out during banner exchange\nConnection to 127.0.0.1 port 2222 timed out", True),
        ("Read from remote host box: Connection reset by peer", False),
        ("client_loop: send disconnect: Connection reset by peer", False),
        ("Timeout, server box not responding.\nconnection closed", False),
        ("Connection to box closed by remote host.\nconnection closed", False),
        # after a command's last line, which had no end of its own
        ("warning: slowclient_loop: send disconnect: Connection reset by peer", False),
        # a shared connection's stale socket: ssh went on without it, and the command ran
        ("Control socket connect(/tmp/x): Connection refused\nmy own failure", False),
        ("curl: (7) Failed to connect to localhost port 80: Connection refused", False),
        ("Connection closed by UNKNOWN port 65535", True),
    ],
)  # fmt: skip
def test_what_never_reached_the_gate(err, down):
    assert unreachable(Result(255, "", err + "\n")) is down


def test_a_busy_gate_is_asked_again(tmp_path):
    ssh = tmp_path / "ssh"
    ssh.write_text(
        f"#!/bin/sh\necho x >> {tmp_path}/did\necho 'hatchway: busy: waited 1s' >&2\nexit 75\n"
    )
    ssh.chmod(0o755)
    assert ssh_runner("box", ssh=[str(ssh)])("ol").status == 75
    assert (tmp_path / "did").read_text() == "x\nx\n"


def test_a_config_that_does_not_load_is_a_refusal(tmp_path, monkeypatch):
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.toml").write_text("busy_wait = 900\n")
    answer = local_runner()("x")
    assert answer.status == 126 and "config.toml does not load" in answer.err
