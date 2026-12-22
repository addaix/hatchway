"""An attributed audit page from the gate's ``calls.jsonl``: who changed what, and when.

The gate appends one line per request (agent, client, rule, outcome), never the command's
output; a request it runs gets two, a ``start`` before and an ``end`` after, which the page
pairs into one row (a start with no end is shown as such: the connection dropped, or it still
runs). :func:`audit_page` turns those lines into one self-contained HTML page a phone can
read: newest first, grouped by day, one row per request that changed something (an allowed
request of any class but ``read``, marked failed when it exited non-zero, since it may have
done part of its work); reads, refusals and the rest are on the page too, shown by a
checkbox that needs no script.

Every field comes from a caller, so in every field what is unprintable (bidi overrides,
escapes, zero-width characters) is shown as ``\ufffd`` and everything is escaped, and the
page shows only what the log holds. Who made a call is said only when the log holds an identity a server checked: the
``auth=`` part of ``client``, the OAuth client id this machine's MCP server authenticated
(:func:`hatchway.mcp.client_label`). Everything else a caller says about itself (``claimed=``,
``ua=``, a far caller's ``relayed_client``) is shown as a claim beside the word
unattributed, never guessed from the agent's key.

>>> rows = audit_rows([{"ts": "2026-12-20T10:00:00+00:00", "agent": "muse",
...     "request": "notes add x", "decision": "allowed", "class": "write",
...     "client": "auth=phone-app ua=Muse/2"}])
>>> rows[0].changed, rows[0].who, rows[0].claim
(True, 'phone-app', 'ua=Muse/2')
"""

from __future__ import annotations

import html
import json
import os
import re
import shlex
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path

from hatchway.gate import REQUEST_LOG_CHARS, clipped
from hatchway.snapshot import write_atomic

#: the class a reading rule has; an allowed request of any other class changed something
READ_CLASS = "read"
#: the window ``hatchway audit`` covers when ``--since`` is not given
DFLT_SINCE = "7d"
_UNITS = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}
UNATTRIBUTED = "unattributed"
#: the most characters of one field the page shows (the gate keeps at most 500 of a request)
FIELD_LIMIT = 1000
#: the largest exit status (or signal, negative) a run can end with; a larger one is forged
MAX_STATUS = 255
_SPAN_HELP = "give a span (30m, 24h, 7d, 2w) or a date (2026-12-01)"


@dataclass(frozen=True)
class AuditRow:
    """One logged request, as the page shows it."""

    when: datetime
    agent: str
    who: str  # the authenticated client id, or UNATTRIBUTED
    attributed: bool  # ``who`` is an identity this machine's MCP server checked (``auth=``)
    request: str
    decision: str
    klass: str
    status: str
    reason: str
    via: str
    seconds: str = ""
    #: False for a request whose start was logged and whose end was not
    ended: bool = True
    #: what the caller said about itself, unchecked (``claimed=``, ``ua=``, a relayed client)
    claim: str = ""
    #: the command an allowed request ran, when ``request`` does not hold all of it
    ran: str = ""

    @property
    def changed(self) -> bool:
        """An allowed request of a writing class: what the page is for (failed or not)."""
        return self.decision == "allowed" and self.klass not in ("", READ_CLASS)

    @property
    def outcome(self) -> str:
        """What the row's tag says: the decision and class, and how a run ended."""
        said = " ".join(w for w in (self.decision, self.klass) if w) or "?"
        if self.decision != "allowed":
            return said
        if not self.ended:
            return f"{said}, no end logged"
        if self.status == "":
            return said
        try:
            # int() also reads ٣, 0_0, +0 and ' 0 ': none is a status a gate logs
            if not re.fullmatch(r"-?[0-9]+", self.status):
                raise ValueError(self.status)
            code = int(self.status)
        except ValueError:  # not a number (a forged or damaged line), or too long to be one
            code = None
        if code == 0:
            return said
        shown = code if code is not None and abs(code) <= MAX_STATUS else "?"
        return f"{said}, failed (exit {shown})"


def parse_since(
    text: str, *, now: datetime | None = None, tz: tzinfo | None = None
) -> datetime:
    """The start of the window ``text`` names: a span back from ``now`` (``30m``, ``24h``,
    ``7d``, ``2w``) or a date or time (``2026-12-01``, ``2026-12-01T09:00``), read in ``tz``
    (default: this machine's zone, as the page shows its days) unless it names its own.

    >>> now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    >>> parse_since("7d", now=now).isoformat()
    '2026-12-13T12:00:00+00:00'
    >>> parse_since("2026-12-01", tz=UTC).isoformat()
    '2026-12-01T00:00:00+00:00'
    >>> parse_since("")
    Traceback (most recent call last):
    ...
    ValueError: --since '': give a span (30m, 24h, 7d, 2w) or a date (2026-12-01)
    >>> parse_since("soon")
    Traceback (most recent call last):
    ...
    ValueError: --since 'soon': give a span (30m, 24h, 7d, 2w) or a date (2026-12-01)
    """
    now = now or datetime.now(UTC)
    try:
        if not text.strip() or not text.isascii():
            raise ValueError(text)  # an empty --since is not the default; ٧d is not 7d
        if m := re.fullmatch(r"\s*([0-9]+)\s*([mhdw])\s*", text):
            when = now - timedelta(**{_UNITS[m[2]]: int(m[1])})
        else:
            when = datetime.fromisoformat(text.strip())
            if not when.tzinfo:
                when = when.replace(tzinfo=tz) if tz else when.astimezone()
        if not 1 < when.year < 9999:
            raise OverflowError
        when.astimezone(UTC)  # the page shows it in a zone: it must be one it can reach
    except OverflowError:
        raise ValueError(f"--since {text!r}: too far back or ahead to place") from None
    except ValueError:
        raise ValueError(f"--since {text!r}: {_SPAN_HELP}") from None
    return when


