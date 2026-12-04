"""The beaconry fragment: read the monitoring-notice history, always as JSON, nothing else."""

from __future__ import annotations

import pytest

from hatchway.config import load_profile
from hatchway.mcp import Result, mk_tools
from hatchway.policy import decide

BEACON_TOOLS = {"beacon_latest", "beacon_list", "beacon_show", "beacon_sources"}
NID = "box/20261204T101500Z-3fa2c1"


@pytest.fixture(scope="module")
def claude_ai():
    return load_profile("claude-ai")


def _allowed(p, request):
    return decide(request, p, flags_present=frozenset())


@pytest.mark.parametrize(
    "request_, argv",
    [
        ("beaconry latest", ("beaconry", "latest", "--json")),
        ("beaconry latest box", ("beaconry", "latest", "--json", "--", "box")),
        (
            "beaconry latest --kind alert box",
            ("beaconry", "latest", "--json", "--kind", "alert", "--", "box"),
        ),
        (
            "beaconry list --since 2d --kind reminder --q 'disk full' --limit 50 box",
            (
                "beaconry",
                "list",
                "--json",
                "--since",
                "2d",
                "--kind",
                "reminder",
                "--q",
                "disk full",
                "--limit",
                "50",
                "--",
                "box",
            ),
        ),
        ("beaconry list", ("beaconry", "list", "--json")),
        (f"beaconry show {NID}", ("beaconry", "show", "--json", "--", NID)),
        ("beaconry sources", ("beaconry", "sources", "--json")),
    ],
)
def test_reads_always_ask_for_json(claude_ai, request_, argv):
    d = _allowed(claude_ai, request_)
    assert d.allowed, d.reason
    assert d.argv == argv


@pytest.mark.parametrize(
    "bad",
    [
        "beaconry latest --on otherhost",  # never read another machine over ssh
        "beaconry latest --on=otherhost",
        "beaconry latest box other",  # one source at most
        "beaconry latest Box",
        "beaconry latest ../etc",
        "beaconry latest 'box; rm -rf ~'",
        "beaconry latest --kind panic",
        "beaconry latest --kind 'alert|x'",
        "beaconry list --limit 51",
        "beaconry list --limit 500",
        "beaconry list --limit 0",
        "beaconry list --since 2w",
        "beaconry list --since 2026-12-01T00:00:00Z",
        "beaconry list --since 1000d",
        "beaconry list --q '-x'",
        "beaconry list --q 'a$(id)'",
        "beaconry list --l 5",  # an argparse abbreviation is not the flag
        "beaconry show",
        "beaconry show box",
        "beaconry show box/../../x",
        f"beaconry show {NID} {NID}",
        f"beaconry show {NID}0",
        "beaconry sources --on otherhost",
        "beaconry sources extra",
        "beaconry tick",
        "beaconry",
    ],
)
def test_abuse_is_refused(claude_ai, bad):
    assert not _allowed(claude_ai, bad).allowed, bad


def test_claude_ai_serves_the_four_beacon_tools_as_reads(claude_ai):
    names = {t.__name__ for t in mk_tools(claude_ai, runner=lambda r: Result(0, "", ""))}
    assert BEACON_TOOLS <= names
    assert {r.klass for r in claude_ai.rules if r.tool in BEACON_TOOLS} == {"read"}
    assert "beacon_latest" in claude_ai.instructions


def test_beacon_tools_build_requests_the_gate_allows(claude_ai):
    seen = []

    def run(request):
        d = decide(request, claude_ai, flags_present=frozenset())
        seen.append(d)
        return Result(0 if d.allowed else 126, "null", d.reason)

    tools = {t.__name__: t for t in mk_tools(claude_ai, runner=run)}
    tools["beacon_latest"]()
    tools["beacon_latest"](source="box", kind="alert")
    tools["beacon_list"](source="box", since="6h", kind="resolved", q="disk", limit="10")
    tools["beacon_show"](id=NID)
    tools["beacon_sources"]()
    assert all(d.allowed for d in seen), [d.reason for d in seen if not d.allowed]
    assert all("--json" in d.argv for d in seen)


def test_the_fragment_alone_holds_only_the_four_reads():
    p = load_profile("beaconry")
    assert {r.tool for r in p.rules} == BEACON_TOOLS
    assert {r.klass for r in p.rules} == {"read"}
    assert all("--on" not in {n for v in r.value_flags for n in v.names} for r in p.rules)
