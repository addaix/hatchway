"""``hatchway audit``: one page from ``calls.jsonl``, who changed what and when, every field escaped."""

import json
import os
import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest

from hatchway.__main__ import main
from hatchway.audit import (
    UNATTRIBUTED,
    audit_page,
    audit_rows,
    parse_since,
    read_calls,
    write_page,
)

NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)


def _rec(ts="2026-12-20T10:00:00+00:00", **kw):
    return {"ts": ts, "agent": "muse", "request": "notes add x", "decision": "allowed", **kw}


def _page(records, **kw):
    return audit_page(records, tz=UTC, now=NOW, **kw)


def test_an_allowed_write_is_a_change_and_a_read_or_a_refusal_is_not():
    rows = audit_rows(
        [
            _rec(**{"class": "write"}),
            _rec(**{"class": "read"}),
            _rec(decision="refused", reason="no rule"),
            _rec(decision="busy", **{"class": "write"}),
        ]
    )
    assert [r.changed for r in rows] == [True, False, False, False]


def test_rows_are_newest_first_and_grouped_by_day():
    page = _page(
        [
            _rec("2026-12-18T09:00:00+00:00", request="older", **{"class": "w"}),
            _rec("2026-12-20T09:00:00+00:00", request="newest", **{"class": "w"}),
            _rec("2026-12-19T09:00:00+00:00", request="middle", **{"class": "w"}),
        ]
    )
    assert page.index("newest") < page.index("middle") < page.index("older")
    assert page.index("2026-12-20 Sun") < page.index("2026-12-19 Sat")


def test_since_leaves_out_older_calls():
    rows = audit_rows(
        [_rec("2026-12-01T00:00:00+00:00"), _rec("2026-12-19T00:00:00+00:00")],
        since=parse_since("7d", now=NOW),
    )
    assert [r.when.day for r in rows] == [19]


def test_who_is_the_authenticated_id_and_everything_else_a_claim_never_the_key():
    """The real label format (``mcp.client_label``): only ``auth=`` is an identity."""
    rows = audit_rows(
        [
            _rec("2026-12-20T10:00:05+00:00", client="auth=phone-app claimed=x ua=Muse/2"),
            _rec("2026-12-20T10:00:04+00:00", client="claimed=foo ua=curl/8"),
            _rec("2026-12-20T10:00:03+00:00", client="ua=x auth=owner-phone"),
            _rec("2026-12-20T10:00:02+00:00", relayed_client="laptop"),
            _rec("2026-12-20T10:00:01+00:00"),
        ]
    )
    assert [(r.who, r.attributed, r.claim) for r in rows] == [
        ("phone-app", True, "claimed=x ua=Muse/2"),
        (UNATTRIBUTED, False, "claimed=foo ua=curl/8"),
        (UNATTRIBUTED, False, "ua=x auth=owner-phone"),  # abuse: an auth= the UA wrote
        (UNATTRIBUTED, False, "relayed laptop"),
        (UNATTRIBUTED, False, ""),
    ]
    page = _page([_rec()])
    assert f'class="who none">{UNATTRIBUTED}<' in page


HOSTILE = '<script>alert(1)</script>"><img src=x onerror=alert(2)>&amp;'


@pytest.mark.parametrize(
    "key",
    ["request", "client", "relayed_client", "agent", "reason", "via", "class", "decision"],
)
def test_every_field_is_escaped(key):
    """Abuse: every field comes from a caller; none may become markup."""
    page = _page([_rec(**{key: HOSTILE})])
    assert "<script" not in page and "<img" not in page
    assert "&lt;script&gt;" in page


def test_a_hostile_timestamp_is_counted_not_shown():
    page = _page([_rec(ts=HOSTILE), _rec()])
    assert "<script" not in page and "1 log line(s) could not be read" in page


def test_the_page_runs_no_script_and_loads_nothing():
    page = _page([_rec(**{"class": "w"})])
    assert "<script" not in page and "src=" not in page and "href=" not in page


def test_reads_and_refusals_are_behind_the_filter():
    page = _page([_rec(**{"class": "read"}), _rec(decision="refused")])
    assert 'id="all"' in page
    assert page.count('class="other"') + page.count('class="refused other"') == 2
    assert 'section class="quiet"' in page  # a day with no change is hidden until asked


