"""What is refused for its length, what the refusal says, and what a long text may do.

The command line and the text of a ``stdin`` flag have a cap each; the whole request stays
under what one SSH command can carry."""

import shlex
import time

import pytest

from hatchway.gate import MARK_MAX_CHARS, gate, mark_request, parse_mark
from hatchway.policy import (
    MAX_REQUEST_BYTES,
    MAX_REQUEST_CHARS,
    MAX_STDIN_CHARS,
    Profile,
    decide,
)

#: Linux refuses one argument, or one environment string, longer than this.
ONE_STRING_BYTES = 128 * 1024

PROFILE = Profile.from_dict(
    {
        "rule": [
            {
                "match": ["note", "add"],
                "argv": ["cat"],
                "stdin": "--text",
                "max_positional": 50,
                "positional_pattern": "[a-z-]+",
                "value_flags": [
                    {"names": ["--text", "-t"], "free": True},
                    {"names": ["--title"], "free": True},
                    {"names": ["--kind"], "pattern": "[a-z-]+"},
                ],
            },
            {
                "match": ["say"],
                "argv": ["echo"],
                "value_flags": [{"names": ["--text"], "free": True}],
            },
        ]
    }
)


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("SSH_CONNECTION", raising=False)
    return tmp_path


def ask(*words):
    return decide(shlex.join(words), PROFILE)


@pytest.mark.parametrize("flag", ["--text", "-t"])
def test_a_text_for_stdin_may_be_longer_than_a_command_line(flag):
    text = "it's long. " * 1000
    assert len(text) > MAX_REQUEST_CHARS
    for d in (ask("note", "add", flag, text), ask("note", "add", f"{flag}={text}")):
        assert d.allowed and d.stdin == text
        assert text not in d.argv


def test_the_text_has_its_own_cap_to_the_character():
    assert ask("note", "add", "--text", "x" * MAX_STDIN_CHARS).allowed
    d = ask("note", "add", "--text", "x" * (MAX_STDIN_CHARS + 1))
    assert not d.allowed
    assert f"has {MAX_STDIN_CHARS + 1} characters" in d.reason
    assert f"the most is {MAX_STDIN_CHARS}" in d.reason


@pytest.mark.parametrize(
    "words",
    [
        ("say", "--text", "x" * 9000),  # this one becomes an argument
        ("note", "add", "--text", "x" * (MAX_STDIN_CHARS + 1)),
        ("note", "add", "--text", "x" * MAX_REQUEST_BYTES),
        ("note", "add", "--text", "hi", "--title", "x" * 9000),
    ],
    ids=["argument", "text", "whole", "title"],
)
def test_the_refusal_says_it_is_length_and_what_to_do(words):
    d = ask(*words)
    assert not d.allowed
    assert "too long" in d.reason
    assert "characters" in d.reason or "bytes" in d.reason
    assert "not about how many requests were sent" in d.reason
    assert "shorter" in d.reason and "link" in d.reason
    assert "limit" not in d.reason
    assert "xxx" not in d.reason  # nothing of what was sent


def test_what_becomes_an_argument_keeps_the_command_line_s_cap():
    assert ask("say", "--text", "x" * 8000).allowed
    assert not ask("say", "--text", "x" * 8192).allowed


@pytest.mark.parametrize(
    "words",
    [
        ("--title", "x" * 9000),
        ("--title=" + "x" * 9000,),
        ("--kind", "x" * 9000),
        ("--kind", "--text", "x" * 9000),  # --text is --kind's value here, not a text
        ("x" * 9000,),
        ("--" + "x" * 9000,),
        ("--title", "x" * 5000, "--kind", "x" * 5000),
        ("x" * 300,) * 40,
    ],
)
def test_beside_a_text_everything_else_keeps_that_cap(words):
    for whole in (("--text", "hi", *words), (*words, "--text", "hi")):
        d = ask("note", "add", *whole)
        assert not d.allowed and "without --text" in d.reason, d.reason


def test_the_whole_request_is_counted_as_it_is_sent():
    """Quoting and accents make a text longer on the way than its own count."""
    for text in ("'" * MAX_STDIN_CHARS, "\U0001f600" * MAX_STDIN_CHARS):
        d = ask("note", "add", "--text", text)
        assert not d.allowed and f"the most is {MAX_REQUEST_BYTES}" in d.reason


def test_a_marked_request_at_the_cap_fits_in_one_string():
    room = MAX_REQUEST_BYTES - len(shlex.join(["note", "add", "--text", " "])) + 1
    request = shlex.join(["note", "add", "--text", " " * room])
    assert len(request.encode()) == MAX_REQUEST_BYTES
    marked = mark_request(request, "a" * 5000, expect=["note", "add"], klass="read")
    assert parse_mark(marked).request == request
    assert len(marked) <= MAX_REQUEST_BYTES + MARK_MAX_CHARS + 1
    assert len(f"SSH_ORIGINAL_COMMAND={marked}\0".encode()) < ONE_STRING_BYTES


def test_a_huge_or_unencodable_request_is_refused_quickly():
    began = time.monotonic()
    for request in (
        "a " * 5_000_000,
        "note add " + "a " * 55_000,
        "note add --text a\ud800b" * 9000,
        "x" * 119_000,
        "'" + "x" * 119_000,
    ):
        assert not decide(request, PROFILE).allowed
    assert time.monotonic() - began < 5


@pytest.mark.parametrize(
    "words",
    [
        ("--text", "SECRET" + "x" * 40_000),
        ("--text", "SECRET" + "x" * 130_000),
        ("--text", "hi", "--title", "SECRET" + "x" * 9000),
        ("--text", "SECRET" * 1500, "--SECRET", "x"),
        ("--text", "hi", "SECRET" * 1500),
    ],
    ids=["text", "whole", "title", "unknown flag", "argument"],
)
@pytest.mark.parametrize("marked", [False, True])
def test_no_refusal_of_a_long_note_logs_or_repeats_it(box, capfd, words, marked):
    request = shlex.join(["note", "add", *words])
    if marked:
        request = mark_request(request, "client", expect=["note", "add"])
    assert gate(request, profile=PROFILE) == 126
    assert "SECRET" not in (box / "data" / "calls.jsonl").read_text()
    if words[-2] != "--SECRET":  # an unknown flag is named to its caller, never in the log
        assert "SECRET" not in capfd.readouterr().err


def test_the_gate_carries_a_long_text_whole(box, capfd):
    text = "é" * 20_000
    assert gate(shlex.join(["note", "add", "--text", text]), profile=PROFILE) == 0
    assert capfd.readouterr().out == text


def test_the_gate_says_why_to_the_caller(box, capfd):
    assert gate(shlex.join(["note", "add", "--text", "x" * 40_000]), profile=PROFILE) == 126
    said = capfd.readouterr().err
    assert "has 40000 characters and the most is 32000" in said
