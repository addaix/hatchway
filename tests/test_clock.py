"""UTC times in an answer are shown in the reader's zone, named; nothing else changes."""

from datetime import UTC, datetime

import pytest

from hatchway.clock import localize
from hatchway.mcp import Result, mk_tool, mk_tools
from hatchway.policy import Rule

NOW = datetime(2026, 12, 4, 18, 30, tzinfo=UTC)
PARIS = "Europe/Paris"


@pytest.mark.parametrize(
    "raw, shown",
    [
        ("2026-12-04T16:18:00Z", "2026-12-04 17:18 CET"),
        ("2026-12-04T16:18:00.123456+00:00", "2026-12-04 17:18 CET"),
        ("2026-12-04 16:18 UTC", "2026-12-04 17:18 CET"),
        ("done at 16:18 UTC.", "done at 17:18 CET."),
        ("2026-07-04T16:18:00Z", "2026-07-04 18:18 CEST"),
    ],
)
def test_utc_times_become_local_with_the_zone_named(raw, shown):
    out = localize(raw, PARIS, now=NOW)
    assert out.splitlines()[0] == "(times in Europe/Paris; now Fri 4 Dec 19:30 CET)"
    assert out.splitlines()[1] == shown


@pytest.mark.parametrize(
    "text",
    [
        "intent 20261201T151433Z-48d04132",
        "at 10:00 tomorrow",
        "UTC+1 is Paris in winter",
        "2026-12-04T16:18:00+01:00",
        "version 0.0.33",
        "",
    ],
)
def test_times_not_marked_utc_are_left_alone(text):
    assert localize(text, PARIS, now=NOW) == text


def test_a_late_bare_time_read_after_midnight_is_yesterday():
    just_after = datetime(2026, 12, 5, 0, 10, tzinfo=UTC)
    assert localize("23:50 UTC", PARIS, now=just_after).splitlines()[1] == "00:50 CET"


def test_no_zone_or_utc_changes_nothing():
    assert localize("2026-12-04T16:18:00Z", None) == "2026-12-04T16:18:00Z"
    assert localize("2026-12-04T16:18:00Z", "UTC") == "2026-12-04T16:18:00Z"


def test_a_tool_shows_its_answer_in_the_zone_it_was_given():
    rule = Rule.from_dict(
        {
            "match": ["crowsnest", "intent", "status"],
            "argv": ["crowsnest"],
            "tool": "intent_status",
        }
    )
    out = mk_tool(
        rule, runner=lambda r: Result(0, "answered 2026-12-04T16:18:00Z", ""), tz=PARIS
    )()
    assert "17:18 CET" in out and "16:18" not in out.split("\n", 1)[1]
    plain = mk_tool(rule, runner=lambda r: Result(0, "answered 2026-12-04T16:18:00Z", ""))()
    assert plain == "answered 2026-12-04T16:18:00Z"


def test_mk_tools_passes_the_zone_to_every_tool():
    from hatchway.config import load_profile

    tools = mk_tools(
        load_profile("claude-ai"),
        runner=lambda r: Result(0, "at 16:18 UTC", ""),
        tz=PARIS,
    )
    assert all("17:18 CET" in t(**_required(t)) for t in tools[:5])


def _required(tool):
    import inspect

    return {
        n: "x"
        for n, p in inspect.signature(tool).parameters.items()
        if p.default is inspect.Parameter.empty
    }
