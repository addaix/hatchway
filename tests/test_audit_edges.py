"""What a row leaves out: the target of a write."""

import html

import pytest

from hatchway.audit import audit_page, read_calls
from hatchway.gate import gate
from hatchway.policy import Profile


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("SSH_CONNECTION", raising=False)
    return tmp_path


def page_of(box):
    records, bad = read_calls(box / "data" / "calls.jsonl")
    assert not bad
    return html.unescape(audit_page(records))


CLASSES = {"w": {}}
ISSUE = r"[a-z]+/[a-z]+#[0-9]+"


def test_the_row_of_a_comment_says_which_issue(box):
    p = Profile.from_dict(
        {
            "classes": CLASSES,
            "rule": [
                {
                    "match": ["comment"],
                    "argv": ["true"],
                    "class": "w",
                    "stdin": "--text",
                    "value_flags": [{"names": ["--text"], "free": True}],
                    "min_positional": 1,
                    "max_positional": 1,
                    "positional_pattern": ISSUE,
                }
            ],
        }
    )
    assert gate("comment --text 'hello' acme/repo#12", profile=p) == 0
    page = page_of(box)
    assert "acme/repo#12" in page


def close_rule():
    return Profile.from_dict(
        {
            "classes": CLASSES,
            "rule": [
                {
                    "match": ["close"],
                    "argv": ["true"],
                    "class": "w",
                    "value_flags": [{"names": ["--comment"], "free": True}],
                    "min_positional": 1,
                    "max_positional": 1,
                    "positional_pattern": ISSUE,
                }
            ],
        }
    )


def test_the_row_of_a_close_with_a_long_comment_says_which_issue_or_that_it_is_cut(box):
    assert gate(f"close --comment '{'why ' * 150}' acme/repo#12", profile=close_rule()) == 0
    page = page_of(box)
    assert "acme/repo#12" in page or "…" in page or "cut" in page


def test_a_caller_cannot_push_its_target_off_the_row_with_spaces(box):
    assert gate("close" + " " * 600 + "acme/repo#12", profile=close_rule()) == 0
    page = page_of(box)
    assert "acme/repo#12" in page


def test_a_row_whose_request_says_it_all_says_it_once(box):
    assert gate("close acme/repo#12", profile=close_rule()) == 0
    assert "ran:" not in page_of(box)


def test_a_command_of_many_words_shows_both_ends(box):
    from hatchway.audit import _ran

    argv = ["tool", *["word"] * 400, "acme/repo#12"]
    line = _ran({"decision": "allowed", "request": "x" * 500, "argv": argv})
    assert line.startswith("tool word") and line.endswith("'acme/repo#12'") and len(line) < 700
    assert _ran({"decision": "allowed", "request": "x" * 500, "argv": [1]}) == ""
    assert _ran({"decision": "refused", "request": "x" * 500, "argv": argv}) == ""


def test_a_withheld_argument_is_not_on_the_page(box):
    p = Profile.from_dict(
        {
            "classes": CLASSES,
            "rule": [
                {
                    "match": ["find"],
                    "argv": ["true"],
                    "class": "w",
                    "withhold": True,
                    "stdin": "--text",
                    "value_flags": [{"names": ["--text"], "free": True}],
                    "max_positional": 1,
                }
            ],
        }
    )
    assert gate("find diagnosis --text hello", profile=p) == 0
    assert "diagnosis" not in page_of(box) and "hello" not in page_of(box)
