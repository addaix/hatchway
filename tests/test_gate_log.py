"""Private text in the gate's log, and calls that crash before or after their log line."""

import json
import os
import shlex
import subprocess
import sys
import time

import pytest

from hatchway.gate import gate
from hatchway.policy import Profile

SECRET = "the diagnosis is private"
STDIN_RULE = {
    "match": ["note", "add"],
    "argv": ["cat"],
    "stdin": "--text",
    "value_flags": [{"names": ["--text"], "free": True}],
}
WITHHOLD_RULE = {
    "match": ["find"],
    "argv": ["true"],
    "max_positional": 3,
    "withhold": True,
}


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("SSH_CONNECTION", raising=False)
    (tmp_path / "cfg" / "profiles").mkdir(parents=True)
    return tmp_path


def log_of(box):
    p = box / "data" / "calls.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def cli(box, request, profile, **env):
    f = box / "cfg" / "profiles" / "p.toml"
    f.write_text(profile)
    return subprocess.run(
        [sys.executable, "-m", "hatchway", "gate", "--profile", "p"],
        check=False,
        env={**os.environ, "SSH_ORIGINAL_COMMAND": request, **env},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_a_too_long_note_is_not_logged(box):
    p = Profile.from_dict({"rule": [STDIN_RULE]})
    assert gate(shlex.join(["note", "add", "--text", SECRET + "x" * 33_000]), profile=p) == 126
    assert SECRET not in json.dumps(log_of(box))


def test_a_note_with_a_stray_apostrophe_is_not_logged(box):
    p = Profile.from_dict({"rule": [STDIN_RULE]})
    assert gate(f"note add --text it's {SECRET}", profile=p) == 126
    assert SECRET not in json.dumps(log_of(box))


def test_an_unquoted_note_is_not_quoted_in_the_logged_reason(box):
    p = Profile.from_dict({"rule": [STDIN_RULE]})
    assert gate("note add --text hello diagnosis,", profile=p) == 126
    assert "diagnosis" not in json.dumps(log_of(box))


def test_a_withheld_search_under_an_unreadable_marker_is_not_logged(box):
    p = Profile.from_dict({"rule": [WITHHOLD_RULE]})
    assert gate("HATCHWAY-MARK:mcp:x:newpart=1 find diagnosis", profile=p) == 126
    assert "diagnosis" not in json.dumps(log_of(box))


def test_a_withheld_search_is_not_logged_while_the_profile_does_not_load(box):
    r = cli(
        box,
        "find diagnosis",
        '[[rule]]\nmatch=["find"]\nargv=["true"]\nwithhold=true\nmax_positional=3\nbogus=1\n',
    )
    assert r.returncode == 126
    assert "diagnosis" not in json.dumps(log_of(box))


PATH_RULE = """
[[rule]]
match = ["spawn"]
argv = ["true"]
value_flags = [{ names = ["--cwd"], path_under_roots = true }]
"""


def test_a_path_in_an_unknown_home_is_a_logged_refusal(box):
    (box / "cfg" / "config.toml").write_text(f'[dispatch]\nroots = ["{box}"]\n')
    r = cli(box, "spawn --cwd ~nosuchuser/x", PATH_RULE)
    assert "Traceback" not in r.stderr
    assert [x["decision"] for x in log_of(box)] == ["refused"]


def test_the_snapshot_list_before_any_snapshot(box):
    r = cli(box, "snapshot", '[[rule]]\nmatch=["snapshot"]\nkind="file"\nroot="out"\n')
    assert "Traceback" not in r.stderr and str(box) not in r.stderr


def test_a_command_whose_output_is_not_utf8(box):
    did = box / "did"
    r = cli(
        box,
        "send",
        f'[[rule]]\nmatch=["send"]\nargv=["sh","-c","echo sent >> {did}; printf \'caf\\\\351\'"]\n',
    )
    assert did.read_text() == "sent\n"  # it ran
    assert r.returncode == 0 and "Traceback" not in r.stderr
    assert log_of(box)[-1].get("phase") == "end"


def test_a_command_that_may_not_be_executed(box):
    f = box / "tool"
    f.write_text("#!/bin/sh\n")
    r = cli(box, "x", f'[[rule]]\nmatch=["x"]\nargv=["{f}"]\n')
    assert "Traceback" not in r.stderr
    assert log_of(box)[-1].get("phase") == "end"


def test_a_timeout_stops_a_command_with_a_detached_child(box):
    (box / "cfg" / "config.toml").write_text("timeout = 1\n")
    t = time.time()
    cli(box, "x", '[[rule]]\nmatch=["x"]\nargv=["sh","-c","setsid sleep 12 & sleep 12"]\n')
    took = time.time() - t
    assert took < 6


def test_a_broken_config_file_is_one_line(box):
    (box / "cfg" / "config.toml").write_text("busy_wait = 900\n")
    r = cli(box, "x", '[[rule]]\nmatch=["x"]\nargv=["true"]\n')
    assert "Traceback" not in r.stderr
    assert log_of(box)


def test_a_refusal_that_quotes_nothing_keeps_its_reason_in_the_log(box):
    p = Profile.from_dict({"rule": [STDIN_RULE]})
    assert gate("note add", profile=p) == 126
    assert log_of(box)[-1]["reason"] == "--text is required"


@pytest.mark.parametrize("words", ["'note' add", "HATCHWAY-MARK:mcp:x:new=1 note add"])
def test_a_note_is_told_by_its_words_however_they_are_written(box, words):
    p = Profile.from_dict({"rule": [STDIN_RULE]})
    assert gate(f"{words} --text it's {SECRET}", profile=p) == 126
    (line,) = log_of(box)
    assert SECRET not in json.dumps(line) and line["request"].startswith(
        "note add [text withheld"
    )


def test_a_request_no_private_rule_is_about_is_logged_as_it_was(box):
    p = Profile.from_dict({"rule": [STDIN_RULE]})
    assert gate("rm -rf 'x", profile=p) == 126
    assert log_of(box)[-1]["request"] == "rm -rf 'x"


def test_bytes_that_are_not_utf8_reach_the_command_as_they_came(box, capfd):
    p = Profile.from_dict({"rule": [STDIN_RULE]})
    assert gate("note add --text caf\udce9", profile=p) == 0
    assert capfd.readouterr().out == "caf\ufffd"


def test_line_ends_read_as_before(box, capfd):
    p = Profile.from_dict({"rule": [{"match": ["x"], "argv": ["printf", "a\\r\\nb\\rc"]}]})
    assert gate("x", profile=p) == 0
    assert capfd.readouterr().out == "a\nb\nc"


@pytest.mark.parametrize("words", ['"note add" "--text=%s"', '"note add" "%s"'])
def test_a_note_quoted_into_its_rules_words_is_not_in_the_reason_either(box, words):
    p = Profile.from_dict({"rule": [STDIN_RULE]})
    assert gate(words % SECRET, profile=p) == 126
    assert SECRET not in json.dumps(log_of(box))


@pytest.mark.parametrize(
    "config",
    ['dispatch = ["/a"]', 'mcp = "flag"', "timeout = inf", "path = [1]", "timeout ="],
)
def test_a_config_of_any_wrong_shape_is_one_line_and_logged(box, config):
    (box / "cfg" / "config.toml").write_text(config + "\n")
    r = cli(box, "x", '[[rule]]\nmatch=["x"]\nargv=["true"]\n')
    assert r.returncode == 126 and len(r.stderr.strip().splitlines()) == 1
    assert log_of(box)[-1]["decision"] == "refused"


def test_an_answer_is_utf8_whatever_the_locale(box):
    rule = '[[rule]]\nmatch=["x"]\nargv=["printf", "a \\\\342\\\\200\\\\246"]\n'
    r = cli(box, "x", rule, PYTHONIOENCODING="latin-1")
    assert (r.returncode, r.stdout) == (0, "a \u2026")
    assert log_of(box)[-1]["phase"] == "end"
