# hatchway.audit

An attributed audit page from the gate’s `calls.jsonl`: who changed what, and when.

The gate appends one line per request (agent, client, rule, outcome), never the command’s
output; a request it runs gets two, a `start` before and an `end` after, which the page
pairs into one row (a start with no end is shown as such: the connection dropped, or it still
runs). [`audit_page()`](#hatchway.audit.audit_page) turns those lines into one self-contained HTML page a phone can
read: newest first, grouped by day, one row per request that changed something (an allowed
request of any class but `read`, marked failed when it exited non-zero, since it may have
done part of its work); reads, refusals and the rest are on the page too, shown by a
checkbox that needs no script.

Every field comes from a caller, so in every field what is unprintable (bidi overrides,
escapes, zero-width characters) is shown as `�` and everything is escaped, and the
page shows only what the log holds. Who made a call is said only when the log holds an identity a server checked: the
`auth=` part of `client`, the OAuth client id this machine’s MCP server authenticated
([`hatchway.mcp.client_label()`](hatchway.mcp.html.md#hatchway.mcp.client_label)). Everything else a caller says about itself (`claimed=`,
`ua=`, a far caller’s `relayed_client`) is shown as a claim beside the word
unattributed, never guessed from the agent’s key.

```pycon
>>> rows = audit_rows([{"ts": "2026-12-20T10:00:00+00:00", "agent": "muse",
...     "request": "notes add x", "decision": "allowed", "class": "write",
...     "client": "auth=phone-app ua=Muse/2"}])
>>> rows[0].changed, rows[0].who, rows[0].claim
(True, 'phone-app', 'ua=Muse/2')
```

### Module Attributes

| [`READ_CLASS`](#hatchway.audit.READ_CLASS)     | the class a reading rule has; an allowed request of any other class changed something                                          |
|-----------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------|
| [`DFLT_SINCE`](#hatchway.audit.DFLT_SINCE)     | the window `hatchway audit` covers when `--since` is not given                                                                 |
| [`FIELD_LIMIT`](#hatchway.audit.FIELD_LIMIT)    | the most characters of one field the page shows (the gate keeps at most 500 of a request)                                      |
| [`MAX_STATUS`](#hatchway.audit.MAX_STATUS)     | the largest exit status (or signal, negative) a run can end with; a larger one is forged                                       |
| [`RAN_WORD_CHARS`](#hatchway.audit.RAN_WORD_CHARS) | How much of each word of a command, and of the whole of it, a row shows.                                                       |
| [`RAN_CHARS`](#hatchway.audit.RAN_CHARS)      | How much of each word of a command, and of the whole of it, a row shows.                                                       |
| [`SYSTEM_TREES`](#hatchway.audit.SYSTEM_TREES)   | the links there (`/dev/stdout`) and the files they lead to belong to the system or to a process, not to whoever reads the log. |
| [`MAX_LINK_HOPS`](#hatchway.audit.MAX_LINK_HOPS)  | how many links [`out_refusal()`](#hatchway.audit.out_refusal) follows before it gives up on a chain            |

### Functions

| [`audit_page`](#hatchway.audit.audit_page)(records, \*[, since, unreadable, ...])   | One self-contained HTML page of `records` (see the module docstring).                                                                                                                                                                          |
|------------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`audit_rows`](#hatchway.audit.audit_rows)(records, \*[, since])                    | The rows of `records` from `since` on, newest first (records with no readable time are left out: [`audit_page()`](#hatchway.audit.audit_page) counts them).                                                                   |
| [`out_refusal`](#hatchway.audit.out_refusal)(path)                                   | Why `hatchway audit --out` must not write `path`, or None when it may.                                                                                                                                                                         |
| [`parse_since`](#hatchway.audit.parse_since)(text, \*[, now, tz])                    | The start of the window `text` names: a span back from `now` (`30m`, `24h`, `7d`, `2w`) or a date or time (`2026-12-01`, `2026-12-01T09:00`), read in `tz` (default: this machine's zone, as the page shows its days) unless it names its own. |
| [`read_calls`](#hatchway.audit.read_calls)(path, \*[, since])                       | The records of `calls.jsonl` at `path` from `since` on, and how many lines could not be read (not a JSON object, or no readable time).                                                                                                         |
| [`write_page`](#hatchway.audit.write_page)(path, page)                              | Write `page` to `path`, readable by its owner only (it holds the gate's log): a new file put in place, so a symlink or another user's file at `path` is replaced, never written through.                                                       |

### Classes

| [`AuditRow`](#hatchway.audit.AuditRow)(when, agent, who, attributed, ...)   | One logged request, as the page shows it.   |
|------------------------------------------------------------------------------------------------|---------------------------------------------|

### *class* hatchway.audit.AuditRow(when, agent, who, attributed, request, decision, klass, status, reason, via, seconds='', ended=True, claim='', ran='')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One logged request, as the page shows it.

#### *property* changed *: [bool](https://docs.python.org/3/builtins/functions.html#bool)*

what the page is for (failed or not).

* **Type:**
  An allowed request of a writing class

#### claim *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

what the caller said about itself, unchecked (`claimed=`, `ua=`, a relayed client)

#### ended *: [bool](https://docs.python.org/3/builtins/functions.html#bool)* *= True*

False for a request whose start was logged and whose end was not

#### *property* outcome *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

the decision and class, and how a run ended.

* **Type:**
  What the row’s tag says

#### ran *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

the command an allowed request ran, when `request` does not hold all of it

### hatchway.audit.DFLT_SINCE *= '7d'*

the window `hatchway audit` covers when `--since` is not given

### hatchway.audit.FIELD_LIMIT *= 1000*

the most characters of one field the page shows (the gate keeps at most 500 of a request)

### hatchway.audit.MAX_LINK_HOPS *= 40*

how many links [`out_refusal()`](#hatchway.audit.out_refusal) follows before it gives up on a chain

### hatchway.audit.MAX_STATUS *= 255*

the largest exit status (or signal, negative) a run can end with; a larger one is forged

### hatchway.audit.RAN_CHARS *= 600*

How much of each word of a command, and of the whole of it, a row shows.

### hatchway.audit.RAN_WORD_CHARS *= 80*

How much of each word of a command, and of the whole of it, a row shows.

### hatchway.audit.READ_CLASS *= 'read'*

the class a reading rule has; an allowed request of any other class changed something

### hatchway.audit.SYSTEM_TREES *= ('/dev', '/proc')*

the links there (`/dev/stdout`) and the files they
lead to belong to the system or to a process, not to whoever reads the log.

* **Type:**
  Where a page must never be put

### hatchway.audit.audit_page(records, `*`, since=None, unreadable=0, tz=None, title='hatchway audit', now=None)

One self-contained HTML page of `records` (see the module docstring).

`tz` is the zone the days and times are shown in (default: this machine’s; each time’s
own offset is in its tooltip, so a window across a clock change reads right);
`unreadable` is the count of log lines [`read_calls()`](#hatchway.audit.read_calls) could not read, said on the
page so a damaged log never reads as a quiet one.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.audit.audit_rows(records, `*`, since=None)

The rows of `records` from `since` on, newest first (records with no readable
time are left out: [`audit_page()`](#hatchway.audit.audit_page) counts them).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`AuditRow`](#hatchway.audit.AuditRow)]

### hatchway.audit.out_refusal(path)

Why `hatchway audit --out` must not write `path`, or None when it may.

The page replaces `path` itself ([`write_page()`](#hatchway.audit.write_page)), so what `path` is matters,
not only what it leads to: a FIFO, a device, or a link to one, and anything in or
reached through `/dev` or `/proc`, where `/dev/stdout` leads to
`/proc/self/fd/1`, which reads as a regular file when stdout is one (#142). A file
on a tmpfs under `/dev` (`/dev/shm`) is refused too.

```pycon
>>> out_refusal(Path('/dev/stdout'))
'in or reached through /dev or /proc'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.audit.parse_since(text, `*`, now=None, tz=None)

The start of the window `text` names: a span back from `now` (`30m`, `24h`,
`7d`, `2w`) or a date or time (`2026-12-01`, `2026-12-01T09:00`), read in `tz`
(default: this machine’s zone, as the page shows its days) unless it names its own.

```pycon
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
```

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime)

### hatchway.audit.read_calls(path, `*`, since=None)

The records of `calls.jsonl` at `path` from `since` on, and how many lines could
not be read (not a JSON object, or no readable time). Read line by line: only the window
is kept, however long the log has grown.

A missing log is an empty one.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)], [`int`](https://docs.python.org/3/builtins/functions.html#int)]

### hatchway.audit.write_page(path, page)

Write `page` to `path`, readable by its owner only (it holds the gate’s log): a new
file put in place, so a symlink or another user’s file at `path` is replaced, never
written through.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)