def test_read_calls_counts_lines_it_cannot_read(tmp_path):
    log = tmp_path / "calls.jsonl"
    log.write_text(json.dumps(_rec()) + "\nnot json\n[1, 2]\n\n" + json.dumps(_rec()) + "\n")
    records, bad = read_calls(log)
    assert len(records) == 2 and bad == 2
    assert read_calls(tmp_path / "missing.jsonl") == ([], 0)


def test_an_empty_window_says_so():
    assert "No calls in this window." in _page([])


def test_the_page_is_written_for_its_owner_only(tmp_path):
    out = tmp_path / "audit.html"
    out.write_text("old")
    os.chmod(out, 0o644)
    write_page(out, "<p>x</p>")
    assert stat.S_IMODE(out.stat().st_mode) == 0o600 and out.read_text() == "<p>x</p>"


def test_parse_since_refuses_what_it_cannot_read():
    with pytest.raises(ValueError, match="--since"):
        parse_since("yesterday")
    assert parse_since("2026-12-01T09:00+01:00").utcoffset().total_seconds() == 3600


def test_cli_writes_the_page_from_the_configured_log(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path))
    ts = datetime.now(UTC).isoformat(timespec="seconds")
    (tmp_path / "calls.jsonl").write_text(
        json.dumps(_rec(ts, request="notes add today", client="auth=phone", **{"class": "w"}))
        + "\n"
    )
    out = tmp_path / "page.html"
    assert main(["audit", "--out", str(out)]) == 0
    assert "notes add today" in out.read_text()
    assert main(["audit", "--since", "1d"]) == 0
    assert "notes add today" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["audit", "--since", "soon"])


# Review round 1: what the gate really writes, and what a hostile log or --out can do.


@pytest.fixture
def gated(tmp_path):
    """A gate with one writing rule that succeeds and one that exits 1, logging into tmp_path."""
    from hatchway import Profile, Settings

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, code in (("ok", 0), ("bad", 1)):
        tool = bin_dir / name
        tool.write_text(f"#!/bin/sh\nexit {code}\n")
        tool.chmod(0o755)
    settings = Settings(
        path=[str(bin_dir)], config_dir=tmp_path / "cfg", data_dir=tmp_path / "data"
    )
    profile = Profile.from_dict(
        {
            "classes": {"w": {}},
            "rule": [
                {"match": ["ok"], "argv": ["ok"], "class": "w"},
                {"match": ["bad"], "argv": ["bad"], "class": "w"},
                {"match": ["look"], "argv": ["ok"]},
            ],
        }
    )
    return settings, profile


def test_a_run_the_gate_logs_twice_is_one_row_and_a_failed_one_says_so(gated):
    from hatchway import gate

    settings, profile = gated
    assert gate("ok", profile=profile, settings=settings, agent="muse") == 0
    assert gate("bad", profile=profile, settings=settings, agent="muse") == 1
    assert gate("look", profile=profile, settings=settings, agent="muse") == 0
    records, bad = read_calls(settings.data_dir / "calls.jsonl")
    assert len(records) == 6 and bad == 0  # a start and an end line per run
    rows = audit_rows(records)
    assert sorted(r.request for r in rows) == ["bad", "look", "ok"]
    by = {r.request: r for r in rows}
    assert by["ok"].changed and by["ok"].outcome == "allowed w"
    assert by["bad"].changed and by["bad"].outcome == "allowed w, failed (exit 1)"
    assert not by["look"].changed
    page = audit_page(records, tz=UTC, now=NOW)
    assert "2 change(s) of 3 call(s)" in page and "failed (exit 1)" in page


def test_a_start_with_no_end_is_shown_as_such():
    (row,) = audit_rows([_rec(phase="start", **{"class": "w"})])
    assert row.changed and row.outcome == "allowed w, no end logged"


def test_an_out_symlink_is_replaced_never_written_through(tmp_path):
    """Abuse: --out pointing at someone else's file must not truncate or fill it."""
    victim = tmp_path / "victim.txt"
    victim.write_text("theirs")
    os.chmod(victim, 0o644)
    link = tmp_path / "audit.html"
    link.symlink_to(victim)
    write_page(link, "<p>log</p>")
    assert victim.read_text() == "theirs" and stat.S_IMODE(victim.stat().st_mode) == 0o644
    assert not link.is_symlink() and link.read_text() == "<p>log</p>"
    assert stat.S_IMODE(link.stat().st_mode) == 0o600


