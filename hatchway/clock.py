"""Times in an answer, in the reader's own zone, with the zone named.

The commands behind a connector print UTC (a server's clock, ISO timestamps). A model
that speaks those to a person compares them with the person's own clock, and gets it
wrong by the offset: "16:18 UTC" was read as an hour ago in Paris when it was six
minutes. :func:`localize` rewrites every time that is marked as UTC into the given zone
and names the zone, and leaves everything else alone (an id that embeds a compact
timestamp, a time with no zone, a time already in another zone, a date that does not
exist). When it rewrote any, it adds one first line with the zone and the current time,
so "how long ago" can be worked out from the answer itself.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, tzinfo

__all__ = ["localize", "zone"]

# 2026-12-04T18:17:31Z, 2026-12-04T18:17:31.123+00:00, 2026-12-04 18:17 UTC, 2026-12-04, 9:05 UTC
_ISO = (
    r"\b(?P<date>\d{4}-\d{2}-\d{2})(?P<sep>T|[ \t]*,[ \t]*|[ \t]+)"
    r"(?P<h>\d{1,2}):(?P<m>\d{2})(?::(?P<s>\d{2})(?:\.\d+)?)?"
    r"(?:Z|[+-]00:?00|\s?UTC)(?![\w+-])"
)
# 18:17 UTC, 18:17:31 UTC (no date: taken as the UTC date of `now`)
_BARE = r"(?<![\d:-])(?P<bare_h>\d{1,2}):(?P<bare_m>\d{2})(?::\d{2})?\s?UTC(?![\w+-])"
# in one pass: the hours of a dated time left as written are never read as a time with no date
_TIME = re.compile(f"{_ISO}|{_BARE}")


def zone(name: str | tzinfo | None) -> tzinfo | None:
    """``name`` as a ``tzinfo`` (an IANA name such as ``Europe/Paris``), or ``None``.

    >>> zone('UTC') is UTC
    True
    >>> zone(None) is None
    True
    >>> zone('Mars/Olympus')
    Traceback (most recent call last):
      ...
    ValueError: unknown time zone 'Mars/Olympus'; name one like 'Europe/Paris'
    """
    if name is None or isinstance(name, tzinfo):
        return name
    text = str(name).strip()
    if not text:
        return None
    if text.upper() in ("UTC", "Z"):
        return UTC
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        return ZoneInfo(text)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"unknown time zone {text!r}; name one like 'Europe/Paris'") from exc


def _label(tz: tzinfo, when: datetime) -> str:
    return when.astimezone(tz).tzname() or str(tz)


def localize(text: str, tz: str | tzinfo | None, *, now: datetime | None = None) -> str:
    """``text`` with every UTC-marked time shown in ``tz``, the zone named.

    >>> now = datetime(2026, 12, 4, 18, 30, tzinfo=UTC)
    >>> print(localize("ready at 2026-12-04T18:24:02Z, asked 18:17 UTC", 'Europe/Paris', now=now))
    (times in Europe/Paris; now Fri 4 Dec 19:30 CET)
    ready at 2026-12-04 19:24 CET, asked 19:17 CET
    >>> localize("id 20261201T151433Z-48d04132, at 10:00, UTC+1", 'Europe/Paris', now=now)
    'id 20261201T151433Z-48d04132, at 10:00, UTC+1'
    >>> localize("2026-12-04T18:24:02Z", None)
    '2026-12-04T18:24:02Z'
    """
    tz = zone(tz)
    if tz is None or tz is UTC or not text:
        return text
    now = now or datetime.now(UTC)
    hits = 0

    def iso(m: re.Match) -> str:
        nonlocal hits
        try:
            when = datetime.fromisoformat(
                f"{m['date']}T{m['h']:0>2}:{m['m']}:{m['s'] or '00'}+00:00"
            )
            local = when.astimezone(tz)
        except (ValueError, OverflowError):  # no such day, or beyond the years there are
            return m.group(0)
        hits += 1
        between = " " if m["sep"] == "T" else m["sep"]  # a comma may part two columns
        return f"{local:%Y-%m-%d}{between}{local:%H:%M} {_label(tz, when)}"

    def bare(m: re.Match) -> str:
        nonlocal hits
        h, mi = int(m["bare_h"]), int(m["bare_m"])
        if h > 23 or mi > 59:
            return m.group(0)
        hits += 1
        day = now.astimezone(UTC).date()
        when = datetime(day.year, day.month, day.day, h, mi, tzinfo=UTC)
        if when - now > timedelta(hours=12):  # "23:50 UTC" read just after midnight
            when -= timedelta(days=1)
        return f"{when.astimezone(tz):%H:%M} {_label(tz, when)}"

    out = _TIME.sub(lambda m: iso(m) if m["date"] else bare(m), text)
    if not hits:
        return text
    here = now.astimezone(tz)
    head = f"(times in {tz}; now {here:%a} {here.day} {here:%b %H:%M} {_label(tz, now)})"
    return f"{head}\n{out}"
