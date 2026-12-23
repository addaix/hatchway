# hatchway.mcp

The second transport: a profile served as MCP tools, one tool per rule.

The SSH gate is the way in for an agent that can open SSH. An agent that speaks MCP but
cannot (a claude.ai custom connector, Claude Desktop, another machine’s MCP client) gets
the same allowlist here: each rule of the profile becomes one tool whose parameters are
the rule’s flags and names, and every call is turned back into the request words and
handed to a *runner*, which takes it through the gate. So the same `decide()`, the same
log, the same gated classes, the same one-call-at-a-time lock, whichever way it arrived.

```pycon
>>> from hatchway.policy import Profile
>>> p = Profile.from_dict({"rule": [{"match": ["crowsnest", "triage"],
...     "argv": ["crowsnest", "triage"], "flags": ["-q", "--quiet"]}]})
>>> calls = []
>>> tools = mk_tools(p, runner=lambda req: calls.append(req) or Result(0, "ok", ""))
>>> [t.__name__ for t in tools]
['crowsnest_triage']
>>> tools[0](quiet=True)
'ok'
>>> calls
['crowsnest triage --quiet']
```

The runner is the seam. [`local_runner()`](#hatchway.mcp.local_runner) (the default) runs the gate on this machine;
[`ssh_runner()`](#hatchway.mcp.ssh_runner) sends the request over SSH to a key whose forced command is the gate,
which is how a process running as its own account reaches a machine’s tools without
holding any of their credentials. Building the server needs `fastmcp`
(`pip install 'hatchway[mcp]'`); nothing else in hatchway imports it.

### Module Attributes

| [`DFLT_MAX_CHARS`](#hatchway.mcp.DFLT_MAX_CHARS)         | how many characters of a command's output one tool call returns; the rest is paged                                                                                                                                                                                                                                                                                              |
|-------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`DFLT_TAG_WORDS`](#hatchway.mcp.DFLT_TAG_WORDS)         | The words a tagged server's instructions offer for a client's tool search ([`tagged()`](#hatchway.mcp.tagged)).                                                                                                                                                                                                                                          |
| [`DFLT_CLASSES`](#hatchway.mcp.DFLT_CLASSES)           | reading only                                                                                                                                                                                                                                                                                                                                                                    |
| [`REFUSED`](#hatchway.mcp.REFUSED)                | the gate's exit statuses a runner may see                                                                                                                                                                                                                                                                                                                                       |
| [`BUSY`](#hatchway.mcp.BUSY)                   | the gate's exit statuses a runner may see                                                                                                                                                                                                                                                                                                                                       |
| [`GATE_MARGIN_S`](#hatchway.mcp.GATE_MARGIN_S)          | a queued call's wait (`busy_wait`), the command's own timeout, and a margin.                                                                                                                                                                                                                                                                                                    |
| [`VIA_ENV`](#hatchway.mcp.VIA_ENV)                | set by [`local_runner()`](#hatchway.mcp.local_runner) (a request over SSH carries neither: its environment is sshd's).                                                                                                                                                                                                                                         |
| [`CLIENT_ENV`](#hatchway.mcp.CLIENT_ENV)             | set by [`local_runner()`](#hatchway.mcp.local_runner) (a request over SSH carries neither: its environment is sshd's).                                                                                                                                                                                                                                         |
| [`CONFIRM_VALUE_CHARS`](#hatchway.mcp.CONFIRM_VALUE_CHARS)    | How much of each value, and of the whole question, a confirmer is shown.                                                                                                                                                                                                                                                                                                        |
| [`CONFIRM_QUESTION_CHARS`](#hatchway.mcp.CONFIRM_QUESTION_CHARS) | How much of each value, and of the whole question, a confirmer is shown.                                                                                                                                                                                                                                                                                                        |
| [`BUSY_LINE`](#hatchway.mcp.BUSY_LINE)              | it ran nothing.                                                                                                                                                                                                                                                                                                                                                                 |
| [`SLOW_CHECK_S`](#hatchway.mcp.SLOW_CHECK_S)           | Over a second (many checkouts on `sys.path`), a check of root's Python that found nothing stands for this many times as long as it took; what Python loads as it starts is still compared at each call.                                                                                                                                                                         |
| [`SLOW_CHECK_STANDS`](#hatchway.mcp.SLOW_CHECK_STANDS)      | Over a second (many checkouts on `sys.path`), a check of root's Python that found nothing stands for this many times as long as it took; what Python loads as it starts is still compared at each call.                                                                                                                                                                         |
| [`COMPOSITE_ATTR`](#hatchway.mcp.COMPOSITE_ATTR)         | the attribute that marks a runner as more than one machine (see `_composite()`).                                                                                                                                                                                                                                                                                                |
| [`IN_SESSION`](#hatchway.mcp.IN_SESSION)             | the command may have run.                                                                                                                                                                                                                                                                                                                                                       |
| [`NOT_REACHED`](#hatchway.mcp.NOT_REACHED)            | What ssh says when it did not reach the far side at all.                                                                                                                                                                                                                                                                                                                        |
| [`DFLT_FAN_OUT_DEADLINE`](#hatchway.mcp.DFLT_FAN_OUT_DEADLINE)  | how long one machine of a [`fan_out()`](#hatchway.mcp.fan_out) may take before it is named as not answering                                                                                                                                                                                                                                               |
| [`DFLT_FAN_OUT_TTL`](#hatchway.mcp.DFLT_FAN_OUT_TTL)       | how long a merged answer is reused for the same request, so its pages hold still                                                                                                                                                                                                                                                                                                |
| [`LATE`](#hatchway.mcp.LATE)                   | the exit status of a part that missed its deadline (the far side may still be running)                                                                                                                                                                                                                                                                                          |
| [`RESERVED_STATUSES`](#hatchway.mcp.RESERVED_STATUSES)      | exit statuses that already mean something on the way to a machine, never a command's own "not here": ok, a part that raised or failed (1), a usage error (2, as argparse exits on a machine running another version), busy, late or timed out, refused, a command that is not installed (127, as the gate says), a command that ended as ssh does (254, the same), unreachable. |

### Functions

| [`annotations_of`](#hatchway.mcp.annotations_of)(tool, profile)                     | The MCP annotations a client sees for `tool`: `readOnlyHint` for a rule of class `read`, and for any other class `destructiveHint` from that class's `destructive` key (default true, as MCP assumes for a tool that is not read-only).                                                                                                       |
|----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`client_label`](#hatchway.mcp.client_label)()                                    | Who the MCP client is, for the log: its authenticated OAuth client id when the server has one (`auth=`), else what it *claims* (its request's client id) and its user agent, as `claimed:` and `ua:` so a reader knows which is which.                                                                                                        |
| [`confirm_question`](#hatchway.mcp.confirm_question)(rule, words)                     | What a person is asked to approve: the rule's class and the whole call, each word shell-quoted (so `"a b"` is one argument and a value cannot pose as the end of the question), printable only and cut to [`CONFIRM_VALUE_CHARS`](#hatchway.mcp.CONFIRM_VALUE_CHARS) with the cut said.                                             |
| [`confirmation_refusal`](#hatchway.mcp.confirmation_refusal)(rule, profile, words, \*)    | Why a `mcp = "confirm"` call may not go ahead, or `None` (not a confirm class, or a person said yes).                                                                                                                                                                                                                                         |
| [`fan_out`](#hatchway.mcp.fan_out)(runners, \*[, label, is_down, ...])       | Ask every runner at once and merge their answers, each part labelled with its name.                                                                                                                                                                                                                                                           |
| [`first_to_accept`](#hatchway.mcp.first_to_accept)(runners, \*, none_status[, ...])  | For reads only: ask every runner at once and answer with the first exit 0, as soon as it comes (a record only one machine holds: which one does not matter to the caller).                                                                                                                                                                    |
| [`local_runner`](#hatchway.mcp.local_runner)(\*[, agent, profile, timeout, ...])  | Run each request through `hatchway gate` on this machine, as this user.                                                                                                                                                                                                                                                                       |
| [`mcp_mode`](#hatchway.mcp.mcp_mode)(rule, profile, \*[, default])            | How `rule` may be reached over MCP: `on` (a `read` rule always), `confirm`, `flag` or `off`; `default` (the machine's `[mcp] default`) when its class says nothing.                                                                                                                                                                           |
| [`mcp_refusal`](#hatchway.mcp.mcp_refusal)(rule, profile, \*, flags_present)     | Why `rule` may not be called over MCP now, or `None` when it may.                                                                                                                                                                                                                                                                             |
| [`mk_server`](#hatchway.mcp.mk_server)([profile, runner, settings, ...])       | A `FastMCP` server over `profile`'s rules.                                                                                                                                                                                                                                                                                                    |
| [`mk_tool`](#hatchway.mcp.mk_tool)(rule, \*, runner[, max_chars, tz, ...])   | One callable for `rule`, with a real signature, so any MCP host can type it.                                                                                                                                                                                                                                                                  |
| [`mk_tools`](#hatchway.mcp.mk_tools)(profile, \*, runner[, classes, ...])     | The tools for every rule of `profile` in one of `classes`, in profile order.                                                                                                                                                                                                                                                                  |
| [`pinned_ssh`](#hatchway.mcp.pinned_ssh)(known_hosts, \*[, port])               | The `ssh` command a server-side connector reaches a gate with: no prompt, the far host's key checked strictly against `known_hosts` (pinned by whoever provisioned the connector, never learned on first use), and a far end that accepts then stalls dropped in about ten seconds rather than at the request's timeout.                      |
| [`pinned_ssh_runner`](#hatchway.mcp.pinned_ssh_runner)(destination, \*, identity, ...) | [`ssh_runner()`](#hatchway.mcp.ssh_runner) over [`pinned_ssh()`](#hatchway.mcp.pinned_ssh): how a connector on a server reaches a machine's gate (directly, or through the reverse tunnel the machine keeps to the server, `port` being the tunnel's end) with a key confined there to `hatchway gate`. |
| [`probe_then_send`](#hatchway.mcp.probe_then_send)(runners, \*, probe, ...[, ...])   | For a request exactly one machine may carry out (it changes something): ask every machine the read-only `probe(request)` at once (exit 0: "it is here"), then send the request to the one that said yes, and to no other.                                                                                                                     |
| [`routed_runner`](#hatchway.mcp.routed_runner)(default, routes)                    | Send a request to the runner of the longest leading words it matches in `routes`.                                                                                                                                                                                                                                                             |
| [`ssh_runner`](#hatchway.mcp.ssh_runner)(destination, \*[, identity, ssh, ...]) | Send each request over SSH to `destination`, whose key's forced command is the gate.                                                                                                                                                                                                                                                          |
| [`tag_lines`](#hatchway.mcp.tag_lines)(name, text)                             | Every non-blank line of `text` prefixed with `[name]`, so merged rows say whose they are.                                                                                                                                                                                                                                                     |
| [`tagged`](#hatchway.mcp.tagged)(tag, instructions, tools, \*[, words])     | `instructions` and `tools` marked with the connector's name `tag`.                                                                                                                                                                                                                                                                            |
| [`tool_name`](#hatchway.mcp.tool_name)(rule)                                   | The MCP name of a rule: its `tool` key, else its words joined by underscores.                                                                                                                                                                                                                                                                 |
| [`unreachable`](#hatchway.mcp.unreachable)(result)                               | Whether `result` is ssh failing to connect, as opposed to the far side answering.                                                                                                                                                                                                                                                             |
| [`with_fallback`](#hatchway.mcp.with_fallback)(primary, fallback, \*[, note, ...]) | `primary`, unless it could not be reached; then `fallback`, with `note` first.                                                                                                                                                                                                                                                                |

### Classes

| [`Result`](#hatchway.mcp.Result)(status, out, err)   | What came back from the gate: its exit status, standard output and error.   |
|-----------------------------------------------------------------------------|-----------------------------------------------------------------------------|

### hatchway.mcp.BUSY *= 75*

the gate’s exit statuses a runner may see

### hatchway.mcp.BUSY_LINE *= 'hatchway: busy:'*

it ran nothing.

* **Type:**
  How the gate’s own “busy” starts (`hatchway.gate.gate()`)

### hatchway.mcp.CLIENT_ENV *= 'HATCHWAY_CLIENT'*

set by
[`local_runner()`](#hatchway.mcp.local_runner) (a request over SSH carries neither: its environment is sshd’s).

* **Type:**
  What the gate’s log line learns about a call that came over MCP

### hatchway.mcp.COMPOSITE_ATTR *= 'hatchway_composite'*

the attribute that marks a runner as more than one machine (see `_composite()`).
A third-party composite sets it to `True` on its runner; a wrapper that hides a
composite must copy it (`functools.wraps` does), or the check does not see it.
One machine reached two ways (`with_fallback` on one host) may set it to `False`.

### hatchway.mcp.CONFIRM_QUESTION_CHARS *= 400*

How much of each value, and of the whole question, a confirmer is shown.

### hatchway.mcp.CONFIRM_VALUE_CHARS *= 60*

How much of each value, and of the whole question, a confirmer is shown.

### hatchway.mcp.DFLT_CLASSES *= ('read',)*

reading only

* **Type:**
  the classes served by default

### hatchway.mcp.DFLT_FAN_OUT_DEADLINE *= 25.0*

how long one machine of a [`fan_out()`](#hatchway.mcp.fan_out) may take before it is named as not answering

### hatchway.mcp.DFLT_FAN_OUT_TTL *= 30.0*

how long a merged answer is reused for the same request, so its pages hold still

### hatchway.mcp.DFLT_MAX_CHARS *= 6000*

how many characters of a command’s output one tool call returns; the rest is paged

### hatchway.mcp.DFLT_TAG_WORDS *= ('session', 'repo', 'issue', 'reminder', 'pile', 'handoff', 'message')*

The words a tagged server’s instructions offer for a client’s tool search ([`tagged()`](#hatchway.mcp.tagged)).

### hatchway.mcp.GATE_MARGIN_S *= 30*

a queued call’s wait (`busy_wait`), the command’s own
timeout, and a margin. The gate queues a concurrent call, so one retry is plenty.

* **Type:**
  How long a client waits for the gate

### hatchway.mcp.IN_SESSION *= re.compile('client_loop:|read from remote host|timeout, server |connection to \\\\S+ closed')*

the command may have run.
(“Connection to HOST port N timed out” is not one: that is a banner that never came.)
Looked for anywhere: a command’s last line may have no end of its own.

* **Type:**
  What ssh says when a connection that was open is lost

### hatchway.mcp.LATE *= 124*

the exit status of a part that missed its deadline (the far side may still be running)

### hatchway.mcp.NOT_REACHED *= re.compile('ssh: connect\\\\b|ssh: could not resolve |(?:kex|ssh)_exchange_identification|connection (?:closed|reset) by |connection timed out during banner exchange|connection to \\\\S+ port \\\\d+ timed out|banner e)*

What ssh says when it did not reach the far side at all.

### hatchway.mcp.REFUSED *= 126*

the gate’s exit statuses a runner may see

### hatchway.mcp.RESERVED_STATUSES *= frozenset({0, 1, 2, 75, 124, 126, 127, 254, 255})*

exit statuses that already mean something on the way to a machine, never a command’s own
“not here”: ok, a part that raised or failed (1), a usage error (2, as argparse exits on
a machine running another version), busy, late or timed out, refused, a command that is
not installed (127, as the gate says), a command that ended as ssh does (254, the same),
unreachable. It must hold every status the gate
(`run_decision`) and the runners can produce on their own.

### *class* hatchway.mcp.Result(status, out, err)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

What came back from the gate: its exit status, standard output and error.

### hatchway.mcp.SLOW_CHECK_S *= 1.0*

Over a second (many checkouts on `sys.path`), a check of root’s Python that found nothing
stands for this many times as long as it took; what Python loads as it starts is still
compared at each call. Only root can have changed anything in between.

### hatchway.mcp.SLOW_CHECK_STANDS *= 10*

Over a second (many checkouts on `sys.path`), a check of root’s Python that found nothing
stands for this many times as long as it took; what Python loads as it starts is still
compared at each call. Only root can have changed anything in between.

### hatchway.mcp.VIA_ENV *= 'HATCHWAY_VIA'*

set by
[`local_runner()`](#hatchway.mcp.local_runner) (a request over SSH carries neither: its environment is sshd’s).

* **Type:**
  What the gate’s log line learns about a call that came over MCP

### hatchway.mcp.annotations_of(tool, profile)

The MCP annotations a client sees for `tool`: `readOnlyHint` for a rule of
class `read`, and for any other class `destructiveHint` from that class’s
`destructive` key (default true, as MCP assumes for a tool that is not read-only).

A client such as claude.ai asks its person before calling a destructive-looking tool,
so a class that only adds (a note, a reminder, an issue held by a publication check)
says `destructive = false`, and the person is asked only for what deserves it.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.mcp.client_label()

Who the MCP client is, for the log: its authenticated OAuth client id when the
server has one (`auth=`), else what it *claims* (its request’s client id) and its user
agent, as `claimed:` and `ua:` so a reader knows which is which. Unprintable
characters are dropped here (the label travels in an environment variable).

Best effort: outside a served request (or with a FastMCP that has no such context)
it is `""`. The label is data the client supplied, logged to tell a chat from an
autonomous client when it identifies itself; the gate never decides by it.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.mcp.confirm_question(rule, words)

What a person is asked to approve: the rule’s class and the whole call, each word
shell-quoted (so `"a b"` is one argument and a value cannot pose as the end of the
question), printable only and cut to [`CONFIRM_VALUE_CHARS`](#hatchway.mcp.CONFIRM_VALUE_CHARS) with the cut said. The
text bound for stdin is never shown, only its length. Raises `ValueError` when the
call does not fit in [`CONFIRM_QUESTION_CHARS`](#hatchway.mcp.CONFIRM_QUESTION_CHARS): a call is never approved unseen.

```pycon
>>> from hatchway.policy import Profile
>>> p = Profile.from_dict({"rule": [{"match": ["ol", "done"], "argv": ["ol"]}]})
>>> confirm_question(p.rules[0], ["ol", "done", "--note", "a b" + chr(27), "x/1"])
"Allow (class 'read'): ol done --note 'a b' x/1 ?"
>>> confirm_question(p.rules[0], ["ol", "done", "x" * 70])[-16:]
'...(+10 chars) ?'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.mcp.confirmation_refusal(rule, profile, words, `*`, default='on', confirmer=None)

Why a `mcp = "confirm"` call may not go ahead, or `None` (not a confirm class, or a
person said yes). Fails closed: no confirmer wired, a `False` or any answer but `True`,
or a confirmer that raises, all refuse.

```pycon
>>> from hatchway.policy import Profile
>>> p = Profile.from_dict({"classes": {"w": {"mcp": "confirm"}},
...     "rule": [{"match": ["x"], "argv": ["x"], "class": "w"}]})
>>> confirmation_refusal(p.rules[0], p, ["x"], confirmer=lambda q: True)
>>> confirmation_refusal(p.rules[0], p, ["x"])[:30]
"class 'w' asks a person at eac"
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.mcp.fan_out(runners, \*, label=<function tag_lines>, is_down=<function unreachable>, deadline=25.0, ttl=30.0, clock=<built-in function monotonic>)

Ask every runner at once and merge their answers, each part labelled with its name.

Where [`with_fallback()`](#hatchway.mcp.with_fallback) asks a second machine only when the first is down,
`fan_out` asks all of them, for questions every machine answers about itself (its
own sessions). The parts come back in the order of `runners`, each through
`label` (default [`tag_lines()`](#hatchway.mcp.tag_lines)). A part that could not be reached, was refused,
was busy, failed, or took longer than `deadline` seconds does not fail the call: it
is named on a line of its own at the end, so the reader knows whose answer is missing
rather than reading a partial list as whole. A part that answered nothing is named too.

The call fails only when no part answered: then the status is a refusal if any part
refused, else the first part’s that reached its machine, and the error names every part.

The merged answer is reused for `ttl` seconds for the same request, so a long answer
read page by page (`offset`) does not shift under the reader. `ttl=0` turns it off.
Only use `fan_out` for reads: a request that changes something must go to one runner.

```pycon
>>> up = lambda r: Result(0, "busy  a\n", "")
>>> down = lambda r: Result(UNREACHABLE, "", "ssh: connect to host x: Operation timed out")
>>> print(fan_out({"mac": down, "tw": up})("crowsnest roster").out, end="")
[tw] busy  a
[mac] (did not answer: ssh: connect to host x: Operation timed out)
```

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Result`](#hatchway.mcp.Result)]

### hatchway.mcp.first_to_accept(runners, \*, none_status, is_none=None, is_down=<function unreachable>, is_refusal=<function \_is_refusal>, deadline=25.0)

For reads only: ask every runner at once and answer with the first exit 0, as soon as
it comes (a record only one machine holds: which one does not matter to the caller).

When none accepts, one answer names each machine and why (its own last line: “not here”
for `none_status`, the command’s exit status for “I do not have it”). Its status is
`none_status` only when every machine said so; [`LATE`](#hatchway.mcp.LATE) when a part may still be
running (it outranks a refusal: the record may be on that machine); a refusal when any part
refused; else `UNREACHABLE` when every other part
was down, or the first failing part’s own status: never `none_status`, since a machine
that could not answer may be the one that has it. Each runner must be one machine: a
[`fan_out()`](#hatchway.mcp.fan_out), [`with_fallback()`](#hatchway.mcp.with_fallback) or [`routed_runner()`](#hatchway.mcp.routed_runner) (whose status may hide a part
that was down) is refused when this is built
(a wrapper must keep the mark: [`COMPOSITE_ATTR`](#hatchway.mcp.COMPOSITE_ATTR)).
`none_status` must be the command’s own ([`RESERVED_STATUSES`](#hatchway.mcp.RESERVED_STATUSES) are refused). Every
machine runs the request, so never use it for one that changes something
([`probe_then_send()`](#hatchway.mcp.probe_then_send)); a part past `deadline` is not waited for, but keeps running.

```pycon
>>> here = lambda r: Result(0, "found", "")
>>> gone = lambda r: Result(3, "", "no job x on this machine")
>>> first_to_accept({"a": gone, "b": here}, none_status=3)("job x").out
'found'
>>> r = first_to_accept({"a": gone, "b": gone}, none_status=3)("job x")
>>> print(r.status, r.err, end="")
3 No machine took it:
[a] no job x on this machine
[b] no job x on this machine
```

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Result`](#hatchway.mcp.Result)]

### hatchway.mcp.local_runner(`*`, agent='mcp', profile=None, timeout=None, busy_retries=1)

Run each request through `hatchway gate` on this machine, as this user.

A subprocess rather than a function call, so the gate’s lock, log and timeout behave
exactly as they do behind sshd.

`timeout` left out: this machine’s `busy_wait` plus its command `timeout` plus a
margin, read at each call as the gate reads them. A shorter one would kill the gate while
its command (in its own session) runs on, and the freed lock would let the next call run
beside it.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Result`](#hatchway.mcp.Result)]

### hatchway.mcp.mcp_mode(rule, profile, `*`, default='on')

How `rule` may be reached over MCP: `on` (a `read` rule always), `confirm`,
`flag` or `off`; `default` (the machine’s `[mcp] default`) when its class says nothing.

```pycon
>>> from hatchway.policy import Profile
>>> p = Profile.from_dict({"classes": {"w": {"mcp": "confirm"}},
...     "rule": [{"match": ["x"], "argv": ["x"], "class": "w"}]})
>>> mcp_mode(p.rules[0], p)
'confirm'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.mcp.mcp_refusal(rule, profile, `*`, flags_present, default='on')

Why `rule` may not be called over MCP now, or `None` when it may.

A connector call can come from an autonomous client (a proactive agent app, a scheduled
task) with nobody watching, so a class that is not `read` is reachable over MCP only
as its `[classes.NAME] mcp` says (`default`, the machine’s `[mcp] default`, when it
says nothing; `on` until an operator sets `flag`): `flag` while the file
`allow-mcp-NAME` exists in the config folder, `on` always, `off` never. This is
on top of the gate’s own `requires_flag`, and it is read at each call, so removing
the file switches the class off without restarting the server. A flag file is a
standing switch an operator sets, not a confirmation of each call. `flags_present`
is a set of flag file names, read only under `flag` (a string raises `TypeError`,
[`flag_names()`](hatchway.policy.html.md#hatchway.policy.flag_names)).

```pycon
>>> from hatchway.policy import Profile
>>> p = Profile.from_dict({"rule": [{"match": ["x"], "argv": ["x"], "class": "w"}], "classes": {"w": {}}})
>>> mcp_refusal(p.rules[0], p, flags_present=frozenset())
>>> mcp_refusal(p.rules[0], p, flags_present=frozenset(), default="flag")[:25]
"class 'w' is not served o"
>>> mcp_refusal(p.rules[0], p, flags_present=frozenset({"allow-mcp-w"}), default="flag")
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.mcp.mk_server(profile=None, `*`, runner=None, settings=None, classes=None, max_chars=6000, name=None, instructions=None, tag=None, tag_words=('session', 'repo', 'issue', 'reminder', 'pile', 'handoff', 'message'), timezone=None, confirmer=None, \*\*server_kwargs)

A `FastMCP` server over `profile`’s rules.

`runner` defaults to [`local_runner()`](#hatchway.mcp.local_runner) with the same profile. `server_kwargs`
go to `FastMCP` (`auth=`, `middleware=`): authentication belongs to whoever
serves this over a network, not to hatchway.

`timezone` (else `$HATCHWAY_TZ`): the reader’s zone, an IANA name; every UTC-marked
time in an answer is shown in it, with the zone named ([`hatchway.clock`](hatchway.clock.html.md#module-hatchway.clock)).

`confirmer`: asked at each call of a class whose mode is `confirm` (see
[`mk_tools()`](#hatchway.mcp.mk_tools)); left out, such a class refuses every call.

`tag` is the name the client knows this connector by. When given, every tool’s
description starts with it and the instructions say to search for it
([`tagged()`](#hatchway.mcp.tagged)): a client that holds many tools offers some only through a tool
search, which then finds all of these by one word. `tag_words` are the example words
the instructions offer for that search; give your own when the default ones name tools
this server does not have.

### hatchway.mcp.mk_tool(rule, `*`, runner, max_chars=6000, tz=None, refuse=None, confirm=None, rule_for=None, mode='')

One callable for `rule`, with a real signature, so any MCP host can type it.

`tz` (an IANA name): UTC-marked times in its answers are shown in that zone, named
([`hatchway.clock.localize()`](hatchway.clock.html.md#hatchway.clock.localize)), so a reader does not compare UTC with their clock.

`refuse(rule)` is asked at every call: a reason (the tool answers `refused: ...`,
nothing runs) or `None`. [`mk_tools()`](#hatchway.mcp.mk_tools) fills it with [`mcp_refusal()`](#hatchway.mcp.mcp_refusal).

`confirm(rule, words)` is asked at every call once the request words are built, and
answers like `refuse` ([`mk_tools()`](#hatchway.mcp.mk_tools) fills it with [`confirmation_refusal()`](#hatchway.mcp.confirmation_refusal)).

`rule_for(words)` is the rule the gate will pick for the request ([`mk_tools()`](#hatchway.mcp.mk_tools)
fills it with the profile’s `rule_for`): a call it decides with another rule is
refused, since the tool’s positional values could otherwise spell a longer rule (a read
tool’s `["close", "5"]` running `gh issue close`) whose class is not served here.
The deciding gate checks the same with its own profile: the call carries `rule.match`
to the runner (`_EXPECT`), which hands it to the gate.

`mode` (the MCP mode this tool serves the rule in, [`mcp_mode()`](#hatchway.mcp.mcp_mode) on this machine;
[`mk_tools()`](#hatchway.mcp.mk_tools) fills it) travels the same way and the gate refuses a request its own
profile and `[mcp] default` would reach in another mode. `""`: not sent.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)

### hatchway.mcp.mk_tools(profile, `*`, runner, classes=None, max_chars=6000, tz=None, flags_present=None, default_mode=None, confirmer=None)

The tools for every rule of `profile` in one of `classes`, in profile order.

`classes` left out: the profile’s own `serve` classes, else reading only.

A class left out is not offered at all; one offered is still decided by the gate,
so a gated class whose flag is absent answers “refused” rather than running.

A class that is not `read` is also refused here when its profile table says
`mcp = "flag"` (or the machine’s `[mcp] default` does) and no file `allow-mcp-NAME`
exists ([`mcp_refusal()`](#hatchway.mcp.mcp_refusal)). `flags_present` (`() -> set of flag file names`, called
per call) and `default_mode` default to this machine’s settings. [`mk_tool()`](#hatchway.mcp.mk_tool) alone
is the unguarded primitive: build tools with this function.

A class whose mode is `confirm` asks `confirmer(question) -> bool` at each call (the
seam for MCP elicitation or any out-of-band approval); with none wired, or when it says
anything but `True` or raises, the call is refused ([`confirmation_refusal()`](#hatchway.mcp.confirmation_refusal)).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)]

### hatchway.mcp.pinned_ssh(known_hosts, `*`, port=None)

The `ssh` command a server-side connector reaches a gate with: no prompt, the far
host’s key checked strictly against `known_hosts` (pinned by whoever provisioned the
connector, never learned on first use), and a far end that accepts then stalls dropped
in about ten seconds rather than at the request’s timeout. `port`: a tunnel’s local end.

```pycon
>>> pinned_ssh("/k/known_hosts", port=2222)[-4:]
('-p', '2222', '-o', 'StrictHostKeyChecking=yes')
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### hatchway.mcp.pinned_ssh_runner(destination, `*`, identity, known_hosts, port=None, \*\*kwargs)

[`ssh_runner()`](#hatchway.mcp.ssh_runner) over [`pinned_ssh()`](#hatchway.mcp.pinned_ssh): how a connector on a server reaches a
machine’s gate (directly, or through the reverse tunnel the machine keeps to the server,
`port` being the tunnel’s end) with a key confined there to `hatchway gate`.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Result`](#hatchway.mcp.Result)]

### hatchway.mcp.probe_then_send(runners, \*, probe, probe_match, none_status, is_none=None, is_down=<function unreachable>, is_refusal=<function \_is_refusal>, confirms=None, ambiguous_status=126, probe_deadline=25.0, send_deadline=None, probe_class=None, profile, classes=None, flags_present=None, default_mode=None)

For a request exactly one machine may carry out (it changes something): ask every
machine the read-only `probe(request)` at once (exit 0: “it is here”), then send the
request to the one that said yes, and to no other.

`probe_match` is the `match` of the rule of `profile` (the server’s, as given to
[`mk_tools()`](#hatchway.mcp.mk_tools)) that serves the probe, and `profile` says its class (`probe_class`
may only repeat it). That class must be one the server offers (`classes`, as
[`mk_tools()`](#hatchway.mcp.mk_tools) takes them: the profile’s `serve` classes, else reading only), or this
is refused when built. Pass the same `classes` as to [`mk_tools()`](#hatchway.mcp.mk_tools): this checks the
operator’s own wiring, it cannot see what the server was given. At each call, before any
machine is asked, the probe is checked as a tool’s own call is: its words must be decided
by that rule (not a longer one), and its class must be served over MCP ([`mcp_refusal()`](#hatchway.mcp.mcp_refusal), with `flags_present` and
`default_mode` as [`mk_tools()`](#hatchway.mcp.mk_tools) takes them); a class served by `confirm` or `off`
is refused when this is built. The probe then goes out expecting that rule, class and mode,
so a gate that receives them (a local runner, or `ssh_runner(mark=True)`; unmarked,
nothing travels) refuses it when it would decide it otherwise; the request itself keeps
the caller’s expected rule. `none_status` is the probe command’s own “not here”
([`RESERVED_STATUSES`](#hatchway.mcp.RESERVED_STATUSES) are refused when this is built); `is_none(answer)` can ask
for more than the status (say, the command’s own words on stderr). Each runner must be
one machine: a [`fan_out()`](#hatchway.mcp.fan_out), [`with_fallback()`](#hatchway.mcp.with_fallback) or [`routed_runner()`](#hatchway.mcp.routed_runner) part may hide
a machine it could not reach, so it is refused when this is built
(a wrapper must keep the mark: [`COMPOSITE_ATTR`](#hatchway.mcp.COMPOSITE_ATTR)). Build the probe from the same
words the request names, or check the yes with `confirms`.

The probe and the checks (`confirms`, `is_none`, `is_down`, `is_refusal`, and
`flags_present`) are the operator’s: one that raises answers with a refusal naming only
the exception’s type, never its message, which goes to no log either.

Sent only when exactly one machine said yes and every other one was checked (it said
`none_status`): a machine that could not be checked (down, late, refused, failed, or a
yes `confirms(request, answer)` rejects) may be the one, so a single yes beside it is
not enough. Otherwise nothing is sent and the answer names each machine and why:
several yeses or a single yes beside an unchecked machine is `ambiguous_status`
(default a refusal: the caller must narrow the request, say by naming the machine
through [`routed_runner()`](#hatchway.mcp.routed_runner)); no yes is `none_status`, or a refusal when every
machine refused. With no yes and a machine that could not be checked, the status says
which way ([`LATE`](#hatchway.mcp.LATE), `UNREACHABLE` or its own failure), never `none_status`.
The send waits for its runner, whose own timeout applies; a `send_deadline` answers
[`LATE`](#hatchway.mcp.LATE) after that many seconds instead, with a note that it may still run there
(it is not stopped), so the caller does not repeat it blindly. The target may move between the probe and the send: the send then fails with
the command’s own error.

```pycon
>>> from hatchway.policy import Profile
>>> has = Profile.from_dict({"rule": [{"match": ["has"], "argv": ["true"], "max_positional": 1}]})
>>> sent = []
>>> def machine(name, has):
...     def run(request):
...         if request.startswith("has "):
...             return Result(0 if has else 3, "", "" if has else "not here")
...         sent.append(name)
...         return Result(0, f"done on {name}", "")
...     return run
>>> send = probe_then_send({"a": machine("a", False), "b": machine("b", True)},
...                        probe=lambda r: "has " + r.split(maxsplit=1)[1],
...                        probe_match=["has"], none_status=3, profile=has)
>>> send("tell x").out, sent
('done on b', ['b'])
>>> both = probe_then_send({"a": machine("a", True), "b": machine("b", True)},
...                        probe=lambda r: "has x", probe_match=["has"], none_status=3,
...                        profile=has)
>>> r = both("tell x"); r.status, r.err.splitlines()[0], sent
(126, 'Nothing was sent: more than one machine said yes:', ['b'])
```

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Result`](#hatchway.mcp.Result)]

### hatchway.mcp.routed_runner(default, routes)

Send a request to the runner of the longest leading words it matches in `routes`.

A key is one word or several separated by spaces; the longest key that the request’s
first words match wins, else `default`. So one server can answer about sessions from
every machine and about one store from one: `routed_runner(server, {"crowsnest":
fan_out(...), "crowsnest intent": server})`.

```pycon
>>> run = routed_runner(lambda r: "default", {"a": lambda r: "a", "a b": lambda r: "a b"})
>>> run("a b c"), run("a c"), run("ab"), run("z")
('a b', 'a', 'default', 'default')
```

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Result`](#hatchway.mcp.Result)]

### hatchway.mcp.ssh_runner(destination, `*`, identity=None, ssh=('ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8'), timeout=180, busy_retries=1, mark=False)

Send each request over SSH to `destination`, whose key’s forced command is the gate.

The request travels as the remote command, which sshd hands to the forced command as
`$SSH_ORIGINAL_COMMAND`; it is never run by a remote shell.

`mark=True` leads the request with a marker word (`hatchway.gate.mark_request()`)
carrying `via` and the sanitised `client` of the call, so the far gate logs them (as
`relayed_client`: over SSH a label is only claimed), and the `match` of the rule the
tool was built from, so the far gate refuses a request its own profile would decide with
another rule (a longer rule only the far profile has). The label is data, never a
decision input; the rule can only refuse. Unmarked, the far gate checks none of this
(the rule, its class, its MCP mode): over SSH they travel only in the marker. Off by
default: a far gate older than the marker does not know the word and would refuse every
request, so turn it on once the far side is updated (a gate with the marker but older
than its rule part logs the rule as part of the label and does not check it).

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Result`](#hatchway.mcp.Result)]

### hatchway.mcp.tag_lines(name, text)

Every non-blank line of `text` prefixed with `[name]`, so merged rows say whose they are.

```pycon
>>> print(tag_lines("tw", "busy  a\n\nidle  b"), end="")
[tw] busy  a

[tw] idle  b
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.mcp.tagged(tag, instructions, tools, `*`, words=('session', 'repo', 'issue', 'reminder', 'pile', 'handoff', 'message'))

`instructions` and `tools` marked with the connector’s name `tag`.

Each tool’s description starts with `"<tag>: "`, and the instructions end with how
to find a tool the client has not loaded: search its tools for `tag` and a word.
`words` are the words offered. Name what this server has: a word it lacks sends the
client’s search to some other connector’s tools.

```pycon
>>> def f(): "Read one file."
>>> text, (g,) = tagged("Fleet", "Tools.", [f])
>>> g.__doc__
'Fleet: Read one file.'
>>> text.endswith("(session, repo, issue, reminder, pile, handoff, message).")
True
>>> tagged("Voice", "", [], words=["style", "note"])[0].endswith("(style, note).")
True
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)]]

### hatchway.mcp.tool_name(rule)

The MCP name of a rule: its `tool` key, else its words joined by underscores.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.mcp.unreachable(result)

Whether `result` is ssh failing to connect, as opposed to the far side answering.

Only then is it safe to ask someone else: the request never reached the gate, so it
ran nowhere. A timeout is not that (the command may have run), and neither is a
connection lost once it was open. One case cannot be told apart: a connection reset while
ssh writes to it, which it reports in the words of a reset before the login. So a fallback
is for reads; a request that changes something goes to one machine. A gate never answers 255 for its command
(`hatchway.gate.COMMAND_SAID_255`); one older than that may, and if its command’s
own ssh printed one of these lines, the request is taken for one that ran nowhere: update
every gate before the server that asks them.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### hatchway.mcp.with_fallback(primary, fallback, \*, note="(the first machine did not answer; this is the fallback's view)\\n", is_down=<function unreachable>)

`primary`, unless it could not be reached; then `fallback`, with `note` first.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Result`](#hatchway.mcp.Result)]