def test_bidi_and_control_characters_are_shown_not_obeyed_or_dropped():
    """Abuse: a right-to-left override, an escape or a zero-width space must neither respell
    what the page shows nor vanish from it."""
    page = _page(
        [_rec(request="notes add \u202etxt.exe\x1b[2J\x00\trm\u200bx", reason="r\u202ex")]
    )
    assert "\u202e" not in page and "\x1b" not in page and "\x00" not in page
    assert "notes add \ufffdtxt.exe\ufffd[2J\ufffd\ufffdrm\ufffdx" in page


def test_a_time_at_the_edge_of_the_calendar_is_counted_not_a_crash():
    page = _page([_rec(ts="9999-12-31T23:59:59-05:00"), _rec(ts="0001-01-01T00:00:00+05:00")])
    assert "2 log line(s) could not be read" in page


def test_a_huge_span_is_refused_as_unreadable_not_a_crash():
    with pytest.raises(ValueError, match="--since"):
        parse_since("99999999999d")


def test_a_line_nested_too_deep_is_counted(tmp_path):
    log = tmp_path / "calls.jsonl"
    log.write_text("[" * 100_000 + "\n" + json.dumps(_rec()) + "\n")
    records, bad = read_calls(log)
    assert len(records) == 1 and bad == 1


def test_read_calls_keeps_only_the_window(tmp_path):
    log = tmp_path / "calls.jsonl"
    log.write_text(
        json.dumps(_rec("2026-11-01T00:00:00+00:00")) + "\n" + json.dumps(_rec()) + "\n"
    )
    records, bad = read_calls(log, since=parse_since("7d", now=NOW))
    assert [r["ts"][:10] for r in records] == ["2026-12-20"] and bad == 0


def test_a_field_that_is_not_text_is_left_empty():
    (row,) = audit_rows([_rec(**{"class": {"a": 1}, "client": ["x"]})])
    assert row.klass == "" and not row.changed and row.who == UNATTRIBUTED


def test_since_and_all_cannot_both_be_given(tmp_path, monkeypatch):
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path))
    with pytest.raises(SystemExit):
        main(["audit", "--since", "1d", "--all"])


def test_a_bare_since_date_is_read_in_the_pages_zone():
    from datetime import timedelta, timezone

    cet = timezone(timedelta(hours=1))
    assert parse_since("2026-12-01", tz=cet).isoformat() == "2026-12-01T00:00:00+01:00"


# Review round 2


def test_two_runs_with_the_same_key_are_two_rows_and_a_cut_one_still_shows():
    """Abuse: the same request twice in one second, the second cut off (no end)."""
    run = {"class": "w"}
    rows = audit_rows(
        [
            _rec(phase="start", **run),
            _rec(phase="end", status=0, **run),
            _rec(phase="start", **run),
        ]
    )
    assert sorted(r.outcome for r in rows) == ["allowed w", "allowed w, no end logged"]


@pytest.mark.parametrize("since", ["0001-01-01T00:00+14:00", "9999-12-31T23:59-14:00"])
def test_a_since_at_the_edge_of_the_calendar_is_refused_not_a_crash(since):
    with pytest.raises(ValueError, match="too far"):
        parse_since(since)


@pytest.mark.parametrize(
    ("status", "said"), [(1, "exit 1"), ("0.0", "exit ?"), ("9" * 5000, "exit ?")]
)
def test_an_odd_exit_status_is_failed_and_never_printed_whole(status, said):
    (row,) = audit_rows([_rec(phase="end", status=status, **{"class": "w"})])
    assert row.outcome == f"allowed w, failed ({said})"


def test_an_out_that_is_a_folder_or_has_no_folder_is_a_usage_error(tmp_path, monkeypatch):
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path))
    for out in (tmp_path, tmp_path / "missing" / "a.html"):
        with pytest.raises(SystemExit):
            main(["audit", "--out", str(out)])
    assert not (tmp_path / "missing").exists()


