"""``hatchway audit``: one page from ``calls.jsonl``, who changed what and when, every field escaped."""

import json
import os
import stat
from datetime import UTC, datetime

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


def test_who_is_the_client_a_claim_or_unattributed_never_the_key():
    rows = audit_rows(
        [
            _rec("2026-12-20T10:00:03+00:00", client="phone"),
            _rec("2026-12-20T10:00:02+00:00", relayed_client="laptop"),
            _rec("2026-12-20T10:00:01+00:00"),
        ]
    )
    assert [(r.who, r.attributed) for r in rows] == [
        ("phone", True),
        ("claims laptop", False),
        (UNATTRIBUTED, False),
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
        json.dumps(_rec(ts, request="notes add today", client="phone", **{"class": "w"}))
        + "\n"
    )
    out = tmp_path / "page.html"
    assert main(["audit", "--out", str(out)]) == 0
    assert "notes add today" in out.read_text()
    assert main(["audit", "--since", "1d"]) == 0
    assert "notes add today" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["audit", "--since", "soon"])
