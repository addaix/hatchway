"""An attributed audit page from the gate's ``calls.jsonl``: who changed what, and when.

The gate appends one line per request (agent, client, rule, outcome), never the command's
output. :func:`audit_page` turns those lines into one self-contained HTML page a phone can
read: newest first, grouped by day, one row per request that changed something (an allowed
request of any class but ``read``); reads, refusals and the rest are on the page too, shown
by a checkbox that needs no script.

Every field comes from a caller, so every field is escaped, and the page shows only what the
log holds. Who made a call is said as the log says it: ``client`` is the label this machine's
own MCP server gave it, ``relayed_client`` is what a far caller *claimed* (marked as a claim),
and a call with neither is labelled unattributed, never guessed from the agent's key.

>>> rows = audit_rows([{"ts": "2026-12-20T10:00:00+00:00", "agent": "muse",
...     "request": "notes add x", "decision": "allowed", "class": "write", "client": "phone"}])
>>> rows[0].changed, rows[0].who
(True, 'phone')
"""

from __future__ import annotations

import html
import json
import os
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path

#: the class a reading rule has; an allowed request of any other class changed something
READ_CLASS = "read"
#: the window ``hatchway audit`` covers when ``--since`` is not given
DFLT_SINCE = "7d"
_UNITS = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}
UNATTRIBUTED = "unattributed"


@dataclass(frozen=True)
class AuditRow:
    """One logged request, as the page shows it."""

    when: datetime
    agent: str
    who: str  # the client, a claimed client, or UNATTRIBUTED
    attributed: bool  # ``who`` is this machine's own label (``client``), not a claim
    request: str
    decision: str
    klass: str
    status: str
    reason: str
    via: str

    @property
    def changed(self) -> bool:
        """An allowed request of a writing class: what the page is for."""
        return self.decision == "allowed" and self.klass not in ("", READ_CLASS)


def parse_since(text: str, *, now: datetime | None = None) -> datetime:
    """The start of the window ``text`` names: a span back from ``now`` (``30m``, ``24h``,
    ``7d``, ``2w``) or a date or time (``2026-12-01``, ``2026-12-01T09:00``, UTC unless it
    says otherwise).

    >>> now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    >>> parse_since("7d", now=now).isoformat()
    '2026-12-13T12:00:00+00:00'
    >>> parse_since("2026-12-01", now=now).isoformat()
    '2026-12-01T00:00:00+00:00'
    >>> parse_since("soon")
    Traceback (most recent call last):
    ...
    ValueError: --since 'soon': give a span (30m, 24h, 7d, 2w) or a date (2026-12-01)
    """
    now = now or datetime.now(UTC)
    m = re.fullmatch(r"\s*(\d+)\s*([mhdw])\s*", text)
    if m:
        return now - timedelta(**{_UNITS[m[2]]: int(m[1])})
    try:
        when = datetime.fromisoformat(text.strip())
    except ValueError:
        raise ValueError(
            f"--since {text!r}: give a span (30m, 24h, 7d, 2w) or a date (2026-12-01)"
        ) from None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def read_calls(path: Path) -> tuple[list[dict], int]:
    """The records of ``calls.jsonl`` at ``path``, and how many lines could not be read.

    A missing log is an empty one. A line that is not a JSON object is counted, not shown.
    """
    if not path.exists():
        return [], 0
    records, bad = [], 0
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError:
                bad += 1
                continue
            if isinstance(record, dict):
                records.append(record)
            else:
                bad += 1
    return records, bad


def _text(record: dict, key: str) -> str:
    value = record.get(key)
    return "" if value is None else str(value)


def _who(record: dict) -> tuple[str, bool]:
    if client := _text(record, "client"):
        return client, True
    if claimed := _text(record, "relayed_client"):
        return f"claims {claimed}", False
    return UNATTRIBUTED, False


