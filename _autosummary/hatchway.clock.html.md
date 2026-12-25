# hatchway.clock

Times in an answer, in the reader’s own zone, with the zone named.

The commands behind a connector print UTC (a server’s clock, ISO timestamps). A model
that speaks those to a person compares them with the person’s own clock, and gets it
wrong by the offset: “16:18 UTC” was read as an hour ago in Paris when it was six
minutes. [`localize()`](#hatchway.clock.localize) rewrites every time that is marked as UTC into the given zone
and names the zone, and leaves everything else alone (an id that embeds a compact
timestamp, a time with no zone, a time already in another zone, a date that does not
exist). When it rewrote any, it adds one first line with the zone and the current time,
so “how long ago” can be worked out from the answer itself.

### Functions

| [`localize`](#hatchway.clock.localize)(text, tz, \*[, now])   | `text` with every UTC-marked time shown in `tz`, the zone named.       |
|----------------------------------------------------------------------------------|------------------------------------------------------------------------|
| [`zone`](#hatchway.clock.zone)(name)                      | `name` as a `tzinfo` (an IANA name such as `Europe/Paris`), or `None`. |

### hatchway.clock.localize(text, tz, `*`, now=None)

`text` with every UTC-marked time shown in `tz`, the zone named.

```pycon
>>> now = datetime(2026, 12, 4, 18, 30, tzinfo=UTC)
>>> print(localize("ready at 2026-12-04T18:24:02Z, asked 18:17 UTC", 'Europe/Paris', now=now))
(times in Europe/Paris; now Fri 4 Dec 19:30 CET)
ready at 2026-12-04 19:24 CET, asked 19:17 CET
>>> localize("id 20261201T151433Z-48d04132, at 10:00, UTC+1", 'Europe/Paris', now=now)
'id 20261201T151433Z-48d04132, at 10:00, UTC+1'
>>> localize("2026-12-04T18:24:02Z", None)
'2026-12-04T18:24:02Z'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.clock.zone(name)

`name` as a `tzinfo` (an IANA name such as `Europe/Paris`), or `None`.

```pycon
>>> zone('UTC') is UTC
True
>>> zone(None) is None
True
>>> zone('Mars/Olympus')
Traceback (most recent call last):
  ...
ValueError: unknown time zone 'Mars/Olympus'; name one like 'Europe/Paris'
```

* **Return type:**
  [`tzinfo`](https://docs.python.org/3/library/datetime.html#datetime.tzinfo) | [`None`](https://docs.python.org/3/builtins/constants.html#None)
