"""The taskdone fragment: a report of a manual task's outcome through ``ol done``, nothing more."""

from __future__ import annotations

import pytest

from hatchway.config import load_profile
from hatchway.mcp import Result, annotations_of, mk_tools
from hatchway.policy import decide

P_FLEET = load_profile("claude-fleet")

TASK = "acme/tracker/42"
BY = ("--by", "browser")
FLAGS = frozenset({"allow-task-report"})


@pytest.fixture(scope="module")
def profile():
    return load_profile("taskdone")


def _decide(p, request, flags=FLAGS):
    return decide(request, p, flags_present=flags)


@pytest.mark.parametrize("outcome", ["blocked", "needs-owner"])
def test_a_blocked_report_runs_ol_done_by_browser(profile, outcome):
    d = _decide(
        profile, f"ol done --outcome {outcome} --note 'the page asked for a login' {TASK}"
    )
    assert d.allowed, d.reason
    assert d.argv[:4] == ("ol", "done", *BY)
    assert d.argv[4:] == (
        "--outcome",
        outcome,
        "--note",
        "the page asked for a login",
        "--",
        TASK,
    )


def test_a_done_report_needs_no_note(profile):
    """`ol done` refuses a note on a done report (its comment is the check's), so none is required."""
    d = _decide(profile, f"ol done --outcome done {TASK}")
    assert d.allowed, d.reason
    assert d.argv == ("ol", "done", *BY, "--outcome", "done", "--", TASK)


def test_without_the_flag_file_the_tool_is_refused(profile):
    d = _decide(profile, f"ol done --outcome done {TASK}", flags=frozenset())
    assert not d.allowed and "allow-task-report" in d.reason


@pytest.mark.parametrize(
    "bad",
    [
        f"ol done --outcome closed --note ok {TASK}",  # an outcome not in the list
        f"ol done --outcome DONE --note ok {TASK}",
        f"ol done --note ok {TASK}",  # no outcome
        f"ol done --outcome blocked --note 'see https://example.org/x' {TASK}",  # no link in a note
        f"ol done --outcome blocked --note 'finish at www.example-login.com/x' {TASK}",  # linked w/o scheme
        f"ol done --outcome blocked --note 'log in at example.org/login first' {TASK}",
        f"ol done --outcome blocked --note 'Visit WWW dot example' {TASK}",
        f"ol done --outcome blocked --note 'see GH-12 for the steps' {TASK}",  # links in repo
        f"ol done --outcome done --note '--force' {TASK}",  # a note that is a flag
        f"ol done --outcome done --note '-x' {TASK}",
        f"ol done --outcome done --note 'ok' --force {TASK}",  # a flag of its own
        f"ol done --outcome done --note ok --by owner {TASK}",  # cannot change who reports
        f"ol done --outcome done --note ok --by=person {TASK}",
        "ol done --outcome done --note ok",  # no task
        f"ol done --outcome done --note ok {TASK} acme/tracker/43",  # two tasks
        "ol done --outcome done --note ok acme/tracker#42",  # not the id form
        "ol done --outcome done --note ok acme/../etc/42",
        "ol done --outcome done --note ok acme/tracker/0",
        "ol done --outcome done --note ok acme/tracker/42/extra",
        "ol done --outcome done --note ok -acme/tracker/42",
        "ol done --outcome done --note 'a;rm -rf x' acme/tracker/42",
        "ol done --outcome done --note '$(id)' acme/tracker/42",
        "ol done --outcome done --note ok acme/tracker/42; id",
        f"ol done --outcome done --note '{'x' * 201}' {TASK}",  # over the cap
        "ol snooze acme/tracker/42 tomorrow",  # a sibling verb is not offered
        "ol close acme/tracker/42",
    ],
)
def test_abuse_is_refused(profile, bad):
    assert not _decide(profile, bad).allowed, bad


def test_the_note_at_the_cap_passes(profile):
    note = "x" * 200
    assert _decide(profile, f"ol done --outcome blocked --note {note} {TASK}").allowed


def test_a_machine_narrows_the_task_to_its_own_repositories(tmp_path):
    (tmp_path / "mine.toml").write_text(
        'extends = "taskdone"\n[[narrow]]\ntool = "task_done"\n'
        'positional_pattern = "myorg/[a-z-]+/[0-9]+"\n'
    )
    mine = load_profile(str(tmp_path / "mine.toml"))
    assert _decide(mine, "ol done --outcome blocked --note ok myorg/tasks/7").allowed
    outside = _decide(mine, "ol done --outcome blocked --note ok other/tasks/7")
    assert not outside.allowed


def test_the_fragment_holds_one_gated_non_destructive_rule(profile):
    assert [r.tool for r in profile.rules] == ["task_done"]
    assert profile.classes["task_report"]["requires_flag"] == "allow-task-report"
    assert profile.classes["task_report"]["destructive"] is False
    assert profile.classes["task_report"]["mcp"] == "on"  # stated: independent of the default


def test_the_tool_is_served_only_with_its_class_and_builds_an_allowed_request(profile):
    assert "task_done" not in {
        t.__name__ for t in mk_tools(profile, runner=lambda r: Result(0, "", ""))
    }
    seen = []

    def run(request):
        d = decide(request, profile, flags_present=FLAGS)
        seen.append(d)
        return Result(0 if d.allowed else 126, "{}", d.reason)

    tools = {t.__name__: t for t in mk_tools(profile, runner=run, classes=["task_report"])}
    t = tools["task_done"]
    assert annotations_of(t, profile) == {"readOnlyHint": False, "destructiveHint": False}
    assert "offset" not in t.__signature__.parameters
    t(task=TASK, outcome="blocked", note="the page asked for a login")
    assert seen and all(d.allowed for d in seen), [d.reason for d in seen if not d.allowed]


@pytest.mark.parametrize(
    "request_text",
    [
        f"ol done --outcome done --outcome blocked {TASK}",  # a value flag twice
        f"ol done --outcome blocked --note one --note two {TASK}",
        f"ol done --outcome=done --outcome blocked {TASK}",  # '=' form then spaced form
        f"ol done --outcome blocked --note a --outcome done {TASK}",  # not adjacent
    ],
)
def test_a_value_flag_given_twice_is_refused(profile, request_text):
    d = _decide(profile, request_text)
    assert not d.allowed
    assert "given twice" in d.reason


def test_a_value_flag_given_once_still_passes(profile):
    assert _decide(profile, f"ol done --outcome blocked --note one {TASK}").allowed


def test_a_boolean_flag_given_twice_is_not_refused():
    """A boolean flag carries no value to smuggle, so repeating it stays allowed (as before)."""
    d = decide("crowsnest triage -q -q", P_FLEET)
    assert d.allowed, d.reason