def _when(record: dict) -> datetime | None:
    try:
        when = datetime.fromisoformat(_text(record, "ts"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _rows(records: Iterable[dict], since: datetime | None) -> Iterator[AuditRow | None]:
    for r in records:
        when = _when(r)
        if when is None:
            yield None  # a record with no readable time: counted, not placed
            continue
        if since is not None and when < since:
            continue
        who, attributed = _who(r)
        yield AuditRow(
            when=when,
            agent=_text(r, "agent"),
            who=who,
            attributed=attributed,
            request=_text(r, "request"),
            decision=_text(r, "decision"),
            klass=_text(r, "class"),
            status=_text(r, "status"),
            reason=_text(r, "reason"),
            via=_text(r, "via"),
        )


def audit_rows(records: Iterable[dict], *, since: datetime | None = None) -> list[AuditRow]:
    """The rows of ``records`` from ``since`` on, newest first (records with no readable
    time are left out: :func:`audit_page` counts them)."""
    return sorted(
        (row for row in _rows(records, since) if row is not None),
        key=lambda row: row.when,
        reverse=True,
    )


_CSS = """
body{font:15px/1.4 system-ui,sans-serif;margin:0 auto;max-width:52rem;padding:0 .8rem 3rem;color:#1b1f24;background:#fff}
h1{font-size:1.3rem;margin:1rem 0 .2rem}h2{font-size:1rem;margin:1.4rem 0 .4rem;border-bottom:1px solid #d0d7de}
.meta{color:#57606a;font-size:.85rem}label{display:block;margin:.8rem 0;font-size:.95rem}
ol{list-style:none;padding:0;margin:0}li{padding:.45rem 0;border-bottom:1px solid #eaeef2}
.top{display:flex;flex-wrap:wrap;gap:.2rem .7rem;font-size:.85rem;color:#57606a}
.req{font-family:ui-monospace,monospace;font-size:.9rem;overflow-wrap:anywhere;margin-top:.15rem}
.who{font-weight:600;color:#1b1f24}.claim,.none{font-style:italic}.none{color:#cf222e}
.tag{border-radius:.6rem;padding:0 .45rem;background:#eaeef2}.changed .tag{background:#fff8c5}
.refused .tag{background:#ffebe9}.reason{color:#57606a;font-size:.85rem;overflow-wrap:anywhere}
#all:not(:checked)~main li.other,#all:not(:checked)~main section.quiet{display:none}
@media (prefers-color-scheme:dark){body{background:#0d1117;color:#e6edf3}.who{color:#e6edf3}
li{border-color:#21262d}h2{border-color:#30363d}.tag{background:#21262d}
.changed .tag{background:#3b2e00}.refused .tag{background:#490202}}
"""


def _row_html(row: AuditRow, tz: tzinfo | None) -> str:
    e = html.escape
    kind = "changed" if row.changed else ("refused" if row.decision == "refused" else "other")
    css = "refused other" if kind == "refused" else kind
    who_class = (
        "who" if row.attributed else ("who none" if row.who == UNATTRIBUTED else "who claim")
    )
    outcome = row.decision + (f" {row.klass}" if row.klass else "")
    parts = [
        f'<time datetime="{e(row.when.isoformat())}">{e(row.when.astimezone(tz).strftime("%H:%M:%S"))}</time>',
        f'<span class="{who_class}">{e(row.who)}</span>',
        f"<span>key {e(row.agent) or '?'}</span>",
        f'<span class="tag">{e(outcome) or "?"}</span>',
    ]
    if row.via:
        parts.append(f"<span>via {e(row.via)}</span>")
    reason = f'<div class="reason">{e(row.reason)}</div>' if row.reason else ""
    return (
        f'<li class="{css}"><div class="top">{"".join(parts)}</div>'
        f'<div class="req">{e(row.request)}</div>{reason}</li>'
    )


def audit_page(
    records: Iterable[dict],
    *,
    since: datetime | None = None,
    unreadable: int = 0,
    tz: tzinfo | None = None,
    title: str = "hatchway audit",
    now: datetime | None = None,
) -> str:
    """One self-contained HTML page of ``records`` (see the module docstring).

    ``tz`` is the zone the times are shown in (default: this machine's); ``unreadable`` is
    the count of log lines :func:`read_calls` could not read, said on the page so a damaged
    log never reads as a quiet one.
    """
    e = html.escape
    now = (now or datetime.now(UTC)).astimezone(tz)
    records = list(records)
    undated = sum(_when(r) is None for r in records)
    rows = audit_rows(records, since=since)
    changed = sum(r.changed for r in rows)
    days: dict[str, list[AuditRow]] = {}
    for row in rows:
        days.setdefault(row.when.astimezone(tz).strftime("%Y-%m-%d %a"), []).append(row)
    sections = []
    for day, day_rows in days.items():
        quiet = "" if any(r.changed for r in day_rows) else ' class="quiet"'
        n = sum(r.changed for r in day_rows)
        items = "".join(_row_html(r, tz) for r in day_rows)
        sections.append(
            f'<section{quiet}><h2>{e(day)} <span class="meta">{n} changed, '
            f"{len(day_rows)} in all</span></h2><ol>{items}</ol></section>"
        )
    window = f"since {since.astimezone(tz):%Y-%m-%d %H:%M}" if since else "the whole log"
    damaged = unreadable + undated
    notes = (
        f'<p class="meta none">{damaged} log line(s) could not be read and are not shown.</p>'
        if damaged
        else ""
    )
    empty = "" if rows else '<p class="meta">No calls in this window.</p>'
    offset = now.strftime("%z")
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{e(title)}</title><style>{_CSS}</style></head><body>"
        f"<h1>{e(title)}</h1>"
        f'<p class="meta">{changed} change(s) of {len(rows)} call(s), {e(window)}. '
        f"Times are UTC{offset[:3]}:{offset[3:]}. Made {now:%Y-%m-%d %H:%M}. "
        "Who: the client this machine's MCP server named; <i>claims</i> marks a name a far "
        "caller gave; <i>unattributed</i> means the log names no client.</p>"
        f"{notes}"
        '<input type="checkbox" id="all"><label for="all">Show reads, refusals and the rest '
        "too</label>"
        f"<main>{''.join(sections)}{empty}</main></body></html>\n"
    )


def write_page(path: Path, page: str) -> Path:
    """Write ``page`` to ``path``, readable by its owner only: it holds the gate's log."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(page)
    return path
