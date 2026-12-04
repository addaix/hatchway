"""The beaconry fragment: read the notice history and the settings, always as JSON; the only
writes are ack, silence and unsilence (reversible, audited, always `--by bosun`)."""

from __future__ import annotations

import pytest

from hatchway.config import load_profile
from hatchway.mcp import Result, annotations_of, mk_tools
from hatchway.policy import decide

BEACON_READS = {
    "beacon_latest",
    "beacon_list",
    "beacon_show",
    "beacon_sources",
    "beacon_settings",
    "beacon_audit",
}
BEACON_WRITES = {"beacon_ack", "beacon_silence", "beacon_unsilence"}
BEACON_TOOLS = BEACON_READS | BEACON_WRITES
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
        ("beaconry settings", ("beaconry", "settings", "--json")),
        ("beaconry settings box", ("beaconry", "settings", "--json", "--", "box")),
        (
            "beaconry audit --since 2d --limit 10 box",
            ("beaconry", "audit", "--json", "--since", "2d", "--limit", "10", "--", "box"),
        ),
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


def test_claude_ai_serves_the_beacon_reads_as_reads(claude_ai):
    names = {t.__name__ for t in mk_tools(claude_ai, runner=lambda r: Result(0, "", ""))}
    assert BEACON_READS <= names and not BEACON_WRITES & names  # writes: only if served
    assert {r.klass for r in claude_ai.rules if r.tool in BEACON_READS} == {"read"}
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


def test_the_fragment_holds_the_reads_and_three_audited_writes():
    p = load_profile("beaconry")
    assert {r.tool for r in p.rules} == BEACON_TOOLS
    assert {r.tool for r in p.rules if r.klass == "read"} == BEACON_READS
    assert {r.tool for r in p.rules if r.klass == "alerts_write"} == BEACON_WRITES
    assert p.classes["alerts_write"]["destructive"] is False
    assert "requires_flag" not in p.classes["alerts_write"]
    for r in p.rules:
        names = {n for v in r.value_flags for n in v.names}
        assert not names & {"--on", "--by", "-o", "-b"}, r.tool
        assert r.argv[2] == "--json", r.tool
        assert not any(v.free for v in r.value_flags), r.tool
    for r in p.rules:
        if r.klass == "alerts_write":
            assert r.argv[3:] == ("--by", "bosun"), r.tool


# --- the writes: ack, silence, unsilence (alerts_write) --------------------------------

BY = ("--by", "bosun")


@pytest.mark.parametrize(
    "request_, argv",
    [
        ("beaconry ack box all", ("beaconry", "ack", "--json", *BY, "--", "box", "all")),
        (
            "beaconry ack box svc:caddy",
            ("beaconry", "ack", "--json", *BY, "--", "box", "svc:caddy"),
        ),
        (
            "beaconry ack --reason 'on it' box disk:/root/py",
            (
                "beaconry",
                "ack",
                "--json",
                *BY,
                "--reason",
                "on it",
                "--",
                "box",
                "disk:/root/py",
            ),
        ),
        (
            "beaconry ack box http:https://apps.example.com/",
            ("beaconry", "ack", "--json", *BY, "--", "box", "http:https://apps.example.com/"),
        ),
        (
            "beaconry silence --for 4h --reason 'planned upgrade' box 'svc:*'",
            (
                "beaconry",
                "silence",
                "--json",
                *BY,
                "--for",
                "4h",
                "--reason",
                "planned upgrade",
                "--",
                "box",
                "svc:*",
            ),
        ),
        (
            "beaconry silence --for 30d --reason 'known, fix due' box disk",
            (
                "beaconry",
                "silence",
                "--json",
                *BY,
                "--for",
                "30d",
                "--reason",
                "known, fix due",
                "--",
                "box",
                "disk",
            ),
        ),
        (
            "beaconry silence --for 720h --reason x box disk",
            (
                "beaconry",
                "silence",
                "--json",
                *BY,
                "--for",
                "720h",
                "--reason",
                "x",
                "--",
                "box",
                "disk",
            ),
        ),
        (
            "beaconry unsilence box s-1a2b3c4d",
            ("beaconry", "unsilence", "--json", *BY, "--", "box", "s-1a2b3c4d"),
        ),
    ],
)
def test_writes_pin_json_and_bosun(claude_ai, request_, argv):
    d = _allowed(claude_ai, request_)
    assert d.allowed, d.reason
    assert d.argv == argv and d.klass == "alerts_write"


