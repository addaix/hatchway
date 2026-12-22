# hatchway

hatchway: a narrow, logged opening through which an outside agent reaches your tools.

An agent that lives elsewhere (a personal assistant on its own cloud VM, a phone
shortcut, another machine’s scheduler) gets one SSH key. That key can do one thing:
run [`gate()`](#hatchway.gate), which reads the requested command line, checks it against a profile
(an allowlist kept as data), logs it, and runs it without a shell, or refuses.

```pycon
>>> from hatchway import decide, load_profile
>>> profile = load_profile("claude-fleet")
>>> decide("crowsnest triage --quiet", profile).allowed
True
>>> decide("crowsnest spawn x --prompt hi", profile).allowed   # gated off by default
False
```

### Functions

| [`authorize`](#hatchway.authorize)(public_key, \*, agent[, profile, ...])   | Add (or confirm) the gate's line for `public_key`, keeping every other line.                        |
|-----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------|
| [`decide`](#hatchway.decide)(request, profile, \*[, flags_present, ...]) | Decide what to do with `request` (the agent's command line, as SSH hands it).                       |
| [`describe`](#hatchway.describe)(profile)                                  | One line per rule, for the `help` answer an agent gets.                                             |
| [`gate`](#hatchway.gate)([request, agent, profile, settings])          | Decide and run one request.                                                                         |
| [`install_schedule`](#hatchway.install_schedule)(\*[, every, dry_run, ...])        | Run the snapshot every `every` seconds.                                                             |
| [`install_skills`](#hatchway.install_skills)(\*[, homes, force, dry_run])        | Link the bundled skills (and agents, if any) into each Claude home.                                 |
| [`key_line`](#hatchway.key_line)(public_key, \*, agent[, profile, ...])    | The `authorized_keys` line that confines `public_key` to the gate.                                  |
| [`load_profile`](#hatchway.load_profile)([name_or_path, settings, check])      | The profile, with `extends` resolved.                                                               |
| [`load_settings`](#hatchway.load_settings)(\*[, config_file])                   | Read `config.toml` (absent is fine) into [`Settings`](#hatchway.Settings). |
| [`revoke`](#hatchway.revoke)(agent, \*[, authorized_keys, dry_run, ...]) | Remove every line whose forced command is the gate for `agent`.                                     |
| [`snapshot`](#hatchway.snapshot)(\*[, profile, settings])                  | Run every snapshot request once; return the index that was written.                                 |

### Classes

| [`Decision`](#hatchway.Decision)(allowed, request[, reason, rule, ...])   | What the gate does with a request: run `argv`, print `path`, or refuse.   |
|----------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------|
| [`Profile`](#hatchway.Profile)(rules[, classes, name, snapshot, ...])    | A named set of rules plus the gating of their classes.                    |
| [`Rule`](#hatchway.Rule)(match[, argv, kind, klass, flags, ...])      | One allowed command shape.                                                |
| [`Settings`](#hatchway.Settings)([profile, path, timeout, ...])           | The resolved configuration the gate and the snapshot run with.            |

### *class* hatchway.Decision(allowed, request, reason='', rule=None, argv=(), path='', stdin=None, located=None, quotes=False)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

What the gate does with a request: run `argv`, print `path`, or refuse.

#### located *: [object](https://docs.python.org/3/builtins/functions.html#object)* *= None*

a `tree` rule’s checked path (`tree.Located`), carried to the gate that opens it

#### quotes *: [bool](https://docs.python.org/3/builtins/functions.html#bool)* *= False*

not for the log of a rule
whose words may be private

* **Type:**
  a refusal whose `reason` quotes a word of the request

### *class* hatchway.Profile(rules, classes=dict(), name='', snapshot=(), instructions='', serve=(), warnings=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A named set of rules plus the gating of their classes.

#### rule_for(tokens)

The rule with the longest `match` that prefixes `tokens`.

* **Return type:**
  [`Rule`](hatchway.policy.html.md#hatchway.policy.Rule) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### serve *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

the classes a connector over this profile offers when the caller names none (empty:
reading only). A profile made for one purpose (`listening`) says so here.

#### warnings *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

what [`hatchway.check.check_profile()`](hatchway.check.html.md#hatchway.check.check_profile) found when the profile was loaded with
`check=True` (one line each); empty otherwise. Never consulted by a decision.

### *class* hatchway.Rule(match, argv=(), kind='exec', klass='read', flags=frozenset({}), value_flags=(), max_positional=0, min_positional=0, positional_pattern='[A-Za-z0-9][A-Za-z0-9._@:+-]{0,127}', root='', help='', tool='', arg='', param='', stdin='', reply='', tail=(), positional_also=(), tree='', action='', withhold=False)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One allowed command shape.

`kind` is `exec` (run `argv` plus the checked extras), `file` (print one
file, named by the single positional argument, from the directory `root`) or `tree`
(`action` `list` or `read`: a folder or a text file anywhere under the folders the
machine’s config names for the tree `tree`; see [`hatchway.tree`](hatchway.tree.html.md#module-hatchway.tree)).
`klass` groups rules for gating: a class listed in the profile’s `[classes]`
table with `requires_flag` is refused until that flag file exists.

`tool`, `param` and `arg` only name things for other transports (the MCP
tool’s name, its positional parameter’s name and that parameter’s description); `stdin` names a `free` value flag
whose value is written to the command’s standard input instead of its arguments,
so a body of text (a note to publish) never lands in `argv`. `reply` shapes a
successful answer for those transports: a template whose only field is `{out}`, the
command’s output stripped (a published link turned into a line to paste elsewhere).
`tail` is fixed words placed after the request’s arguments (`-`, for a command
that reads its text from standard input only in that position). `withhold` keeps the
request’s arguments out of the gate’s log (the rule’s words and the arguments’ length
are logged instead), for arguments that are themselves personal data: search words, a
conversation’s reference naming the person written to.

#### positional_also *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

an argument must fullmatch every one too

* **Type:**
  narrowings of `positional_pattern` (`[[narrow]]`)

#### tree *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

the configured tree (`[trees.NAME]`) and `list` or `read`

* **Type:**
  a `tree` rule

### *class* hatchway.Settings(profile='claude-fleet', path=list(), timeout=120, busy_wait=30, busy_queue=4, roots=dict(), dispatch_roots=list(), trees=dict(), snapshot_to='', mcp_default='on', config_dir=config_dir(), data_dir=data_dir())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The resolved configuration the gate and the snapshot run with.

#### all_roots()

File-rule roots: `out` (the snapshot) always, plus the configured ones.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

#### mcp_default *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= 'on'*

how a class that does not say `mcp` is reached over MCP (`config.toml` `[mcp] default`):
`on` (the long-standing behaviour) or `flag` (needs `allow-mcp-NAME`)

#### served_trees()

The configured trees, each also refusing the gate’s own config and records.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Tree`](hatchway.tree.html.md#hatchway.tree.Tree)]

#### trees *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Tree](hatchway.tree.html.md#hatchway.tree.Tree)]*

the folders each tree rule may read, parsed (a bad table raises)

* **Type:**
  `[trees.NAME]`

### hatchway.authorize(public_key, `*`, agent, profile=None, from_='100.64.0.0/10,fd7a:115c:a1e0::/48', authorized_keys='~/.ssh/authorized_keys', replace=False, dry_run=False, settings=None)

Add (or confirm) the gate’s line for `public_key`, keeping every other line.

Returns `{"action": "added" | "ok" | "replaced" | "conflict", ...}`, plus
`"warnings"` when `from_` admits more than one machine (see `from_warning()`).
A line for the same key with different options is a `conflict` unless `replace`.
The command line asks for `--from` (an address, or `tailnet`) or `--anywhere`
rather than defaulting; this function keeps the tailnet range as its default.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.decide(request, profile, `*`, flags_present=frozenset({}), dispatch_roots=(), roots=None, trees=None, expect=(), expect_class='', expect_mode='', mcp_default='on')

Decide what to do with `request` (the agent’s command line, as SSH hands it).

`flags_present` names the flag files that exist (a gated class needs its flag);
`dispatch_roots` are the directories a `path_under_roots` value must sit in;
`roots` maps a file rule’s `root` name to a directory; `trees` maps a tree rule’s
`tree` name to its configured [`Tree`](hatchway.tree.html.md#hatchway.tree.Tree) (none: every tree rule is
refused).

`expect` (a rule’s `match`, sent by an MCP server with the request) refuses a request
this profile decides with any other rule, longer or shorter: a tool built from one
machine’s copy of a rule cannot reach a longer rule only the deciding machine’s profile
has, nor run under a broader rule when that profile lacks the tool’s own. It can only
refuse; left empty, nothing changes.

`expect_mode` (the mode the tool serves that rule in, `effective_mcp_mode()` of the tool’s
machine) refuses a request whose rule this profile reaches over MCP in another mode, with
`mcp_default` (this machine’s `[mcp] default`) standing for a class that says nothing.

`expect_class` (the class of that rule, sent the same way) refuses a request this profile
decides with the same `match` under another class: an MCP mode (`flag`, `confirm`,
`off`) is enforced only from the server’s own copy of the profile, so a far profile
that files the rule under a different class (say a stricter one, whose mode the server
never applied) must not serve it. It compares class names, not modes.

```pycon
>>> q = Profile.from_dict({"rule": [{"match": ["gh", "issue"], "argv": ["gh", "issue"]},
...     {"match": ["gh", "issue", "close"], "argv": ["gh", "issue", "close"]}]})
>>> decide("gh issue close 5", q, expect=["gh", "issue"]).reason
"this machine decides the request with another rule than the tool's 'gh issue'"
```

```pycon
>>> p = Profile.from_dict({"rule": [
...     {"match": ["snapshot"], "kind": "file", "root": "out"}]})
>>> decide("snapshot ../../.ssh/id_ed25519", p, roots={"out": "/tmp/o"}).allowed
False
```

* **Return type:**
  [`Decision`](hatchway.policy.html.md#hatchway.policy.Decision)

### hatchway.describe(profile)

One line per rule, for the `help` answer an agent gets.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.gate(request=None, `*`, agent='agent', profile=None, settings=None)

Decide and run one request. `request` defaults to `$SSH_ORIGINAL_COMMAND`.

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### hatchway.install_schedule(\*, every=300, dry_run=False, use_whenthen=None, source='hatchway schedule', quote='', home=None, platform=None, run=<function run>, which=<function which>)

Run the snapshot every `every` seconds.

Through whenthen when it is there (`use_whenthen=None` decides; an interval under a
minute cannot be a whenthen job), else with launchd (macOS) or a systemd user timer.
`home`, `platform`, `run` and `which` are the seams a test replaces (see
[`hatchway.jobs.load_user_job()`](hatchway.jobs.html.md#hatchway.jobs.load_user_job)).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.install_skills(`*`, homes=None, force=False, dry_run=False)

Link the bundled skills (and agents, if any) into each Claude home. Idempotent;
something else already at a name is reported as `conflict` and left alone.
Rows are those of `hatchway._bundled.install_bundled()`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### hatchway.key_line(public_key, `*`, agent, profile=None, from_='100.64.0.0/10,fd7a:115c:a1e0::/48', binary=None)

The `authorized_keys` line that confines `public_key` to the gate.

```pycon
>>> key_line("ssh-ed25519 AAAAC3Nz hatch", agent="muse", binary="/b/hatchway")
'command="/b/hatchway gate --agent muse",restrict,from="100.64.0.0/10,fd7a:115c:a1e0::/48" ssh-ed25519 AAAAC3Nz hatch'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.load_profile(name_or_path='claude-fleet', `*`, settings=None, check=False)

The profile, with `extends` resolved.

`check=True` also fills [`Profile.warnings`](#hatchway.Profile.warnings) with what
[`hatchway.check.check_profile()`](hatchway.check.html.md#hatchway.check.check_profile) finds (a rule redefined from a bundled one, a class
dropped, or a refusal at load, which loads the profile a second time). It is for
long-lived callers that can say so (the MCP server, `setup`), not the gate, which is
a new process per request and must not pay for it or print it.

* **Return type:**
  [`Profile`](hatchway.policy.html.md#hatchway.policy.Profile)

### hatchway.load_settings(`*`, config_file=None, \*\*overrides)

Read `config.toml` (absent is fine) into [`Settings`](#hatchway.Settings).

* **Return type:**
  [`Settings`](hatchway.config.html.md#hatchway.config.Settings)

### hatchway.revoke(agent, `*`, authorized_keys='~/.ssh/authorized_keys', dry_run=False, settings=None)

Remove every line whose forced command is the gate for `agent`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.snapshot(`*`, profile=None, settings=None)

Run every snapshot request once; return the index that was written.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### Modules

| [`apply`](hatchway.apply.html.md#module-hatchway.apply)         | Change a machine's private profile and prove the change, or put it back.                             |
|--------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------|
| [`audit`](hatchway.audit.html.md#module-hatchway.audit)         | An attributed audit page from the gate's `calls.jsonl`: who changed what, and when.                  |
| [`check`](hatchway.check.html.md#module-hatchway.check)         | Check a private profile against the rules it shadows.                                                |
| [`clock`](hatchway.clock.html.md#module-hatchway.clock)         | Times in an answer, in the reader's own zone, with the zone named.                                   |
| [`config`](hatchway.config.html.md#module-hatchway.config)       | Where hatchway keeps its configuration and its records, and how a profile is found.                  |
| [`connector`](hatchway.connector.html.md#module-hatchway.connector) | Serve a profile to claude.ai from your own machine: OAuth for exactly one identity, behind a tunnel. |
| [`install`](hatchway.install.html.md#module-hatchway.install)     | Putting a hatch on a machine: the `authorized_keys` line, the snapshot timer, the skills.            |
| [`jobs`](hatchway.jobs.html.md#module-hatchway.jobs)           | Write a per-user launchd agent or systemd user unit and load it: the one place that does.            |
| [`mcp`](hatchway.mcp.html.md#module-hatchway.mcp)             | The second transport: a profile served as MCP tools, one tool per rule.                              |
| [`policy`](hatchway.policy.html.md#module-hatchway.policy)       | The allowlist: which command lines an outside agent may run, decided without running anything.       |
| [`tree`](hatchway.tree.html.md#module-hatchway.tree)           | Read-only access to allowlisted folder trees: the `tree` rule kind.                                  |
| [`tunnel`](hatchway.tunnel.html.md#module-hatchway.tunnel)       | Keep a reverse tunnel up, so a server can reach this machine's gate through loopback.                |