def test_an_offset_with_seconds_reads_as_hours_and_minutes():
    from datetime import timedelta, timezone

    odd = timezone(timedelta(hours=5, minutes=30, seconds=45))
    assert "Times are UTC+05:30 " in audit_page([], tz=odd, now=NOW)


# #142: connector refusals, --out that is not a file, digits that are not ASCII


def test_a_connector_refusal_is_dated_and_shown_with_its_reason(tmp_path):
    import asyncio
    from types import SimpleNamespace

    pytest.importorskip("fastmcp")
    from hatchway.config import Settings
    from hatchway.connector import Allow, middleware

    settings = Settings.from_mapping({}, config_dir=tmp_path / "c", data_dir=tmp_path)
    mw = middleware(
        Allow("github", "octocat"),
        settings=settings,
        token_getter=lambda: SimpleNamespace(claims={"login": "mallory"}),
    )

    async def nxt(_):
        return "ran"

    with pytest.raises(PermissionError):
        asyncio.run(mw.on_request(SimpleNamespace(method="tools/call"), nxt))
    records, unreadable = read_calls(tmp_path / "calls.jsonl")
    assert unreadable == 0
    (row,) = audit_rows(records)
    assert row.decision == "refused" and row.reason == "identity not allowed"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs here")
def test_an_out_that_is_not_a_regular_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path))
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    link = tmp_path / "to-pipe"
    link.symlink_to(fifo)
    for out in (fifo, link):
        with pytest.raises(SystemExit):
            main(["audit", "--out", str(out)])
        assert stat.S_ISFIFO(os.stat(out).st_mode)  # untouched
    page = tmp_path / "page.html"
    page.write_text("old")
    other = tmp_path / "link.html"
    other.symlink_to(page)
    assert main(["audit", "--out", str(other)]) == 0  # a link to a file is replaced, as before
    assert page.read_text() == "old"


def test_out_dash_is_stdout(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert main(["audit", "--out", "-"]) == 0
    assert capsys.readouterr().out.startswith("<!") and not (tmp_path / "-").exists()


@pytest.mark.parametrize("since", ["", " ", "\u0667d", "\u0662\u0660\u0662\u0666-12-01"])
def test_an_empty_or_non_ascii_since_is_refused(since, tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="--since"):
        parse_since(since)
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path))
    with pytest.raises(SystemExit):
        main(["audit", "--since", since])


@pytest.mark.parametrize("status", ["\u0663", "0_0", "+0", " 0 "])
def test_a_status_is_ascii_digits_or_not_a_number(status):
    (row,) = audit_rows([_rec(phase="end", status=status, **{"class": "w"})])
    assert row.outcome == "allowed w, failed (exit ?)"


@pytest.mark.skipif(not os.path.exists("/proc/self/fd"), reason="no /proc here")
def test_an_out_that_leads_through_proc_is_refused_even_when_stdout_is_a_file(
    tmp_path, monkeypatch
):
    """#142 review: /dev/stdout leads to /proc/self/fd/1, a regular file when stdout is one
    (as under pytest's fd capture, which this test relies on)."""
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path))
    link = tmp_path / "stdout"
    link.symlink_to("/proc/self/fd/1")
    with pytest.raises(SystemExit):
        main(["audit", "--out", str(link)])
    assert link.is_symlink()  # not replaced
    for out in ("/dev/stdout", "/proc/self/fd/1"):
        with pytest.raises(SystemExit):
            main(["audit", "--out", out])


@pytest.mark.skipif(not os.path.exists("/proc/self/fd"), reason="no /proc here")
def test_a_dot_dot_after_a_link_is_followed_as_the_kernel_does(tmp_path, monkeypatch):
    """#142 review round 2: ``e2/..`` is /dev when e2 leads to /dev/shm, whatever the text says."""
    from hatchway.audit import out_refusal

    monkeypatch.chdir(tmp_path)
    (tmp_path / "e2").symlink_to("/dev/shm")
    (tmp_path / "e").symlink_to("/proc/self/fdinfo")
    (tmp_path / "y").symlink_to("e/../fd/1")
    assert out_refusal(Path("e2/../stdout"))
    assert out_refusal(Path("y"))
    assert out_refusal(tmp_path / "e2" / ".." / "null")
    (tmp_path / "plain").mkdir()
    assert out_refusal(Path("plain/../page.html")) is None
