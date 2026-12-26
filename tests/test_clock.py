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
        load_profile("beaconry"),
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


NEW_YORK = "America/New_York"


@pytest.mark.parametrize(
    "zone, written",
    [
        (PARIS, "2026-02-30 10:00 UTC"),  # no such day
        (PARIS, "2026-02-30T10:00 UTC"),
        (PARIS, "2026-13-01T10:00:00Z"),
        (PARIS, "2026-12-04T10:61:00Z"),
        (PARIS, "2016-12-31T23:59:60Z"),  # a leap second
        (PARIS, "0000-00-00 00:00:00 UTC"),
        (PARIS, "24:00 UTC"),
        (PARIS, "10:61 UTC"),
        (PARIS, "9999-12-31T23:59:59Z"),  # past the last year there, in Paris
        (NEW_YORK, "0001-01-01T00:00:00Z"),  # before the first one, in New York
    ],
)
def test_a_time_that_cannot_be_placed_stays_as_written(zone, written):
    assert localize(f"until {written}.", zone, now=NOW) == f"until {written}."
    both = localize(f"until {written}, made 2026-12-04T18:24:02Z", zone, now=NOW)
    head, line = both.split("\n")
    assert head.startswith(f"(times in {zone}; now ")
    assert line.startswith(f"until {written}, made 2026-12-04 ") and "18:24" not in line


def test_a_tool_answers_when_its_output_holds_a_time_that_cannot_be_placed():
    rule = Rule.from_dict({"match": ["ol"], "argv": ["ol"], "tool": "ol"})
    out = mk_tool(rule, runner=lambda r: Result(0, "due 2026-02-30 10:00 UTC", ""), tz=PARIS)()
    assert out == "due 2026-02-30 10:00 UTC"


@pytest.mark.parametrize(
    "written, shown",
    [
        ("2026-12-04, 23:30 UTC", "2026-12-05, 00:30 CET"),
        ("2026-12-04,23:30 UTC", "2026-12-05,00:30 CET"),
        ("2026-12-04 ,  23:30:15 UTC", "2026-12-05 ,  00:30 CET"),
        ("2026-12-04  23:30 UTC", "2026-12-05  00:30 CET"),
        ("2026-12-04\t23:30Z", "2026-12-05\t00:30 CET"),
        ("2026-12-04 9:00 UTC", "2026-12-04 10:00 CET"),
        ("2026-12-04, 9:00 UTC", "2026-12-04, 10:00 CET"),
    ],
)
def test_the_date_beside_a_time_moves_with_it_and_what_parts_them_stays(written, shown):
    assert localize(f"due {written}.", PARIS, now=NOW).splitlines()[1] == f"due {shown}."


def test_a_one_digit_hour_moves_the_day_back_too():
    out = localize("2026-12-04 2:00 UTC", NEW_YORK, now=NOW)
    assert out.splitlines()[1] == "2026-12-03 21:00 EST"


@pytest.mark.parametrize(
    "written", ["2026-02-30, 10:00 UTC", "2026-12-04, 24:00 UTC", "2026-02-30  9:00 UTC"]
)
def test_a_date_that_cannot_be_placed_keeps_its_hour_however_it_is_written(written):
    assert localize(written, PARIS, now=NOW) == written


def test_a_date_on_the_line_above_is_not_that_of_a_time():
    out = localize("2026-12-01\n18:17 UTC", PARIS, now=NOW)
    assert out.splitlines()[1:] == ["2026-12-01", "19:17 CET"]