def read_calls(path: Path, *, since: datetime | None = None) -> tuple[list[dict], int]:
    """The records of ``calls.jsonl`` at ``path`` from ``since`` on, and how many lines could
    not be read (not a JSON object, or no readable time). Read line by line: only the window
    is kept, however long the log has grown.

    A missing log is an empty one.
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
            except (ValueError, RecursionError):  # RecursionError: nested too deep to read
                bad += 1
                continue
            when = _when(record) if isinstance(record, dict) else None
            if when is None:
                bad += 1
            elif since is None or when >= since:
                records.append(record)
    return records, bad


def _text(record: dict, key: str) -> str:
    """A field as the page may show it: a string or a number, cut short, each unprintable
    character shown as ``\ufffd`` (never dropped: the page must not respell what was logged);
    anything else empty."""
    value = record.get(key)
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        return ""
    return "".join(c if c.isprintable() else "\ufffd" for c in str(value)[:FIELD_LIMIT])


#: How much of each word of a command, and of the whole of it, a row shows.
RAN_WORD_CHARS, RAN_CHARS = 80, 600


def _ran(record: dict) -> str:
    """The command an allowed request ran, each word cut short with the cut said, when the
    request as logged leaves some of it out: a text for standard input (the log keeps only its
    length), or a request too long for the log. So a row always says what was acted on.

    >>> _ran({"decision": "allowed", "request": "comment [stdin: 5 chars]",
    ...       "argv": ["gh", "issue", "comment", "--", "o/r#4"]})
    "gh issue comment -- 'o/r#4'"
    >>> _ran({"decision": "allowed", "request": "ol", "argv": ["ol"]})
    ''
    """
    request, argv = record.get("request"), record.get("argv")
    if record.get("decision") != "allowed" or not isinstance(request, str):
        return ""
    if not isinstance(argv, list) or not all(isinstance(w, str) for w in argv):
        return ""
    if len(request) < REQUEST_LOG_CHARS and not _STDIN_NOTE.search(request):
        return ""
    words = [shlex.quote(clipped(w, RAN_WORD_CHARS)) for w in argv]
    line = " ".join(words)
    if len(line) > RAN_CHARS:  # both ends: what is acted on is usually the last word
        half = RAN_CHARS // 2
        line = f"{line[:half]} ...({len(line) - 2 * half} chars)... {line[-half:]}"
    return _text({"ran": line}, "ran")


#: How :func:`hatchway.gate.gate` ends the request of a rule that takes a text.
_STDIN_NOTE = re.compile(r"\[stdin: \d+ chars\]$")


def _who(record: dict) -> tuple[str, bool, str]:
    """``(who, attributed, claim)``: the ``auth=`` id of ``client`` when it starts with one
    (:func:`hatchway.mcp.client_label` puts it first), else :data:`UNATTRIBUTED` and what the
    caller claimed."""
    client = _text(record, "client")
    if client.startswith("auth="):
        who, _, rest = client.removeprefix("auth=").partition(" ")
        if who:
            return who, True, rest
    relayed = _text(record, "relayed_client")
    claim = " ".join(w for w in (client, relayed and f"relayed {relayed}") if w)
    return UNATTRIBUTED, False, claim


def _when(record: dict) -> datetime | None:
    """The record's time (UTC when it names no zone), or None when it has none a page can
    place: unreadable, or so near year 1 or 9999 that a zone could carry it out of range."""
    try:
        when = datetime.fromisoformat(_text(record, "ts"))
    except ValueError:
        return None
    if not 1 < when.year < 9999:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _key(record: dict) -> tuple:
    """What a run's ``start`` and ``end`` lines share (one call at a time per agent)."""
    return tuple(_text(record, k) for k in ("ts", "agent", "request"))