@pytest.mark.parametrize(
    "bad",
    [
        "beaconry ack box",  # a key (or all) is required
        "beaconry ack all",
        "beaconry ack box all extra",
        "beaconry ack --by me box all",  # who it is, is pinned
        "beaconry ack --by=me box all",
        "beaconry ack -b me box all",
        "beaconry ack --on otherhost box all",
        "beaconry ack box ../x",
        "beaconry ack box 'svc:a..b'",
        "beaconry ack box -all",
        "beaconry ack box 'all; id'",
        "beaconry ack box 'svc:$(id)'",
        "beaconry ack --reason '-x' box all",
        "beaconry silence box disk",  # --for and --reason are required
        "beaconry silence --for 4h box disk",
        "beaconry silence --reason x box disk",
        "beaconry silence --for 31d --reason x box disk",  # at most 30 days
        "beaconry silence --for 721h --reason x box disk",
        "beaconry silence --for 0h --reason x box disk",
        "beaconry silence --for 2w --reason x box disk",
        "beaconry silence --for 4 --reason x box disk",
        "beaconry silence --until 2027-01-01T00:00:00Z --reason x box disk",
        "beaconry silence --for 4h --reason x box '*'",  # never everything
        "beaconry silence --for 4h --reason x box '*:caddy'",
        "beaconry silence --for 4h --reason x box 'svc:*:*'",
        "beaconry silence --for 4h --reason x box 'svc:[ab]'",
        "beaconry silence --for 4h --reason 'x; rm -rf ~' box disk",
        "beaconry silence --for 4h --reason x --by me box disk",
        "beaconry silence --fo 4h --reason x box disk",  # an abbreviation is not the flag
        "beaconry unsilence box",
        "beaconry unsilence box s-1a2b",
        "beaconry unsilence box s-1a2b3c4d s-1a2b3c4e extra",
        "beaconry unsilence --by me box s-1a2b3c4d",
        "beaconry set box DISK_WARN_PCT 85",  # tuning knobs is not offered
        "beaconry set box renotify_hours 12 --by bosun",
        "beaconry mcp",
        "beaconry settings --on otherhost",
        "beaconry settings box other",
        "beaconry audit --limit 51",
        "beaconry audit --since 2w",
    ],
)
def test_write_abuse_is_refused(claude_ai, bad):
    assert not _allowed(claude_ai, bad).allowed, bad


def test_the_writes_are_served_only_with_their_class_and_never_destructive(claude_ai):
    tools = mk_tools(
        claude_ai, runner=lambda r: Result(0, "", ""), classes=["read", "alerts_write"]
    )
    assert BEACON_TOOLS <= {t.__name__ for t in tools}
    for t in tools:
        if t.__name__ in BEACON_WRITES:
            assert annotations_of(t, claude_ai) == {
                "readOnlyHint": False,
                "destructiveHint": False,
            }
            assert (
                "offset" not in t.__signature__.parameters
            )  # a write is never re-run to page


def test_write_tools_build_requests_the_gate_allows(claude_ai):
    seen = []

    def run(request):
        d = decide(request, claude_ai, flags_present=frozenset())
        seen.append(d)
        return Result(0 if d.allowed else 126, "{}", d.reason)

    tools = {
        t.__name__: t
        for t in mk_tools(claude_ai, runner=run, classes=["read", "alerts_write"])
    }
    tools["beacon_settings"](source="box")
    tools["beacon_audit"](source="box", since="2d", limit="5")
    tools["beacon_ack"](source_and_key=["box", "all"])
    tools["beacon_silence"](
        source_and_match=["box", "svc:*"], for_="4h", reason="planned upgrade"
    )
    tools["beacon_unsilence"](source_and_id=["box", "s-1a2b3c4d"])
    assert all(d.allowed for d in seen), [d.reason for d in seen if not d.allowed]
    assert all(d.argv[3:5] == BY for d in seen if d.klass == "alerts_write")