def _rows(records: Iterable[dict], since: datetime | None) -> Iterator[AuditRow | None]:
    records = list(records)
    # counted, and used up one per start in log order: two runs with the same key (the same
    # request twice in one second) are two rows, and one cut short still shows
    ends = Counter(_key(r) for r in records if r.get("phase") == "end")
    for r in records:
        when = _when(r)
        if when is None:
            yield None  # a record with no readable time: counted, not placed
            continue
        if since is not None and when < since:
            continue
        started = r.get("phase") == "start"
        if started and ends[_key(r)] > 0:
            ends[_key(r)] -= 1
            continue  # its end line is the row
        who, attributed, claim = _who(r)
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
            seconds=_text(r, "seconds"),
            ended=not started,
            claim=claim,
            ran=_ran(r),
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
.req{font-family:ui-monospace,monospace;font-size:.9rem;overflow-wrap:anywhere;margin-top:.15rem;overflow:hidden}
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
    who_class = "who" if row.attributed else "who none"
    local = row.when.astimezone(tz)
    attrs = f'datetime="{e(row.when.isoformat())}" title="{e(local.isoformat())}"'
    parts = [
        f"<time {attrs}>{e(local.strftime('%H:%M:%S'))}</time>",
        f'<span class="{who_class}">{e(row.who)}</span>',
        *([f'<span class="claim">{e(row.claim)}</span>'] if row.claim else []),
        f"<span>key {e(row.agent) or '?'}</span>",
        f'<span class="tag">{e(row.outcome)}</span>',
    ]
    if row.via:
        parts.append(f"<span>via {e(row.via)}</span>")
    if row.seconds:
        parts.append(f"<span>{e(row.seconds)}s</span>")
    reason = f'<div class="reason">{e(row.reason)}</div>' if row.reason else ""
    ran = f'<div class="req">ran: {e(row.ran)}</div>' if row.ran else ""
    return (
        f'<li class="{css}"><div class="top">{"".join(parts)}</div>'
        f'<div class="req">{e(row.request)}</div>{ran}{reason}</li>'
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

    ``tz`` is the zone the days and times are shown in (default: this machine's; each time's
    own offset is in its tooltip, so a window across a clock change reads right);
    ``unreadable`` is the count of log lines :func:`read_calls` could not read, said on the
    page so a damaged log never reads as a quiet one.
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
        f'<p class="meta none">{damaged} log line(s) could not be read and are not shown'
        f"{' (counted over the whole log: an undated line has no place in a window)' if since else ''}"
        ".</p>"
        if damaged
        else ""
    )
    empty = "" if rows else '<p class="meta">No calls in this window.</p>'
    minutes = int(now.utcoffset().total_seconds() // 60)
    offset = f"{'-' if minutes < 0 else '+'}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{e(title)}</title><style>{_CSS}</style></head><body>"
        f"<h1>{e(title)}</h1>"
        f'<p class="meta">{changed} change(s) of {len(rows)} call(s), {e(window)}. '
        f"Times are UTC{offset} (each time's own offset is in its tooltip). "
        f"Made {now:%Y-%m-%d %H:%M}. "
        "Who: the client id this machine's MCP server authenticated; <i>unattributed</i> means "
        "the log holds none, and what the caller said about itself, unchecked, is beside it in "
        "<i>italics</i>.</p>"
        f"{notes}"
        '<input type="checkbox" id="all"><label for="all">Show reads, refusals and the rest '
        "too</label>"
        f"<main>{''.join(sections)}{empty}</main></body></html>\n"
    )


#: Where a page must never be put: the links there (``/dev/stdout``) and the files they
#: lead to belong to the system or to a process, not to whoever reads the log.
SYSTEM_TREES = ("/dev", "/proc")

#: how many links :func:`out_refusal` follows before it gives up on a chain
MAX_LINK_HOPS = 40


def out_refusal(path: Path) -> str | None:
    """Why ``hatchway audit --out`` must not write ``path``, or None when it may.

    The page replaces ``path`` itself (:func:`write_page`), so what ``path`` is matters,
    not only what it leads to: a FIFO, a device, or a link to one, and anything in or
    reached through ``/dev`` or ``/proc``, where ``/dev/stdout`` leads to
    ``/proc/self/fd/1``, which reads as a regular file when stdout is one (#142). A file
    on a tmpfs under ``/dev`` (``/dev/shm``) is refused too.

    >>> out_refusal(Path('/dev/stdout'))
    'in or reached through /dev or /proc'
    """

    def system(p: str) -> bool:
        return any(p == t or p.startswith(t + os.sep) for t in SYSTEM_TREES)

    # never abspath or normpath a hop: they drop ``a/..`` as text, while the kernel follows
    # ``a`` first (a link to /dev makes ``a/../stdout`` /dev/stdout); realpath follows it too
    hop = Path.cwd() / path
    for _ in range(MAX_LINK_HOPS):
        if system(str(hop)) or system(os.path.realpath(hop.parent)):
            return "in or reached through /dev or /proc"
        if not hop.is_symlink():
            break
        hop = hop.parent / os.readlink(hop)  # an absolute target replaces the whole path
    else:
        return "a chain of links too long to follow"
    if path.exists() and not path.is_file():
        return "not a regular file"
    return None


def write_page(path: Path, page: str) -> Path:
    """Write ``page`` to ``path``, readable by its owner only (it holds the gate's log): a new
    file put in place, so a symlink or another user's file at ``path`` is replaced, never
    written through."""
    write_atomic(path, page)
    return path
